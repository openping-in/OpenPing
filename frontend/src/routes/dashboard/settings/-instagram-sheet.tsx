import { useEffect, useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import { Badge, Field, FormCard, Sheet, SheetSave, field, sheetCancelBtn } from "./-parts"
import { CopyRow } from "./-whatsapp-sheet"

export type InstagramAccount = {
  id: string; username: string | null; external_id: string; status: "active" | "reconnect"
  webhook_url: string; webhook_verify_token: string | null
}

export function InstagramSheet({ accounts, readOnly = false, onClose, onChanged }: {
  accounts: InstagramAccount[]; readOnly?: boolean; onClose: () => void; onChanged: () => void
}) {
  const [token, setToken] = useState("")
  const [secret, setSecret] = useState("")
  const [shown, setShown] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const [noComments, setNoComments] = useState("")
  const ready = token.trim().length >= 20 && secret.trim().length >= 16

  async function connect() {
    if (!ready || busy) return
    setError("")
    setBusy(true)
    try {
      const res = await fetch(`${API}/instagram/accounts`, {
        method: "POST", credentials: "include", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ access_token: token.trim(), app_secret: secret.trim() }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) return setError(formatError(data.detail, "Could not connect this account"))
      toast.success(`Connected @${data.username}. Now paste the webhook details into Meta.`)
      setNoComments(data.comments === false ? data.username : "")
      setToken("")
      setSecret("")
      onChanged()
    } catch {
      setError("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  async function disconnect(account: InstagramAccount) {
    if (!(await confirmAction(`Disconnect @${account.username}?`, "New messages stop arriving here. Past chats and contacts stay, and you can connect it again any time.", "Disconnect", { danger: true }))) return
    setBusy(true)
    try {
      const res = await fetch(`${API}/instagram/accounts/${account.id}`, { method: "DELETE", credentials: "include" })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) toast.error(formatError(data.detail, "Could not disconnect"))
      else toast.success("Instagram was disconnected.")
      onChanged()
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  const input = `${field} font-mono !text-[13px]`
  return (
    <Sheet
      title="Instagram"
      sub="Messages to these accounts arrive in your inbox, beside WhatsApp."
      onRequestClose={onClose}
      onEnter={connect}
      footer={
        <>
          <button type="button" onClick={onClose} className={sheetCancelBtn}>Done</button>
          {!readOnly && <SheetSave enabled={ready} busy={busy} onClick={connect}>{busy ? "Checking with Meta…" : "Connect account"}</SheetSave>}
        </>
      }
    >
      {accounts.map((a) => (
        <FormCard key={a.id} className="py-1">
          <div className="flex items-center gap-3 border-b border-[var(--op-line-2)] py-2.5">
            <span className="min-w-0 flex-1 truncate text-[15px] font-semibold">@{a.username ?? a.external_id}</span>
            <Badge tone={a.status === "active" ? "ok" : "warn"}>{a.status === "active" ? "Connected" : "Reconnect"}</Badge>
          </div>
          {a.status !== "active" && <p role="status" className="m-0 py-2.5 text-[13px] text-[var(--op-warn)]">Meta no longer accepts this account’s token. Paste a new one below to receive and reply again.</p>}
          {!readOnly && <CopyRow label="Webhook URL" where="Paste into Meta" value={a.webhook_url} />}
          {!readOnly && a.webhook_verify_token && <CopyRow label="Verify token" where="Paste into Meta" value={a.webhook_verify_token} shown={shown === a.id} onToggle={() => setShown((s) => (s === a.id ? "" : a.id))} />}
          {a.status === "active" && <ChatStarters account={a} readOnly={readOnly} />}
          {!readOnly && <button type="button" onClick={() => disconnect(a)} disabled={busy} className="min-h-10 cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-[#D70015] disabled:opacity-50">Disconnect</button>}
        </FormCard>
      ))}
      {!accounts.length && readOnly && <p className="m-0 text-[13px] text-[var(--op-muted)]">No Instagram account is connected yet.</p>}
      {!readOnly && (
        <FormCard className="flex flex-col gap-3">
          <h3 className="m-0 text-sm font-semibold">{accounts.length ? "Connect another, or replace a token" : "Connect an account"}</h3>
          <p className="m-0 text-xs leading-normal text-[var(--op-muted)]">In your Meta app, open Instagram → API setup with Instagram login. Add your professional account there and generate its token.</p>
          <p className="m-0 text-xs leading-normal text-[var(--op-muted)]">
            For flows, the app also needs the <code>instagram_business_manage_comments</code> permission before you generate the token, and the webhook fields <code>comments</code>, <code>messaging_referral</code> and <code>message_echoes</code>. The last one tells flows to stop when your team replies in the Instagram app. Comments reach apps in Live mode only.
          </p>
          <Field label="Access token" hint="From “Generate access tokens”. It is renewed for you.">
            <input type="password" value={token} onChange={(e) => setToken(e.target.value.slice(0, 1000))} placeholder="IGAA…" autoComplete="off" spellCheck={false} className={input} />
          </Field>
          <Field label="Instagram app secret" hint="At the top of the same page. It proves that messages really come from Meta.">
            <input type="password" value={secret} onChange={(e) => setSecret(e.target.value.slice(0, 300))} placeholder="••••••••••••••••" autoComplete="off" spellCheck={false} className={input} />
          </Field>
        </FormCard>
      )}
      {noComments && (
        <p role="alert" className="m-0 rounded-2xl bg-[var(--op-warn-bg)] px-4 py-3 text-[13px] leading-normal text-[var(--op-warn)]">
          @{noComments} is connected for messages, but Meta didn’t allow comments, and may not report replies your team types in the Instagram app. Add the instagram_business_manage_comments permission in your Meta app, generate a new token and connect again.
        </p>
      )}
      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
    </Sheet>
  )
}

type Starters = { questions: string[]; menu: { title: string; url: string }[] }

/** What Instagram offers people to tap in a chat: questions in a new one, and a menu in every one. */
function ChatStarters({ account, readOnly }: { account: InstagramAccount; readOnly: boolean }) {
  const [open, setOpen] = useState(false)
  const [starters, setStarters] = useState<Starters | null>(null)
  const [error, setError] = useState("")
  const [busy, setBusy] = useState(false)
  useEffect(() => {
    if (!open) return
    let gone = false
    fetch(`${API}/instagram/accounts/${account.id}/starters`, { credentials: "include" })
      .then(async (res) => {
        const data = await res.json().catch(() => ({}))
        if (gone) return
        if (res.ok) setStarters(data)
        else setError(formatError(data.detail, "Could not load them from Instagram"))
      })
      .catch(() => !gone && setError("Could not reach the server"))
    return () => { gone = true }
  }, [open, account.id])

  async function save() {
    if (!starters) return
    setError("")
    setBusy(true)
    try {
      const res = await fetch(`${API}/instagram/accounts/${account.id}/starters`, {
        method: "PUT", credentials: "include", headers: { "Content-Type": "application/json" }, body: JSON.stringify(starters),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) return setError(formatError(data.detail, "Could not save them"))
      setStarters(data)
      toast.success("Saved. Instagram can take a few minutes to show them.")
    } catch {
      setError("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  const link = "cursor-pointer self-start border-0 bg-transparent p-0 text-[13px] font-semibold text-[var(--op-rust)] disabled:opacity-50"
  const row = "flex items-center gap-2"
  const change = (patch: Partial<Starters>) => setStarters((old) => old && { ...old, ...patch })
  return (
    <div className="flex flex-col gap-2.5 border-b border-[var(--op-line-2)] py-2.5">
      <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex cursor-pointer items-center justify-between gap-2 border-0 bg-transparent p-0 text-left">
        <span className="flex flex-col"><span className="text-[13px] font-semibold">Questions and menu in the chat</span><span className="text-[11px] text-[var(--op-muted)]">A tap arrives as a message, so a flow with that keyword answers it.</span></span>
        <span aria-hidden="true" className="text-[var(--op-muted)]">{open ? "−" : "+"}</span>
      </button>
      {open && !starters && !error && <span className="text-xs text-[var(--op-muted)]">Loading from Instagram…</span>}
      {open && starters && (
        <fieldset disabled={readOnly || busy} className="m-0 flex min-w-0 flex-col gap-2 border-0 p-0">
          <span className="text-xs font-semibold text-[var(--op-ink-2)]">Questions, shown when someone opens a new chat</span>
          {starters.questions.map((q, i) => (
            <span key={i} className={row}>
              <input aria-label={`Question ${i + 1}`} value={q} maxLength={80} placeholder="What are your prices?" onChange={(e) => change({ questions: starters.questions.map((x, j) => (j === i ? e.target.value : x)) })} className={field} />
              {!readOnly && <button type="button" aria-label={`Remove question ${i + 1}`} onClick={() => change({ questions: starters.questions.filter((_, j) => j !== i) })} className={link}>Remove</button>}
            </span>
          ))}
          {!readOnly && starters.questions.length < 4 && <button type="button" onClick={() => change({ questions: [...starters.questions, ""] })} className={link}>+ Add question</button>}
          <span className="mt-1 text-xs font-semibold text-[var(--op-ink-2)]">Menu, always there. An item with a link opens it</span>
          {starters.menu.map((m, i) => {
            const set = (patch: Partial<Starters["menu"][number]>) => change({ menu: starters.menu.map((x, j) => (j === i ? { ...x, ...patch } : x)) })
            return (
              <span key={i} className={row}>
                <input aria-label={`Menu item ${i + 1}`} value={m.title} maxLength={30} placeholder="Track my order" onChange={(e) => set({ title: e.target.value })} className={field} />
                <input aria-label={`Menu item ${i + 1} link`} value={m.url} maxLength={2000} inputMode="url" placeholder="Link (optional)" onChange={(e) => set({ url: e.target.value })} className={field} />
                {!readOnly && <button type="button" aria-label={`Remove menu item ${i + 1}`} onClick={() => change({ menu: starters.menu.filter((_, j) => j !== i) })} className={link}>Remove</button>}
              </span>
            )
          })}
          {!readOnly && starters.menu.length < 5 && <button type="button" onClick={() => change({ menu: [...starters.menu, { title: "", url: "" }] })} className={link}>+ Add menu item</button>}
          {!readOnly && <button type="button" onClick={save} className="min-h-9 cursor-pointer self-start rounded-full border-0 bg-[#C2410C] px-4 text-[13px] font-semibold text-white disabled:opacity-50">{busy ? "Saving…" : "Save to Instagram"}</button>}
        </fieldset>
      )}
      {open && error && <p role="alert" className="m-0 text-xs text-[var(--op-bad)]">{error}</p>}
    </div>
  )
}
