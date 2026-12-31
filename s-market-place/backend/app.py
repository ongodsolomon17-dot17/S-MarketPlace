"""STECH MART API - the entry point. Gunicorn runs it as `app:app`.

Project map (backend/):
    config.py           settings from environment variables
    database.py         connecting to Neon + creating/upgrading tables
    auth.py             login tokens and "who is this?" helpers
    categories.py       product categories (pick from the list or type a new one)
    feed.py             the personalised "For you" recommendation feed
    order_service.py    cancelling, expiring and settling orders
    payment_service.py  Paystack
    maintenance.py      periodic housekeeping
    deal_service.py     deletes finished Fast Finger deals after 24 hours
    escrow_service.py   holds buyers' money until delivery; commission, release, refund, balances
    routes/             the web endpoints: accounts, shop, orders, seller, deals, delivery (QR), wallet, community (shop profiles, followers, ratings), social (likes, shares, activity), admin
"""
import os

import cloudinary
import psycopg
from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix

import config
from database import db, ensure_schema
from routes import onboarding, accounts, admin, chat, chat_admin, community, deals, delivery, orders, seller, shop, social, trader_tools, wallet, security, growth, locations, shipping_admin, shipments, discovery, account_security, external_auth, staff_admin, cross_border, phone_verify, interest, ai_image, photo_search, communities
import maintenance
from monitoring import init_monitoring
from cloudflare import CloudflareRealIP

def create_app():
    """Build and configure the Flask application."""
    init_monitoring()                                                 # Sentry, only if SENTRY_DSN is set on Render
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 5 * 1024 * 1024               # reject uploads over 5 MB
    app.wsgi_app = CloudflareRealIP(app.wsgi_app)                     # (does nothing unless TRUST_CLOUDFLARE=1) real visitor IP behind Cloudflare
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)         # trust Render's proxy for the real visitor IP

    # Only the Vercel site(s) listed in FRONTEND_ORIGIN may call this API from a browser.
    CORS(app, origins=config.ORIGINS, supports_credentials=False,
         allow_headers=['Content-Type', 'Authorization', 'X-Visitor-Id'],
         methods=['GET', 'POST', 'PUT', 'PATCH', 'DELETE', 'OPTIONS'])

    cloudinary.config(cloud_name=os.environ.get('CLOUDINARY_CLOUD_NAME'), api_key=os.environ.get('CLOUDINARY_API_KEY'),
                      api_secret=os.environ.get('CLOUDINARY_API_SECRET'), secure=True)

    for blueprint in (onboarding.bp, accounts.bp, shop.bp, orders.bp, seller.bp, deals.bp, delivery.bp, wallet.bp, community.bp, admin.bp, trader_tools.bp, chat.bp, chat_admin.bp, social.bp, security.bp, growth.bp, locations.bp, shipping_admin.bp, shipments.bp, discovery.bp, account_security.bp, external_auth.bp, staff_admin.bp, cross_border.bp, phone_verify.bp, interest.bp, ai_image.bp, photo_search.bp, communities.bp):
        app.register_blueprint(blueprint)

    register_hooks(app)
    register_error_handlers(app)
    return app


def register_hooks(app):
    """Things that run around every request."""

    @app.before_request
    def prepare_api_request():
        if request.path.startswith('/api/'):
            ensure_schema()
            maintenance.run_periodically()

    @app.after_request
    def add_security_headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'strict-origin-when-cross-origin'
        if request.path.startswith('/api/'):
            response.headers['Cache-Control'] = 'no-store'
            response.headers['Content-Security-Policy'] = "default-src 'none'; frame-ancestors 'none'"
        if request.is_secure and not config.DEBUG:
            response.headers['Strict-Transport-Security'] = 'max-age=31536000; includeSubDomains'
        return response

    @app.get('/api/health')
    def health():
        """Open /api/health after deploying: it reports whether the database and payments are set up."""
        try:
            with db() as con:
                con.execute('SELECT 1')
            return jsonify(status='ok', database='connected',
                           payments='configured' if config.PAYSTACK_SECRET_KEY else 'not configured')
        except Exception:    # noqa: BLE001
            app.logger.exception('Health check failed')
            return jsonify(status='error', error='Database connection failed'), 503


def register_error_handlers(app):
    """Always answer with JSON, so the frontend never has to parse an HTML error page."""

    @app.errorhandler(413)
    def too_large(_error):
        return jsonify(error='The image is too large. Maximum size is 5MB.'), 413

    @app.errorhandler(psycopg.OperationalError)
    def database_unavailable(_error):
        app.logger.exception('Database unavailable')
        return jsonify(error='The database is waking up. Please try again in a few seconds.'), 503

    @app.errorhandler(Exception)
    def unexpected_error(error):
        if isinstance(error, HTTPException):                          # 404, 405 and friends
            return jsonify(error=error.description), error.code
        app.logger.exception('Unhandled error')
        try:
            import sentry_sdk
            sentry_sdk.capture_exception(error)                       # no-op unless Sentry is on
        except ImportError:
            pass
        return jsonify(error='Something went wrong on our side. Please try again.'), 500


# Create the tables at start-up if Neon is reachable; otherwise the first request retries.
try:
    ensure_schema()
except Exception:    # noqa: BLE001
    print('Database not reachable at start-up; will retry on the first request.')

app = create_app()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=config.DEBUG)
