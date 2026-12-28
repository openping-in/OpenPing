// Settings for Instagram's steps (and if/else), choosing what a new flow starts from, and which
// account it runs on. Limits are the Instagram messaging API's; the API checks them again.
import { useEffect, useState } from "react"

import { ChannelIcon } from "@/components/channel-icon"
import { Dropdown } from "@/components/ui/dropdown"

import { PostPicker, type Post } from "../inbox/-rich-message"
import { ICONS, MEDIA_NODES, api, newId, starterGraph, type Catalog, type CatalogEntry, type FlowNode, type Graph, type MatchMode, type Media } from "./-flow"
import { Heading, label } from "./-inspector"
import {
  IG_TEXT_BYTES,
  OPS,
  OWN_HINTS,
  PAUSES,
  RECIPES,
  TIMEOUT_NAMES,
  bytes,
  recipeGraph,
  type Account,
  type Channel,
  type CommentReplyProps,
  type CommentTriggerProps,
  type ConditionOp,
  type ConditionProps,
  type ConditionRule,
  type DefaultTriggerProps,
  type HandoffProps,
  type IgButton,
  type IgButtonsProps,
  type IgCard,
  type IgCardsProps,
  type IgFileProps,
  type IgPostProps,
  type InstagramPost,
  type MatchProps,
  type PrivateReplyProps,
  type QuickRepliesProps,
  type RefTriggerProps,
  type ReplyTimeout,
  type WhatsAppProps,
} from "./-instagram-steps"
import { Items, NextStep, Note, Reply, Section, Text } from "./-interactive-panel"
import { PATHS } from "./-words"
import { MediaFields, RadioCard, Segmented, ToggleRow, hint } from "./-message-panel"

type Set = (patch: Record<string, unknown>) => void
type Props = {
  node: FlowNode
  entry: CatalogEntry
  accounts: Account[]
  /** The account the flow runs on; null for all. */
  accountId: string | null
  media: Map<string, Media>
  onMedia: (files: Media[]) => void
  problem?: string
  onChange: (properties: Record<string, unknown>) => void
  onDelete: () => void
}

const TIMES = (ids: ReplyTimeout[]): [ReplyTimeout, string][] => ids.map((id) => [id, TIMEOUT_NAMES[id]])
const chipButton = "min-h-9 cursor-pointer rounded-full border border-dashed border-[#E2C3AE] bg-[var(--op-peach-4)] px-3 text-xs font-semibold text-[var(--op-rust)]"
const box = "flex flex-col rounded-[14px] shadow-[inset_0_0_0_1px_var(--op-line)] [&>button:first-child]:border-t-0"

export function OwnStepPanel({ node, entry, accounts, accountId, media, onMedia, problem, onChange, onDelete }: Props) {
  const set: Set = (patch) => onChange({ ...node.properties, ...patch })
  const p = node.properties
  const trigger = entry.kind === "trigger"
  const kind = MEDIA_NODES[node.type]
  // A handoff's "pause" is how long flows stay out, not a wait before the next step.
  const plain = !trigger && !entry.waits && node.type !== "ig_handoff" && "pause" in p
  const mixed = !accountId && accounts.filter((a) => a.channel === "instagram").length > 1 && (node.type === "ig_post" || p.where === "chosen")
  return (
    <>
      <Heading kicker={trigger ? "Trigger · Instagram" : entry.group === "logic" ? "Logic" : "Instagram"} title={entry.label} icon={ICONS[node.type]} hero={trigger} session={!trigger} onDelete={trigger ? undefined : onDelete} />
      <p className="m-0 text-[13px] leading-snug text-[var(--op-muted)]">{ABOUT[node.type] ?? `${OWN_HINTS[node.type]}.`}</p>
      {problem && <Note warn>{problem}</Note>}
      {mixed && <Note warn>A post belongs to one account, but this flow runs on all of them. Choose the post’s account next to the flow’s name.</Note>}

      {node.type === "ig_comment_trigger" && <CommentTrigger props={p as CommentTriggerProps} set={set} account={postsAccount(accounts, accountId)} />}
      {node.type === "ig_story_reply_trigger" && <Match props={p as MatchProps} set={set} any="Any reply" anyHint="Including a quick emoji they send as a message." />}
      {node.type === "ig_ref_trigger" && <RefTrigger props={p as RefTriggerProps} set={set} account={postsAccount(accounts, accountId)} />}
      {node.type === "ig_default_trigger" && <DefaultTrigger props={p as DefaultTriggerProps} set={set} />}
      {trigger && <NextStep props={p} set={set} trigger={node.type === "ig_comment_trigger" ? "someone comments" : "it happens"} />}

      {node.type === "ig_comment_reply" && <CommentReply props={p as CommentReplyProps} set={set} />}
      {node.type === "ig_private_reply" && <PrivateReply props={p as PrivateReplyProps} set={set} />}
      {(node.type === "ig_text" || node.type === "ig_question") && <Message value={p.text as string} set={set} name={node.type === "ig_text" ? "Message" : "Question"} />}
      {node.type === "ig_question" && <IgReply type={node.type} props={p as PrivateReplyProps} set={set} always />}
      {node.type === "ig_quick_replies" && <QuickReplies props={p as QuickRepliesProps} set={set} />}
      {node.type === "ig_buttons" && <ButtonsStep props={p as IgButtonsProps} set={set} />}
      {node.type === "ig_cards" && <Cards props={p as IgCardsProps} set={set} media={media} onMedia={onMedia} />}
      {kind && <MediaFields kind={kind} props={p as IgFileProps} media={media} onMedia={onMedia} set={set} fileOnly about={FILES[node.type]} />}
      {node.type === "ig_post" && <SharePost props={p as IgPostProps} set={set} account={postsAccount(accounts, accountId)} />}
      {node.type === "ig_whatsapp" && <OpenWhatsApp props={p as WhatsAppProps} set={set} accounts={accounts} />}
      {node.type === "condition" && <Condition props={p as ConditionProps} set={set} />}
      {node.type === "ig_handoff" && <Handoff props={p as HandoffProps} set={set} />}
      {plain && <NextStep props={p} set={set} />}

      {entry.window === "session" && entry.group !== "logic" && (
        <div className={`${hint} px-0.5`}>Instagram delivers this only within 24 hours of their last message. Otherwise the flow takes “{PATHS.error}”, or ends there.</div>
      )}
    </>
  )
}

const ABOUT: Record<string, string> = {
  ig_comment_trigger: "Starts when someone comments. If several flows fit a comment, the one with chosen posts wins, then the one with keywords.",
  ig_story_reply_trigger: "Starts when someone replies to one of your stories.",
  ig_story_mention_trigger: "Starts when someone tags you in their story. Private accounts’ stories don’t reach you.",
  ig_ref_trigger: "Starts when someone opens your chat from an ig.me link, its QR code, or an ad.",
  ig_default_trigger: "Starts for a message no other flow takes. It stays quiet while a flow waits for an answer, or your team has the chat.",
  ig_private_reply: "Instagram allows one DM per comment, within 7 days of it. Anything more has to wait until they reply.",
  ig_comment_reply: "Everyone can see it. Write a few versions so a busy post doesn’t repeat itself.",
  ig_whatsapp: "Opens your WhatsApp with a message ready; they tap Send. A WhatsApp flow with that keyword then takes over.",
  condition: "Takes “Yes” when the rules hold, and “No” when they don’t.",
  ig_follow_check: "Takes “Follows you” or “Doesn’t”. Instagram answers this only for people who have messaged you.",
  ig_handoff: "Ends this flow and leaves the chat in your inbox. No flow answers there until the time is up, or someone lets flows back in.",
}
const FILES: Record<string, string> = {
  ig_image: "Instagram takes JPEG and PNG up to 8 MB.",
  ig_video: "Instagram takes MP4. Up to 16 MB here.",
  ig_audio: "Instagram takes AAC and M4A, not MP3. Up to 16 MB here.",
  ig_document: "Instagram takes PDF files only, up to 25 MB.",
}

/** Whose posts to show: the flow's account, or the only (first) one. */
const postsAccount = (accounts: Account[], id: string | null) => accounts.find((a) => (id ? a.id === id : a.channel === "instagram"))

// ---- Triggers ----

const MODES: [MatchMode, string][] = [["contains", "Contains"], ["exact", "Exact"], ["starts", "Starts"]]

function Words({ name, words, onChange, placeholder }: { name: string; words: string[]; onChange: (words: string[]) => void; placeholder: string }) {
  const [draft, setDraft] = useState("")
  const add = () => {
    const fresh = draft.split(",").map((w) => w.trim()).filter((w) => w && !words.includes(w))
    if (fresh.length) onChange([...words, ...fresh])
    setDraft("")
  }
  return (
    <div className="flex flex-wrap gap-1.5 rounded-2xl bg-[var(--op-field)] p-2 shadow-[inset_0_1px_2px_rgba(20,20,20,0.06)]">
      {words.map((w) => (
        <span key={w} className="flex max-w-full items-center gap-1 rounded-full bg-[var(--op-card)] py-[3px] pr-1.5 pl-2.5 text-xs font-semibold shadow-[0_1px_1.5px_rgba(20,20,20,0.1)]">
          <span className="truncate">{w}</span>
          <button type="button" aria-label={`Remove ${w}`} onClick={() => onChange(words.filter((x) => x !== w))} className="cursor-pointer border-0 bg-transparent p-0 text-[var(--op-muted-2)]">×</button>
        </span>
      ))}
      <input
        aria-label={name}
        value={draft}
        placeholder={placeholder}
        onChange={(e) => setDraft(e.target.value)}
        onBlur={add}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === ",") {
            e.preventDefault()
            add()
          } else if (e.key === "Backspace" && !draft && words.length) onChange(words.slice(0, -1))
        }}
        className="min-w-24 flex-1 border-0 bg-transparent px-1 py-[3px] text-xs text-[var(--op-ink)] outline-none"
      />
    </div>
  )
}

function Match({ props, set, any, anyHint }: { props: MatchProps; set: Set; any: string; anyHint: string }) {
  return (
    <div className="flex flex-col gap-2">
      <span className={label}>What they write</span>
      <div role="radiogroup" aria-label="What they write" className="flex flex-col gap-2">
        <RadioCard on={props.match === "any"} label={any} hint={anyHint} onPick={() => set({ match: "any" })} />
        <RadioCard on={props.match === "keywords"} label="Only with a keyword" hint="Any one of your words is enough." onPick={() => set({ match: "keywords" })} />
      </div>
      {props.match === "keywords" && (
        <>
          <Words name="Add keyword" words={props.keywords} onChange={(keywords) => set({ keywords })} placeholder="Add keyword…" />
          <Segmented name="Match mode" value={props.match_mode} onPick={(match_mode) => set({ match_mode })} options={MODES} />
          <div className={box}>
            <ToggleRow on={props.whole_words} label="Whole words only" hint="“price” won’t match “priceless”" onFlip={(whole_words) => set({ whole_words })} />
          </div>
        </>
      )}
    </div>
  )
}

const loadPosts = (account: Account) => (after?: string) =>
  api<{ posts: Post[]; after: string | null }>(`/flows/meta/instagram-posts?account_id=${account.id}${after ? `&after=${encodeURIComponent(after)}` : ""}`)
const kept = (post: Post): InstagramPost => ({ id: post.id, caption: post.caption.slice(0, 300), url: post.url ?? "" })
const NO_ACCOUNT = "Connect an Instagram account in Settings to choose from its posts."

function CommentTrigger({ props, set, account }: { props: CommentTriggerProps; set: Set; account?: Account }) {
  const ids = props.posts.map((p) => p.id)
  return (
    <>
      <div className="flex flex-col gap-2">
        <span className={label}>Where</span>
        <Segmented name="Where" value={props.where} onPick={(where) => set({ where })} options={[["all", "Any post or reel"], ["chosen", "Chosen posts"]]} />
        {props.where === "chosen" && (
          account ? (
            <>
              <PostPicker key={account.id} picked={ids} load={loadPosts(account)}
                onPick={(post) => set({ posts: ids.includes(post.id) ? props.posts.filter((p) => p.id !== post.id) : [...props.posts, kept(post)].slice(0, 50) })} />
              <span className={hint}>{ids.length ? `${ids.length} chosen` : "None chosen yet"}. New posts aren’t added by themselves.</span>
            </>
          ) : <Note warn>{NO_ACCOUNT}</Note>
        )}
      </div>
      <Match props={props} set={set} any="Any comment" anyHint="Every comment starts this flow." />
      <div className={box}>
        <ToggleRow on={props.include_replies} label="Comments under comments too" hint="Answers people write under someone else’s comment." onFlip={(include_replies) => set({ include_replies })} />
      </div>
    </>
  )
}

function RefTrigger({ props, set, account }: { props: RefTriggerProps; set: Set; account?: Account }) {
  const ref = props.refs[0]
  const url = `https://ig.me/m/${account?.name ?? "yourname"}?ref=${ref || "sale"}`
  return (
    <>
      <div className="flex flex-col gap-2">
        <span className={label}>Links with this ref</span>
        <Words name="Add ref" words={props.refs} onChange={(refs) => set({ refs })} placeholder="sale" />
        <span className={hint}>Letters, digits, - and _. Share the link below, or make a QR code of it.</span>
        {ref && <code className="rounded-xl bg-[var(--op-field)] px-3 py-2 text-[11px] break-all select-all">{url}</code>}
      </div>
      <div className={box}>
        <ToggleRow on={props.ads} label="Ads that open a chat" hint="Starts for anyone who messages you from a click-to-message ad." onFlip={(ads) => set({ ads })} />
      </div>
    </>
  )
}

function DefaultTrigger({ props, set }: { props: DefaultTriggerProps; set: Set }) {
  return (
    <div className="flex flex-col gap-2">
      <span className={label}>How often</span>
      <Segmented name="How often" value={props.every} onPick={(every) => set({ every })} options={[["day", "Once a day each"], ["message", "Every message"]]} />
      <span className={hint}>{props.every === "day" ? "One person gets it at most once a day (UTC), however much they write." : "People get it again for every message, which can feel like talking to a wall."}</span>
    </div>
  )
}

// ---- Messages ----

function Message({ value, set, name = "Message", max = IG_TEXT_BYTES, help }: { value: string; set: Set; name?: string; max?: number; help?: string }) {
  const used = bytes(value)
  return (
    <>
      <Text name={name} value={value} max={max} req area rows={5} chips onChange={(text) => set({ text })} help={help} />
      {max === IG_TEXT_BYTES && used > IG_TEXT_BYTES && <Note warn>Too long: emoji and non-English letters take more room. {used.toLocaleString("en-US")} of {IG_TEXT_BYTES.toLocaleString("en-US")} bytes used.</Note>}
    </>
  )
}

function IgReply({ type, props, set, always, paths, times = ["30m", "1h", "4h", "23h"], limit }: {
  type: string
  props: { wait_for_reply: boolean; reply_timeout: ReplyTimeout; save_as: string }
  set: Set; always?: boolean; paths?: string; times?: ReplyTimeout[]; limit?: string
}) {
  return <Reply type={type} props={props} set={set} always={always} paths={paths} timeouts={TIMES(times)} saves="what they answered."
    limit={limit ?? "At most 23 hours: after 24 Instagram won’t deliver your next message."} />
}

function CommentReply({ props, set }: { props: CommentReplyProps; set: Set }) {
  const { texts } = props
  return (
    <div className="flex flex-col gap-2.5">
      {texts.map((text, i) => (
        <div key={i} className="flex flex-col gap-1">
          <Text name={texts.length > 1 ? `Answer ${i + 1}` : "Answer"} value={text} max={300} req={i === 0} placeholder="Sent you a DM!" area rows={2} chips
            onChange={(next) => set({ texts: texts.map((t, j) => (j === i ? next : t)) })} />
          {texts.length > 1 && <button type="button" onClick={() => set({ texts: texts.filter((_, j) => j !== i) })} className="cursor-pointer self-end border-0 bg-transparent p-0 text-[11px] font-semibold text-[var(--op-bad)]">Remove</button>}
        </div>
      ))}
      {texts.length < 10 && <button type="button" onClick={() => set({ texts: [...texts, ""] })} className={chipButton}>Add another version</button>}
    </div>
  )
}

function PrivateReply({ props, set }: { props: PrivateReplyProps; set: Set }) {
  return (
    <>
      <Message value={props.text} set={set} help="End with a question, so they reply: only then can the flow send more." />
      <IgReply type="ig_private_reply" props={props} set={set} times={["1h", "23h", "3d", "7d"]} paths={`Adds “They replied” and “${PATHS.timeout}” paths.`}
        limit={`“${PATHS.timeout}” can’t send them another message.`} />
    </>
  )
}

function QuickReplies({ props, set }: { props: QuickRepliesProps; set: Set }) {
  return (
    <>
      <Message value={props.text} set={set} />
      <Items name="Quick replies" items={props.replies} max={13} min={1} counter={`${props.replies.length} / 13`} addLabel="Add quick reply"
        blank={() => ({ key: newId("r"), title: "" })} onChange={(replies) => set({ replies })}
        help="Instagram on a computer doesn’t show them, so typing the same words counts too."
        render={(r, update, i) => <Text name={`Title ${i + 1}`} value={r.title} max={20} req onChange={(title) => update({ title })} />} />
      <IgReply type="ig_quick_replies" props={props} set={set} paths={`Adds a path for each quick reply, plus “${PATHS.other}” and “${PATHS.timeout}”.`} />
    </>
  )
}

const blankButton = (): IgButton => ({ key: newId("b"), type: "reply", title: "", url: "" })

function Buttons({ buttons, min, onChange }: { buttons: IgButton[]; min: number; onChange: (buttons: IgButton[]) => void }) {
  return (
    <Items name="Buttons" items={buttons} max={3} min={min} counter={`${buttons.length} / 3`} addLabel="Add button" blank={blankButton} onChange={onChange}
      render={(b, update) => (
        <>
          <Segmented name="Button type" value={b.type} onPick={(type) => update({ type })} options={[["reply", "Answers"], ["link", "Opens a link"]]} />
          <Text name="Title" value={b.title} max={20} req onChange={(title) => update({ title })} />
          {b.type === "link" && <Text name="Link" value={b.url} max={2000} req placeholder="https://yourstore.com/sale" onChange={(url) => update({ url })} />}
        </>
      )} />
  )
}

function ButtonsStep({ props, set }: { props: IgButtonsProps; set: Set }) {
  return (
    <>
      <Message value={props.text} max={640} set={set} />
      <Buttons buttons={props.buttons} min={1} onChange={(buttons) => set({ buttons })} />
      <Waits type="ig_buttons" props={props} set={set} buttons={props.buttons} />
    </>
  )
}

/** Links give nothing to wait for: only an answer button does. */
function Waits({ type, props, set, buttons }: { type: string; props: IgButtonsProps | IgCardsProps; set: Set; buttons: IgButton[] }) {
  if (!buttons.some((b) => b.type === "reply")) return <NextStep props={{ pause: props.pause }} set={set} />
  return <IgReply type={type} props={props} set={set} paths={`Adds a path for each answer button, plus “${PATHS.other}” and “${PATHS.timeout}”.`} />
}

const blankCard = (): IgCard => ({ title: "", subtitle: "", source: "none", media_id: null, image_url: "", url: "", buttons: [] })

function Cards({ props, set, media, onMedia }: { props: IgCardsProps; set: Set; media: Map<string, Media>; onMedia: (files: Media[]) => void }) {
  const { cards } = props
  const [open, setOpen] = useState(0)
  const at = Math.min(open, cards.length - 1)
  const card = cards[at]
  const update = (patch: Partial<IgCard>) => set({ cards: cards.map((c, i) => (i === at ? { ...c, ...patch } : c)) })
  return (
    <>
      <div className="flex flex-wrap items-center gap-1.5">
        {cards.map((c, i) => (
          <button key={i} type="button" aria-pressed={i === at} onClick={() => setOpen(i)} title={c.title}
            className={`min-h-8 min-w-8 cursor-pointer rounded-full border-0 px-2.5 text-xs font-semibold ${i === at ? "bg-[var(--op-peach-2)] text-[var(--op-rust-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]" : "bg-[var(--op-chip)] text-[var(--op-ink-2)]"}`}>
            {i + 1}
          </button>
        ))}
        {cards.length < 10 && <button type="button" onClick={() => { set({ cards: [...cards, blankCard()] }); setOpen(cards.length) }} className={chipButton}>Add card</button>}
      </div>
      {card && (
        // Remounted per card: the picture field keeps its own tab.
        <div key={at} className="flex flex-col gap-3 rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line)]">
          <div className="flex items-center justify-between">
            <span className={label}>Card {at + 1} of {cards.length}</span>
            {cards.length > 1 && <button type="button" onClick={() => { set({ cards: cards.filter((_, i) => i !== at) }); setOpen(Math.max(0, at - 1)) }} className="cursor-pointer border-0 bg-transparent p-0 text-[11px] font-semibold text-[var(--op-bad)]">Remove</button>}
          </div>
          <Text name="Title" value={card.title} max={80} req chips onChange={(title) => update({ title })} />
          <Text name="Subtitle" value={card.subtitle} max={80} onChange={(subtitle) => update({ subtitle })} />
          <div className={box}>
            <ToggleRow on={card.source !== "none"} label="Picture" hint="Shown at the top of the card." onFlip={(on) => update({ source: on ? "file" : "none" })} />
          </div>
          {card.source !== "none" && (
            <MediaFields kind="image" fileOnly label="Picture" media={media} onMedia={onMedia} about={FILES.ig_image}
              props={{ source: card.source, media_id: card.media_id, url: card.image_url }}
              set={({ url, ...rest }) => update({ ...rest, ...(url === undefined ? {} : { image_url: url as string }) } as Partial<IgCard>)} />
          )}
          <Text name="Link when tapped" value={card.url} max={2000} onChange={(url) => update({ url })} />
          <Buttons buttons={card.buttons} min={0} onChange={(buttons) => update({ buttons })} />
        </div>
      )}
      <Waits type="ig_cards" props={props} set={set} buttons={cards.flatMap((c) => c.buttons)} />
    </>
  )
}

function SharePost({ props, set, account }: { props: IgPostProps; set: Set; account?: Account }) {
  if (!account) return <Note warn>{NO_ACCOUNT}</Note>
  return (
    <div className="flex flex-col gap-2">
      <span className={label}>Post</span>
      <PostPicker key={account.id} picked={props.post ? [props.post.id] : []} load={loadPosts(account)} onPick={(post) => set({ post: kept(post) })} />
    </div>
  )
}

function OpenWhatsApp({ props, set, accounts }: { props: WhatsAppProps; set: Set; accounts: Account[] }) {
  // Only a number people can call opens a chat; our own ID for it doesn't.
  const numbers = accounts.filter((a) => a.channel === "whatsapp" && (a.name ?? "").replace(/\D/g, "").length >= 7)
  return (
    <>
      <Message value={props.text} max={640} set={set} />
      <Text name="Button" value={props.button} max={20} req onChange={(button) => set({ button })} />
      <div className="flex flex-col gap-1.5">
        <Text name="Your WhatsApp number" value={props.phone} max={32} req placeholder="+91 98200 00000" onChange={(phone) => set({ phone })} />
        {numbers.filter((n) => n.name !== props.phone).map((n) => (
          <button key={n.id} type="button" onClick={() => set({ phone: n.name })} className="cursor-pointer self-start border-0 bg-transparent p-0 text-[11px] font-semibold text-[var(--op-rust)]">Use {n.name}</button>
        ))}
      </div>
      <Text name="Message they will send" value={props.message} max={300} req chips placeholder="ORDER" onChange={(message) => set({ message })}
        help="Put a keyword of one of your live WhatsApp flows in it, and that flow answers." />
      <div className={box}>
        <ToggleRow on={props.link_contact} label="Make them one contact" hint="Adds a short code like #K7M2PQ9X to the message. When it arrives, their Instagram and WhatsApp join up." onFlip={(link_contact) => set({ link_contact })} />
      </div>
    </>
  )
}

// ---- Logic ----

function Condition({ props, set }: { props: ConditionProps; set: Set }) {
  const { rules } = props
  const update = (i: number, patch: Partial<ConditionRule>) => set({ rules: rules.map((r, j) => (j === i ? { ...r, ...patch } : r)) })
  return (
    <>
      {rules.length > 1 && <Segmented name="Rules" value={props.match} onPick={(match) => set({ match })} options={[["all", "All rules hold"], ["any", "Any rule holds"]]} />}
      {rules.map((r, i) => (
        <div key={i} className="flex flex-col gap-2.5 rounded-2xl p-3 shadow-[inset_0_0_0_1px_var(--op-line)]">
          <div className="flex items-center justify-between">
            <span className={label}>Rule {i + 1}</span>
            {rules.length > 1 && <button type="button" onClick={() => set({ rules: rules.filter((_, j) => j !== i) })} className="cursor-pointer border-0 bg-transparent p-0 text-[11px] font-semibold text-[var(--op-bad)]">Remove</button>}
          </div>
          <Text name="Check" value={r.left} max={200} req chips onChange={(left) => update(i, { left })} />
          <Dropdown aria-label={`Rule ${i + 1} comparison`} value={r.op} onChange={(op) => update(i, { op })} options={OPS.map(([value, text]) => ({ value: value as ConditionOp, label: text }))} />
          {!r.op.endsWith("empty") && <Text name="Against" value={r.right} max={200} req placeholder="price" onChange={(right) => update(i, { right })} />}
        </div>
      ))}
      {rules.length < 10 && <button type="button" onClick={() => set({ rules: [...rules, { left: "{{trigger.text}}", op: "contains", right: "" }] })} className={chipButton}>Add rule</button>}
      <span className={hint}>Capital letters don’t matter. “More than” and “less than” compare numbers.</span>
    </>
  )
}

function Handoff({ props, set }: { props: HandoffProps; set: Set }) {
  return (
    <div className="flex flex-col gap-2">
      <Section title="Keep flows out for" />
      <Segmented name="Keep flows out for" value={props.pause} onPick={(pause) => set({ pause })} options={PAUSES} />
      <span className={hint}>Your team can also step in any time: a reply from the inbox or the Instagram app stops this chat’s flows for 30 minutes.</span>
    </div>
  )
}

// ---- The flow ----

/** Which channel the flow runs on, and which Instagram account. */
export function FlowAccount({ channel, accounts, value, onChange }: { channel: Channel; accounts: Account[]; value: string | null; onChange: (id: string | null) => void }) {
  const mine = accounts.filter((a) => a.channel === "instagram")
  if (channel === "whatsapp") return <span className="inline-flex items-center gap-1"><ChannelIcon channel="whatsapp" size={12} /> WhatsApp</span>
  if (mine.length < 2 && !value) return <span className="inline-flex items-center gap-1"><ChannelIcon channel="instagram" size={12} /> {mine[0] ? `@${mine[0].name}` : "Instagram"}</span>
  return (
    <span className="inline-flex items-center gap-1">
      <ChannelIcon channel="instagram" size={12} />
      <Dropdown aria-label="Instagram account" size="sm" value={value ?? "all"} onChange={(id) => onChange(id === "all" ? null : id)}
        options={[{ value: "all", label: "All Instagram accounts" }, ...mine.map((a) => ({ value: a.id, label: `@${a.name ?? a.external_id}` })),
          ...(value && !mine.some((a) => a.id === value) ? [{ value, label: "Disconnected account" }] : [])]} />
    </span>
  )
}

/** What a new flow starts from. Shown once an Instagram account is connected; until then a flow is WhatsApp's. */
export function StartPicker({ catalog, onPick }: { catalog: Catalog; onPick: (channel: Channel, graph: Graph, name: string) => void }) {
  const tile = "flex min-h-[132px] cursor-pointer flex-col items-start gap-2 rounded-[20px] border border-[var(--op-line)] bg-[var(--op-card)] p-4 text-left hover:shadow-[0_8px_24px_rgba(20,20,20,0.08)] focus-visible:outline-2 focus-visible:outline-[#E2560F]"
  const card = (key: string, icon: string, title: string, text: string, pick: () => void) => (
    <button key={key} type="button" onClick={pick} className={tile}>
      <span className="flex size-9 items-center justify-center rounded-full bg-[var(--op-peach)]">
        <svg aria-hidden="true" width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="var(--op-rust)" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round"><path d={ICONS[icon]} /></svg>
      </span>
      <span className="text-[15px] font-semibold tracking-[-0.01em] text-[var(--op-ink)]">{title}</span>
      <span className="text-[13px] leading-snug text-[var(--op-muted)]">{text}</span>
    </button>
  )
  const blank = starterGraph(catalog)
  const grid = "grid grid-cols-[repeat(auto-fill,minmax(240px,1fr))] gap-3"
  const heading = "op-display m-0 flex items-center gap-2 text-lg font-semibold tracking-[-0.02em]"
  return (
    <div className="mx-auto flex w-full max-w-[1040px] flex-1 flex-col gap-4 px-6 py-8">
      <h1 className="op-display m-0 text-[28px] font-bold tracking-[-0.03em]">What should this flow do?</h1>
      <h2 className={heading}><ChannelIcon channel="instagram" size={18} /> On Instagram</h2>
      <div className={grid}>
        {RECIPES.filter((r) => r.steps.every(([, type]) => catalog[type])).map((r) => card(r.id, r.icon, r.title, r.text, () => onPick("instagram", recipeGraph(r, catalog), r.name)))}
        {card("ig-blank", "ig_text", "Start from scratch", "Just a trigger. Links, ads and story mentions are there too.", () => onPick("instagram", blank, "Untitled flow"))}
      </div>
      <h2 className={`${heading} mt-3`}><ChannelIcon channel="whatsapp" size={18} /> On WhatsApp</h2>
      <div className={grid}>{card("wa-blank", "keyword_trigger", "Reply to a keyword", "Starts when someone messages a word you choose.", () => onPick("whatsapp", blank, "Untitled flow"))}</div>
    </div>
  )
}

/** The accounts flows can run on or point to. */
export function useAccounts(): Account[] | null {
  const [accounts, setAccounts] = useState<Account[] | null>(null)
  useEffect(() => {
    let gone = false
    api<Account[]>("/flows/meta/accounts").then((a) => !gone && setAccounts(a)).catch(() => !gone && setAccounts([]))
    return () => { gone = true }
  }, [])
  return accounts
}
