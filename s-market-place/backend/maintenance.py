"""Housekeeping that runs now and then, triggered by normal traffic (there is no separate scheduler)."""
import threading
import time

from flask import current_app

import deal_service
import escrow_service
import feed
import image_service
import order_service
import product_service
from database import db

import subscription_service

_last_run = 0.0
_last_purge = 0.0
_last_prune = 0.0
_last_recon = 0.0
_cleanup_lock = threading.Lock()      # makes sure only one Cloudinary clean-up runs at a time


def run_periodically(force=False, background=True):
    """Housekeeping, triggered by normal traffic.

    Once a minute: release expired unpaid orders, delete Fast Finger deals that finished over 24 hours ago,
    erase products deleted over 30 days ago, and start the Cloudinary picture clean-up.
    Once an hour: purge old "For you" feed history.

    background=False runs the Cloudinary clean-up right here (used by the tests).
    """
    global _last_run, _last_purge, _last_prune, _last_recon
    now = time.monotonic()
    if not force and now - _last_run < 60:
        return
    _last_run = now
    try:
        with db() as con:
            order_service.release_expired_orders(con)
            deal_service.purge_old_deals(con)
            product_service.purge_deleted_products(con)
            escrow_service.auto_release(con)
            subscription_service.create_due_subscription_in_app_notices(con)
            import moderation
            moderation.expire_suspensions(con)
            if now - _last_purge > 3600:
                _last_purge = now
                feed.purge_old_interactions(con)
            if now - _last_recon > 86400 or _last_recon == 0.0:
                _last_recon = now
                import payout_rules
                issues = payout_rules.reconcile(con)
                if issues:
                    escrow_service.notify_admins(con, 'Payout books do not match', f'{len(issues)} payout problem(s) found. Open Payouts → Money check.', 'admin')
            if now - _last_prune > 86400 or _last_prune == 0.0:
                _last_prune = now
                prune_old_records(con)
            pictures_waiting = con.execute('SELECT 1 FROM image_cleanup LIMIT 1').fetchone() is not None
            fingerprints_waiting = _fingerprints_waiting(con)
        
        try:
            import payout_transfer_service
            payout_transfer_service.poll()
        except Exception:    # noqa: BLE001
            current_app.logger.exception('Payout follow-up failed')
        subscription_service.send_pending_subscription_notice_emails(
            current_app.logger
        )
        if pictures_waiting:
            run_image_cleanup(current_app._get_current_object(), background)
        if fingerprints_waiting:
            run_fingerprinting(current_app._get_current_object(), fingerprints_waiting, background)
    except Exception:    # noqa: BLE001 - housekeeping must never break a customer's request
        current_app.logger.exception('Maintenance failed')


def prune_old_records(con):
    """Once a day: drop records nobody needs any more so tables stay small as the shop grows."""
    stale = con.execute("""SELECT d.id, oi.product_name, oi.order_id FROM disputes d JOIN order_items oi ON oi.id = d.order_item_id
                           WHERE d.status='open' AND d.reminded_at IS NULL AND d.created_at < NOW() - INTERVAL '2 days' LIMIT 50""").fetchall()
    for d in stale:        # nudge the admins once about a dispute that has waited 2 days
        escrow_service.notify_admins(con, 'Dispute waiting 2 days', f"{d['product_name']} (order #{d['order_id']}) still needs a decision.", 'admin')
        con.execute('UPDATE disputes SET reminded_at = NOW() WHERE id = %s', (d['id'],))
    con.execute("DELETE FROM notifications WHERE created_at < NOW() - INTERVAL '90 days'")
    con.execute("DELETE FROM security_log WHERE created_at < NOW() - INTERVAL '180 days'")
    con.execute("DELETE FROM security_codes WHERE expires_at < NOW() - INTERVAL '1 day' OR used_at < NOW() - INTERVAL '1 day'")
    con.execute("DELETE FROM sms_sends WHERE created_at < NOW() - INTERVAL '7 days'")
    con.execute("DELETE FROM rate_limits WHERE window_start < NOW() - INTERVAL '1 day'")
    con.execute("DELETE FROM route_cache WHERE created_at < NOW() - INTERVAL '30 days'")
    con.execute("DELETE FROM discovery_daily WHERE day < CURRENT_DATE - 180")
    con.execute("DELETE FROM discovery_products WHERE day < CURRENT_DATE - 180")


def _fingerprints_waiting(con):
    """The active look-alike engine's name when it is switched on, connected and has pictures still to fingerprint, else None."""
    import visual_search_service as vs
    row = con.execute('SELECT photo_search, photo_search_engine FROM ai_image_settings WHERE id=1').fetchone()
    if not row or not row['photo_search'] or row['photo_search_engine'] not in vs.ENGINES or not vs.ready(row['photo_search_engine']):
        return None
    if not vs.pgvector_ready(con) or not vs.has_work(con, row['photo_search_engine']):
        return None
    return row['photo_search_engine']


_fingerprint_lock = threading.Lock()


def run_fingerprinting(app, engine, background=True):
    """New and changed product pictures get their fingerprint a few at a time, in a separate thread (a slow engine never makes a shopper wait)."""
    def work():
        if not _fingerprint_lock.acquire(blocking=False):
            return
        try:
            import visual_search_service as vs
            with app.app_context():
                vs.index_batch(engine, 5)
        except Exception:    # noqa: BLE001
            app.logger.exception('Fingerprinting failed')
        finally:
            _fingerprint_lock.release()
    if background:
        threading.Thread(target=work, daemon=True).start()
    else:
        work()


def run_image_cleanup(app, background=True):
    """Delete the waiting pictures from Cloudinary. By default this happens in a separate thread,
    so a slow Cloudinary never makes a shopper wait."""
    if background:
        threading.Thread(target=_cleanup_worker, args=(app,), daemon=True).start()
    else:
        _cleanup_worker(app)


def _cleanup_worker(app):
    if not _cleanup_lock.acquire(blocking=False):
        return                                          # another clean-up is already running
    try:
        with app.app_context(), db() as con:
            import ai_image_service
            ai_image_service.queue_stale_results(con)
            image_service.process_queue(con, app.logger)
    except Exception:    # noqa: BLE001
        app.logger.exception('Picture clean-up failed')
    finally:
        _cleanup_lock.release()
