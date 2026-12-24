import { useState } from "react"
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
          {!readOnly && <button type="button" onClick={() => disconnect(a)} disabled={busy} className="min-h-10 cursor-pointer border-0 bg-transparent p-0 text-[13px] font-semibold text-[#D70015] disabled:opacity-50">Disconnect</button>}
        </FormCard>
      ))}
      {!accounts.length && readOnly && <p className="m-0 text-[13px] text-[var(--op-muted)]">No Instagram account is connected yet.</p>}
      {!readOnly && (
        <FormCard className="flex flex-col gap-3">
          <h3 className="m-0 text-sm font-semibold">{accounts.length ? "Connect another, or replace a token" : "Connect an account"}</h3>
          <p className="m-0 text-xs leading-normal text-[var(--op-muted)]">In your Meta app, open Instagram → API setup with Instagram login. Add your professional account there and generate its token.</p>
          <Field label="Access token" hint="From “Generate access tokens”. OpenPing renews it for you.">
            <input type="password" value={token} onChange={(e) => setToken(e.target.value.slice(0, 1000))} placeholder="IGAA…" autoComplete="off" spellCheck={false} className={input} />
          </Field>
          <Field label="Instagram app secret" hint="At the top of the same page. It proves that messages really come from Meta.">
            <input type="password" value={secret} onChange={(e) => setSecret(e.target.value.slice(0, 300))} placeholder="••••••••••••••••" autoComplete="off" spellCheck={false} className={input} />
          </Field>
        </FormCard>
      )}
      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
    </Sheet>
  )
}
