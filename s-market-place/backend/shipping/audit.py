"""One place to record sensitive delivery changes (who changed what)."""
import json


def audit(con, actor_id, action, target='', details=None):
    con.execute('INSERT INTO delivery_audit_log(actor_id, action, target, details) VALUES(%s,%s,%s,%s::jsonb)',
                (actor_id, action[:60], str(target)[:80], json.dumps(details or {}, default=str)))
