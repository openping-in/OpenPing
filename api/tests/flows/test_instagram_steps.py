"""Flows on Instagram, offline: which flow an event starts, what blocks a flow from going live, and the
messages its steps send. Run: uv run python -m tests.flows.test_instagram_steps"""

import asyncio
from types import SimpleNamespace

from pydantic import ValidationError

from app.channels.instagram import events as webhook_events
from app.channels.instagram import flow_event
from app.models.flows import FlowWorkflow
from app.schemas.flows import FlowGraph
from app.services.instagram_flows import matching
from app.utils.flow_messages import ContactInfo, condition_met, quick_reply_payload
from app.utils.instagram_messages import build, classify, whatsapp_link
from app.utils.node_catalog import NODE_CATALOG

US = SimpleNamespace(external_id="1784", name="shop")
ASHA = ContactInfo(phone="", name="Asha", variables={"trigger.text": "Price?", "vars.size": "Large", "vars.count": "12", "vars.long": "x" * 100})


def node(node_id, type_, **properties):
    return {"id": node_id, "type": type_, "position": {"x": 0, "y": 0}, "properties": properties}


def graph(*nodes, edges=()):
    return FlowGraph.model_validate({"nodes": nodes, "edges": [
        {"id": f"e{i}", "source": a, "source_port": port, "target": b} for i, (a, port, b) in enumerate(edges)]})


def flow(name, type_, **properties):
    return FlowWorkflow(owner_id="0" * 32, name=name, channel="instagram", graph={"nodes": [node("t", type_, **properties)], "edges": []})


def said(text=None, **message):
    return {"sender": {"id": "9001"}, "recipient": {"id": US.external_id}, "timestamp": 1700000000000,
            "message": {"mid": "m1", **({"text": text} if text else {}), **message}}


def comment(text, media="p1", who="9001", username="asha", **more):
    return {"comment": {"id": "c1", "text": text, "from": {"id": who, "username": username}, "media": {"id": media}, **more}}


def events():
    assert flow_event(US, said("hi", is_echo=True)) is None and flow_event(US, said("hi", is_deleted=True)) is None
    assert flow_event(US, said(is_unsupported=True)) is None
    assert flow_event(US, {"sender": {"id": "9001"}, "reaction": {"mid": "m", "action": "react"}}) is None
    assert flow_event(US, said("hi"))["kind"] == "message" and flow_event(US, said("hi"))["timestamp"] == 1700000000
    assert flow_event(US, said("wow", reply_to={"story": {"id": "s"}}))["kind"] == "story_reply"
    # Quoting one of our messages is a plain message.
    assert flow_event(US, said("wow", reply_to={"mid": "m0"}))["kind"] == "message"
    assert flow_event(US, said(attachments=[{"type": "story_mention", "payload": {"url": "https://x"}}]))["kind"] == "story_mention"
    tap = flow_event(US, {"sender": {"id": "9001"}, "timestamp": 5000, "postback": {"title": "Yes", "payload": "p"}})
    assert (tap["kind"], tap["text"], tap["payload"], tap["id"]) == ("message", "Yes", "p", "postback-9001-5000")
    opened = flow_event(US, {"sender": {"id": "9001"}, "timestamp": 5000, "referral": {"ref": "sale"}})
    assert opened["kind"] == "referral" and opened["referral"]["ref"] == "sale"
    # Our own comments never start a flow, or a public reply would answer itself forever.
    assert flow_event(US, comment("hi", who=US.external_id)) is None and flow_event(US, comment("hi", who="77", username="Shop")) is None
    assert flow_event(US, comment("hi", who="")) is None
    # Meta's docs show a comment both ways: in `changes`, and on the entry itself.
    value = comment("hi")["comment"]
    for entry in ({"changes": [{"field": "comments", "value": value}]}, {"field": "comments", "value": value}):
        assert webhook_events({"object": "instagram", "entry": [{"id": US.external_id, **entry}]}) == [(US.external_id, {"comment": value})]
    # The other name Meta's docs use for a comment's ID, and an ad's copy of a post.
    ad = flow_event(US, {"comment": {"comment_id": "c2", "from": {"id": "9001"}, "media": {"id": "ad-copy", "original_media_id": "p1"}, "parent_id": "c1"}})
    assert (ad["id"], ad["posts"], ad["reply"]) == ("c2", ["ad-copy", "p1"], True)


async def triggers():
    async def starts(flows, event):
        return [f.name for f in await matching(flows, flow_event(US, event))]

    any_post = flow("any", "ig_comment_trigger")
    word = flow("word", "ig_comment_trigger", match="keywords", keywords=["price"])
    chosen = flow("chosen", "ig_comment_trigger", where="chosen", posts=[{"id": "p1"}])
    both = flow("both", "ig_comment_trigger", where="chosen", posts=[{"id": "p1"}], match="keywords", keywords=["price"])
    everything = [any_post, word, chosen, both]
    # One DM per comment, so one flow: the most specific.
    assert await starts(everything, comment("Price?")) == ["both"]
    assert await starts(everything, comment("nice")) == ["chosen"]
    assert await starts(everything, comment("Price?", media="p2")) == ["word"]
    assert await starts(everything, comment("nice", media="p2")) == ["any"]
    assert await starts([any_post, flow("newer", "ig_comment_trigger")], comment("x")) == ["any"]
    assert await starts([chosen], comment("x", media="p2")) == []
    assert await starts([any_post], comment("x", parent_id="c0")) == []
    assert await starts([flow("replies", "ig_comment_trigger", include_replies=True)], comment("x", parent_id="c0")) == ["replies"]

    keyword = flow("keyword", "keyword_trigger", keywords=["price"])
    story = flow("story", "ig_story_reply_trigger")
    default = flow("default", "ig_default_trigger")
    mention = flow("mention", "ig_story_mention_trigger")
    link = flow("link", "ig_ref_trigger", refs=["sale"])
    ads = flow("ads", "ig_ref_trigger", ads=True)
    live = [any_post, keyword, story, default, mention, link, ads]
    assert await starts(live, said("what's the price")) == ["keyword"]
    # The default reply only takes what nothing else does.
    assert await starts(live, said("hello")) == ["default"]
    assert await starts(live, said("price", reply_to={"story": {"id": "s"}})) == ["story"]
    assert await starts([keyword, default], said("price", reply_to={"story": {"id": "s"}})) == ["keyword"]
    assert await starts(live, said(attachments=[{"type": "story_mention"}])) == ["mention"]
    # A mention nobody handles isn't a question for the default reply.
    assert await starts([default], said(attachments=[{"type": "story_mention"}])) == []
    # A tapped starter question or menu item counts as writing its text.
    taps = flow("taps", "keyword_trigger", keywords=["prices"])
    typed = flow("typed", "keyword_trigger", keywords=["prices"], look_in=["text"])
    assert await starts([taps, typed], {"sender": {"id": "9001"}, "timestamp": 1, "postback": {"mid": "x", "title": "Prices", "payload": "Prices"}}) == ["taps"]

    def opened(**referral):
        return {"sender": {"id": "9001"}, "timestamp": 1, "referral": referral}
    assert await starts(live, opened(ref="sale", source="SHORTLINK")) == ["link"]
    assert await starts(live, opened(source="ADS", ad_id="5")) == ["ads"]
    # Only opening the chat isn't a message to answer.
    assert await starts(live, opened(ref="other")) == []
    assert await starts(live, said("hello", referral={"ref": "sale"})) == ["link"]
    assert await starts(live, said("price", referral={"ref": "other"})) == ["keyword"]


def going_live():
    def texts(g, channel="instagram"):
        return {(p["node_id"], p["text"]) for p in g.problems(channel)}

    dm = node("dm", "ig_private_reply", text="Hi {{contact.name}}")
    public = node("pub", "ig_comment_reply", texts=["Sent you a DM"])
    more = node("more", "ig_text", text="Here it is")
    start = node("t", "ig_comment_trigger")
    ready = graph(start, public, dm, more, edges=[("t", "out", "pub"), ("pub", "out", "dm"), ("dm", "answered", "more")])
    assert not ready.problems("instagram")
    # Instagram refuses a second message before they answer, whichever way it is reached.
    for port in ("timeout", "error"):
        early = graph(start, dm, more, edges=[("t", "out", "dm"), ("dm", port, "more")])
        assert [n for n, _ in texts(early)] == ["more"], port
    both = graph(start, dm, more, edges=[("t", "out", "dm"), ("dm", "answered", "more"), ("dm", "timeout", "more")])
    assert [n for n, _ in texts(both)] == ["more"]
    assert {n for n, _ in texts(graph(start, more, edges=[("t", "out", "more")]))} == {"more"}
    twice = graph(start, dm, {**dm, "id": "dm2"}, edges=[("t", "out", "dm"), ("dm", "timeout", "dm2")])
    assert [n for n, _ in texts(twice)] == ["dm2"]
    # Two branches with one DM each are fine: a run takes one.
    split = graph(start, node("if", "condition", rules=[{"right": "price"}]), dm, {**dm, "id": "dm2"},
                  edges=[("t", "out", "if"), ("if", "yes", "dm"), ("if", "no", "dm2")])
    assert not split.problems("instagram")
    # A loop ends the check.
    loop = graph(start, dm, more, edges=[("t", "out", "dm"), ("dm", "answered", "more"), ("more", "out", "more")])
    assert not loop.problems("instagram")
    assert {n for n, _ in texts(graph(node("t", "keyword_trigger", keywords=["a"]), dm, edges=[("t", "out", "dm")]))} == {"dm"}

    whatsapp_step = graph(node("t", "keyword_trigger", keywords=["a"]), node("a", "send_text", text="x"), edges=[("t", "out", "a")])
    assert not whatsapp_step.problems() and texts(whatsapp_step) == {("a", "This step can't be used on Instagram")}
    assert texts(graph(start, dm, edges=[("t", "out", "dm")]), "whatsapp") >= {("t", "This step can't be used on WhatsApp")}

    def problems(type_, **properties):
        return NODE_CATALOG[type_].properties.model_validate(properties).problems()
    assert problems("ig_text", text="न" * 334) and not problems("ig_text", text="न" * 333)  # bytes, not characters
    # Text over buttons is counted in characters.
    assert not problems("ig_buttons", text="न" * 640) and not problems("ig_whatsapp", text="न" * 640, phone="+91 98000 00000", message="hi")
    # A pattern would run in the webhook worker, for every organization.
    assert "Patterns (Regex) can't be used on Instagram; choose another way to match" in {
        t for _, t in texts(graph(node("t", "keyword_trigger", keywords=["price("], match_mode="regex"), more, edges=[("t", "out", "more")]))}
    links = node("b", "ig_buttons", text="x", save_as="pick", buttons=[{"key": "a", "type": "link", "title": "Go", "url": "https://x.test"}])
    assert graph(start, links).saved_answers() == set()  # nothing to tap, so nothing is saved
    assert problems("ig_text", text="{{nope}}") and problems("ig_text")
    assert problems("ig_comment_trigger", where="chosen") and problems("ig_comment_trigger", match="keywords")
    assert problems("ig_ref_trigger") and problems("ig_ref_trigger", refs=["a b"]) and not problems("ig_ref_trigger", refs=["a-b_c=1"])
    assert problems("ig_buttons", text="x", buttons=[{"key": "a", "type": "link", "title": "Go", "url": "http://x.test"}])
    assert problems("ig_quick_replies", text="x", replies=[{"key": "a", "title": "Same"}, {"key": "b", "title": "same"}])
    assert problems("ig_whatsapp", text="x", phone="12", message="hi") and not problems("ig_whatsapp", text="x", phone="+91 98000 00000", message="hi")
    assert problems("ig_cards", cards=[{"title": "Only"}]) and not problems("ig_cards", cards=[{"title": "A", "subtitle": "b"}])
    for too_many in ({"replies": [{"key": str(i), "title": str(i)} for i in range(14)]},):
        try:
            NODE_CATALOG["ig_quick_replies"].properties.model_validate(too_many)
            raise AssertionError("14 quick replies were accepted")
        except ValidationError:
            pass


def messages():
    token = "flow-run:step"
    message, shown = build("ig_private_reply", {"text": "Hi {{contact.name}}, about {{trigger.text}}"}, ASHA, token)
    assert message == {"text": "Hi Asha, about Price?"} == {"text": shown["text"]}
    quick = {"text": "Size?", "replies": [{"key": "s", "title": "Small "}, {"key": "l", "title": "Large"}]}
    message, _ = build("ig_quick_replies", quick, ASHA, token)
    assert message["quick_replies"][1] == {"content_type": "text", "title": "Large", "payload": quick_reply_payload(token, "l")}
    assert classify("ig_quick_replies", quick, {"reply_id": quick_reply_payload(token, "l"), "text": "Large"}, token) == "l"
    # Instagram on a computer doesn't show quick replies: the title typed counts as a tap.
    assert classify("ig_quick_replies", quick, {"reply_id": None, "text": " small"}, token) == "s"
    assert classify("ig_quick_replies", quick, {"reply_id": None, "text": "medium"}, token) == "other"
    assert classify("ig_quick_replies", quick, {"reply_id": quick_reply_payload("other:step", "l"), "text": "Large"}, token) == "other"
    assert classify("ig_question", {"text": "x"}, {"reply_id": None, "text": ""}, token) == "answered"

    buttons = {"text": "Look", "buttons": [{"key": "a", "title": "Yes"}, {"key": "b", "type": "link", "title": "Shop", "url": "https://x.test/?n={{contact.name}}"}]}
    payload = build("ig_buttons", buttons, ContactInfo("", "A B", {}), token)[0]["attachment"]["payload"]
    assert payload["buttons"] == [{"type": "postback", "title": "Yes", "payload": quick_reply_payload(token, "a")},
                                  {"type": "web_url", "title": "Shop", "url": "https://x.test/?n=A%20B"}]
    assert NODE_CATALOG["ig_buttons"].ports(buttons) == ("a", "other", "timeout", "error")
    # Links alone give nothing to wait for.
    assert NODE_CATALOG["ig_buttons"].ports({**buttons, "buttons": buttons["buttons"][1:]}) == ("out", "error")

    media = "11111111-1111-4111-8111-111111111111"
    cards = {"cards": [{"title": "{{vars.long}}", "source": "file", "media_id": media, "url": "https://x.test"},
                       {"title": "Two", "source": "url", "image_url": "https://x.test/a.jpg", "buttons": [{"key": "k", "title": "Pick"}]}]}
    message, shown = build("ig_cards", cards, ASHA, token, assets={media: "asset-1"})
    first, second = message["attachment"]["payload"]["elements"]
    assert len(first["title"]) == 80 and first["image_url"] == {"asset_id": "asset-1"} and first["default_action"]["url"] == "https://x.test"
    assert second["image_url"] == "https://x.test/a.jpg" and second["buttons"][0]["type"] == "postback" and shown["asset_ids"] == ["asset-1"]
    assert classify("ig_cards", cards, {"reply_id": quick_reply_payload(token, "k"), "text": "Pick"}, token) == "k"

    assert build("ig_document", {"source": "url", "url": "https://x.test/a.pdf"}, ASHA, token)[0]["attachment"] == {
        "type": "file", "payload": {"url": "https://x.test/a.pdf"}}
    assert build("ig_post", {"post": {"id": "p1"}}, ASHA, token)[0]["attachment"] == {"type": "MEDIA_SHARE", "payload": {"id": "p1"}}
    assert whatsapp_link("+91 98000-00000", "Hi & hello", "ABCD2345") == "https://wa.me/919800000000?text=Hi%20%26%20hello%20%23ABCD2345"
    button = build("ig_whatsapp", {"text": "Chat", "phone": "919800000000", "message": "PRICE"}, ASHA, token)[0]["attachment"]["payload"]["buttons"][0]
    assert button == {"type": "web_url", "title": "Open WhatsApp", "url": "https://wa.me/919800000000?text=PRICE"}


def conditions():
    def met(match="all", *rules):
        return condition_met({"match": match, "rules": [dict(zip(("left", "op", "right"), r)) for r in rules]}, ASHA)
    assert met("all", ("{{trigger.text}}", "contains", "PRICE")) and not met("all", ("{{trigger.text}}", "not_contains", "price"))
    assert met("all", ("{{vars.size}}", "is", "large")) and met("all", ("{{vars.size}}", "is_not", "small"))
    assert met("all", ("{{vars.gone}}", "empty", "")) and met("all", ("{{contact.name}}", "not_empty", ""))
    # As numbers, not as text: "12" sorts before "9".
    assert met("all", ("{{vars.count}}", "greater", "9")) and not met("all", ("{{vars.count}}", "less", "9"))
    assert not met("all", ("{{vars.size}}", "greater", "9"))
    yes, no = ("{{vars.size}}", "is", "large"), ("{{vars.size}}", "is", "small")
    assert not met("all", yes, no) and met("any", yes, no)


if __name__ == "__main__":
    events()
    asyncio.run(triggers())
    going_live()
    messages()
    conditions()
    print("ok")
