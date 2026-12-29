import { useEffect, useState } from "react";
import { ExternalLink, GalleryHorizontal, Heart, ImagePlus, Images, LoaderCircle, MessageSquareReply, Plus, SmilePlus, SquareMousePointer, X } from "lucide-react";
import { Popover } from "radix-ui";

// What a chat can send besides text, files and templates: quick replies, buttons, cards, the account's
// own posts and a heart. The API says which ones each channel takes (`sends`, `quick_replies`).

export type Asset = { id: string; kind: string; filename: string };
type LinkButton = { title: string; url: string };
// `key` is the card's own: its picture's upload can end after cards moved, or another chat was opened.
type CardDraft = { key: number; uploading: boolean; title: string; subtitle: string; url: string; image: Asset | null; buttons: LinkButton[] };
export type Post = { id: string; caption: string; image: string | null; url: string | null; at: string | null };
export type Rich =
  | { type: "quick_replies"; titles: string[] }
  | { type: "buttons"; buttons: LinkButton[] }
  | { type: "carousel"; cards: CardDraft[] }
  | { type: "post"; post: Post | null };
type Can = { sends: string[]; quick_replies: number };

const MAX_CARDS = 10, MAX_BUTTONS = 3;
export const BUTTONS_TEXT_LIMIT = 640;
const newButton = (): LinkButton => ({ title: "", url: "" });
let cardKey = 0;
const newCard = (): CardDraft => ({ key: ++cardKey, uploading: false, title: "", subtitle: "", url: "", image: null, buttons: [] });
const START: Record<Rich["type"], () => Rich> = {
  quick_replies: () => ({ type: "quick_replies", titles: ["", ""] }),
  buttons: () => ({ type: "buttons", buttons: [newButton()] }),
  carousel: () => ({ type: "carousel", cards: [newCard(), newCard()] }),
  post: () => ({ type: "post", post: null }),
};

// "shop.com/tee" is what people type; Meta needs the scheme.
const link = (url: string) => { const t = url.trim(); return !t ? null : /^[a-z][a-z0-9+.-]*:/i.test(t) ? t : `https://${t}`; };
const badLink = (url: string) => { const t = link(url); return !!t && !/^https?:\/\/[^\s/]+\.[^\s]+$/i.test(t); };
const buttonBody = (b: LinkButton) => ({ title: b.title.trim(), url: link(b.url) });

/** Why this can't be sent yet, or "" when it can. */
export function richProblem(rich: Rich, text: string): string {
  if (rich.type === "post") return rich.post ? "" : "Pick a post";
  if (rich.type === "quick_replies") {
    if (!text.trim()) return "Write the message the replies go under";
    return rich.titles.some((t) => t.trim()) ? "" : "Add at least one reply";
  }
  const buttons = rich.type === "buttons" ? rich.buttons : rich.cards.flatMap((c) => c.buttons);
  if (rich.type === "buttons") {
    if (!text.trim()) return "Write the message the buttons go under";
    if (text.length > BUTTONS_TEXT_LIMIT) return `Text above buttons can be up to ${BUTTONS_TEXT_LIMIT} characters`;
  } else {
    if (rich.cards.some((c) => c.uploading)) return "Wait for the picture to upload";
    const at = rich.cards.findIndex((c) => !c.title.trim());
    if (at >= 0) return `Card ${at + 1} needs a title`;
    const bare = rich.cards.findIndex((c) => !c.subtitle.trim() && !c.url.trim() && !c.image && !c.buttons.length);
    if (bare >= 0) return `Card ${bare + 1} needs a picture, subtitle, link or button too`;
    if (rich.cards.some((c) => badLink(c.url))) return "Check the card's link";
  }
  if (buttons.some((b) => !b.title.trim())) return "Every button needs a label";
  return buttons.some((b) => badLink(b.url)) ? "Check the button's link" : "";
}

/** The request for it. Quick replies and buttons carry the composer's text; the rest have none. */
export function richBody(rich: Rich, text: string): Record<string, unknown> {
  if (rich.type === "quick_replies") return { type: "text", text, quick_replies: rich.titles.map((t) => t.trim()).filter(Boolean) };
  if (rich.type === "buttons") return { type: "buttons", text, buttons: rich.buttons.map(buttonBody) };
  if (rich.type === "carousel") return { type: "carousel", cards: rich.cards.map((c) => ({
    title: c.title.trim(), subtitle: c.subtitle.trim(), url: link(c.url), asset_id: c.image?.id ?? null, buttons: c.buttons.map(buttonBody) })) };
  return { type: "post", post: rich.post && { id: rich.post.id, url: rich.post.url, caption: rich.post.caption } };
}

const MENU = [
  { type: "quick_replies", label: "Quick replies", hint: "Answers they can tap", icon: MessageSquareReply },
  { type: "buttons", label: "Buttons", hint: "Links or replies under a message", icon: SquareMousePointer },
  { type: "carousel", label: "Cards", hint: "Up to 10, side by side", icon: GalleryHorizontal },
  { type: "post", label: "Share a post", hint: "One of your own posts", icon: Images },
  { type: "heart", label: "Heart", hint: "Sent straight away", icon: Heart },
] as const;

export function RichMenu({ can, active, disabled, onPick, onHeart }: { can: Can; active: boolean; disabled: boolean; onPick: (rich: Rich) => void; onHeart: () => void }) {
  const [open, setOpen] = useState(false);
  const items = MENU.filter((x) => x.type === "quick_replies" ? can.quick_replies > 0 : can.sends.includes(x.type));
  if (!items.length) return null;
  return <Popover.Root open={open && !disabled} onOpenChange={setOpen}>
    <Popover.Trigger disabled={disabled} aria-label="More message types" title="More message types" className={`flex size-10 flex-none cursor-pointer items-center justify-center rounded-full border-0 disabled:cursor-default disabled:opacity-40 ${active || open ? "bg-[var(--wa-code)]" : "bg-transparent enabled:hover:bg-[var(--wa-code)]"}`}><Plus size={22} className="text-[var(--wa-muted)]" /></Popover.Trigger>
    <Popover.Portal>
      <Popover.Content align="start" side="top" sideOffset={8} collisionPadding={12} className="op-app z-50 flex w-64 flex-col gap-0.5 rounded-2xl border border-[var(--op-line-3)] bg-[var(--op-card)] p-1.5 text-[var(--op-ink)] shadow-[0_18px_40px_rgba(0,0,0,0.28)]">
        {items.map(({ type, label, hint, icon: Icon }) => <button key={type} type="button" onClick={() => { setOpen(false); if (type === "heart") onHeart(); else onPick(START[type]()); }} className="flex cursor-pointer items-center gap-3 rounded-xl border-0 bg-transparent px-2.5 py-2 text-left hover:bg-[var(--op-chip)]">
          <span className="flex size-8 flex-none items-center justify-center rounded-lg bg-[var(--op-peach)] text-[var(--op-rust)]"><Icon size={16} /></span>
          <span className="flex min-w-0 flex-col"><span className="text-[13px] font-semibold">{label}</span><span className="text-[11.5px] text-[var(--op-muted)]">{hint}</span></span>
        </button>)}
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}

const EMOJIS = ["❤️", "👍", "😂", "😮", "😢", "🔥"];

export function ReactionPicker({ disabled, onPick }: { disabled: boolean; onPick: (emoji: string) => void }) {
  const [open, setOpen] = useState(false);
  const [other, setOther] = useState("");
  const pick = (emoji: string) => { setOpen(false); setOther(""); onPick(emoji); };
  return <Popover.Root open={open} onOpenChange={setOpen}>
    <Popover.Trigger disabled={disabled} aria-label="React" title="React" className="flex size-7 cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--wa-bubble)] text-[var(--wa-muted)] shadow-sm hover:text-[var(--wa-ink)]"><SmilePlus size={14} /></Popover.Trigger>
    <Popover.Portal>
      <Popover.Content side="top" sideOffset={6} collisionPadding={12} className="op-app z-50 flex items-center gap-0.5 rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] p-1 shadow-[0_8px_24px_rgba(0,0,0,0.22)]">
        {EMOJIS.map((e) => <button key={e} type="button" aria-label={`React with ${e}`} onClick={() => pick(e)} className="flex size-9 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-xl hover:bg-[var(--op-chip)]">{e}</button>)}
        <form onSubmit={(e) => { e.preventDefault(); if (/^(?=.*[\p{Extended_Pictographic}\p{Regional_Indicator}\u20E3])[^\p{L}\s]+$/u.test(other.trim())) pick(other.trim()); }}>
          <input aria-label="Another emoji" title="Type or paste any emoji, then Enter" placeholder="Any…" maxLength={16} value={other} onChange={(e) => setOther(e.target.value)} className="h-9 w-14 rounded-full border-0 bg-[var(--op-chip)] px-2 text-center text-sm outline-none" />
        </form>
        <button type="button" aria-label="Remove your reaction" title="Remove your reaction" onClick={() => pick("")} className="flex size-9 cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-[var(--op-muted)] hover:bg-[var(--op-chip)]"><X size={16} /></button>
      </Popover.Content>
    </Popover.Portal>
  </Popover.Root>;
}

const field = "min-h-9 w-full min-w-0 rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-[13px] text-[var(--op-ink)] outline-none placeholder:text-[var(--op-muted-2)] focus:border-[#E8A57E] focus:shadow-[0_0_0_4px_rgba(226,86,15,0.12)]";
const iconButton = "flex size-8 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-[var(--op-muted)] hover:bg-[var(--op-chip)] disabled:cursor-default disabled:opacity-40";
const addButton = "flex min-h-8 cursor-pointer items-center gap-1.5 self-start rounded-full border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 text-xs font-semibold text-[var(--op-ink)]";
const swap = <T,>(list: T[], at: number, value: T) => list.map((x, i) => (i === at ? value : x));
const drop = <T,>(list: T[], at: number) => list.filter((_, i) => i !== at);

function ButtonFields({ buttons, onChange, least = 0 }: { buttons: LinkButton[]; onChange: (buttons: LinkButton[]) => void; least?: number }) {
  return <>
    {buttons.map((b, i) => <div key={i} className="flex items-center gap-1.5">
      <input aria-label={`Button ${i + 1} label`} placeholder="Label" maxLength={20} value={b.title} onChange={(e) => onChange(swap(buttons, i, { ...b, title: e.target.value }))} className={field} />
      <input aria-label={`Button ${i + 1} link`} placeholder="Link (optional)" inputMode="url" maxLength={2000} value={b.url} onChange={(e) => onChange(swap(buttons, i, { ...b, url: e.target.value }))} className={field} />
      <button type="button" aria-label={`Remove button ${i + 1}`} disabled={buttons.length <= least} onClick={() => onChange(drop(buttons, i))} className={iconButton}><X size={14} /></button>
    </div>)}
    {buttons.length < MAX_BUTTONS && <button type="button" onClick={() => onChange([...buttons, newButton()])} className={addButton}><Plus size={13} />Add button</button>}
  </>;
}

function CardFields({ card, at, removable, upload, imageUrl, onChange, onRemove }: {
  card: CardDraft; at: number; removable: boolean; upload: ((file: File) => Promise<Asset>) | null; imageUrl: (id: string) => string;
  onChange: (change: Partial<CardDraft>) => void; onRemove: () => void;
}) {
  const busy = card.uploading;
  const [error, setError] = useState("");
  async function pick(file: File) {
    if (!upload) return;
    onChange({ uploading: true }); setError("");
    try { onChange({ image: await upload(file), uploading: false }); } catch (e) { onChange({ uploading: false }); setError((e as Error).message); }
  }
  return <fieldset className="m-0 flex w-[280px] flex-none flex-col gap-2 rounded-2xl border border-[var(--op-line-3)] bg-[var(--op-card)] p-2.5">
    <legend className="sr-only">Card {at + 1}</legend>
    <div className="flex items-center justify-between text-xs font-semibold text-[var(--op-muted)]">Card {at + 1}<button type="button" aria-label={`Remove card ${at + 1}`} disabled={!removable} onClick={onRemove} className={iconButton}><X size={14} /></button></div>
    {card.image ? <div className="relative">
      <img src={imageUrl(card.image.id)} alt={card.image.filename} className="block h-32 w-full rounded-xl object-cover" />
      <button type="button" aria-label={`Remove card ${at + 1}'s picture`} onClick={() => onChange({ image: null })} className="absolute top-1.5 right-1.5 flex size-7 cursor-pointer items-center justify-center rounded-full border-0 bg-black/55 text-white"><X size={14} /></button>
    </div> : upload && <label className="flex h-20 cursor-pointer items-center justify-center gap-2 rounded-xl border border-dashed border-[var(--op-line-3)] text-xs font-semibold text-[var(--op-muted)] focus-within:border-[#E8A57E] hover:bg-[var(--op-chip)]">
      {busy ? <LoaderCircle size={16} className="animate-spin" /> : <ImagePlus size={16} />}{busy ? "Uploading…" : "Add picture"}
      <input type="file" accept="image/jpeg,image/png" disabled={busy} className="sr-only" onChange={(e) => { const file = e.target.files?.[0]; if (file) void pick(file); e.target.value = ""; }} />
    </label>}
    {error && <p role="alert" className="m-0 text-xs text-destructive">{error}</p>}
    <input aria-label={`Card ${at + 1} title`} placeholder="Title" maxLength={80} value={card.title} onChange={(e) => onChange({ title: e.target.value })} className={field} />
    <input aria-label={`Card ${at + 1} subtitle`} placeholder="Subtitle (optional)" maxLength={80} value={card.subtitle} onChange={(e) => onChange({ subtitle: e.target.value })} className={field} />
    <input aria-label={`Card ${at + 1} link`} placeholder="Link when tapped (optional)" inputMode="url" maxLength={2000} value={card.url} onChange={(e) => onChange({ url: e.target.value })} className={field} />
    <ButtonFields buttons={card.buttons} onChange={(buttons) => onChange({ buttons })} />
  </fieldset>;
}

/** Your posts to pick from. `picked` holds the IDs of those chosen. */
export function PostPicker({ picked, load, onPick }: { picked: string[]; load: (after?: string) => Promise<{ posts: Post[]; after: string | null }>; onPick: (post: Post) => void }) {
  const [posts, setPosts] = useState<Post[] | null>(null);
  const [after, setAfter] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let gone = false;
    load().then((d) => { if (!gone) { setPosts(d.posts); setAfter(d.after); } }).catch((e: Error) => { if (!gone) setError(e.message); });
    return () => { gone = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the panel is remounted for another chat
  }, []);
  function more() {
    setBusy(true); setError("");
    load(after ?? undefined).then((d) => { setPosts((old) => [...(old ?? []), ...d.posts]); setAfter(d.after); }).catch((e: Error) => setError(e.message)).finally(() => setBusy(false));
  }
  if (!posts && !error) return <LoaderCircle className="mx-auto my-4 animate-spin text-[var(--op-muted)]" aria-label="Loading posts" />;
  return <div className="flex max-h-64 flex-col gap-2 overflow-y-auto">
    <div role="listbox" aria-label="Your posts" className="grid grid-cols-[repeat(auto-fill,minmax(96px,1fr))] gap-1.5">
      {posts?.map((p) => <button key={p.id} type="button" role="option" aria-selected={picked.includes(p.id)} title={p.caption} onClick={() => onPick(p)} className={`relative aspect-square cursor-pointer overflow-hidden rounded-xl border-0 bg-[var(--op-chip)] p-0 ${picked.includes(p.id) ? "outline-3 -outline-offset-3 outline-[#C2410C]" : ""}`}>
        {p.image ? <img src={p.image} alt={p.caption || "Post"} loading="lazy" className="size-full object-cover" /> : <span className="line-clamp-4 p-2 text-[11px] text-[var(--op-muted)]">{p.caption || "Post"}</span>}
      </button>)}
    </div>
    {posts?.length === 0 && <p className="m-0 py-3 text-center text-[13px] text-[var(--op-muted)]">This account has no posts yet.</p>}
    {error && <p role="alert" className="m-0 text-xs text-destructive">{error}</p>}
    {after && <button type="button" disabled={busy} onClick={more} className={`${addButton} self-center`}>{busy ? "Loading…" : "More posts"}</button>}
  </div>;
}

export function RichEditor({ rich, maxReplies, problem, upload, imageUrl, loadPosts, onChange, onClose }: {
  rich: Rich; maxReplies: number; problem: string; upload: ((file: File) => Promise<Asset>) | null; imageUrl: (id: string) => string;
  loadPosts: (after?: string) => Promise<{ posts: Post[]; after: string | null }>;
  /** Takes an updater: a card's upload can finish after other fields changed. */
  onChange: (update: (rich: Rich) => Rich) => void; onClose: () => void;
}) {
  const label = MENU.find((x) => x.type === rich.type)!.label;
  const patch = (key: number, change: Partial<CardDraft>) => onChange((r) => (r.type === "carousel" ? { ...r, cards: r.cards.map((c) => (c.key === key ? { ...c, ...change } : c)) } : r));
  return <section aria-label={label} className="flex flex-col gap-2 rounded-2xl border border-[var(--op-line-3)] bg-[var(--op-panel)] p-3">
    <div className="flex items-center justify-between gap-2"><span className="text-[13px] font-semibold text-[var(--op-ink)]">{label}</span><button type="button" aria-label="Back to a plain reply" onClick={onClose} className={iconButton}><X size={16} /></button></div>
    {rich.type === "quick_replies" && <div className="flex flex-wrap items-center gap-1.5">
      {rich.titles.map((t, i) => <span key={i} className="flex w-[180px] items-center gap-1">
        <input aria-label={`Reply ${i + 1}`} placeholder={`Reply ${i + 1}`} maxLength={20} value={t} onChange={(e) => onChange(() => ({ ...rich, titles: swap(rich.titles, i, e.target.value) }))} className={field} />
        <button type="button" aria-label={`Remove reply ${i + 1}`} disabled={rich.titles.length === 1} onClick={() => onChange(() => ({ ...rich, titles: drop(rich.titles, i) }))} className={iconButton}><X size={14} /></button>
      </span>)}
      {rich.titles.length < maxReplies && <button type="button" onClick={() => onChange(() => ({ ...rich, titles: [...rich.titles, ""] }))} className={`${addButton} self-center`}><Plus size={13} />Add reply</button>}
    </div>}
    {rich.type === "buttons" && <ButtonFields buttons={rich.buttons} least={1} onChange={(buttons) => onChange(() => ({ ...rich, buttons }))} />}
    {rich.type === "carousel" && <div className="flex max-h-[380px] items-start gap-2 overflow-auto pb-1">
      {rich.cards.map((card, i) => <CardFields key={card.key} card={card} at={i} removable={rich.cards.length > 1} upload={upload} imageUrl={imageUrl} onChange={(change) => patch(card.key, change)} onRemove={() => onChange(() => ({ ...rich, cards: drop(rich.cards, i) }))} />)}
      {rich.cards.length < MAX_CARDS && <button type="button" onClick={() => onChange(() => ({ ...rich, cards: [...rich.cards, newCard()] }))} className={`${addButton} flex-none self-center`}><Plus size={13} />Add card</button>}
    </div>}
    {rich.type === "post" && <PostPicker picked={rich.post ? [rich.post.id] : []} load={loadPosts} onPick={(post) => onChange(() => ({ type: "post", post }))} />}
    <p className="m-0 text-xs text-[var(--op-muted)]">{problem || (rich.type === "buttons" || rich.type === "carousel" ? "Ready to send. A button without a link sends its label back as their reply." : "Ready to send")}</p>
  </section>;
}

export type SentCard = { title: string; subtitle?: string; url?: string | null; asset_id?: string | null; buttons?: { title: string; url?: string | null }[] };

/** A sent carousel, in the thread. */
export function SentCards({ cards, imageUrl }: { cards: SentCard[]; imageUrl: (id: string) => string | null }) {
  return <div className="flex max-w-full gap-1.5 overflow-x-auto">
    {cards.map((card, i) => {
      const image = card.asset_id ? imageUrl(card.asset_id) : null;
      return <div key={i} className="flex w-[210px] flex-none flex-col overflow-hidden rounded-md bg-[var(--wa-code)]">
        {image && <img src={image} alt="" loading="lazy" className="block h-32 w-full object-cover" />}
        <div className="flex-1 px-2.5 py-2">
          <div className="text-[13.5px] font-semibold break-words">{card.title}</div>
          {card.subtitle && <div className="text-xs break-words opacity-75">{card.subtitle}</div>}
          {card.url && <a href={card.url} target="_blank" rel="noreferrer" className="block truncate text-xs text-current underline opacity-75">{card.url}</a>}
        </div>
        {card.buttons?.map((b, j) => <span key={j} className="flex items-center justify-center gap-1.5 border-t border-[var(--wa-line)] px-2 py-2 text-[13px] font-medium text-[var(--wa-action)]">{b.url && <ExternalLink size={12} />}{b.title}</span>)}
      </div>;
    })}
  </div>;
}
