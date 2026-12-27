"""One inbox for every channel: contacts belong to an organization, and conversations and messages to
an account and a customer's address.

Conversation and message IDs stay: Meta returns them in delivery updates, and queued replies name them.
The old tables (inbox_conversations, inbox_message_keys) are left as they were, for a later release to
drop. What messages say is still only in ClickHouse; app/migrations/chat_content.py copies it next."""

from alembic import op
from sqlalchemy import text

from app.plugins import DEFAULT_ORG, hooks

revision, down_revision = "0002", "0001"

_OWNERS = """
    CREATE TEMP TABLE waba_orgs ON COMMIT DROP AS
    SELECT w.waba_id, coalesce(o.org_id, {unowned}) AS org_id
    FROM (SELECT waba_id FROM contacts UNION SELECT waba_id FROM whatsapp_connections
          UNION SELECT waba_id FROM inbox_media_assets {old}) w
    LEFT JOIN ({owners}) o ON o.waba_id = w.waba_id
    WHERE w.waba_id IS NOT NULL
"""

_CONTACTS = (
    f"ALTER TABLE contacts ADD COLUMN org_id UUID NOT NULL DEFAULT '{DEFAULT_ORG}'",
    "ALTER TABLE contacts ADD COLUMN merged_into UUID REFERENCES contacts (id) ON DELETE CASCADE",
    "ALTER TABLE contacts ALTER COLUMN phone DROP NOT NULL",
    "UPDATE contacts c SET org_id = o.org_id FROM waba_orgs o WHERE o.waba_id = c.waba_id AND c.org_id <> o.org_id",
    # The oldest is kept, its name with it. The others stay, hidden, so what names them still works.
    """CREATE TEMP TABLE contact_merges ON COMMIT DROP AS
       SELECT merged_id, kept_id FROM (
           SELECT id AS merged_id, first_value(id) OVER (PARTITION BY org_id, phone_digits ORDER BY id) AS kept_id
           FROM contacts WHERE phone_digits <> '') c WHERE merged_id <> kept_id""",
    "UPDATE contacts c SET merged_into = m.kept_id FROM contact_merges m WHERE m.merged_id = c.id",
    # What only the duplicates know.
    """UPDATE contacts c SET instagram_username = coalesce(c.instagram_username, d.instagram),
                             facebook_user_id = coalesce(c.facebook_user_id, d.facebook)
       FROM (SELECT m.kept_id, max(x.instagram_username) AS instagram, max(x.facebook_user_id) AS facebook
             FROM contact_merges m JOIN contacts x ON x.id = m.merged_id GROUP BY m.kept_id) d WHERE d.kept_id = c.id""",
    "DROP INDEX IF EXISTS uq_contacts_waba_phone_digits",
    "CREATE UNIQUE INDEX uq_contacts_org_phone_digits ON contacts (org_id, phone_digits) WHERE phone_digits <> '' AND merged_into IS NULL",
    "CREATE INDEX ix_contacts_merged_into ON contacts (merged_into)",
)

# A number belongs to one WABA at a time: its connection's, else that of its latest chat or file.
_ACCOUNTS = (
    """CREATE TEMP TABLE numbers ON COMMIT DROP AS
       SELECT DISTINCT ON (phone_number_id) phone_number_id, waba_id FROM (
           SELECT phone_number_id, waba_id, 0 AS rank, updated_at AS at FROM whatsapp_connections
           {old} UNION ALL SELECT phone_number_id, waba_id, 1, last_activity_at FROM inbox_conversations {end}
           UNION ALL SELECT phone_number_id, waba_id, 2, created_at FROM inbox_media_assets
       ) n WHERE phone_number_id <> '' AND waba_id <> '' ORDER BY phone_number_id, rank, at DESC""",
    """INSERT INTO channel_accounts (org_id, channel, external_id, name, status, connected_by, created_at, updated_at)
       SELECT o.org_id, 'whatsapp', n.phone_number_id, w.display_phone_number,
              CASE WHEN w.id IS NULL THEN 'disconnected' ELSE 'active' END, w.connected_by, coalesce(w.created_at, now()), now()
       FROM numbers n JOIN waba_orgs o ON o.waba_id = n.waba_id
       LEFT JOIN whatsapp_connections w ON w.phone_number_id = n.phone_number_id""",
    """INSERT INTO whatsapp_accounts (account_id, waba_id)
       SELECT a.id, n.waba_id FROM channel_accounts a JOIN numbers n ON a.channel = 'whatsapp' AND a.external_id = n.phone_number_id""",
    "ALTER TABLE inbox_media_assets ADD COLUMN IF NOT EXISTS account_id UUID REFERENCES channel_accounts (id)",
    "ALTER TABLE inbox_media_assets ADD COLUMN IF NOT EXISTS provider_url VARCHAR",
    "ALTER TABLE inbox_media_assets ALTER COLUMN waba_id DROP NOT NULL",
    "ALTER TABLE inbox_media_assets ALTER COLUMN phone_number_id DROP NOT NULL",
    """UPDATE inbox_media_assets m SET account_id = a.id FROM channel_accounts a
       WHERE a.channel = 'whatsapp' AND a.external_id = m.phone_number_id AND m.account_id IS NULL""",
    "ALTER TABLE inbox_media_assets ALTER COLUMN account_id SET NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_inbox_media_assets_account_id ON inbox_media_assets (account_id)",
)

_CHATS = (
    # A hidden number was never stored here, only in the messages: a placeholder until those are copied.
    """CREATE TEMP TABLE chats ON COMMIT DROP AS
       SELECT c.*, a.id AS account_id, a.org_id, coalesce(c.phone, 'unknown:' || c.id) AS address,
              first_value(c.id) OVER (PARTITION BY a.id, coalesce(c.phone, 'unknown:' || c.id) ORDER BY c.last_activity_at DESC, c.id DESC) AS kept_id
       FROM inbox_conversations c JOIN channel_accounts a ON a.channel = 'whatsapp' AND a.external_id = c.phone_number_id""",
    """INSERT INTO contact_channels (org_id, contact_id, channel, address, created_at)
       SELECT DISTINCT ON (c.org_id, c.address) c.org_id, coalesce(m.kept_id, c.contact_id), 'whatsapp', c.address, now()
       FROM chats c LEFT JOIN contact_merges m ON m.merged_id = c.contact_id
       ORDER BY c.org_id, c.address, (c.contact_id IS NULL), c.last_activity_at DESC""",
    """INSERT INTO conversations (id, account_id, contact_channel_id, profile_name, last_message_id, last_activity_at,
                                  last_inbound_at, next_seq, read_seq, unread_count, revision)
       SELECT c.id, c.account_id, t.id, c.profile_name, c.last_message_id::uuid, c.last_activity_at, c.last_inbound_at,
              c.next_seq, c.read_seq, c.unread_count, c.revision
       FROM chats c JOIN contact_channels t ON t.org_id = c.org_id AND t.channel = 'whatsapp' AND t.address = c.address
       WHERE c.id = c.kept_id""",
    """INSERT INTO messages (id, conversation_id, account_id, provider_message_id, direction, seq, type, text, expired, provider_at, created_at)
       SELECT k.id, c.kept_id, c.account_id, k.wamid, k.direction, CASE WHEN k.projected THEN k.seq END, 'unknown', '',
              k.expired, k.provider_at, k.created_at
       FROM inbox_message_keys k JOIN chats c ON c.id = k.conversation_id""",
    # The same person and number under two WABAs (the number moved) is one chat now: its messages in
    # order of time, and only the later chat's unread ones unread.
    """WITH joined AS (SELECT kept_id FROM chats GROUP BY kept_id HAVING count(*) > 1),
            ordered AS (SELECT m.id, row_number() OVER (PARTITION BY m.conversation_id ORDER BY m.created_at, m.seq, m.id) AS seq
                        FROM messages m JOIN joined j ON j.kept_id = m.conversation_id WHERE m.seq IS NOT NULL)
       UPDATE messages m SET seq = o.seq FROM ordered o WHERE o.id = m.id""",
    """WITH joined AS (SELECT kept_id FROM chats GROUP BY kept_id HAVING count(*) > 1),
            last AS (SELECT m.conversation_id, max(m.seq) AS seq FROM messages m JOIN joined j ON j.kept_id = m.conversation_id GROUP BY 1)
       UPDATE conversations c SET next_seq = l.seq, read_seq = greatest(0, l.seq - (c.next_seq - c.read_seq))
       FROM last l WHERE l.conversation_id = c.id AND l.seq IS NOT NULL""",
    # Where chat_content.py has got to, and what it checks itself against.
    """CREATE TABLE chat_content_copy (done BOOLEAN NOT NULL DEFAULT FALSE, last_conversation UUID, last_message UUID,
                                       messages BIGINT NOT NULL, copied BIGINT NOT NULL DEFAULT 0, missing BIGINT NOT NULL DEFAULT 0,
                                       contacts_merged BIGINT NOT NULL, chats_joined BIGINT NOT NULL)""",
    """INSERT INTO chat_content_copy (messages, contacts_merged, chats_joined)
       SELECT (SELECT count(*) FROM inbox_message_keys), (SELECT count(*) FROM contact_merges), (SELECT count(*) FROM chats WHERE id <> kept_id)""",
)


def upgrade() -> None:
    conn = op.get_bind()
    # A database from before the inbox has nothing to move.
    chats = conn.scalar(text("SELECT to_regclass('inbox_conversations') IS NOT NULL AND to_regclass('inbox_message_keys') IS NOT NULL"))
    # Rows of a WABA nobody owns stay apart from every organization's, and from each other's.
    owners, unowned = hooks.waba_owners, "md5('waba:' || w.waba_id)::uuid"
    if owners is None:
        owners, unowned = "SELECT NULL::varchar AS waba_id, NULL::uuid AS org_id", f"'{DEFAULT_ORG}'::uuid"
    old, end = ("", "") if chats else ("/*", "*/")
    op.execute(_OWNERS.format(owners=owners, unowned=unowned,
                              old="UNION SELECT waba_id FROM inbox_conversations" if chats else ""))
    for statement in (*_CONTACTS, *hooks.contacts_merged, *(s.format(old=old, end=end) for s in _ACCOUNTS),
                      *(_CHATS if chats else ())):
        # Plain, so a colon in it is never taken for a parameter.
        conn.exec_driver_sql(statement)
    if chats:
        _check(conn)


def _check(conn) -> None:
    """Undo everything rather than start with a chat, message or contact missing."""
    for what, wrong in {
        "chats left behind": "SELECT count(*) FROM chats c LEFT JOIN conversations n ON n.id = c.kept_id WHERE n.id IS NULL",
        "chats of no account": "SELECT (SELECT count(*) FROM inbox_conversations) - (SELECT count(*) FROM chats)",
        "messages left behind": "SELECT (SELECT count(*) FROM inbox_message_keys) - (SELECT count(*) FROM messages)",
        "wrong unread counts": """SELECT count(*) FROM chats c JOIN conversations n ON n.id = c.id WHERE n.unread_count <> c.unread_count""",
        "chats linked to a merged contact": """SELECT count(*) FROM contact_channels t JOIN contacts c ON c.id = t.contact_id
                                               WHERE c.merged_into IS NOT NULL""",
    }.items():
        if count := conn.scalar(text(wrong)):
            raise RuntimeError(f"Moving chats to the new tables would leave {count} {what}; nothing was changed")
