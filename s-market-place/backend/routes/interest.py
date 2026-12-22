"""Interest counters for features that are "coming soon" (Services, Wishlist).

Only totals per day are stored: no user ids, no IPs, no locations. Admins read them as a chart.
"""
from datetime import date, timedelta

from flask import Blueprint, jsonify, request

from auth import require_perm
from database import db
from helpers import TOO_MANY_MESSAGE, int_arg, json_body, too_many_requests

bp = Blueprint('interest', __name__)
KINDS = ('services', 'wishlist')


@bp.post('/api/interest/<kind>')
def log_interest(kind):
    if kind not in KINDS:
        return jsonify(error='Unknown feature.'), 404
    if too_many_requests('interest', 40, 3600):
        return jsonify(error=TOO_MANY_MESSAGE), 429
    action = json_body().get('action')
    column = 'notifies' if action == 'notify' else 'views'
    with db() as con:
        con.execute(
            f"""INSERT INTO interest_clicks (day, kind, {column}) VALUES (CURRENT_DATE, %s, 1)
                ON CONFLICT (day, kind) DO UPDATE SET {column} = interest_clicks.{column} + 1""", (kind,))
    return jsonify(ok=True)


@bp.get('/api/admin/interest')
@require_perm('overview.view')
def interest_report():
    days = int_arg('days', 30, 7, 90)
    start = date.today() - timedelta(days=days - 1)
    with db() as con:
        rows = con.execute('SELECT day, kind, views, notifies FROM interest_clicks WHERE day >= %s', (start,)).fetchall()
    by = {(r['day'], r['kind']): r for r in rows}
    series = []
    for i in range(days):
        d = start + timedelta(days=i)
        item = {'day': d.isoformat()}
        for k in KINDS:
            row = by.get((d, k))
            item[k] = row['views'] if row else 0
            item[k + '_notify'] = row['notifies'] if row else 0
        series.append(item)
    totals = {k: {'views': sum(s[k] for s in series), 'notifies': sum(s[k + '_notify'] for s in series)} for k in KINDS}
    return jsonify(days=days, series=series, totals=totals)
