# Channels: contacts, conversations and messages

Every channel (WhatsApp, Instagram, later ones) uses the same tables and the same inbox.

| Table | Holds |
| --- | --- |
| `channel_accounts` | Our side: each number or profile we send from. Kept when disconnected, so its chats stay readable |
| `whatsapp_accounts`, `whatsapp_connections`, `instagram_connections` | What only one channel has: its WABA, tokens and secrets. Credentials are deleted on disconnect |
| `contacts` | People. They belong to the business (`org_id`), and `phone` is optional |
| `contact_channels` | The customer's side: where a contact can be reached on a channel. Made when a chat starts |
| `conversations` | One per account and customer address |
| `messages` | Text, status, reaction and order of every message, whatever its channel |

Broadcast reports stay in ClickHouse (`message_events`). Templates and opt-outs still belong to a WABA. A STOP
applies to the WABA it was sent to; opting a contact out by hand applies to all of them.

What a channel allows (templates, files, text length, reply window) is in `app/channels/__init__.py`. Code asks
that, never "is this WhatsApp?".

## Upgrading to 3.0

The API upgrades the database when it starts, tracked by Alembic (`app/migrations/`). `python -m app.migrate`
does the same as a separate step, which is better for a large database.

1. **Stop the API and the flow worker.** Old code must not write during the upgrade. Meta retries webhooks
   meanwhile, so no message is lost.
2. **Back up PostgreSQL and ClickHouse.**
3. Run `python -m app.migrate`, or start the new version. It joins contacts that share a phone number, moves
   chats into the new tables, and copies their text from ClickHouse. An interrupted copy continues when it is
   run again. The inbox opens only once its checks pass.

Joined contacts are kept with `merged_into` set, so reports and links that hold an old ID still work. The old
tables aren't changed or dropped. After the new version has taken messages, don't go back to the old one: it
can't see them, and its startup deletes contacts it takes for duplicates.

API changes: `GET /inbox/conversations` lists every account (filter with `channel` or `account_id`), `phone`
can be null on contacts and conversations, and contacts have `org_id` in place of `waba_id`.

## Instagram

Off by default. Set `INSTAGRAM_ENABLED=true`.

1. Use an Instagram Business or Creator account. In the Instagram app, allow access to messages for connected
   tools (Settings → Messages and story replies → Message controls).
2. In your Meta app, add Instagram and open **API setup with Instagram login**. Add the account and generate
   its token, with `instagram_business_basic`, `instagram_business_manage_messages` and, for flows,
   `instagram_business_manage_comments`. Meta asks for that last one to report comments, and also replies your
   team types in the Instagram app, which stop a chat's flows.
3. In OpenPing, open **Settings → Instagram** and paste the token and the Instagram app secret.
4. Paste the webhook URL and verify token shown there into the same Meta page, and subscribe to `messages`,
   `messaging_postbacks`, `messaging_seen`, `message_reactions`, `messaging_referral` (links and ads),
   `comments` and `message_echoes` (replies typed in the Instagram app). The URL must be public HTTPS (`PUBLIC_API_URL`).

An account connected before flows could answer comments needs a new token with the comments permission: paste it in
the same place. Until then its flows still answer messages.

| | |
| --- | --- |
| Receives | Text, photos, video, voice, files, reactions, story replies and mentions, unsent messages |
| Sends | Within 24 hours of the customer's last message: text (up to 1,000 bytes) with up to 13 quick replies, up to 10 pictures in one message, video, audio, PDF, text with up to 3 buttons, up to 10 cards side by side, one of the account's own posts, a heart, reactions |
| Status | Sent and read. Meta reports no "delivered" |
| Token | Lasts 60 days and is renewed daily once 30 or fewer are left. An account Meta no longer accepts shows "Reconnect" |

Files also need `INBOX_MEDIA_ENABLED=true` and an https `PUBLIC_API_URL`: Instagram takes a file only as a link. When
one is sent, OpenPing gives Meta a signed link to that file alone (`/public/inbox-media/…`), which expires after an
hour, or 30 days for a card's picture. Limits are Meta's: JPEG, PNG or GIF up to 8 MB; MP4, MOV, WebM, OGG or AVI video,
AAC, M4A or WAV audio, and PDF up to 25 MB. Files can't have a caption, so the inbox sends the text as the next message.
Meta shows quick replies and cards in the phone app, not on desktop.

Instagram has no location or contact messages, and nothing like broadcasts to people who haven't written.

## Flows on Instagram

A flow runs on one channel. A new one asks which, once an Instagram account is connected, and runs on every
Instagram account or a chosen one. Only what Meta's API offers is there.

| Starts when | |
| --- | --- |
| Comment | On any post or chosen ones, with any words or a keyword. Meta sends comments only to an app in Live mode with Advanced Access to the comments permission, and only for a public account |
| Keyword, story reply, story mention | A message to the account |
| Link or ad | Someone opens the chat from `ig.me/m/<name>?ref=<word>`, its QR code or an ad |
| Default reply | A message nothing else took |

- **Comments.** Meta allows one DM per comment, within 7 days, and nothing more until the person replies. A comment
  starts one flow: chosen posts win over any post, then keywords over any words, then the older flow.
- **Messages.** A link or ad's flow comes first, then a flow waiting for this person's answer, a story reply, a
  keyword, and the default reply. Everything after a comment's first DM needs the 24-hour window.
- **Your team.** A reply from the inbox or the Instagram app stops the chat's flows and keeps message flows out for 30
  minutes; the *Hand to your team* step does so for up to 7 days. The inbox shows it, with a button to let them back
  in. Comments still start flows.
- **Open WhatsApp.** A button that opens your WhatsApp with a message ready; a WhatsApp flow with that keyword goes
  on. It can carry a code (single use, 7 days) that joins the person's Instagram and WhatsApp into one contact. A
  forwarded link can't join someone who already has another number or Instagram account.
- **Questions and menu.** *Settings → Instagram* sets the questions a new chat offers (4) and its menu (5). A tap
  arrives as a message, so a keyword flow answers it.
