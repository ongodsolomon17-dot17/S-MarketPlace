"""One chat per pair of people: joins the duplicate chats made by earlier versions (safe to run every start-up)."""


def merge_duplicate_chats(con):
    groups = con.execute(
        """SELECT array_agg(id ORDER BY last_message_id DESC NULLS LAST, id) AS ids FROM chat_conversations
           WHERE kind='direct' AND trader_id IS NOT NULL
           GROUP BY LEAST(buyer_id, trader_id), GREATEST(buyer_id, trader_id) HAVING COUNT(*) > 1""").fetchall()
    for group in groups:
        keep, others = group['ids'][0], group['ids'][1:]
        everything = group['ids']
        # Messages someone had cleared from their list must stay cleared after the chats are joined.
        con.execute(
            """UPDATE chat_messages m SET hidden_for = array_append(m.hidden_for, cm.user_id)
               FROM chat_members cm WHERE cm.conversation_id = m.conversation_id AND m.conversation_id = ANY(%s)
                 AND cm.hidden_before_id > 0 AND m.id <= cm.hidden_before_id AND NOT (cm.user_id = ANY(m.hidden_for))""", (everything,))
        con.execute(
            """UPDATE chat_members k SET
                   last_read_id = GREATEST(k.last_read_id, a.read_id),
                   last_delivered_id = GREATEST(k.last_delivered_id, a.delivered_id),
                   hidden_before_id = 0
               FROM (SELECT user_id, MAX(last_read_id) AS read_id, MAX(last_delivered_id) AS delivered_id
                     FROM chat_members WHERE conversation_id = ANY(%s) GROUP BY user_id) a
               WHERE k.conversation_id = %s AND k.user_id = a.user_id""", (everything, keep))
        for table in ('chat_messages', 'chat_offers', 'chat_events', 'chat_reports', 'chat_audit_log'):
            con.execute(f'UPDATE {table} SET conversation_id=%s WHERE conversation_id = ANY(%s)', (keep, others))
        con.execute('DELETE FROM chat_conversations WHERE id = ANY(%s)', (others,))
        con.execute(
            """UPDATE chat_conversations c SET last_message_id = m.id, last_message_at = m.created_at
               FROM (SELECT id, created_at FROM chat_messages WHERE conversation_id=%s ORDER BY id DESC LIMIT 1) m
               WHERE c.id=%s""", (keep, keep))
        # Someone who had cleared every message keeps this chat out of their list.
        con.execute(
            """UPDATE chat_members cm SET hidden_before_id = c.last_message_id FROM chat_conversations c
               WHERE c.id=%s AND cm.conversation_id=c.id AND c.last_message_id IS NOT NULL
                 AND NOT EXISTS (SELECT 1 FROM chat_messages m WHERE m.conversation_id=c.id AND NOT (cm.user_id = ANY(m.hidden_for)))""", (keep,))
    con.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uq_chat_people ON chat_conversations
                   (LEAST(buyer_id, trader_id), GREATEST(buyer_id, trader_id)) WHERE kind='direct'""")
