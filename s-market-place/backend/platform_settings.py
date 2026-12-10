"""Admin switches stored in the database (so they can be flipped from the admin panel without a redeploy)."""

PLATFORM_DELIVERY = 'platform_delivery'      # 'on' = Stech Mart collects, ships and delivers; 'off' = traders deliver themselves


def get(con, key, default=''):
    row = con.execute('SELECT value FROM platform_settings WHERE key=%s', (key,)).fetchone()
    return row['value'] if row else default


def put(con, key, value, user_id):
    con.execute("""INSERT INTO platform_settings(key, value, updated_by, updated_at) VALUES(%s,%s,%s,NOW())
                   ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=NOW()""", (key, value, user_id))


def platform_delivery_on(con):
    """Off unless an admin has switched it on. While off, every trader delivers (and is paid the delivery fee) as before."""
    return get(con, PLATFORM_DELIVERY, 'off') == 'on'
