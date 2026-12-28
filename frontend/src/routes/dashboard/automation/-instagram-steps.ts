// Instagram's flow steps, and the if/else step WhatsApp flows have too: their settings, paths, cards and
// ready-made flows. Mirrors node_catalog.py in the API. No runtime imports, so -flow.ts can use it.
import type { Catalog, FlowEdge, FlowNode, Graph, MatchMode, Pause } from "./-flow"

export type Channel = "whatsapp" | "instagram"
/** From GET /flows/meta/accounts. */
export type Account = { id: string; channel: Channel; name: string | null; external_id: string }
export type InstagramPost = { id: string; caption: string; url: string }
type Next = { pause?: Pause | null }
export type MatchProps = Next & {
  match: "any" | "keywords"; keywords: string[]; match_mode: MatchMode
  whole_words: boolean; ignore_case_accents: boolean; ignore_spaces_emoji: boolean
}
export type CommentTriggerProps = MatchProps & { where: "all" | "chosen"; posts: InstagramPost[]; include_replies: boolean }
export type RefTriggerProps = Next & { refs: string[]; ads: boolean }
export type DefaultTriggerProps = Next & { every: "day" | "message" }
export type ReplyTimeout = "30m" | "1h" | "4h" | "23h" | "3d" | "7d"
export type IgWaiting = Next & { wait_for_reply: boolean; reply_timeout: ReplyTimeout; save_as: string }
export type IgTextProps = Next & { text: string }
export type PrivateReplyProps = IgWaiting & { text: string }
export type CommentReplyProps = Next & { texts: string[] }
export type QuickReplyItem = { key: string; title: string }
export type QuickRepliesProps = IgWaiting & { text: string; replies: QuickReplyItem[] }
export type IgButton = { key: string; type: "reply" | "link"; title: string; url: string }
export type IgButtonsProps = IgWaiting & { text: string; buttons: IgButton[] }
export type IgCard = {
  title: string; subtitle: string; source: "none" | "file" | "url"; media_id: string | null; image_url: string; url: string; buttons: IgButton[]
}
export type IgCardsProps = IgWaiting & { cards: IgCard[] }
export type IgFileProps = Next & { source: "file" | "url"; media_id: string | null; url: string }
export type IgPostProps = Next & { post: InstagramPost | null }
export type WhatsAppProps = Next & { text: string; button: string; phone: string; message: string; link_contact: boolean }
export type ConditionOp = "is" | "is_not" | "contains" | "not_contains" | "empty" | "not_empty" | "greater" | "less"
export type ConditionRule = { left: string; op: ConditionOp; right: string }
export type ConditionProps = { match: "all" | "any"; rules: ConditionRule[] }
export type HandoffProps = { pause: "1h" | "4h" | "1d" | "7d" }

/** Steps whose settings and card are drawn here. */
export const isOwnStep = (type: string) => type.startsWith("ig_") || type === "condition"

export const OPS: [ConditionOp, string][] = [
  ["contains", "contains"], ["not_contains", "doesn’t contain"], ["is", "is"], ["is_not", "is not"],
  ["empty", "is empty"], ["not_empty", "has a value"], ["greater", "is more than"], ["less", "is less than"],
]
export const PAUSES: [HandoffProps["pause"], string][] = [["1h", "1 hour"], ["4h", "4 hours"], ["1d", "1 day"], ["7d", "7 days"]]
export const TIMEOUT_NAMES: Record<ReplyTimeout, string> = { "30m": "30 min", "1h": "1 hour", "4h": "4 hours", "23h": "23 hours", "3d": "3 days", "7d": "7 days" }

/** Instagram counts a message in bytes: an emoji is four, a Hindi letter three. */
export const IG_TEXT_BYTES = 1000
export const bytes = (text: string) => new TextEncoder().encode(text).length

/** The answers someone can tap, each with its own path. */
function answers(n: FlowNode): { key: string; title: string }[] {
  if (n.type === "ig_quick_replies") return (n.properties as QuickRepliesProps).replies
  const buttons = n.type === "ig_buttons" ? (n.properties as IgButtonsProps).buttons
    : n.type === "ig_cards" ? (n.properties as IgCardsProps).cards.flatMap((c) => c.buttons) : []
  return buttons.filter((b) => b.type === "reply")
}

/** Paths of a step that can wait for a reply (CatalogNode.ports). */
export function waitingPorts(n: FlowNode): string[] {
  const waits = (n.properties as IgWaiting).wait_for_reply
  if (n.type === "ig_question" || (n.type === "ig_private_reply" && waits)) return ["answered", "timeout", "error"]
  const keys = answers(n).map((a) => a.key)
  return waits && keys.length ? [...keys, "other", "timeout", "error"] : ["out", "error"]
}

/** What a path is called when it isn't one of the usual ones. */
export function ownPortLabel(n: FlowNode, port: string): string | null {
  if (n.type === "ig_follow_check") return { yes: "Follows you", no: "Doesn’t", error: "Couldn’t check" }[port] ?? null
  if (n.type === "condition") return { yes: "Yes", no: "No" }[port] ?? null
  if (n.type === "ig_private_reply" && port === "answered") return "They replied"
  const at = answers(n).findIndex((a) => a.key === port)
  return at < 0 ? null : answers(n)[at].title.trim() || `Reply ${at + 1}`
}

const CAMERA = "M7.5 3.5h9a4 4 0 0 1 4 4v9a4 4 0 0 1-4 4h-9a4 4 0 0 1-4-4v-9a4 4 0 0 1 4-4zM12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8zM17 7h.01"
const COMMENT = "M5 4.5h14A1.5 1.5 0 0 1 20.5 6v9a1.5 1.5 0 0 1-1.5 1.5h-7l-4.5 4v-4H5A1.5 1.5 0 0 1 3.5 15V6A1.5 1.5 0 0 1 5 4.5z"
export const OWN_ICONS: Record<string, string> = {
  ig_comment_trigger: `${COMMENT}M8 9h8M8 12h5`,
  ig_story_reply_trigger: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM13 9l3 3-3 3M16 12H8.5",
  ig_story_mention_trigger: "M12 8a4 4 0 1 1 0 8 4 4 0 0 1 0-8zM16 8v5.5a2.3 2.3 0 0 0 4.5 0V12a8.5 8.5 0 1 0-3.5 6.9",
  ig_ref_trigger: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
  ig_default_trigger: "M4.5 5.5h15v10h-9l-4 3.5v-3.5h-2zM8 10.5h.01M12 10.5h.01M16 10.5h.01",
  ig_private_reply: "M4 12 20 4.5 15.5 20l-4-6zM11.5 14 20 4.5",
  ig_comment_reply: `${COMMENT}M12 8v5M9.5 10.5h5`,
  ig_text: "M5 6.5h14M5 11h14M5 15.5h9",
  ig_image: "M6 4h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2zM4 16l4.5-4.5 4 4 2.5-2.5L20 18M15.5 8.5h.01",
  ig_video: "M5 6h10a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2zM17 10.5l4-2.5v8l-4-2.5",
  ig_audio: "M12 4a3 3 0 0 1 3 3v5a3 3 0 0 1-6 0V7a3 3 0 0 1 3-3zM6 11.5a6 6 0 0 0 12 0M12 17.5V20",
  ig_document: "M7 3.5h7l4.5 4.5v12a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1v-15.5a1 1 0 0 1 1-1zM14 3.5V8h4.5",
  ig_post: CAMERA,
  ig_question: "M12 3.5a8.5 8.5 0 1 1-4.3 15.8L3.5 20.5l1.2-4.2A8.5 8.5 0 0 1 12 3.5zM9.8 9.6a2.3 2.3 0 1 1 3.2 2.1c-.6.3-1 .8-1 1.4v.4M12 16.3h.01",
  ig_quick_replies: "M4 5.5h16v6H4zM4 15h4.5v4H4zM11 15h4.5v4H11z",
  ig_buttons: "M5 4.5h14v5H5zM5 14.5h14v5H5zM9 17h6",
  ig_cards: "M7 5h10a1.5 1.5 0 0 1 1.5 1.5v11A1.5 1.5 0 0 1 17 19H7a1.5 1.5 0 0 1-1.5-1.5v-11A1.5 1.5 0 0 1 7 5zM2.5 7.5v9M21.5 7.5v9",
  ig_whatsapp: "M12 3.5a8.5 8.5 0 0 1 7.4 12.7l1.1 4.3-4.4-1.1A8.5 8.5 0 1 1 12 3.5zM9 9.5c0 3 2.5 5.5 5.5 5.5l1-1.7-2-1-1 .8a5 5 0 0 1-1.6-1.6l.8-1-1-2z",
  condition: "M12 3.5v5M12 8.5 6 14v6.5M12 8.5l6 5.5v6.5",
  ig_follow_check: "M10 4.5a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM3.5 19.5c.6-3.5 3.2-5.5 6.5-5.5 1.3 0 2.5.3 3.5.9M14.5 18l2 2 4-4.5",
  ig_handoff: "M12 4a3.5 3.5 0 1 1 0 7 3.5 3.5 0 0 1 0-7zM5 20c.6-3.8 3.5-6 7-6s6.4 2.2 7 6",
}

export const OWN_HINTS: Record<string, string> = {
  ig_comment_trigger: "Someone comments on your post, reel or ad",
  ig_story_reply_trigger: "Someone replies to your story",
  ig_story_mention_trigger: "Someone tags you in their story",
  ig_ref_trigger: "Someone opens the chat from your link, QR code or ad",
  ig_default_trigger: "A message no other flow takes",
  ig_private_reply: "One direct message to whoever commented",
  ig_comment_reply: "Your answer under the comment, for everyone to see",
  ig_text: "Up to 1,000 bytes, about 1,000 English letters",
  ig_image: "A JPEG or PNG picture",
  ig_video: "An MP4 video",
  ig_audio: "An AAC or M4A audio file",
  ig_document: "A PDF file",
  ig_post: "One of your own posts or reels",
  ig_question: "Ask anything and wait for their reply",
  ig_quick_replies: "Up to 13 answers to tap, gone once one is used",
  ig_buttons: "Up to 3 buttons that stay in the chat: links or answers",
  ig_cards: "Up to 10 cards, side by side, with pictures and buttons",
  ig_whatsapp: "A button that opens your WhatsApp with a message ready to send",
  condition: "Splits the flow by what they wrote or answered",
  ig_follow_check: "Splits the flow by whether they follow you",
  ig_handoff: "Ends the flow, and keeps flows out while your team answers",
}

const clip = (text: string, max = 150) => (text.length > max ? `${text.slice(0, max)}…` : text)
const plural = (n: number, one: string) => `${n} ${n === 1 ? one : `${one}s`}`
const pauses = (p?: Pause | null) => (p ? `pauses ${p.amount} ${p.amount === 1 ? p.unit.slice(0, -1) : p.unit}` : "")
const varName = (text: string) => text.replace(/\{\{\s*([^}|]+?)\s*(?:\|[^}]*)?\}\}/g, (_, v: string) =>
  ({ "trigger.text": "Their message", "contact.name": "Their name", "contact.first_name": "Their first name", "contact.phone": "Their phone" })[v] ?? v.replace(/^vars\./, ""))

/** "Starts when", in a few words, with its keywords. */
export function startsWhen(graph: Graph): { text: string; keywords: string[] } {
  const known = graph.nodes.find((n) => n.type in TRIGGER_WORDS || n.type === "keyword_trigger")
  if (!known) return { text: "", keywords: [] }
  const p = known.properties as CommentTriggerProps & RefTriggerProps & DefaultTriggerProps
  const keywords = known.type === "keyword_trigger" || p.match === "keywords" ? p.keywords : known.type === "ig_ref_trigger" ? p.refs : []
  return { text: TRIGGER_WORDS[known.type]?.(p) ?? "", keywords }
}
const TRIGGER_WORDS: Record<string, (p: CommentTriggerProps & RefTriggerProps & DefaultTriggerProps) => string> = {
  ig_comment_trigger: (p) => (p.where === "all" ? "Comments on any post" : p.posts.length ? `Comments on ${plural(p.posts.length, "post")}` : "Comments on chosen posts"),
  ig_story_reply_trigger: () => "Replies to your story",
  ig_story_mention_trigger: () => "Mentions you in a story",
  ig_ref_trigger: (p) => (p.ads && p.refs.length ? "Opens your link or ad" : p.ads ? "Messages you from an ad" : "Opens your link"),
  ig_default_trigger: () => "Any other message",
}

export type Summary = { kicker: string; title: string; bubble: string; meta: string; chips: string[] }

/** What a step's card on the canvas says. */
export function ownSummary(n: FlowNode, catalog: Catalog, fileName: (id: string) => string | undefined): Summary {
  const label = catalog[n.type]?.label ?? n.type
  const out: Summary = { kicker: `Instagram · ${label}`, title: label, bubble: "", meta: "", chips: [] }
  const meta: string[] = []
  if (n.type in TRIGGER_WORDS) {
    const { text, keywords } = startsWhen({ nodes: [n], edges: [] })
    const p = n.properties as CommentTriggerProps & DefaultTriggerProps
    if (n.type === "ig_comment_trigger" || n.type === "ig_story_reply_trigger") meta.push(p.match === "any" ? "Any words" : "With a keyword")
    if (p.include_replies) meta.push("replies under comments too")
    if (p.every) meta.push(p.every === "day" ? "Once a day per person" : "Every time")
    if (p.pause) meta.push(`then ${pauses(p.pause)}`)
    return { ...out, kicker: `Trigger · ${label}`, title: text, meta: meta.join(" · "), chips: keywords.length > 6 ? [...keywords.slice(0, 6), `+${keywords.length - 6}`] : keywords }
  }
  if (n.type === "condition") {
    const p = n.properties as ConditionProps
    const rules = p.rules.map((r) => `${varName(r.left) || "…"} ${OPS.find(([op]) => op === r.op)?.[1]}${r.op.endsWith("empty") ? "" : ` “${varName(r.right) || "…"}”`}`)
    return { ...out, kicker: "Logic", title: "If / else", bubble: rules.slice(0, 3).join(p.match === "all" ? "\nand " : "\nor "), meta: rules.length > 3 ? `and ${rules.length - 3} more` : "" }
  }
  if (n.type === "ig_follow_check") return { ...out, kicker: "Logic", title: "Do they follow you?" }
  if (n.type === "ig_handoff") {
    return { ...out, kicker: "Logic", title: "Hand to your team", meta: `Flows stay out of the chat for ${PAUSES.find(([id]) => id === (n.properties as HandoffProps).pause)?.[1]}` }
  }
  const p = n.properties as Partial<QuickRepliesProps & IgButtonsProps & IgCardsProps & IgFileProps & IgPostProps & WhatsAppProps & CommentReplyProps>
  out.bubble = clip(p.text ?? "")
  if (n.type === "ig_comment_reply") {
    const texts = p.texts!.filter((t) => t.trim())
    out.bubble = clip(texts[0] ?? "")
    if (texts.length > 1) meta.push(`One of ${texts.length} answers`)
  } else if (p.replies) meta.push(p.replies.map((r) => r.title || "…").join(" · "))
  else if (p.buttons) meta.push(p.buttons.map((b) => `${b.title || "…"}${b.type === "link" ? " ↗" : ""}`).join(" · "))
  else if (p.cards) {
    out.title = plural(p.cards.length, "card")
    out.bubble = clip(p.cards.map((c) => c.title || "…").join(" · "))
  } else if (n.type === "ig_whatsapp") {
    out.title = p.button || label
    meta.push(p.message ? `They send “${clip(p.message, 40)}”` : "")
  } else if (n.type === "ig_post") out.title = p.post ? clip(p.post.caption, 40) || "One of your posts" : "Choose a post"
  else if (p.source) out.title = p.source === "url" ? (p.url ? "From a link" : "Add a link") : p.media_id ? fileName(p.media_id) ?? "Uploaded file" : "Choose a file"
  const w = n.properties as Partial<IgWaiting>
  if (waitingPortsOf(n) && w.wait_for_reply) meta.push(`Waits ${TIMEOUT_NAMES[w.reply_timeout!]} for a reply`)
  if (waitingPortsOf(n) && w.wait_for_reply && w.save_as) meta.push(`Saves it as {{vars.${w.save_as}}}`)
  if (w.pause) meta.push(`Then ${pauses(w.pause)}`)
  return { ...out, meta: meta.filter(Boolean).join(" · ") }
}
const waitingPortsOf = (n: FlowNode) => "wait_for_reply" in n.properties && waitingPorts(n).includes("timeout")

/** The trigger's new type, keeping what both kinds have (keywords, the pause). */
export function switchedTrigger(n: FlowNode, type: string, catalog: Catalog): FlowNode {
  const defaults = structuredClone(catalog[type].defaults)
  const kept = Object.fromEntries(Object.entries(n.properties).filter(([key]) => key in defaults))
  // A keyword trigger has no such choice: its words are the choice.
  if ("match" in defaults && !("match" in n.properties) && (n.properties.keywords as string[] | undefined)?.length) kept.match = "keywords"
  return { ...n, type, properties: { ...defaults, ...kept } }
}

// ---- Ready-made flows ----

type StepSpec = [id: string, type: string, x: number, y: number, properties: Record<string, unknown>]
type Recipe = { id: string; title: string; text: string; icon: string; name: string; steps: StepSpec[]; links: [string, string, string][] }

const DROP = 270
export const RECIPES: Recipe[] = [
  {
    id: "comment", title: "Comment to DM", name: "Comment to DM", icon: "ig_comment_trigger",
    text: "Someone comments a word like “price”. Answer under the comment and send them a DM.",
    steps: [
      ["trigger", "ig_comment_trigger", 0, 0, { match: "keywords", keywords: ["price", "link"] }],
      ["public", "ig_comment_reply", 0, DROP, { texts: ["Just sent you a DM 📩", "Check your DMs 🙌"] }],
      ["dm", "ig_private_reply", 0, DROP * 2, { text: "Hi! Thanks for your comment. Want the details? Reply YES and I’ll send them." }],
      ["details", "ig_text", 0, DROP * 3, { text: "" }],
    ],
    links: [["trigger", "out", "public"], ["public", "out", "dm"], ["dm", "answered", "details"]],
  },
  {
    id: "whatsapp", title: "Comment to WhatsApp", name: "Comment to WhatsApp", icon: "ig_whatsapp",
    text: "Take a commenter from Instagram to a WhatsApp chat, with their first message already written.",
    steps: [
      ["trigger", "ig_comment_trigger", 0, 0, { match: "keywords", keywords: ["order", "buy"] }],
      ["public", "ig_comment_reply", 0, DROP, { texts: ["Sent you a DM 📩"] }],
      ["dm", "ig_private_reply", 0, DROP * 2, { text: "Hi! We take orders on WhatsApp. Reply YES and I’ll send you the button." }],
      ["open", "ig_whatsapp", 0, DROP * 3, { text: "Tap below and send the message to start your order.", message: "ORDER" }],
    ],
    links: [["trigger", "out", "public"], ["public", "out", "dm"], ["dm", "answered", "open"]],
  },
  {
    id: "keyword", title: "DM keyword", name: "DM keyword", icon: "ig_quick_replies",
    text: "Someone messages a word like “size”. Ask what they need and answer by their choice.",
    steps: [
      ["trigger", "keyword_trigger", 0, 0, {}],
      ["ask", "ig_quick_replies", 0, DROP, { text: "Hi {{contact.first_name|there}}! What can I help with?", replies: [{ key: "r1", title: "Prices" }, { key: "r2", title: "Talk to someone" }] }],
      ["prices", "ig_text", -320, DROP * 2 + 40, { text: "" }],
      ["team", "ig_handoff", 40, DROP * 2 + 40, {}],
    ],
    links: [["trigger", "out", "ask"], ["ask", "r1", "prices"], ["ask", "r2", "team"]],
  },
  {
    id: "story", title: "Story reply", name: "Story reply", icon: "ig_story_reply_trigger",
    text: "Someone replies to your story. Answer straight away, while they’re looking.",
    steps: [["trigger", "ig_story_reply_trigger", 0, 0, {}], ["answer", "ig_text", 0, DROP, { text: "Thanks for replying to our story, {{contact.first_name|there}}! 💛" }]],
    links: [["trigger", "out", "answer"]],
  },
  {
    id: "follow", title: "Followers only", name: "Followers only", icon: "ig_follow_check",
    text: "Give a code or link to people who follow you, and ask the others to follow first.",
    steps: [
      ["trigger", "keyword_trigger", 0, 0, {}],
      ["check", "ig_follow_check", 0, DROP, {}],
      ["gift", "ig_text", -180, DROP * 2, { text: "" }],
      ["follow", "ig_text", 180, DROP * 2, { text: "Follow us, then send the word again and I’ll share the code 🎁" }],
    ],
    links: [["trigger", "out", "check"], ["check", "yes", "gift"], ["check", "no", "follow"]],
  },
  {
    id: "default", title: "Default reply", name: "Default reply", icon: "ig_default_trigger",
    text: "Answers messages no other flow takes, once a day per person, so nobody waits in silence.",
    steps: [["trigger", "ig_default_trigger", 0, 0, {}], ["answer", "ig_text", 0, DROP, { text: "Hi {{contact.first_name|there}}! We’ve got your message and will reply soon." }]],
    links: [["trigger", "out", "answer"]],
  },
]

export function recipeGraph(recipe: Recipe, catalog: Catalog): Graph {
  return {
    nodes: recipe.steps.map(([id, type, x, y, properties]) => ({ id, type, position: { x, y }, properties: { ...structuredClone(catalog[type].defaults), ...structuredClone(properties) } })),
    edges: recipe.links.map(([source, source_port, target]): FlowEdge => ({ id: `${source}-${source_port}`, source, source_port, target })),
  }
}
