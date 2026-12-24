"""Optional error tracking with Sentry.

Switched ON only when SENTRY_DSN is set (on Render, never in the repository or the frontend).
Without it, or if the sentry-sdk package is missing, nothing happens and the app runs as before.
Personal data is never sent: no cookies, headers, request bodies, IP addresses or user details.
"""
import os

_SENSITIVE = ('password', 'token', 'secret', 'authorization', 'cookie', 'key', 'otp', 'code', 'phone', 'email', 'card')


def _scrub(event, _hint):
    request = event.get('request') or {}
    for field in ('cookies', 'headers', 'data', 'query_string', 'env'):
        request.pop(field, None)
    event['request'] = request
    event.pop('user', None)
    for frame_list in ((event.get('exception') or {}).get('values') or []):
        for frame in ((frame_list.get('stacktrace') or {}).get('frames') or []):
            frame['vars'] = {k: '[hidden]' for k in (frame.get('vars') or {})}
    return event


def init_monitoring():
    """Returns True when Sentry was started."""
    dsn = os.environ.get('SENTRY_DSN', '').strip()
    if not dsn.startswith('https://'):
        return False
    try:
        import sentry_sdk
        from sentry_sdk.integrations.flask import FlaskIntegration
    except ImportError:
        print('SENTRY_DSN is set but sentry-sdk is not installed; error tracking is OFF.')
        return False
    sentry_sdk.init(dsn=dsn, integrations=[FlaskIntegration()], send_default_pii=False, include_local_variables=False,
                    traces_sample_rate=0.0, environment=os.environ.get('SENTRY_ENVIRONMENT', 'production'),
                    before_send=_scrub, max_request_body_size='never')
    return True
