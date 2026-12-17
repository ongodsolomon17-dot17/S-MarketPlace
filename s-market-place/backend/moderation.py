"""Moderation core: warnings, hiding / unhiding / removing products, suspending traders, reversing actions.
Every action is written to the trader's record (mod_actions, so it can be appealed) and to the chained staff audit log."""
from flask import jsonify

import escrow_service
import staff_service as ss
from helpers import iso

APPEALABLE = {'warning', 'product_hidden', 'edits_required', 'product_removed', 'suspension', 'corridor'}
KIND_LABEL = {'warning': 'Warning', 'product_hidden': 'Product hidden', 'edits_required': 'Product hidden until edited',
              'product_removed': 'Product removed', 'suspension': 'Account suspended', 'corridor': 'Cross-border selling'}
MIN_REASON = 20


def reason_text(raw, minimum=MIN_REASON):
    text = ' '.join(str(raw or '').split())[:600]
    return text if len(text) >= minimum else None


def _new_action(con, p, kind, trader, product, reason, strike):
    return con.execute(
        'INSERT INTO mod_actions(kind, trader_id, product_id, product_name, strike, reason, country, created_by) VALUES(%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id',
        (kind, trader['id'], product['id'] if product else None, (product['name'] if product else '')[:160], bool(strike), reason, trader['country'], p['id'])).fetchone()['id']


def strike_count(con, trader_id):
    return con.execute("SELECT COUNT(*) AS n FROM mod_actions WHERE trader_id=%s AND strike AND status='active'", (trader_id,)).fetchone()['n']


def _tell_trader(con, trader_id, title, body):
    escrow_service.notify(con, trader_id, title, body, 'trader-dashboard')


def _appeal_hint(action_id):
    return f' Case #{action_id}. If you disagree, open Account → Moderation and appeal within 7 days.'


def act_on_product(con, p, user, product_id, action, reason, data, strike=False):
    """Do one moderation action on a reported product. Returns a Flask response."""
    if action not in ('warn', 'hide', 'require_edits', 'remove', 'unhide', 'dismiss'):
        return jsonify(error='Choose a valid action.'), 400
    row = con.execute('SELECT p.*, u.id AS tid, u.store_name, u.username, u.country, u.suspended_at FROM products p JOIN users u ON u.id=p.trader_id WHERE p.id=%s FOR UPDATE OF p', (product_id,)).fetchone()
    if not row or not ss.can_see_country(p, row['country']):
        return jsonify(error='Product not found.'), 404
    if action == 'remove' and 'product.remove' not in p['perms']:
        return jsonify(error='Your role cannot remove products permanently.', missing_permission='product.remove'), 403
    text = reason_text(reason, 10 if action == 'dismiss' else MIN_REASON)
    if not text:
        return jsonify(error=f'Write the reason ({10 if action == "dismiss" else MIN_REASON}+ characters). The trader will see it.'), 400
    trader = {'id': row['tid'], 'country': row['country']}
    product = {'id': row['id'], 'name': row['name']}
    label = f"{row['name']} ({row['store_name'] or row['username']})"
    hidden_action = None
    if action == 'unhide':
        if not row['admin_hidden_at']:
            return jsonify(error='This product was not hidden by an admin.'), 400
        hidden_action = con.execute('SELECT * FROM mod_actions WHERE id=%s', (row['admin_hidden_action'],)).fetchone() if row['admin_hidden_action'] else None
        if hidden_action and hidden_action['created_by'] != p['id'] and 'action.reverse_others' not in p['perms']:
            return jsonify(error="Only the admin who hid it (or someone allowed to reverse others' actions) can unhide it.", missing_permission='action.reverse_others'), 403
    if action in ('hide', 'require_edits') and row['admin_hidden_at']:
        return jsonify(error='An admin already hid this product. Unhide it first, or remove it.'), 400
    if action == 'remove' and row['deleted_at'] and row['admin_hidden_at']:
        return jsonify(error='This product was already removed.'), 400
    if action in ('hide', 'require_edits', 'remove', 'warn') and row['deleted_at'] and not row['admin_hidden_at']:
        return jsonify(error='The trader already deleted this product.'), 400
    if action == 'unhide':
        if row['purged_at']:
            return jsonify(error='This product was erased permanently (30 days after removal) and cannot be restored.'), 409
        if row['suspended_at'] and not (hidden_action and hidden_action['kind'] == 'suspension'):
            return jsonify(error="The trader's shop is suspended. Reactivate the trader first; the product would stay hidden otherwise."), 409
    needed = ss.confirm(con, data)
    if needed:
        return needed

    action_id = None
    if action == 'warn':
        action_id = _new_action(con, p, 'warning', trader, product, text, strike)
        _tell_trader(con, trader['id'], 'Warning about one of your products', f"{row['name']}: {text}" + _appeal_hint(action_id))
    elif action in ('hide', 'require_edits'):
        kind = 'product_hidden' if action == 'hide' else 'edits_required'
        action_id = _new_action(con, p, kind, trader, product, text, strike)
        con.execute('UPDATE products SET is_paused=TRUE, is_active=FALSE, admin_hidden_at=NOW(), admin_hidden_action=%s WHERE id=%s', (action_id, product_id))
        _tell_trader(con, trader['id'], 'A product was hidden', f"{row['name']} is hidden. {text}" + _appeal_hint(action_id))
    elif action == 'remove':
        action_id = _new_action(con, p, 'product_removed', trader, product, text, True if strike is None else strike)
        con.execute('UPDATE products SET is_active=FALSE, is_paused=FALSE, deleted_at=NOW(), admin_hidden_at=NOW(), admin_hidden_action=%s WHERE id=%s', (action_id, product_id))
        _tell_trader(con, trader['id'], 'A product was removed', f"{row['name']} was removed. {text}" + _appeal_hint(action_id))
    elif action == 'unhide':
        con.execute('UPDATE products SET is_active=TRUE, is_paused=FALSE, deleted_at=CASE WHEN %s THEN NULL ELSE deleted_at END, admin_hidden_at=NULL, admin_hidden_action=NULL WHERE id=%s',
                    (bool(hidden_action and hidden_action['kind'] == 'product_removed') or bool(row['deleted_at'] and not hidden_action), product_id))
        if hidden_action:
            con.execute("UPDATE mod_actions SET status='reversed', reversed_by=%s, reversed_at=NOW(), reverse_reason=%s WHERE id=%s AND status='active'", (p['id'], text, hidden_action['id']))
        _tell_trader(con, trader['id'], 'Your product is visible again', f"{row['name']} is back on the shop. {text}")
        action_id = hidden_action['id'] if hidden_action else None
    # close the open reports on this product
    if action in ('warn', 'hide', 'require_edits', 'remove'):
        con.execute("UPDATE product_reports SET status='resolved', resolution=%s, resolved_at=NOW() WHERE product_id=%s AND status='open'", ('hide' if action != 'warn' else 'warn', product_id))
    elif action == 'dismiss':
        con.execute("UPDATE product_reports SET status='dismissed', resolution='dismiss', resolved_at=NOW() WHERE product_id=%s AND status='open'", (product_id,))
    strikes = strike_count(con, trader['id'])
    ss.log(con, p, f'product.{action}', 'moderation', target_type='product', target_id=product_id, target_label=label, reason=text, case_id=action_id,
           impact=action == 'remove', country=row['country'], after={'strikes': strikes})
    if action != 'unhide' and strike and strikes >= 3:
        for admin_id in ss.admin_ids(con):
            escrow_service.notify(con, admin_id, 'A trader reached 3 strikes', f"{row['store_name'] or row['username']} has {strikes} active strikes. Consider a suspension review.", 'admin')
    return jsonify(message={'warn': 'Warning sent.', 'hide': 'Product hidden. The trader was notified.', 'require_edits': 'Product hidden until it is edited.',
                            'remove': 'Product removed.', 'unhide': 'Product is visible again.', 'dismiss': 'Reports dismissed.'}[action], action_id=action_id, strikes=strikes)


def lift_suspension(con, trader_id, action_id):
    con.execute("UPDATE users SET suspended_at=NULL, suspended_until=NULL, suspend_reason='' WHERE id=%s", (trader_id,))
    con.execute('UPDATE products SET is_active=TRUE, is_paused=FALSE, admin_hidden_at=NULL, admin_hidden_action=NULL '
                'WHERE trader_id=%s AND admin_hidden_action=%s AND deleted_at IS NULL', (trader_id, action_id))


def reverse_blocker(con, action):
    """A reason this action can no longer be undone (or None). A removed product is erased for good 30 days later."""
    if action['status'] == 'active' and action['kind'] in ('product_hidden', 'edits_required', 'product_removed') and action['product_id']:
        row = con.execute('SELECT purged_at FROM products WHERE id=%s', (action['product_id'],)).fetchone()
        if not row or row['purged_at']:
            return 'The product was erased permanently, so this cannot be undone.'
    return None


def reverse_effect(con, action, by_id, reason):
    """Undo what a moderation action did. Returns True when something was reversed."""
    if action['status'] != 'active':
        return False
    if action['kind'] in ('product_hidden', 'edits_required', 'product_removed') and action['product_id']:
        con.execute('UPDATE products SET is_active=TRUE, is_paused=FALSE, deleted_at=NULL, admin_hidden_at=NULL, admin_hidden_action=NULL '
                    'WHERE id=%s AND admin_hidden_action=%s', (action['product_id'], action['id']))
    elif action['kind'] == 'suspension':
        lift_suspension(con, action['trader_id'], action['id'])
    elif action['kind'] == 'corridor' and action.get('ref_id'):
        con.execute("UPDATE cross_border_requests SET status='approved', decided_at=NOW(), updated_at=NOW(), decision_reason=%s "
                    "WHERE id=%s AND status IN ('declined','paused','revoked')", ('Reversed: ' + reason[:500], action['ref_id']))
    con.execute("UPDATE mod_actions SET status='reversed', reversed_by=%s, reversed_at=NOW(), reverse_reason=%s WHERE id=%s", (by_id, reason[:600], action['id']))
    return True


def suspend_trader(con, p, trader, reason, until, data):
    """Suspend a trader: shop products hidden, payouts and new listings paused. They can still sign in to read the reason and appeal."""
    if trader['suspended_at']:
        return jsonify(error='This trader is already suspended.'), 400
    needed = ss.confirm(con, data)
    if needed:
        return needed
    action_id = con.execute(
        "INSERT INTO mod_actions(kind, trader_id, strike, reason, country, created_by) VALUES('suspension',%s,FALSE,%s,%s,%s) RETURNING id",
        (trader['id'], reason, trader['country'], p['id'])).fetchone()['id']
    con.execute('UPDATE users SET suspended_at=NOW(), suspended_until=%s, suspend_reason=%s WHERE id=%s', (until, reason[:500], trader['id']))
    hidden = con.execute('UPDATE products SET is_active=FALSE, is_paused=TRUE, admin_hidden_at=NOW(), admin_hidden_action=%s '
                         'WHERE trader_id=%s AND admin_hidden_at IS NULL AND deleted_at IS NULL AND is_active', (action_id, trader['id'])).rowcount
    when = f" until {until.strftime('%d %b %Y')}" if until else ''
    _tell_trader(con, trader['id'], 'Your account was suspended', f'Your shop is hidden{when}. {reason}' + _appeal_hint(action_id))
    ss.log(con, p, 'trader.suspend', 'member', target_type='trader', target_id=trader['id'], target_label=trader['store_name'] or trader['username'],
           reason=reason, case_id=action_id, impact=True, country=trader['country'], before={'status': 'active'}, after={'status': 'suspended', 'products_hidden': hidden})
    return jsonify(message='Account suspended. The shop is hidden and payouts are paused.', action_id=action_id, products_hidden=hidden)


def reactivate_trader(con, p, trader, reason, data):
    if not trader['suspended_at']:
        return jsonify(error='This trader is not suspended.'), 400
    needed = ss.confirm(con, data)
    if needed:
        return needed
    action = con.execute("SELECT * FROM mod_actions WHERE trader_id=%s AND kind='suspension' AND status='active' ORDER BY id DESC LIMIT 1", (trader['id'],)).fetchone()
    if action:
        reverse_effect(con, action, p['id'], reason)
    else:
        lift_suspension(con, trader['id'], -1)
    _tell_trader(con, trader['id'], 'Your account is active again', f'Your shop is back. {reason}')
    ss.log(con, p, 'trader.reactivate', 'member', target_type='trader', target_id=trader['id'], target_label=trader['store_name'] or trader['username'],
           reason=reason, case_id=action['id'] if action else None, country=trader['country'], before={'status': 'suspended'}, after={'status': 'active'})
    return jsonify(message='Account reactivated. The shop is visible again.')


def expire_suspensions(con):
    """Called by the periodic housekeeping: lift suspensions whose end date has passed."""
    for t in con.execute('SELECT id, store_name, username, country FROM users WHERE suspended_at IS NOT NULL AND suspended_until IS NOT NULL AND suspended_until <= NOW()').fetchall():
        action = con.execute("SELECT * FROM mod_actions WHERE trader_id=%s AND kind='suspension' AND status='active' ORDER BY id DESC LIMIT 1", (t['id'],)).fetchone()
        if action:
            reverse_effect(con, action, 0, 'The suspension period ended.')
        else:
            lift_suspension(con, t['id'], -1)
        _tell_trader(con, t['id'], 'Your account is active again', 'The suspension period has ended and your shop is visible again.')
        ss.log(con, None, 'trader.suspension_ended', 'member', target_type='trader', target_id=t['id'], target_label=t['store_name'] or t['username'], country=t['country'])


def action_dict(r):
    return {'id': r['id'], 'kind': r['kind'], 'label': KIND_LABEL.get(r['kind'], r['kind']), 'product_id': r['product_id'], 'product_name': r['product_name'],
            'strike': r['strike'], 'reason': r['reason'], 'status': r['status'], 'created_at': iso(r['created_at']), 'reverse_reason': r['reverse_reason']}
