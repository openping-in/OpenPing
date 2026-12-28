"""Turns an Instagram step's settings into the message for one person, and what the thread shows for it.
Pure, like flow_messages. `assets` names the inbox copy of each flow file the step sends."""

from urllib.parse import quote

from app.utils.flow_messages import ContactInfo, quick_reply_payload, render
from app.utils.node_catalog import MEDIA_NODES, NODE_CATALOG


def build(node_type: str, props: dict, contact: ContactInfo, token: str, *, assets: dict[str, str] | None = None,
          code: str | None = None) -> tuple[dict, dict]:
    """(message, content). A file is {"asset_id"}, which inbox_sender.with_links turns into a link."""
    props = NODE_CATALOG[node_type].properties.model_validate(props).model_dump()
    assets = assets or {}
    if node_type in ("ig_text", "ig_question", "ig_private_reply"):
        text = render(props["text"], contact)
        return {"text": text}, {"type": "text", "text": text}
    if node_type == "ig_quick_replies":
        text, titles = render(props["text"], contact), [r["title"].strip() for r in props["replies"]]
        replies = [{"content_type": "text", "title": title, "payload": quick_reply_payload(token, r["key"])}
                   for r, title in zip(props["replies"], titles)]
        return {"text": text, "quick_replies": replies}, {"type": "text", "text": text, "parts": {"buttons": titles}}
    if node_type in MEDIA_NODES:
        kind = MEDIA_NODES[node_type]
        url = render(props["url"], contact, url=True)
        payload = {"asset_id": assets[props["media_id"]]} if props["source"] == "file" else {"url": url}
        shown = {"type": kind, "text": kind.capitalize(), **({"asset_id": payload["asset_id"]} if "asset_id" in payload else {"link": url})}
        return {"attachment": {"type": "file" if kind == "document" else kind, "payload": payload}}, shown
    if node_type == "ig_post":
        post = props["post"]
        return {"attachment": {"type": "MEDIA_SHARE", "payload": {"id": post["id"]}}}, \
            {"type": "post", "text": post["caption"] or "Shared a post", "link": post["url"]}
    if node_type in ("ig_buttons", "ig_whatsapp"):
        text = render(props["text"], contact)
        buttons = [_button(b, contact, token) for b in props["buttons"]] if node_type == "ig_buttons" else [
            {"type": "web_url", "title": props["button"].strip(), "url": whatsapp_link(props["phone"], render(props["message"], contact), code)}]
        return _template({"template_type": "button", "text": text, "buttons": buttons}), \
            {"type": "buttons", "text": text, "parts": {"buttons": [b["title"] for b in buttons]}}
    if node_type == "ig_cards":
        cards = [_card(c, contact, token, assets) for c in props["cards"]]
        shown = [{"title": sent["title"], "subtitle": sent.get("subtitle"), "url": (sent.get("default_action") or {}).get("url"),
                  "asset_id": assets.get(c["media_id"]) if c["source"] == "file" else None,
                  "buttons": [{"title": b["title"], "url": b.get("url")} for b in sent.get("buttons", [])]}
                 for c, sent in zip(props["cards"], cards)]
        pictures = [c["asset_id"] for c in shown if c["asset_id"]]
        return _template({"template_type": "generic", "elements": cards}), \
            {"type": "carousel", "text": " · ".join(c["title"] for c in shown), "cards": shown, **({"asset_ids": pictures} if pictures else {})}
    raise ValueError(f"{node_type!r} is not an Instagram message step")


def whatsapp_link(phone: str, message: str, code: str | None) -> str:
    digits = "".join(c for c in phone if c.isdigit())
    return f"https://wa.me/{digits}?text={quote(f'{message} #{code}' if code else message, safe='')}"


def _template(payload: dict) -> dict:
    return {"attachment": {"type": "template", "payload": payload}}


def _button(button: dict, contact: ContactInfo, token: str) -> dict:
    if button["type"] == "link":
        return {"type": "web_url", "title": button["title"].strip(), "url": render(button["url"], contact, url=True)}
    return {"type": "postback", "title": button["title"].strip(), "payload": quick_reply_payload(token, button["key"])}


def _card(card: dict, contact: ContactInfo, token: str, assets: dict[str, str]) -> dict:
    subtitle, url = render(card["subtitle"], contact), render(card["url"], contact, url=True)
    picture = {"asset_id": assets[card["media_id"]]} if card["source"] == "file" else \
        render(card["image_url"], contact, url=True) if card["source"] == "url" else None
    # A variable may have made either longer than Instagram takes.
    return {"title": render(card["title"], contact)[:80], **({"subtitle": subtitle[:80]} if subtitle else {}),
            **({"image_url": picture} if picture else {}), **({"default_action": {"type": "web_url", "url": url}} if url else {}),
            **({"buttons": [_button(b, contact, token) for b in card["buttons"]]} if card["buttons"] else {})}


def classify(node_type: str, props: dict, reply: dict, token: str) -> str:
    """The port for someone's answer: the button they tapped, or typed, as computers don't show quick replies."""
    spec = NODE_CATALOG[node_type].properties.model_validate(props)
    if node_type in ("ig_question", "ig_private_reply"):
        return "answered"
    if tapped := reply.get("reply_id"):
        return next((port for port in spec.reply_ports() if tapped == quick_reply_payload(token, port)), "other")
    options = [(r["key"], r["title"]) for r in props.get("replies") or []] or [
        (b["key"], b["title"]) for holder in (props, *(props.get("cards") or [])) for b in holder.get("buttons") or [] if b["type"] == "reply"]
    typed = str(reply.get("text") or "").strip().casefold()
    return next((key for key, title in options if typed and title.strip().casefold() == typed), "other")
