"""Admin switches stored in the database (so they can be flipped from the admin panel without a redeploy)."""

PLATFORM_DELIVERY = 'platform_delivery'      # 'on' = Stech Mart collects, ships and delivers; 'off' = traders deliver themselves


def get(con, key, default=''):
    row = con.execute('SELECT value FROM platform_settings WHERE key=%s', (key,)).fetchone()
    return row['value'] if row else default


def put(con, key, value, user_id):
    con.execute("""INSERT INTO platform_settings(key, value, updated_by, updated_at) VALUES(%s,%s,%s,NOW())
                   ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_by=EXCLUDED.updated_by, updated_at=NOW()""", (key, value, user_id))


def delivery_flags(con, country):
    """The three delivery switches of ONE country. `platform` (Stech Mart delivers and receives the fee) only counts when the super admin
    allowed it for that country AND dynamic delivery is on there. `dynamic` = the distance/weight engine is available to its traders."""
    row = con.execute('SELECT dynamic_delivery_on, platform_delivery_allowed, platform_delivery_on FROM country_settings WHERE country=%s', (country or 'ng',)).fetchone()
    if not row:
        return {'dynamic': False, 'allowed': False, 'platform': False}
    return {'dynamic': bool(row['dynamic_delivery_on']), 'allowed': bool(row['platform_delivery_allowed']),
            'platform': bool(row['platform_delivery_on'] and row['platform_delivery_allowed'] and row['dynamic_delivery_on'])}


def platform_delivery_on(con, country='ng'):
    """Off unless that country's admin switched it on (with the super admin's permission). While off, traders deliver and are paid the fee."""
    return delivery_flags(con, country)['platform']


def dynamic_delivery_on(con, country='ng'):
    return delivery_flags(con, country)['dynamic']
