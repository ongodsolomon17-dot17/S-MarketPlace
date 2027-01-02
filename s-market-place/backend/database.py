"""Database access: connecting to Neon PostgreSQL and creating/upgrading the tables."""
import psycopg
from psycopg.rows import dict_row

from chat_merge import merge_duplicate_chats
import config
from categories import category_match_key


def db():
    """Open a connection to Neon. Use as `with db() as con:` - it commits on success and rolls back on error."""
    if not config.DATABASE_URL:
        raise RuntimeError('DATABASE_URL is missing. Add your Neon connection string to the Render environment variables.')
    return psycopg.connect(config.DATABASE_URL, row_factory=dict_row, connect_timeout=10, sslmode=config.DB_SSLMODE)


# Each statement is safe to run on every start-up (CREATE ... IF NOT EXISTS / ADD COLUMN IF NOT EXISTS),
# so the same list both creates a fresh database and upgrades an older one without losing data.
SCHEMA = [
    # ---- people ----------------------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS users (
        id BIGSERIAL PRIMARY KEY,
        role VARCHAR(10) NOT NULL CHECK(role IN ('buyer','trader')),
        first_name VARCHAR(80) NOT NULL, last_name VARCHAR(80) NOT NULL,
        username VARCHAR(30) NOT NULL UNIQUE, email VARCHAR(255) NOT NULL UNIQUE,
        phone VARCHAR(40) NOT NULL DEFAULT '', password_hash TEXT NOT NULL,
        store_name VARCHAR(120) NOT NULL DEFAULT '', store_description TEXT NOT NULL DEFAULT '',
        profile_image TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    # ---- categories (chosen from a list, or typed in by traders) ---------------------------------
    """CREATE TABLE IF NOT EXISTS categories (
        id BIGSERIAL PRIMARY KEY,
        name VARCHAR(60) NOT NULL,
        match_key VARCHAR(60) NOT NULL UNIQUE,          -- lets "shoe" and "Shoes" count as the same category
        created_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    # ---- products --------------------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS products (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        name VARCHAR(120) NOT NULL, price NUMERIC(12,2) NOT NULL CHECK(price >= 0),
        category VARCHAR(60) NOT NULL DEFAULT 'General',
        description TEXT NOT NULL DEFAULT '', image TEXT NOT NULL DEFAULT '',
        stock INTEGER NOT NULL DEFAULT 0 CHECK(stock >= 0),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    # ---- orders ----------------------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS orders (
        id BIGSERIAL PRIMARY KEY, buyer_id BIGINT NOT NULL REFERENCES users(id),
        total NUMERIC(12,2) NOT NULL, status VARCHAR(40) NOT NULL DEFAULT 'Awaiting payment',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS order_items (
        id BIGSERIAL PRIMARY KEY, order_id BIGINT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
        product_id BIGINT NOT NULL REFERENCES products(id), quantity INTEGER NOT NULL CHECK(quantity > 0),
        unit_price NUMERIC(12,2) NOT NULL)""",

    # ---- what people look at: powers the personalised "For you" feed ------------------------------
    """CREATE TABLE IF NOT EXISTS interactions (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,        -- set when the person is signed in
        visitor_id VARCHAR(64) NOT NULL DEFAULT '',                    -- random id the browser keeps for guests
        product_id BIGINT REFERENCES products(id) ON DELETE CASCADE,
        trader_id BIGINT,
        category VARCHAR(60) NOT NULL DEFAULT '',
        kind VARCHAR(12) NOT NULL CHECK(kind IN ('view','cart','purchase','category')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    # ---- Fast Finger: time-limited price-slash deals posted by traders ----------------------------
    # status is worked out when read: 'sold' (trader marked it), 'ended' (countdown reached zero) or 'live'.
    # Finished deals are deleted by the system 24 hours after they ended or were marked sold.
    """CREATE TABLE IF NOT EXISTS flash_deals (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title VARCHAR(120) NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        image TEXT NOT NULL DEFAULT '',
        original_price NUMERIC(12,2) NOT NULL CHECK(original_price > 0),
        price NUMERIC(12,2) NOT NULL CHECK(price >= 0),
        ends_at TIMESTAMPTZ NOT NULL,
        sold_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    # ---- pictures waiting to be deleted from Cloudinary (see image_service.py) --------------------
    """CREATE TABLE IF NOT EXISTS image_cleanup (
        id BIGSERIAL PRIMARY KEY,
        url TEXT NOT NULL UNIQUE,
        public_id VARCHAR(200) NOT NULL,
        attempts INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    # ---- escrow: traders' bank details, payout requests, disputes and notifications ---------------
    """CREATE TABLE IF NOT EXISTS payout_accounts (
        trader_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        bank_code VARCHAR(20) NOT NULL, bank_name VARCHAR(120) NOT NULL,
        account_number VARCHAR(20) NOT NULL, account_name VARCHAR(160) NOT NULL,
        verified_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS payouts (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL REFERENCES users(id),
        amount NUMERIC(12,2) NOT NULL CHECK(amount > 0),
        status VARCHAR(12) NOT NULL DEFAULT 'requested' CHECK(status IN ('requested','paid','rejected')),
        bank_name VARCHAR(120) NOT NULL, account_number VARCHAR(20) NOT NULL, account_name VARCHAR(160) NOT NULL,  -- copied at request time
        reference VARCHAR(120) NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), resolved_at TIMESTAMPTZ)""",
    """CREATE TABLE IF NOT EXISTS disputes (
        id BIGSERIAL PRIMARY KEY,
        order_item_id BIGINT NOT NULL REFERENCES order_items(id) ON DELETE CASCADE,
        buyer_id BIGINT NOT NULL REFERENCES users(id),
        reason_type VARCHAR(24) NOT NULL, details TEXT NOT NULL,
        photo1 TEXT NOT NULL DEFAULT '', photo2 TEXT NOT NULL DEFAULT '',
        status VARCHAR(12) NOT NULL DEFAULT 'open' CHECK(status IN ('open','released','refunded')),
        admin_note TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), resolved_at TIMESTAMPTZ)""",
    """CREATE TABLE IF NOT EXISTS notifications (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title VARCHAR(160) NOT NULL, body TEXT NOT NULL DEFAULT '', link VARCHAR(60) NOT NULL DEFAULT '',
        read_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    # ---- account security (reset codes, login lockout, sign out everywhere, security log) ----------
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS token_version INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS failed_logins INTEGER NOT NULL DEFAULT 0",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS locked_until TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_verified_at TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS google_sub TEXT",
    # ---- staff system: roles, countries, invites, PIN, grants, moderation cases, appeals, notices, chained audit log ----
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS country VARCHAR(2) NOT NULL DEFAULT 'ng'",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS suspended_at TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS suspended_until TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS suspend_reason VARCHAR(500) NOT NULL DEFAULT ''",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS admin_hidden_at TIMESTAMPTZ",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS admin_hidden_action BIGINT",
    """CREATE TABLE IF NOT EXISTS country_settings (
        country VARCHAR(2) PRIMARY KEY, name VARCHAR(80) NOT NULL DEFAULT '',
        admin_limit SMALLINT NOT NULL DEFAULT 3 CHECK (admin_limit BETWEEN 1 AND 3),
        launched BOOLEAN NOT NULL DEFAULT TRUE)""",
    """CREATE TABLE IF NOT EXISTS staff_members (
        user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
        role VARCHAR(12) NOT NULL CHECK (role IN ('moderator','support','finance','lead')),
        country VARCHAR(2) NOT NULL, status VARCHAR(10) NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
        invited_by BIGINT, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), suspended_at TIMESTAMPTZ, suspend_reason VARCHAR(500) NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS staff_invites (
        id BIGSERIAL PRIMARY KEY, token_hash CHAR(64) NOT NULL UNIQUE, email VARCHAR(160) NOT NULL,
        role VARCHAR(12) NOT NULL CHECK (role IN ('moderator','support','finance','lead')), country VARCHAR(2) NOT NULL,
        expires_at TIMESTAMPTZ NOT NULL, created_by BIGINT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        used_at TIMESTAMPTZ, used_by BIGINT, revoked_at TIMESTAMPTZ)""",
    """CREATE TABLE IF NOT EXISTS staff_grants (
        id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE RESTRICT, permission VARCHAR(40) NOT NULL,
        reason VARCHAR(300) NOT NULL DEFAULT '', granted_by BIGINT NOT NULL, granted_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        expires_at TIMESTAMPTZ, revoked_at TIMESTAMPTZ, revoked_by BIGINT)""",
    "CREATE INDEX IF NOT EXISTS idx_staff_grants_user ON staff_grants(user_id)",
    """CREATE TABLE IF NOT EXISTS staff_pins (
        user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, pin_hash TEXT NOT NULL,
        set_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), failed SMALLINT NOT NULL DEFAULT 0, locked_until TIMESTAMPTZ)""",
    """CREATE TABLE IF NOT EXISTS staff_audit (
        id BIGSERIAL PRIMARY KEY, actor_id BIGINT, actor_name VARCHAR(120) NOT NULL DEFAULT '', actor_role VARCHAR(20) NOT NULL DEFAULT '',
        country VARCHAR(2) NOT NULL DEFAULT '', category VARCHAR(12) NOT NULL, action VARCHAR(60) NOT NULL, impact BOOLEAN NOT NULL DEFAULT FALSE,
        target_type VARCHAR(30) NOT NULL DEFAULT '', target_id BIGINT, target_label VARCHAR(160) NOT NULL DEFAULT '',
        reason VARCHAR(600) NOT NULL DEFAULT '', before JSONB, after JSONB, case_id BIGINT,
        ip VARCHAR(60) NOT NULL DEFAULT '', device VARCHAR(160) NOT NULL DEFAULT '',
        prev_hash CHAR(64) NOT NULL, hash CHAR(64) NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_staff_audit_created ON staff_audit(created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_staff_audit_actor ON staff_audit(actor_id, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS mod_actions (
        id BIGSERIAL PRIMARY KEY, kind VARCHAR(20) NOT NULL, trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_id BIGINT, product_name VARCHAR(160) NOT NULL DEFAULT '', strike BOOLEAN NOT NULL DEFAULT FALSE,
        reason VARCHAR(600) NOT NULL, status VARCHAR(10) NOT NULL DEFAULT 'active', country VARCHAR(2) NOT NULL DEFAULT 'ng',
        created_by BIGINT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        reversed_by BIGINT, reversed_at TIMESTAMPTZ, reverse_reason VARCHAR(600) NOT NULL DEFAULT '')""",
    "CREATE INDEX IF NOT EXISTS idx_mod_actions_trader ON mod_actions(trader_id, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS mod_appeals (
        id BIGSERIAL PRIMARY KEY, action_id BIGINT NOT NULL REFERENCES mod_actions(id) ON DELETE CASCADE,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE, level SMALLINT NOT NULL DEFAULT 1,
        statement VARCHAR(1500) NOT NULL, evidence JSONB NOT NULL DEFAULT '[]'::jsonb, contact_pref VARCHAR(10) NOT NULL DEFAULT 'app',
        status VARCHAR(12) NOT NULL DEFAULT 'submitted', outcome VARCHAR(20), decision_reason VARCHAR(1000) NOT NULL DEFAULT '',
        reviewer_id BIGINT, country VARCHAR(2) NOT NULL DEFAULT 'ng', due_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), decided_at TIMESTAMPTZ, UNIQUE(action_id, level))""",
    """CREATE TABLE IF NOT EXISTS admin_notices (
        id BIGSERIAL PRIMARY KEY, audience VARCHAR(10) NOT NULL CHECK (audience IN ('user','traders','buyers','everyone')),
        target_user_id BIGINT, country VARCHAR(2) NOT NULL DEFAULT '', title VARCHAR(160) NOT NULL, message VARCHAR(2000) NOT NULL,
        require_ack BOOLEAN NOT NULL DEFAULT FALSE, important BOOLEAN NOT NULL DEFAULT FALSE, created_by BIGINT NOT NULL,
        recipients INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS admin_notice_acks (
        notice_id BIGINT NOT NULL REFERENCES admin_notices(id) ON DELETE CASCADE, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        acked_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(notice_id, user_id))""",
    """CREATE TABLE IF NOT EXISTS payment_events (
        id BIGSERIAL PRIMARY KEY,
        at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        provider VARCHAR(30) NOT NULL DEFAULT 'paystack',
        source VARCHAR(12) NOT NULL,
        event VARCHAR(60) NOT NULL DEFAULT '',
        reference VARCHAR(120) NOT NULL DEFAULT '',
        order_id INTEGER,
        result VARCHAR(40) NOT NULL DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_payment_events_at ON payment_events(at DESC)",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS payouts_open BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS payout_bank_country VARCHAR(40) NOT NULL DEFAULT ''",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS account_min SMALLINT NOT NULL DEFAULT 6",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS account_max SMALLINT NOT NULL DEFAULT 20",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS resolve_accounts BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS min_payout NUMERIC(12,2)",
    # ---- automatic payouts: per-country limits (NULL = the code default), the decision for every payout and an append-only event trail
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS payout_limit_per_unverified NUMERIC(14,2)",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS payout_limit_per_verified NUMERIC(14,2)",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS payout_limit_daily_unverified NUMERIC(14,2)",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS payout_limit_daily_verified NUMERIC(14,2)",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS auto_payout BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS bank_code VARCHAR(20) NOT NULL DEFAULT ''",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS provider VARCHAR(40) NOT NULL DEFAULT ''",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS provider_reference VARCHAR(80)",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS transfer_code VARCHAR(80) NOT NULL DEFAULT ''",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS attempts SMALLINT NOT NULL DEFAULT 0",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS sent_at TIMESTAMPTZ",
    "CREATE UNIQUE INDEX IF NOT EXISTS payouts_provider_reference_idx ON payouts(provider_reference) WHERE provider_reference IS NOT NULL",
    # 'processing' = handed to the provider, waiting for its answer (an admin cannot mark these paid or declined by hand)
    """DO $$ BEGIN
         IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'payouts_status_v2') THEN
           ALTER TABLE payouts DROP CONSTRAINT IF EXISTS payouts_status_check;
           ALTER TABLE payouts ADD CONSTRAINT payouts_status_v2 CHECK (status IN ('requested','processing','paid','rejected'));
         END IF; END $$""",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS auto_decision VARCHAR(10) NOT NULL DEFAULT ''",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS review_reasons TEXT[] NOT NULL DEFAULT '{}'",
    """CREATE TABLE IF NOT EXISTS payout_events (
        id BIGSERIAL PRIMARY KEY, payout_id BIGINT NOT NULL REFERENCES payouts(id), event VARCHAR(30) NOT NULL,
        detail TEXT NOT NULL DEFAULT '', created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_payout_events_payout ON payout_events(payout_id, id)",
    """CREATE OR REPLACE FUNCTION payout_events_frozen() RETURNS trigger AS $$
       BEGIN RAISE EXCEPTION 'payout_events is append-only'; END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS payout_events_no_change ON payout_events",
    "CREATE TRIGGER payout_events_no_change BEFORE UPDATE OR DELETE ON payout_events FOR EACH ROW EXECUTE FUNCTION payout_events_frozen()",
    "ALTER TABLE payout_accounts ADD COLUMN IF NOT EXISTS name_verified BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE payouts ADD COLUMN IF NOT EXISTS name_verified BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS subscriptions_open BOOLEAN",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS subscriptions_start_at TIMESTAMPTZ",
    "UPDATE country_settings SET subscriptions_open = (country = 'ng') WHERE subscriptions_open IS NULL",
    "INSERT INTO country_settings(country, name) VALUES ('ng','Nigeria') ON CONFLICT DO NOTHING",
    "UPDATE country_settings SET payouts_open=TRUE, payout_bank_country='nigeria', account_min=10, account_max=10, resolve_accounts=TRUE WHERE country='ng' AND payout_bank_country=''",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS dial_code VARCHAR(5) NOT NULL DEFAULT ''",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'NGN'",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS currency_symbol VARCHAR(6) NOT NULL DEFAULT '₦'",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS currency_decimals SMALLINT NOT NULL DEFAULT 2",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS payment_provider VARCHAR(40) NOT NULL DEFAULT ''",
    "UPDATE country_settings SET dial_code='234', payment_provider='paystack' WHERE country='ng' AND dial_code=''",
    """CREATE TABLE IF NOT EXISTS fx_rates (
        base VARCHAR(3) NOT NULL, quote VARCHAR(3) NOT NULL, rate NUMERIC(20,8) NOT NULL CHECK (rate > 0),
        margin_pct NUMERIC(5,2) NOT NULL DEFAULT 0 CHECK (margin_pct BETWEEN 0 AND 15),
        updated_by BIGINT, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (base, quote))""",
    """CREATE TABLE IF NOT EXISTS cross_border_requests (
        id BIGSERIAL PRIMARY KEY, trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE, dest_country VARCHAR(2) NOT NULL,
        status VARCHAR(12) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','info_needed','approved','declined','paused','revoked','cancelled')),
        plan VARCHAR(1000) NOT NULL, link VARCHAR(500) NOT NULL DEFAULT '', info_request VARCHAR(600) NOT NULL DEFAULT '',
        decided_by BIGINT, decided_at TIMESTAMPTZ, decision_reason VARCHAR(600) NOT NULL DEFAULT '',
        due_at TIMESTAMPTZ NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_cross_border_open ON cross_border_requests(trader_id, dest_country) WHERE status IN ('pending','info_needed','approved','paused')",
    "CREATE INDEX IF NOT EXISTS idx_cross_border_dest ON cross_border_requests(dest_country, status)",
    """CREATE TABLE IF NOT EXISTS cross_border_rates (
        dest_country VARCHAR(2) NOT NULL, origin_country VARCHAR(2) NOT NULL, base_fee_minor BIGINT NOT NULL CHECK (base_fee_minor >= 0),
        per_item_minor BIGINT NOT NULL DEFAULT 0 CHECK (per_item_minor >= 0), per_kg_minor BIGINT NOT NULL DEFAULT 0 CHECK (per_kg_minor >= 0),
        free_over_minor BIGINT, eta_min_days SMALLINT NOT NULL DEFAULT 5, eta_max_days SMALLINT NOT NULL DEFAULT 10,
        max_kg NUMERIC(8,2) NOT NULL DEFAULT 30, updated_by BIGINT, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (dest_country, origin_country))""",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS dynamic_delivery_on BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS platform_delivery_allowed BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS platform_delivery_on BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE country_settings ADD COLUMN IF NOT EXISTS delivery_migrated BOOLEAN NOT NULL DEFAULT FALSE",
    """CREATE TABLE IF NOT EXISTS domestic_delivery_rates (
        country VARCHAR(2) PRIMARY KEY, base_fee_minor BIGINT NOT NULL CHECK (base_fee_minor >= 0),
        per_item_minor BIGINT NOT NULL DEFAULT 0 CHECK (per_item_minor >= 0), per_kg_minor BIGINT NOT NULL DEFAULT 0 CHECK (per_kg_minor >= 0),
        free_over_minor BIGINT, eta_min_days SMALLINT NOT NULL DEFAULT 1, eta_max_days SMALLINT NOT NULL DEFAULT 5,
        max_kg NUMERIC(8,2) NOT NULL DEFAULT 30, enabled BOOLEAN NOT NULL DEFAULT FALSE, updated_by BIGINT, updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'NGN'",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS buyer_country VARCHAR(2)",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS buyer_currency VARCHAR(3)",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS fx_rate NUMERIC(20,8)",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS charge_minor BIGINT",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS cb_delivery_minor BIGINT NOT NULL DEFAULT 0",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_provider VARCHAR(40) NOT NULL DEFAULT 'paystack'",
    "ALTER TABLE mod_actions ADD COLUMN IF NOT EXISTS ref_id BIGINT",
    "CREATE UNIQUE INDEX IF NOT EXISTS users_google_sub_idx ON users(google_sub) WHERE google_sub IS NOT NULL",
    """CREATE TABLE IF NOT EXISTS security_codes (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        purpose VARCHAR(20) NOT NULL,             -- reset, verify or email_change
        code_hash VARCHAR(64) NOT NULL, new_email VARCHAR(255),
        attempts INTEGER NOT NULL DEFAULT 0,
        expires_at TIMESTAMPTZ NOT NULL, used_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_security_codes_user ON security_codes(user_id, purpose, id DESC)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS phone_verified_at TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_pending BOOLEAN NOT NULL DEFAULT FALSE",     # true right after sign-up until the setup slides are done or skipped
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_nag_off BOOLEAN NOT NULL DEFAULT FALSE",     # "Don't show again" on the reminder pop-up
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS onboarding_skipped TEXT[] NOT NULL DEFAULT '{}'",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS delivery_kind VARCHAR(8) CHECK (delivery_kind IS NULL OR delivery_kind IN ('free','dynamic','flat','per_km'))",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS delivery_per_km NUMERIC(12,2) CHECK (delivery_per_km IS NULL OR (delivery_per_km > 0 AND delivery_per_km <= 100000))",
    "ALTER TABLE security_codes ADD COLUMN IF NOT EXISTS new_phone VARCHAR(40)",
    "CREATE UNIQUE INDEX IF NOT EXISTS users_phone_verified_idx ON users(phone) WHERE phone_verified_at IS NOT NULL AND phone <> ''",
    """CREATE TABLE IF NOT EXISTS sms_sends (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
        phone VARCHAR(40) NOT NULL, provider VARCHAR(30) NOT NULL, ok BOOLEAN NOT NULL DEFAULT FALSE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_sms_sends_user ON sms_sends(user_id, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_sms_sends_phone ON sms_sends(phone, created_at DESC)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS vacation_on BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS vacation_until TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS vacation_message VARCHAR(200) NOT NULL DEFAULT ''",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS away_on BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS away_message VARCHAR(300) NOT NULL DEFAULT ''",
    """CREATE TABLE IF NOT EXISTS trader_quick_replies (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        title VARCHAR(40) NOT NULL, body VARCHAR(500) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_quick_replies_trader ON trader_quick_replies(trader_id, id)",
    """CREATE TABLE IF NOT EXISTS interest_clicks (
        day DATE NOT NULL, kind VARCHAR(20) NOT NULL,
        views INTEGER NOT NULL DEFAULT 0, notifies INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (day, kind))""",
    """CREATE TABLE IF NOT EXISTS security_log (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
        event VARCHAR(40) NOT NULL, detail VARCHAR(200) NOT NULL DEFAULT '',
        ip VARCHAR(60) NOT NULL DEFAULT '', device VARCHAR(64) NOT NULL DEFAULT '', device_label VARCHAR(120) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_security_log_user ON security_log(user_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_security_log_event ON security_log(event, id DESC)",

    # ---- upgrades for databases created by earlier versions --------------------------------------
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS original_price NUMERIC(12,2)",            # the "was" price (price slash)
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS show_quantity BOOLEAN NOT NULL DEFAULT TRUE",  # show "5 left" or just "In stock"
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS is_paused BOOLEAN NOT NULL DEFAULT FALSE",      # trader paused it (can resume)
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ",                         # trader deleted it (30 days to restore)
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS purged_at TIMESTAMPTZ",                          # set when only an empty shell is left
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE products DROP CONSTRAINT IF EXISTS products_category_check",         # categories are no longer a fixed list
    "ALTER TABLE products ALTER COLUMN category TYPE VARCHAR(60)",
    "ALTER TABLE products ALTER COLUMN category SET DEFAULT 'General'",
    "UPDATE products SET category='Perfumes & Fragrances' WHERE category IN ('men','women','gift','unisex')",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_name VARCHAR(160) NOT NULL DEFAULT ''",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_phone VARCHAR(40) NOT NULL DEFAULT ''",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_address TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_city VARCHAR(80) NOT NULL DEFAULT ''",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS shipping_state VARCHAR(80) NOT NULL DEFAULT ''",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_reference VARCHAR(80)",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS paid_at TIMESTAMPTZ",
    "ALTER TABLE orders ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS product_name VARCHAR(120) NOT NULL DEFAULT ''",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS fulfilment_status VARCHAR(20) NOT NULL DEFAULT 'Pending'",
    # Products hidden by the older "delete" (is_active false, not paused) start their 30 days now.
    # This must come AFTER the is_active / is_paused / deleted_at columns above exist.
    "UPDATE products SET deleted_at = NOW() WHERE NOT is_active AND NOT is_paused AND deleted_at IS NULL",

    # ---- indexes (make the common lookups fast) --------------------------------------------------
    # ---- more pictures per product, trader bio and banner, likes and shares ------------------------
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS extra_images JSONB NOT NULL DEFAULT '[]'::jsonb",   # up to 4, besides `image`
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS bio VARCHAR(120) NOT NULL DEFAULT ''",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS banner_image TEXT NOT NULL DEFAULT ''",
    """CREATE TABLE IF NOT EXISTS product_likes (
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, product_id))""",
    "CREATE INDEX IF NOT EXISTS idx_product_likes_product ON product_likes(product_id)",
    """CREATE TABLE IF NOT EXISTS saved_items (
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (user_id, product_id))""",
    "CREATE INDEX IF NOT EXISTS idx_saved_items_user ON saved_items(user_id, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS ai_image_settings (
        id INT PRIMARY KEY CHECK (id = 1),
        enabled BOOLEAN NOT NULL DEFAULT FALSE,
        max_tries INT NOT NULL DEFAULT 3,
        max_prompt INT NOT NULL DEFAULT 200,
        features JSONB NOT NULL DEFAULT '{"rebrand": false, "upscale": false, "background": false, "effects": false}',
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "INSERT INTO ai_image_settings(id) VALUES (1) ON CONFLICT DO NOTHING",
    "ALTER TABLE ai_image_settings ADD COLUMN IF NOT EXISTS max_tries_subscribed INT NOT NULL DEFAULT 30",
    "ALTER TABLE ai_image_settings ADD COLUMN IF NOT EXISTS photo_search BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE ai_image_settings ADD COLUMN IF NOT EXISTS photo_search_daily INT NOT NULL DEFAULT 15",
    """CREATE TABLE IF NOT EXISTS photo_search_usage (
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        day DATE NOT NULL DEFAULT CURRENT_DATE,
        n INT NOT NULL DEFAULT 0,
        PRIMARY KEY (user_id, day))""",
    "ALTER TABLE photo_search_usage ADD COLUMN IF NOT EXISTS n_product INT NOT NULL DEFAULT 0",
    "ALTER TABLE ai_image_settings ADD COLUMN IF NOT EXISTS product_identify_daily INT NOT NULL DEFAULT 40",
    """CREATE TABLE IF NOT EXISTS ai_image_tokens (
        trader_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        used INT NOT NULL DEFAULT 0,
        bonus INT NOT NULL DEFAULT 0)""",
    "ALTER TABLE ai_image_tokens ADD COLUMN IF NOT EXISTS exhausted_at TIMESTAMPTZ",
    "ALTER TABLE ai_image_settings ADD COLUMN IF NOT EXISTS photo_search_engine VARCHAR(12) NOT NULL DEFAULT 'vision'",
    "ALTER TABLE ai_image_settings ADD COLUMN IF NOT EXISTS visual_min_similarity REAL NOT NULL DEFAULT 0.6",
    """CREATE TABLE IF NOT EXISTS ai_image_usage (
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_ref VARCHAR(40) NOT NULL,
        used INT NOT NULL DEFAULT 0,
        PRIMARY KEY (trader_id, product_ref))""",
    """CREATE TABLE IF NOT EXISTS ai_image_jobs (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_ref VARCHAR(40) NOT NULL,
        tool VARCHAR(20) NOT NULL,
        preset VARCHAR(20),
        prompt VARCHAR(500) NOT NULL DEFAULT '',
        status VARCHAR(20) NOT NULL DEFAULT 'queued',
        error VARCHAR(300),
        source_url TEXT,
        result_url TEXT,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        finished_at TIMESTAMPTZ)""",
    "CREATE INDEX IF NOT EXISTS idx_ai_image_jobs_trader ON ai_image_jobs(trader_id, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS product_shares (
        id BIGSERIAL PRIMARY KEY,
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        channel VARCHAR(10) NOT NULL DEFAULT 'link' CHECK (channel IN ('link','chat')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_product_shares_user ON product_shares(user_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_product_shares_product ON product_shares(product_id)",

    "CREATE INDEX IF NOT EXISTS idx_products_trader ON products(trader_id)",
    "CREATE INDEX IF NOT EXISTS idx_products_category ON products(category)",
    "CREATE INDEX IF NOT EXISTS idx_orders_buyer ON orders(buyer_id)",
    "CREATE INDEX IF NOT EXISTS idx_orders_pending ON orders(status, expires_at)",
    "CREATE INDEX IF NOT EXISTS idx_order_items_order ON order_items(order_id)",
    "CREATE INDEX IF NOT EXISTS idx_order_items_product ON order_items(product_id)",
    "CREATE INDEX IF NOT EXISTS idx_interactions_user ON interactions(user_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_interactions_visitor ON interactions(visitor_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_interactions_product ON interactions(product_id)",
    # Fast Finger deals can be bought: they have a quantity, and an order line can point at a deal instead of a product.
    "ALTER TABLE flash_deals ADD COLUMN IF NOT EXISTS quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 0)",
    # sold_by_trader: TRUE when the trader pressed "Mark as sold"; FALSE when it sold out by itself.
    # (Pre-existing deals can only have been marked by the trader, hence the one-time DEFAULT TRUE below.)
    "ALTER TABLE flash_deals ADD COLUMN IF NOT EXISTS sold_by_trader BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE flash_deals ALTER COLUMN sold_by_trader SET DEFAULT FALSE",
    "ALTER TABLE order_items ALTER COLUMN product_id DROP NOT NULL",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS deal_id BIGINT REFERENCES flash_deals(id) ON DELETE SET NULL",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS trader_id BIGINT",     # who sells this line (works for products AND deals)
    "UPDATE order_items oi SET trader_id = p.trader_id FROM products p WHERE oi.product_id = p.id AND oi.trader_id IS NULL",
    "CREATE INDEX IF NOT EXISTS idx_order_items_trader ON order_items(trader_id)",
    "CREATE INDEX IF NOT EXISTS idx_order_items_deal ON order_items(deal_id)",
    # Escrow: where each order line's money is. unpaid -> held -> released (to the trader) | disputed -> released/refunded
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS escrow_status VARCHAR(12) NOT NULL DEFAULT 'unpaid'",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS commission NUMERIC(12,2) NOT NULL DEFAULT 0",     # what the marketplace keeps
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS seller_amount NUMERIC(12,2) NOT NULL DEFAULT 0",  # what the trader receives
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS delivery_code VARCHAR(24)",                       # the one-time code inside the QR
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS code_scanned_at TIMESTAMPTZ",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS delivered_at TIMESTAMPTZ",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS released_at TIMESTAMPTZ",
    # Lines that were already paid before escrow existed are treated as held (no commission was taken on them).
    "UPDATE order_items oi SET escrow_status='held', seller_amount = oi.quantity * oi.unit_price "
    "FROM orders o WHERE o.id = oi.order_id AND o.status = 'Paid' AND oi.escrow_status = 'unpaid'",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_order_items_code ON order_items(delivery_code) WHERE delivery_code IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_order_items_escrow ON order_items(trader_id, escrow_status)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_disputes_one_open ON disputes(order_item_id) WHERE status = 'open'",
    "CREATE INDEX IF NOT EXISTS idx_payouts_trader ON payouts(trader_id, status)",
    "CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_products_deleted ON products(deleted_at) WHERE deleted_at IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_flash_deals_trader ON flash_deals(trader_id)",
    "CREATE INDEX IF NOT EXISTS idx_flash_deals_ends ON flash_deals(ends_at)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_username_lower ON users(LOWER(username))",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower ON users(LOWER(email))",
        # ---- trader subscriptions --------------------------------------------------------------------
    """CREATE TABLE IF NOT EXISTS trader_subscriptions (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
        status VARCHAR(12) NOT NULL DEFAULT 'trial'
            CHECK(status IN ('trial','active','expired','cancelled')),
        plan VARCHAR(10)
            CHECK(plan IS NULL OR plan IN ('monthly','yearly')),
        trial_starts_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        trial_ends_at TIMESTAMPTZ NOT NULL DEFAULT (NOW() + INTERVAL '7 days'),
        current_period_starts_at TIMESTAMPTZ,
        current_period_ends_at TIMESTAMPTZ,
        auto_renew BOOLEAN NOT NULL DEFAULT FALSE,
        paystack_customer_code VARCHAR(100),
        paystack_subscription_code VARCHAR(100),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "ALTER TABLE trader_subscriptions "
    "ADD COLUMN IF NOT EXISTS paystack_subscription_email_token_encrypted TEXT",
    "CREATE INDEX IF NOT EXISTS idx_trader_subscriptions_status_expiry "
    "ON trader_subscriptions(status, trial_ends_at, current_period_ends_at)",
   
    """INSERT INTO trader_subscriptions(trader_id)
        SELECT id FROM users WHERE role='trader'
        ON CONFLICT (trader_id) DO NOTHING""",  
        """CREATE TABLE IF NOT EXISTS trader_subscription_notice_log (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        period_end_at TIMESTAMPTZ NOT NULL,
        notice_type VARCHAR(12) NOT NULL
            CHECK(notice_type IN ('five_day', 'expired')),
        in_app_sent_at TIMESTAMPTZ,
        email_sent_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        UNIQUE(trader_id, period_end_at, notice_type))""",

    """CREATE TABLE IF NOT EXISTS trader_subscription_plans (
        plan VARCHAR(10) PRIMARY KEY CHECK(plan IN ('monthly','yearly')),
        price_ngn INTEGER NOT NULL CHECK(price_ngn > 0),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    "ALTER TABLE trader_subscription_plans "
    "ADD COLUMN IF NOT EXISTS paystack_plan_code VARCHAR(100)",

    """INSERT INTO trader_subscription_plans(plan, price_ngn)
       VALUES ('monthly', 3500), ('yearly', 37800)
       ON CONFLICT (plan) DO NOTHING""",

    """CREATE TABLE IF NOT EXISTS trader_subscription_payments (
        id BIGSERIAL PRIMARY KEY,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        plan VARCHAR(10) NOT NULL CHECK(plan IN ('monthly', 'yearly')),
        amount_ngn INTEGER NOT NULL CHECK(amount_ngn > 0),
        auto_renew BOOLEAN NOT NULL DEFAULT FALSE,
        reference VARCHAR(120) NOT NULL UNIQUE,
        paystack_plan_code VARCHAR(100),
        paystack_subscription_code VARCHAR(100),
        paystack_transaction_id VARCHAR(40),
        status VARCHAR(12) NOT NULL DEFAULT 'pending'
            CHECK(status IN ('pending', 'paid', 'failed')),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        paid_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    # ---- subscriptions in other countries: a price per plan in the country's own money (Nigeria keeps trader_subscription_plans)
    """CREATE TABLE IF NOT EXISTS subscription_prices (
        plan VARCHAR(10) NOT NULL CHECK(plan IN ('monthly','yearly')),
        country VARCHAR(2) NOT NULL,
        currency VARCHAR(3) NOT NULL,
        amount NUMERIC(14,2) NOT NULL CHECK(amount > 0),
        provider VARCHAR(30) NOT NULL DEFAULT '',
        provider_plan_code VARCHAR(100),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (plan, country))""",
    "ALTER TABLE trader_subscription_payments ADD COLUMN IF NOT EXISTS currency VARCHAR(3) NOT NULL DEFAULT 'NGN'",
    "ALTER TABLE trader_subscription_payments ADD COLUMN IF NOT EXISTS amount_minor BIGINT",
    "ALTER TABLE trader_subscription_payments ADD COLUMN IF NOT EXISTS provider VARCHAR(30) NOT NULL DEFAULT 'paystack'",
    "ALTER TABLE trader_subscription_payments ALTER COLUMN amount_ngn DROP NOT NULL",
    "UPDATE trader_subscription_payments SET amount_minor = amount_ngn * 100 WHERE amount_minor IS NULL AND amount_ngn IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS idx_trader_subscription_payments_trader "
    "ON trader_subscription_payments(trader_id, created_at DESC)",
    # ---- admin tools: audit log, MFA and recovery codes --------------------------------------------
    """CREATE TABLE IF NOT EXISTS admin_audit_log (
        id BIGSERIAL PRIMARY KEY,
        admin_user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        action VARCHAR(80) NOT NULL,
        target_type VARCHAR(80) NOT NULL,
        target_id BIGINT,
        details JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_admin_audit_log_created "
    "ON admin_audit_log(created_at DESC)",   
    
     """CREATE TABLE IF NOT EXISTS admin_mfa (
        admin_user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE RESTRICT,
        secret_encrypted TEXT,
        pending_secret_encrypted TEXT,
        pending_secret_expires_at TIMESTAMPTZ,
        enabled_at TIMESTAMPTZ,
        last_used_step BIGINT NOT NULL DEFAULT -1,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",

    """CREATE TABLE IF NOT EXISTS admin_mfa_recovery_codes (
        id BIGSERIAL PRIMARY KEY,
        admin_user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE RESTRICT,
        code_hash CHAR(64) NOT NULL UNIQUE,
        used_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_admin_mfa_recovery_available "
    "ON admin_mfa_recovery_codes(admin_user_id) WHERE used_at IS NULL",          

    # ---- trader community: verified badge, followers and buyer ratings ----------------------------
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS is_verified BOOLEAN NOT NULL DEFAULT FALSE",   # set only by the superadmin
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS verified_at TIMESTAMPTZ",
    """CREATE TABLE IF NOT EXISTS follows (
        follower_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (follower_id, trader_id),
        CHECK (follower_id <> trader_id))""",
    "CREATE INDEX IF NOT EXISTS idx_follows_trader ON follows(trader_id)",
    # One rating per delivered order line. A buyer can only rate after confirming they received the item.
    """CREATE TABLE IF NOT EXISTS trader_ratings (
        id BIGSERIAL PRIMARY KEY,
        order_item_id BIGINT NOT NULL UNIQUE REFERENCES order_items(id) ON DELETE CASCADE,
        buyer_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        stars SMALLINT NOT NULL CHECK (stars BETWEEN 1 AND 5),
        comment TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_trader_ratings_trader ON trader_ratings(trader_id, id DESC)",
    # Trader security PIN: only a salted, server-peppered hash is stored, never the PIN itself.
    """CREATE TABLE IF NOT EXISTS trader_pins (
        trader_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        pin_hash TEXT NOT NULL,
        failed_attempts INTEGER NOT NULL DEFAULT 0,
        locked_until TIMESTAMPTZ,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    # How buyers reach a trader: the built-in chat, or the trader's own chat link.
    """CREATE TABLE IF NOT EXISTS trader_chat_settings (
        trader_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        mode VARCHAR(10) NOT NULL DEFAULT 'system' CHECK (mode IN ('system','external')),
        url TEXT NOT NULL DEFAULT '',
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    # Short one-way notes from a trader to the buyer of an order line (the buyer cannot reply).
    """CREATE TABLE IF NOT EXISTS order_item_messages (
        id BIGSERIAL PRIMARY KEY,
        order_item_id BIGINT NOT NULL REFERENCES order_items(id) ON DELETE CASCADE,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        body VARCHAR(200) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_order_item_messages_item ON order_item_messages(order_item_id, id)",
    # ================================================================= built-in chat
    """CREATE TABLE IF NOT EXISTS chat_conversations (
        id BIGSERIAL PRIMARY KEY,
        kind VARCHAR(10) NOT NULL DEFAULT 'direct' CHECK (kind IN ('direct','support')),
        buyer_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        trader_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
        product_id BIGINT REFERENCES products(id) ON DELETE SET NULL,
        order_item_id BIGINT REFERENCES order_items(id) ON DELETE SET NULL,
        subject VARCHAR(120) NOT NULL DEFAULT '',
        status VARCHAR(10) NOT NULL DEFAULT 'open' CHECK (status IN ('open','closed')),
        last_message_id BIGINT,
        last_message_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        last_preview VARCHAR(160) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "DROP INDEX IF EXISTS uq_chat_pair",      # replaced by one chat per pair of people (chat_merge.py)
    "DROP INDEX IF EXISTS uq_chat_product",      # replaced by one chat per pair of people (chat_merge.py)
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_order ON chat_conversations(order_item_id) WHERE order_item_id IS NOT NULL",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_support ON chat_conversations(buyer_id) WHERE kind='support'",
    """CREATE TABLE IF NOT EXISTS chat_members (
        conversation_id BIGINT NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        last_read_id BIGINT NOT NULL DEFAULT 0,
        last_delivered_id BIGINT NOT NULL DEFAULT 0,
        hidden_before_id BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (conversation_id, user_id))""",
    "CREATE INDEX IF NOT EXISTS idx_chat_members_user ON chat_members(user_id)",
    """CREATE TABLE IF NOT EXISTS chat_offers (
        id BIGSERIAL PRIMARY KEY,
        conversation_id BIGINT NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
        product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        buyer_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        made_by BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        amount NUMERIC(12,2) NOT NULL CHECK (amount > 0),
        quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity BETWEEN 1 AND 1000),
        status VARCHAR(10) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','accepted','declined','countered','withdrawn','used')),
        order_id BIGINT REFERENCES orders(id) ON DELETE SET NULL,
        expires_at TIMESTAMPTZ NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        responded_at TIMESTAMPTZ)""",
    "CREATE INDEX IF NOT EXISTS idx_chat_offers_conv ON chat_offers(conversation_id, id DESC)",
    # Offers made by the trader for one buyer: own delivery terms (NULL = use the product's own), and "the buyer may counter only once".
    "ALTER TABLE chat_offers ADD COLUMN IF NOT EXISTS delivery_fee NUMERIC(12,2) CHECK (delivery_fee IS NULL OR delivery_fee >= 0)",
    "ALTER TABLE chat_offers ADD COLUMN IF NOT EXISTS buyer_countered BOOLEAN NOT NULL DEFAULT FALSE",
    # Never two live offers for the same buyer and product: keep the newest, then let the database enforce it.
    """UPDATE chat_offers o SET status='withdrawn', responded_at=NOW()
       WHERE o.status IN ('pending','accepted') AND o.order_id IS NULL
         AND o.id < (SELECT MAX(x.id) FROM chat_offers x WHERE x.buyer_id=o.buyer_id AND x.product_id=o.product_id
                     AND x.status IN ('pending','accepted') AND x.order_id IS NULL)""",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_live_offer ON chat_offers(buyer_id, product_id) WHERE status IN ('pending','accepted') AND order_id IS NULL",
    """CREATE TABLE IF NOT EXISTS chat_messages (
        id BIGSERIAL PRIMARY KEY,
        conversation_id BIGINT NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
        sender_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
        is_staff BOOLEAN NOT NULL DEFAULT FALSE,
        kind VARCHAR(10) NOT NULL DEFAULT 'text' CHECK (kind IN ('text','image','voice','offer','system','call')),
        body VARCHAR(2000) NOT NULL DEFAULT '',
        body_original VARCHAR(2000),
        file_url TEXT NOT NULL DEFAULT '',
        file_type VARCHAR(40) NOT NULL DEFAULT '',
        file_size INTEGER NOT NULL DEFAULT 0,
        duration_sec INTEGER NOT NULL DEFAULT 0,
        reply_to_id BIGINT REFERENCES chat_messages(id) ON DELETE SET NULL,
        offer_id BIGINT REFERENCES chat_offers(id) ON DELETE SET NULL,
        meta JSONB NOT NULL DEFAULT '{}'::jsonb,
        spam_score SMALLINT NOT NULL DEFAULT 0,
        flagged BOOLEAN NOT NULL DEFAULT FALSE,
        edited_at TIMESTAMPTZ,
        deleted_at TIMESTAMPTZ,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_conv ON chat_messages(conversation_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_chat_messages_sender ON chat_messages(sender_id, created_at DESC)",
    """CREATE TABLE IF NOT EXISTS chat_events (
        id BIGSERIAL PRIMARY KEY,
        conversation_id BIGINT NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
        to_user_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
        type VARCHAR(20) NOT NULL,
        payload JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_chat_events_conv ON chat_events(conversation_id, id)",
    """CREATE TABLE IF NOT EXISTS chat_typing (
        conversation_id BIGINT NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        until TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (conversation_id, user_id))""",
    """CREATE TABLE IF NOT EXISTS chat_presence (
        user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS chat_settings (
        user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        show_online BOOLEAN NOT NULL DEFAULT TRUE,
        read_receipts BOOLEAN NOT NULL DEFAULT TRUE,
        allow_new_chats BOOLEAN NOT NULL DEFAULT TRUE,
        smart_replies BOOLEAN NOT NULL DEFAULT TRUE,
        translate_to VARCHAR(8) NOT NULL DEFAULT '')""",
    """CREATE TABLE IF NOT EXISTS chat_blocks (
        blocker_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        blocked_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (blocker_id, blocked_id))""",
    """CREATE TABLE IF NOT EXISTS chat_reports (
        id BIGSERIAL PRIMARY KEY,
        conversation_id BIGINT NOT NULL REFERENCES chat_conversations(id) ON DELETE CASCADE,
        message_id BIGINT REFERENCES chat_messages(id) ON DELETE SET NULL,
        reporter_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        reported_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
        reason VARCHAR(20) NOT NULL,
        details VARCHAR(500) NOT NULL DEFAULT '',
        status VARCHAR(10) NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','dismissed')),
        resolution VARCHAR(30) NOT NULL DEFAULT '',
        resolution_note VARCHAR(500) NOT NULL DEFAULT '',
        resolved_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        resolved_at TIMESTAMPTZ)""",
    "CREATE INDEX IF NOT EXISTS idx_chat_reports_status ON chat_reports(status, id DESC)",
    """CREATE TABLE IF NOT EXISTS chat_restrictions (
        user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        banned_until TIMESTAMPTZ NOT NULL,
        reason VARCHAR(200) NOT NULL DEFAULT '',
        set_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS chat_audit_log (
        id BIGSERIAL PRIMARY KEY,
        actor_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
        actor_role VARCHAR(10) NOT NULL DEFAULT '',
        action VARCHAR(40) NOT NULL,
        conversation_id BIGINT,
        message_id BIGINT,
        target_user_id BIGINT,
        detail JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_chat_audit_created ON chat_audit_log(id DESC)",
    "ALTER TABLE chat_conversations ADD COLUMN IF NOT EXISTS staff_read_id BIGINT NOT NULL DEFAULT 0",
    """CREATE TABLE IF NOT EXISTS chat_translations (
        message_id BIGINT NOT NULL REFERENCES chat_messages(id) ON DELETE CASCADE,
        lang VARCHAR(8) NOT NULL,
        text VARCHAR(4000) NOT NULL,
        PRIMARY KEY (message_id, lang))""",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (delivery_fee >= 0)",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS delivery_fee NUMERIC(12,2) NOT NULL DEFAULT 0 CHECK (delivery_fee >= 0)",
    "ALTER TABLE chat_messages ADD COLUMN IF NOT EXISTS hidden_for BIGINT[] NOT NULL DEFAULT '{}'",
    # when someone pressed x on the category tabs: only what they open after this counts
    """CREATE TABLE IF NOT EXISTS category_tab_resets (
        owner VARCHAR(80) PRIMARY KEY, cleared_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_interactions_category ON interactions(created_at, category)",
    # ---- scale safety: shared rate-limit counters and clean-up indexes ------------------------------
    """CREATE TABLE IF NOT EXISTS rate_limits (
        key VARCHAR(160) PRIMARY KEY, window_start TIMESTAMPTZ NOT NULL DEFAULT NOW(), hits INTEGER NOT NULL DEFAULT 1)""",
    "CREATE INDEX IF NOT EXISTS idx_notifications_created ON notifications(created_at)",
    "CREATE INDEX IF NOT EXISTS idx_security_log_created ON security_log(created_at)",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS release_warned_at TIMESTAMPTZ",
    "ALTER TABLE disputes ADD COLUMN IF NOT EXISTS reminded_at TIMESTAMPTZ",
    # ---- v9.3 features: saved addresses, stock alerts, product reports, dispute assignment, notification settings
    """CREATE TABLE IF NOT EXISTS saved_addresses (
        id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        label VARCHAR(40) NOT NULL DEFAULT '', name VARCHAR(120) NOT NULL, phone VARCHAR(30) NOT NULL,
        address VARCHAR(300) NOT NULL, city VARCHAR(80) NOT NULL, state VARCHAR(80) NOT NULL,
        is_default BOOLEAN NOT NULL DEFAULT FALSE, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_saved_addresses_user ON saved_addresses(user_id)",
    """CREATE TABLE IF NOT EXISTS stock_alerts (
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (user_id, product_id))""",
    """CREATE TABLE IF NOT EXISTS product_reports (
        id BIGSERIAL PRIMARY KEY, product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
        reporter_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        reason VARCHAR(20) NOT NULL, details VARCHAR(500) NOT NULL DEFAULT '',
        status VARCHAR(10) NOT NULL DEFAULT 'open' CHECK (status IN ('open','resolved','dismissed')),
        assigned_to BIGINT REFERENCES users(id) ON DELETE SET NULL, resolution VARCHAR(30) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), resolved_at TIMESTAMPTZ,
        UNIQUE (product_id, reporter_id))""",
    "CREATE INDEX IF NOT EXISTS idx_product_reports_status ON product_reports(status, id DESC)",
    "ALTER TABLE disputes ADD COLUMN IF NOT EXISTS assigned_to BIGINT REFERENCES users(id) ON DELETE SET NULL",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS email_updates BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS stock_alerts BOOLEAN NOT NULL DEFAULT TRUE",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS low_stock_notified BOOLEAN NOT NULL DEFAULT FALSE",
    # ---- delivery system, phase 2: real coordinates on addresses, trader collection address, audit trail
    "ALTER TABLE saved_addresses ADD COLUMN IF NOT EXISTS latitude DOUBLE PRECISION",
    "ALTER TABLE saved_addresses ADD COLUMN IF NOT EXISTS longitude DOUBLE PRECISION",
    "ALTER TABLE saved_addresses ADD COLUMN IF NOT EXISTS country VARCHAR(2) NOT NULL DEFAULT 'ng'",
    "ALTER TABLE saved_addresses ADD COLUMN IF NOT EXISTS area VARCHAR(120) NOT NULL DEFAULT ''",
    "ALTER TABLE saved_addresses ADD COLUMN IF NOT EXISTS landmark VARCHAR(160) NOT NULL DEFAULT ''",
    "ALTER TABLE saved_addresses ADD COLUMN IF NOT EXISTS place_id VARCHAR(300) NOT NULL DEFAULT ''",
    "ALTER TABLE saved_addresses ADD COLUMN IF NOT EXISTS geo_source VARCHAR(10) NOT NULL DEFAULT 'none' CHECK (geo_source IN ('none','gps','search','pin'))",
    """CREATE TABLE IF NOT EXISTS trader_pickup_addresses (
        trader_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        contact_name VARCHAR(120) NOT NULL, contact_phone VARCHAR(30) NOT NULL,
        address VARCHAR(300) NOT NULL, area VARCHAR(120) NOT NULL DEFAULT '', city VARCHAR(80) NOT NULL, state VARCHAR(80) NOT NULL,
        country VARCHAR(2) NOT NULL DEFAULT 'ng', landmark VARCHAR(160) NOT NULL DEFAULT '', pickup_notes VARCHAR(300) NOT NULL DEFAULT '',
        latitude DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90),
        longitude DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
        place_id VARCHAR(300) NOT NULL DEFAULT '', geo_source VARCHAR(10) NOT NULL DEFAULT 'pin' CHECK (geo_source IN ('gps','search','pin')),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS delivery_audit_log (
        id BIGSERIAL PRIMARY KEY, actor_id BIGINT REFERENCES users(id) ON DELETE SET NULL,
        action VARCHAR(60) NOT NULL, target VARCHAR(80) NOT NULL DEFAULT '', details JSONB NOT NULL DEFAULT '{}'::jsonb,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_delivery_audit_created ON delivery_audit_log(created_at DESC)",
    # ---- Communities: shop-type communities per state, area communities that open at 20 verified traders
    """CREATE TABLE IF NOT EXISTS community_members (
        id BIGSERIAL PRIMARY KEY, trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        country VARCHAR(2) NOT NULL DEFAULT 'ng', state VARCHAR(80) NOT NULL, city VARCHAR(80) NOT NULL, area VARCHAR(120) NOT NULL,
        category VARCHAR(60) NOT NULL, shop_name VARCHAR(120) NOT NULL DEFAULT '',
        address VARCHAR(300) NOT NULL DEFAULT '', latitude DOUBLE PRECISION, longitude DOUBLE PRECISION,   -- address and pin are PRIVATE: never sent to shoppers
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), UNIQUE (trader_id, category))""",
    "CREATE INDEX IF NOT EXISTS idx_community_members_place ON community_members (country, lower(state), lower(category))",
    """CREATE TABLE IF NOT EXISTS communities (
        id BIGSERIAL PRIMARY KEY, slug VARCHAR(160) NOT NULL UNIQUE, country VARCHAR(2) NOT NULL DEFAULT 'ng',
        state VARCHAR(80) NOT NULL, city VARCHAR(80) NOT NULL, area VARCHAR(120) NOT NULL, category VARCHAR(60) NOT NULL,
        name VARCHAR(220) NOT NULL, area_key VARCHAR(200) NOT NULL UNIQUE, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS community_requests (
        id BIGSERIAL PRIMARY KEY, trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        reason VARCHAR(400) NOT NULL DEFAULT '', status VARCHAR(10) NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
        decided_by BIGINT REFERENCES users(id) ON DELETE SET NULL, decided_at TIMESTAMPTZ, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS community_settings (
        id SMALLINT PRIMARY KEY CHECK (id = 1), min_verified INT NOT NULL DEFAULT 20 CHECK (min_verified BETWEEN 0 AND 500),
        min_unverified INT NOT NULL DEFAULT 0 CHECK (min_unverified BETWEEN 0 AND 500))""",
    "INSERT INTO community_settings (id) VALUES (1) ON CONFLICT DO NOTHING",
    """CREATE TABLE IF NOT EXISTS rating_replies (
        id BIGSERIAL PRIMARY KEY, rating_id BIGINT NOT NULL REFERENCES trader_ratings(id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE, body VARCHAR(300) NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS idx_rating_replies_rating ON rating_replies(rating_id, id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS community_one_pending ON community_requests (trader_id) WHERE status = 'pending'",
    # ---- smart discovery: hashtags
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS hashtags TEXT[] NOT NULL DEFAULT '{}'",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS shop_hashtags TEXT[] NOT NULL DEFAULT '{}'",
    "CREATE INDEX IF NOT EXISTS idx_products_hashtags ON products USING GIN (hashtags)",
    "CREATE INDEX IF NOT EXISTS idx_pickup_city_state ON trader_pickup_addresses (lower(state), lower(city))",
    # ---- smart discovery phase 2: trader links and aggregated search analytics (counters only: no queries, users or locations)
    """CREATE TABLE IF NOT EXISTS trader_links (
        id BIGSERIAL PRIMARY KEY, trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        kind VARCHAR(12) NOT NULL CHECK (kind IN ('instagram','facebook','tiktok','whatsapp','website')),
        url VARCHAR(300) NOT NULL CHECK (url LIKE 'https://%'), position INTEGER NOT NULL DEFAULT 0,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), UNIQUE (trader_id, url))""",
    "ALTER TABLE payout_accounts ADD COLUMN IF NOT EXISTS changed_at TIMESTAMPTZ",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS price_alert_at TIMESTAMPTZ",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS price_alerts BOOLEAN NOT NULL DEFAULT TRUE",
    """CREATE TABLE IF NOT EXISTS user_sessions (
        id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        sid VARCHAR(32) NOT NULL UNIQUE, device_label VARCHAR(80) NOT NULL DEFAULT '', ip VARCHAR(60) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), last_seen TIMESTAMPTZ NOT NULL DEFAULT NOW(), revoked_at TIMESTAMPTZ)""",
    "CREATE INDEX IF NOT EXISTS idx_user_sessions_user ON user_sessions(user_id, revoked_at)",
    """CREATE TABLE IF NOT EXISTS user_mfa (
        user_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, secret_encrypted TEXT NOT NULL,
        enabled_at TIMESTAMPTZ, last_used_step BIGINT NOT NULL DEFAULT 0, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    """CREATE TABLE IF NOT EXISTS user_mfa_recovery_codes (
        id BIGSERIAL PRIMARY KEY, user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        code_hash CHAR(64) NOT NULL, used_at TIMESTAMPTZ, UNIQUE (user_id, code_hash))""",
    "ALTER TABLE trader_links DROP CONSTRAINT IF EXISTS trader_links_kind_check",
    "ALTER TABLE trader_links DROP CONSTRAINT IF EXISTS trader_links_kind_allowed",
    "ALTER TABLE trader_links ADD CONSTRAINT trader_links_kind_allowed CHECK (kind IN ('instagram','facebook','tiktok','whatsapp','schat','website'))",
    "CREATE INDEX IF NOT EXISTS idx_trader_links_trader ON trader_links(trader_id)",
    """CREATE TABLE IF NOT EXISTS discovery_daily (
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE, day DATE NOT NULL,
        shop_impressions INTEGER NOT NULL DEFAULT 0, product_impressions INTEGER NOT NULL DEFAULT 0,
        product_clicks INTEGER NOT NULL DEFAULT 0, shop_visits INTEGER NOT NULL DEFAULT 0,
        via_hashtag INTEGER NOT NULL DEFAULT 0, via_geo INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (trader_id, day))""",
    """CREATE TABLE IF NOT EXISTS discovery_products (
        product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE, day DATE NOT NULL,
        impressions INTEGER NOT NULL DEFAULT 0, clicks INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (product_id, day))""",
    # ---- delivery system, phase 3: shipping profiles, delivery mode, admin-set rates, route cache
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS ship_weight_kg NUMERIC(8,3) CHECK (ship_weight_kg IS NULL OR (ship_weight_kg > 0 AND ship_weight_kg <= 1000))",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS ship_length_cm NUMERIC(6,1) CHECK (ship_length_cm IS NULL OR (ship_length_cm >= 1 AND ship_length_cm <= 300))",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS ship_width_cm NUMERIC(6,1) CHECK (ship_width_cm IS NULL OR (ship_width_cm >= 1 AND ship_width_cm <= 300))",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS ship_height_cm NUMERIC(6,1) CHECK (ship_height_cm IS NULL OR (ship_height_cm >= 1 AND ship_height_cm <= 300))",
    "ALTER TABLE products ADD COLUMN IF NOT EXISTS units_per_package INTEGER NOT NULL DEFAULT 1 CHECK (units_per_package BETWEEN 1 AND 1000)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS delivery_mode VARCHAR(8) NOT NULL DEFAULT 'flat' CHECK (delivery_mode IN ('flat','dynamic'))",
    """CREATE TABLE IF NOT EXISTS delivery_rate_config (
        id BIGSERIAL PRIMARY KEY, created_by BIGINT REFERENCES users(id) ON DELETE SET NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        min_fee_kobo BIGINT NOT NULL CHECK (min_fee_kobo >= 0),
        volumetric_divisor INTEGER NOT NULL CHECK (volumetric_divisor BETWEEN 1000 AND 20000),
        distance_bands JSONB NOT NULL, weight_bands JSONB NOT NULL, extra_charges JSONB NOT NULL DEFAULT '[]'::jsonb,
        max_distance_km INTEGER NOT NULL CHECK (max_distance_km > 0), max_weight_kg NUMERIC(8,2) NOT NULL CHECK (max_weight_kg > 0),
        round_up_to_kobo INTEGER NOT NULL DEFAULT 10000 CHECK (round_up_to_kobo >= 1),
        quote_ttl_minutes INTEGER NOT NULL DEFAULT 15 CHECK (quote_ttl_minutes BETWEEN 1 AND 240))""",
    """CREATE TABLE IF NOT EXISTS route_cache (
        origin_lat NUMERIC(8,4) NOT NULL, origin_lng NUMERIC(8,4) NOT NULL, dest_lat NUMERIC(8,4) NOT NULL, dest_lng NUMERIC(8,4) NOT NULL,
        provider VARCHAR(10) NOT NULL, meters INTEGER NOT NULL CHECK (meters >= 0), created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        PRIMARY KEY (origin_lat, origin_lng, dest_lat, dest_lng, provider))""",
    "ALTER TABLE trader_ratings ADD COLUMN IF NOT EXISTS reply TEXT NOT NULL DEFAULT ''",
    "ALTER TABLE trader_ratings ADD COLUMN IF NOT EXISTS replied_at TIMESTAMPTZ",

    # ---- Delivery Phase 4: one shipment per trader per order, sponsorship, combined route plans ---------------
    # Money is integer kobo. A shipment's pricing columns are a snapshot: a trigger refuses to change them after the row exists.
    """CREATE TABLE IF NOT EXISTS shipments (
        id BIGSERIAL PRIMARY KEY,
        order_id BIGINT REFERENCES orders(id) ON DELETE CASCADE,
        quote_id VARCHAR(40),
        trader_id BIGINT NOT NULL REFERENCES users(id),
        buyer_id BIGINT NOT NULL REFERENCES users(id),
        pricing_mode VARCHAR(8) NOT NULL CHECK (pricing_mode IN ('flat','dynamic')),
        engine VARCHAR(12) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending','awaiting_pickup','picked_up','in_transit','delivered','failed','cancelled')),
        pickup JSONB NOT NULL DEFAULT '{}'::jsonb,
        dropoff JSONB NOT NULL DEFAULT '{}'::jsonb,
        items JSONB NOT NULL DEFAULT '[]'::jsonb,
        packages JSONB NOT NULL DEFAULT '[]'::jsonb,
        actual_g INTEGER NOT NULL DEFAULT 0 CHECK (actual_g >= 0),
        volumetric_g INTEGER NOT NULL DEFAULT 0 CHECK (volumetric_g >= 0),
        chargeable_g INTEGER NOT NULL DEFAULT 0 CHECK (chargeable_g >= 0),
        distance_m INTEGER NOT NULL DEFAULT 0 CHECK (distance_m >= 0),
        distance_method VARCHAR(24) NOT NULL DEFAULT '',
        rates_id BIGINT REFERENCES delivery_rate_config(id),
        full_fee_kobo BIGINT NOT NULL CHECK (full_fee_kobo >= 0),
        sponsor_trader_kobo BIGINT NOT NULL DEFAULT 0 CHECK (sponsor_trader_kobo >= 0),
        sponsor_platform_kobo BIGINT NOT NULL DEFAULT 0 CHECK (sponsor_platform_kobo >= 0),
        buyer_fee_kobo BIGINT NOT NULL CHECK (buyer_fee_kobo >= 0),
        promo_id BIGINT,
        breakdown JSONB NOT NULL DEFAULT '[]'::jsonb,
        plan_seq INTEGER,
        actual_cost_kobo BIGINT CHECK (actual_cost_kobo IS NULL OR actual_cost_kobo >= 0),
        courier_name VARCHAR(80) NOT NULL DEFAULT '',
        tracking_ref VARCHAR(80) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        picked_up_at TIMESTAMPTZ, delivered_at TIMESTAMPTZ,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT shipments_money_adds_up CHECK (sponsor_trader_kobo + sponsor_platform_kobo <= full_fee_kobo
                                                  AND buyer_fee_kobo = full_fee_kobo - sponsor_trader_kobo - sponsor_platform_kobo))""",
    "CREATE INDEX IF NOT EXISTS ix_shipments_order ON shipments(order_id)",
    "CREATE INDEX IF NOT EXISTS ix_shipments_trader ON shipments(trader_id, id DESC)",
    """CREATE OR REPLACE FUNCTION shipments_freeze_snapshot() RETURNS trigger AS $$
       BEGIN
         IF NEW.trader_id <> OLD.trader_id OR NEW.buyer_id <> OLD.buyer_id OR NEW.pricing_mode <> OLD.pricing_mode OR NEW.engine <> OLD.engine
            OR NEW.pickup <> OLD.pickup OR NEW.dropoff <> OLD.dropoff OR NEW.items <> OLD.items OR NEW.packages <> OLD.packages
            OR NEW.actual_g <> OLD.actual_g OR NEW.volumetric_g <> OLD.volumetric_g OR NEW.chargeable_g <> OLD.chargeable_g
            OR NEW.distance_m <> OLD.distance_m OR NEW.full_fee_kobo <> OLD.full_fee_kobo OR NEW.sponsor_trader_kobo <> OLD.sponsor_trader_kobo
            OR NEW.sponsor_platform_kobo <> OLD.sponsor_platform_kobo OR NEW.buyer_fee_kobo <> OLD.buyer_fee_kobo
            OR NEW.breakdown <> OLD.breakdown OR NEW.rates_id IS DISTINCT FROM OLD.rates_id THEN
           RAISE EXCEPTION 'shipment pricing snapshot cannot be changed';
         END IF;
         RETURN NEW;
       END $$ LANGUAGE plpgsql""",
    "DROP TRIGGER IF EXISTS trg_shipments_freeze ON shipments",
    "CREATE TRIGGER trg_shipments_freeze BEFORE UPDATE ON shipments FOR EACH ROW EXECUTE FUNCTION shipments_freeze_snapshot()",
    # a trader's own sponsorship of their buyers' delivery (paid out of that trader's side only)
    """CREATE TABLE IF NOT EXISTS delivery_sponsorships (
        trader_id BIGINT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
        mode VARCHAR(8) NOT NULL DEFAULT 'none' CHECK (mode IN ('none','fixed','percent','full')),
        fixed_kobo BIGINT NOT NULL DEFAULT 0 CHECK (fixed_kobo >= 0),
        percent_bp INTEGER NOT NULL DEFAULT 0 CHECK (percent_bp BETWEEN 0 AND 10000),
        cap_kobo BIGINT CHECK (cap_kobo IS NULL OR cap_kobo >= 0),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    # admin promo campaigns (paid by the platform), for everyone or for one trader
    """CREATE TABLE IF NOT EXISTS delivery_promos (
        id BIGSERIAL PRIMARY KEY,
        name VARCHAR(80) NOT NULL,
        kind VARCHAR(8) NOT NULL CHECK (kind IN ('fixed','percent','full')),
        fixed_kobo BIGINT NOT NULL DEFAULT 0 CHECK (fixed_kobo >= 0),
        percent_bp INTEGER NOT NULL DEFAULT 0 CHECK (percent_bp BETWEEN 0 AND 10000),
        cap_kobo BIGINT CHECK (cap_kobo IS NULL OR cap_kobo >= 0),
        min_items_kobo BIGINT NOT NULL DEFAULT 0 CHECK (min_items_kobo >= 0),
        trader_id BIGINT REFERENCES users(id) ON DELETE CASCADE,
        starts_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        ends_at TIMESTAMPTZ NOT NULL,
        budget_kobo BIGINT CHECK (budget_kobo IS NULL OR budget_kobo >= 0),
        spent_kobo BIGINT NOT NULL DEFAULT 0 CHECK (spent_kobo >= 0),
        is_active BOOLEAN NOT NULL DEFAULT TRUE,
        created_by BIGINT REFERENCES users(id),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        CONSTRAINT promo_within_budget CHECK (budget_kobo IS NULL OR spent_kobo <= budget_kobo))""",
    # the courier's combined collect-then-deliver route for one order
    """CREATE TABLE IF NOT EXISTS delivery_plans (
        id BIGSERIAL PRIMARY KEY,
        order_id BIGINT REFERENCES orders(id) ON DELETE CASCADE,
        buyer_id BIGINT NOT NULL REFERENCES users(id),
        stops JSONB NOT NULL, legs JSONB NOT NULL,
        total_distance_m INTEGER, method VARCHAR(24) NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    "CREATE INDEX IF NOT EXISTS ix_delivery_plans_order ON delivery_plans(order_id)",
    # ---- Delivery Phase 5: a delivery quote the buyer must hold (single use, expires) before an order can be paid ----
    """CREATE TABLE IF NOT EXISTS delivery_quotes (
        id VARCHAR(48) PRIMARY KEY,
        buyer_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        fingerprint CHAR(64) NOT NULL,
        payload JSONB NOT NULL,
        delivery_total_kobo BIGINT NOT NULL CHECK (delivery_total_kobo >= 0),
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
        expires_at TIMESTAMPTZ NOT NULL,
        order_id BIGINT REFERENCES orders(id) ON DELETE SET NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_delivery_quotes_buyer ON delivery_quotes(buyer_id, created_at DESC)",
    # ---- small admin switches (key/value). Currently: whether Stech Mart handles collection and delivery itself ----
    """CREATE TABLE IF NOT EXISTS platform_settings (
        key VARCHAR(60) PRIMARY KEY,
        value VARCHAR(200) NOT NULL,
        updated_by BIGINT REFERENCES users(id) ON DELETE SET NULL,
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""",
    # ---- Fast Finger deals get a category and extra pictures, like normal products ----
    "ALTER TABLE flash_deals ADD COLUMN IF NOT EXISTS category VARCHAR(40) NOT NULL DEFAULT 'General'",
    "ALTER TABLE flash_deals ADD COLUMN IF NOT EXISTS extra_images JSONB NOT NULL DEFAULT '[]'::jsonb",
    "CREATE INDEX IF NOT EXISTS idx_flash_deals_category ON flash_deals(category)",
    "ALTER TABLE delivery_rate_config ADD COLUMN IF NOT EXISTS country VARCHAR(2) NOT NULL DEFAULT 'ng'",
    "DROP INDEX IF EXISTS uq_delivery_rate_active",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_delivery_rate_active_country ON delivery_rate_config(country) WHERE is_active",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS delivery_mode_chosen BOOLEAN NOT NULL DEFAULT FALSE",
    "UPDATE users SET delivery_mode_chosen=TRUE WHERE delivery_mode='dynamic' AND NOT delivery_mode_chosen",
    # Nigeria keeps working exactly as before: its old global Stech Mart delivery switch becomes Nigeria's own switch (once).
    """UPDATE country_settings SET platform_delivery_allowed=TRUE, delivery_migrated=TRUE,
              dynamic_delivery_on=COALESCE((SELECT value='on' FROM platform_settings WHERE key='platform_delivery'), FALSE),
              platform_delivery_on=COALESCE((SELECT value='on' FROM platform_settings WHERE key='platform_delivery'), FALSE)
       WHERE country='ng' AND NOT delivery_migrated""",
    # Cross-border delivery: a hub in the buyer's country, goods flagged as already at that hub, and the trader's per-corridor choice of who delivers.
    """CREATE TABLE IF NOT EXISTS trader_hubs (
        trader_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE, country VARCHAR(2) NOT NULL,
        contact_name VARCHAR(120) NOT NULL, contact_phone VARCHAR(30) NOT NULL, address VARCHAR(300) NOT NULL, area VARCHAR(120) NOT NULL DEFAULT '',
        city VARCHAR(80) NOT NULL, state VARCHAR(80) NOT NULL DEFAULT '', notes VARCHAR(300) NOT NULL DEFAULT '',
        latitude DOUBLE PRECISION NOT NULL CHECK (latitude BETWEEN -90 AND 90), longitude DOUBLE PRECISION NOT NULL CHECK (longitude BETWEEN -180 AND 180),
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (trader_id, country))""",
    """CREATE TABLE IF NOT EXISTS product_hub_stock (
        product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE, country VARCHAR(2) NOT NULL, PRIMARY KEY (product_id, country))""",
    "ALTER TABLE cross_border_requests ADD COLUMN IF NOT EXISTS self_delivery BOOLEAN NOT NULL DEFAULT FALSE",
    "ALTER TABLE order_items ADD COLUMN IF NOT EXISTS hold_until TIMESTAMPTZ",
]

_schema_ready = False


def _ensure_search_indexes(con):
    """Trigram indexes make product search (ILIKE '%word%') fast on a big catalogue. Skipped quietly if the
    database does not allow the pg_trgm extension - search still works, just without the speed-up."""
    try:
        with con.transaction():
            con.execute('CREATE EXTENSION IF NOT EXISTS pg_trgm')
            con.execute('CREATE INDEX IF NOT EXISTS idx_products_name_trgm ON products USING gin (name gin_trgm_ops)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_products_category_trgm ON products USING gin (category gin_trgm_ops)')
            con.execute('CREATE INDEX IF NOT EXISTS idx_products_desc_trgm ON products USING gin (description gin_trgm_ops)')
    except Exception:    # noqa: BLE001
        pass


def _ensure_visual_tables(con):
    """Photo search by look-alike needs the pgvector extension (Neon: allowed). If the database refuses it, everything else
    keeps working and the admin screen says "pgvector is not enabled" - see backend/sql/enable_pgvector.sql."""
    try:
        with con.transaction():
            con.execute('CREATE EXTENSION IF NOT EXISTS vector')
            con.execute("""CREATE TABLE IF NOT EXISTS product_embeddings (
                product_id BIGINT NOT NULL REFERENCES products(id) ON DELETE CASCADE,
                model VARCHAR(12) NOT NULL,
                image_url TEXT NOT NULL,
                embedding vector,
                error_at TIMESTAMPTZ,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (product_id, model))""")
    except Exception:    # noqa: BLE001
        pass


def initialize_database():
    """Create the tables and add the starter categories, without touching existing records."""
    with db() as con:
        con.execute('SELECT pg_advisory_xact_lock(727274)')      # stops two workers building tables at the same time
        for statement in SCHEMA:
            con.execute(statement)
        _ensure_search_indexes(con)
        _ensure_visual_tables(con)
        merge_duplicate_chats(con)
        for name in config.DEFAULT_CATEGORIES:
            con.execute('INSERT INTO categories(name, match_key) VALUES(%s,%s) ON CONFLICT (match_key) DO NOTHING',
                        (name, category_match_key(name)))


def ensure_schema():
    """Make sure the tables exist before serving requests (retries if Neon was asleep at start-up)."""
    global _schema_ready
    if _schema_ready or not config.DATABASE_URL:
        return
    initialize_database()
    _schema_ready = True
