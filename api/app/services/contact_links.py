"""One person on Instagram and WhatsApp. A flow's Open WhatsApp button writes a message with a code in it
(models.ContactLink); whoever sends that message from WhatsApp is the person the button was sent to."""

import logging
import re
import secrets
from datetime import timedelta

from sqlalchemy import text as sql
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.models.channels import ContactChannel
from app.models.contacts import Contact, ContactLink
from app.models.templates import utcnow
from app.plugins import hooks
from app.repositories.contacts import ContactRepository

logger = logging.getLogger(__name__)
VALID_FOR = timedelta(days=7)
# Without the letters and digits that look alike.
_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_CODE = re.compile(rf"\s*#([{_ALPHABET}]{{8}})(?![A-Za-z0-9])")


def make(session: AsyncSession, theirs: ContactChannel) -> str:
    """The caller commits."""
    code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
    session.add(ContactLink(code=code, org_id=theirs.org_id, contact_channel_id=theirs.id, expires_at=utcnow() + VALID_FOR))
    return code


async def claim(session: AsyncSession, org_id: str, phone: str, text: str) -> str:
    """Join the sender's contact with the one the code was made for; the message without its code. Commits."""
    found = _CODE.search(text)
    link = found and (await session.exec(select(ContactLink).where(
        ContactLink.code == found[1], ContactLink.org_id == org_id).with_for_update())).first()
    if not link:
        return text
    try:
        async with session.begin_nested():
            if link.used_at is None and link.expires_at > utcnow():
                kept = await ContactRepository(session).find_by_phone_digits(org_id, phone)
                theirs = await session.get(ContactChannel, link.contact_channel_id, with_for_update=True)
                if kept and theirs and await _join(session, theirs, kept):
                    link.used_at = utcnow()
                    session.add(link)
    except Exception:
        # Their message still starts its flow.
        logger.exception("Could not join a contact's Instagram and WhatsApp")
    await session.commit()
    return (text[:found.start()] + text[found.end():]).strip()


async def _join(session: AsyncSession, theirs: ContactChannel, kept: Contact) -> bool:
    other = await session.get(Contact, theirs.contact_id, with_for_update=True) if theirs.contact_id else None
    if other is None or other.id == kept.id:
        theirs.contact_id = kept.id
        session.add(theirs)
        return True
    # A contact with a number of its own is someone the team knows by it, and one Instagram account is
    # not two people's: a forwarded link must not join strangers.
    if other.phone_digits or kept.instagram_username and kept.instagram_username != other.instagram_username:
        return False
    kept.instagram_username, kept.facebook_user_id = other.instagram_username, kept.facebook_user_id or other.facebook_user_id
    other.merged_into = kept.id
    session.add_all([kept, other])
    await session.flush()
    await session.execute(sql("UPDATE contact_channels SET contact_id = :kept WHERE contact_id = :other"), {"kept": kept.id, "other": other.id})
    if hooks.contacts_merged:
        await session.execute(sql("CREATE TEMP TABLE contact_merges (merged_id UUID, kept_id UUID) ON COMMIT DROP"))
        await session.execute(sql("INSERT INTO contact_merges VALUES (:other, :kept)"), {"kept": kept.id, "other": other.id})
        connection = await session.connection()
        for statement in hooks.contacts_merged:
            await connection.exec_driver_sql(statement)
    return True
