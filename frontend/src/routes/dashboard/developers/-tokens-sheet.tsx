import { useRef, useState } from "react"
import { toast } from "sonner"

import { confirmAction } from "@/components/op"
import { Checkbox } from "@/components/ui/checkbox"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import { INDIA } from "@/lib/countries"

import { FormCard, Icon, Sheet, SheetSave, field, ghostBtn, sheetCancelBtn } from "../settings/-parts"
import { Required, Segmented } from "../templates/-form-parts"
import { CodePicker } from "./-parts"

export type ApiToken = {
  id: string
  name: string
  hint: string
  scopes: string[]
  country_code: string | null
  expires_at: string | null
  last_used_at: string | null
  created_at: string
}

export type TokenScope = { key: string; label: string; description: string }

const KEY = "M7.5 10a5.5 5.5 0 1 1 0 11 5.5 5.5 0 0 1 0-11zM11.4 11.6 21 2M15.5 7.5l3 3L22 7l-3-3"

const EXPIRY = [
  { id: "30", label: "30 days" },
  { id: "90", label: "90 days" },
  { id: "365", label: "1 year" },
  { id: "", label: "Never" },
]

// What someone makes a token for, before any talk of access.
const USES = [
  { id: "send", label: "Send messages", sub: "With the API, or a link", icon: "M21 3 10 14M21 3l-7 18-4-7-7-4z" },
  { id: "sdk", label: "Use an SDK", sub: "You pick its access", icon: "M8.5 7.5 4 12l4.5 4.5M15.5 7.5 20 12l-4.5 4.5M13.5 5l-3 14" },
] as const
export type TokenUse = (typeof USES)[number]["id"]

const day = (iso: string) => new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })
const lastDay = (days: number) => day(new Date(Date.now() + days * 86_400_000).toISOString())
const expired = (t: ApiToken) => !!t.expires_at && new Date(t.expires_at).getTime() <= Date.now()

function ScopeRow({ scope, on, onChange }: { scope: TokenScope; on: boolean; onChange: (on: boolean) => void }) {
  return (
    <label className="flex cursor-pointer items-start gap-2.5 py-1">
      <Checkbox className="mt-0.5" checked={on} onCheckedChange={(next) => onChange(next === true)} />
      <span className="flex min-w-0 flex-col">
        <span className="text-[13px] font-semibold">{scope.label}</span>
        <span className="text-xs leading-[1.45] text-[var(--op-muted)]">{scope.description}</span>
      </span>
    </label>
  )
}

/** One thing at a time: the tokens there are, then the form for a new one, then the new token to copy. */
export function TokensSheet({ tokens, scopes, startWith, onChanged, onClose }: {
  tokens: ApiToken[]
  scopes: TokenScope[]
  /** What this person most likely came for. */
  startWith: TokenUse
  onChanged: () => Promise<void>
  onClose: () => void
}) {
  const [view, setView] = useState<"list" | "new">(tokens.length ? "list" : "new")
  const [name, setName] = useState("")
  const [use, setUse] = useState<TokenUse>(startWith)
  const [picked, setPicked] = useState(["contacts:read"])
  const [expiry, setExpiry] = useState("90")
  const [country, setCountry] = useState(INDIA)
  const [busy, setBusy] = useState<string | null>(null)
  // The new token, shown this once: the server keeps only its hash.
  const [made, setMade] = useState<{ name: string; token: string } | null>(null)
  const [copied, setCopied] = useState(false)
  // Set by a first try, so the form doesn't complain before anyone has typed.
  const [tried, setTried] = useState(false)
  const [error, setError] = useState("")
  const nameInput = useRef<HTMLInputElement>(null)
  const noName = tried && !name.trim()
  const access = use === "send" ? ["send"] : picked
  const noAccess = tried && !access.length
  const sends = access.includes("send")
  const label = (key: string) => scopes.find((s) => s.key === key)?.label ?? key
  const toggle = (key: string) => (on: boolean) => setPicked((now) => (on ? [...now, key] : now.filter((k) => k !== key)))

  function start() {
    setName("")
    setUse(startWith)
    setPicked(["contacts:read"])
    setTried(false)
    setError("")
    setView("new")
  }

  async function leave(next: () => void) {
    if (made && !copied && !(await confirmAction("Copied your token?", "You won’t be able to see it again after closing this.", "Close", { cancel: "Go back" }))) return
    next()
  }

  async function create() {
    if (busy) return
    setTried(true)
    if (!name.trim()) return nameInput.current?.focus()
    if (!access.length) return
    setError("")
    setBusy("create")
    try {
      const res = await fetch(`${API}/auth/tokens`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ name: name.trim(), scopes: access, expires_in_days: Number(expiry) || null, country_code: sends ? country.dial : null }),
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        setError(formatError(data.detail, "Could not create the token"))
        return
      }
      setCopied(false)
      setMade({ name: data.name, token: data.token })
      await onChanged()
    } catch {
      setError("Could not reach the server")
    } finally {
      setBusy(null)
    }
  }

  async function revoke(t: ApiToken) {
    if (!(await confirmAction(`Revoke ${t.name}?`, "Anything using this token stops working right away. This can’t be undone.", "Revoke", { danger: true }))) return
    setBusy(t.id)
    try {
      const res = await fetch(`${API}/auth/tokens/${t.id}`, { method: "DELETE", credentials: "include" })
      // 404: already revoked, which is what was asked for.
      if (!res.ok && res.status !== 404) {
        const data = await res.json().catch(() => ({}))
        toast.error(formatError(data.detail, "Could not revoke the token"))
        return
      }
      toast.success(`Revoked ${t.name}.`)
      await onChanged()
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(null)
    }
  }

  if (made) {
    const copy = () => navigator.clipboard.writeText(made.token).then(() => setCopied(true), () => toast.error("Couldn’t copy. Select it and copy by hand."))
    const done = () => {
      setMade(null)
      setView("list")
    }
    return (
      <Sheet
        title="Your new token"
        sub="Copy it now and keep it somewhere safe. For your security, we can’t show it again."
        onRequestClose={() => leave(onClose)}
        footer={
          <>
            <button type="button" onClick={() => leave(done)} className={sheetCancelBtn}>Done</button>
            <SheetSave enabled onClick={copy}>{copied ? "Copied ✓" : "Copy token"}</SheetSave>
          </>
        }
      >
        <FormCard className="flex flex-col gap-2">
          <span className="text-[13px] font-semibold">{made.name}</span>
          <code aria-label="Token" className="block rounded-xl bg-[var(--op-chip)] px-3 py-2.5 font-mono text-[13px] leading-[1.6] break-all text-[var(--op-ink)] select-all">{made.token}</code>
        </FormCard>
        <p className="m-0 text-xs leading-[1.45] text-[var(--op-muted)]">
          Put it in your software where it asks for a token or API key. In a request, it goes in the header <code className="rounded bg-[var(--op-chip)] px-1 font-mono">Authorization: Bearer</code>. Lost it? Revoke it and make a new one.
        </p>
      </Sheet>
    )
  }

  if (view === "list") {
    return (
      <Sheet
        title="Access tokens"
        sub="A token is like a password for your software. It lets your software use OpenPing as you."
        onRequestClose={onClose}
        footer={
          <>
            <button type="button" onClick={onClose} className={sheetCancelBtn}>Close</button>
            <SheetSave enabled onClick={start}>New token</SheetSave>
          </>
        }
      >
        {tokens.length > 0 ? (
          <ul className="m-0 flex list-none flex-col rounded-2xl bg-[var(--op-card)] px-4 py-1 shadow-[inset_0_0_0_1px_var(--op-line)]">
              {tokens.map((t) => (
                <li key={t.id} className="flex items-center gap-3 border-b border-[var(--op-line-2)] py-2.5 last:border-b-0">
                  <span className="flex size-9 flex-none items-center justify-center rounded-xl bg-[var(--op-chip)] text-[var(--op-ink-2)]">
                    <Icon d={KEY} size={17} width={1.8} />
                  </span>
                  <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <span className="truncate text-sm font-semibold">{t.name}</span>
                    <span className="text-xs leading-[1.45] text-[var(--op-muted)]">
                      <span className="font-mono">{t.hint}…</span>
                      {" · "}{t.last_used_at ? `used ${day(t.last_used_at)}` : "never used"}
                      {" · "}{!t.expires_at ? "never expires" : expired(t) ? "expired" : `expires ${day(t.expires_at)}`}
                    </span>
                    <span className="text-xs leading-[1.45] text-[var(--op-muted)]">{t.scopes.map(label).join(", ") || "No access"}{t.country_code && ` · adds +${t.country_code}`}</span>
                  </span>
                  <button type="button" disabled={busy !== null} onClick={() => revoke(t)} className={ghostBtn}>Revoke</button>
                </li>
              ))}
          </ul>
        ) : (
          <p className="m-0 text-[13px] text-[var(--op-muted)]">You have no tokens. Make one to connect your software.</p>
        )}
      </Sheet>
    )
  }

  return (
    <Sheet
      title="New token"
      sub="A token is like a password for your software. You copy it on the next screen."
      onRequestClose={onClose}
      onEnter={create}
      footer={
        <>
          <button type="button" onClick={tokens.length ? () => setView("list") : onClose} className={sheetCancelBtn}>{tokens.length ? "Back" : "Cancel"}</button>
          <SheetSave enabled busy={busy === "create"} onClick={create}>{busy === "create" ? "Creating…" : "Create token"}</SheetSave>
        </>
      }
    >
      <FormCard className="flex flex-col gap-4">
        <label className="flex flex-col gap-1.5">
          <span className="text-xs font-semibold text-[var(--op-ink-2)]">Name<Required /></span>
          <input ref={nameInput} autoFocus value={name} onChange={(e) => setName(e.target.value.slice(0, 100))} placeholder="e.g. Order updates" autoComplete="off" aria-required="true" aria-invalid={noName} aria-describedby="token-name-hint" className={`${field} ${noName ? "shadow-[inset_0_0_0_1.5px_var(--op-bad)]! focus-visible:shadow-[inset_0_0_0_1.5px_var(--op-bad)]!" : ""}`} />
          <span id="token-name-hint" role={noName ? "alert" : undefined} className={`text-xs leading-snug ${noName ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}`}>{noName ? "Give the token a name." : "Only you see this. It helps you tell your tokens apart."}</span>
        </label>
        <div className="flex flex-col gap-1.5">
          <span className="text-xs font-semibold text-[var(--op-ink-2)]">What will you use it for?</span>
          <div role="radiogroup" aria-label="What will you use it for?" className="grid grid-cols-2 gap-2 max-sm:grid-cols-1">
            {USES.map((u) => {
              const on = use === u.id
              return (
                <button
                  key={u.id}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => setUse(u.id)}
                  className={`flex cursor-pointer items-center gap-2.5 rounded-xl border p-2.5 text-left ${on ? "border-[#C2410C] bg-[var(--op-peach-2)]" : "border-[var(--op-line)] bg-transparent hover:border-[var(--op-line-3)]"}`}
                >
                  <span className={`flex size-9 flex-none items-center justify-center rounded-[10px] ${on ? "bg-[#C2410C] text-white" : "bg-[var(--op-chip)] text-[var(--op-ink)]"}`}><Icon d={u.icon} size={17} width={1.8} /></span>
                  <span className="flex min-w-0 flex-col gap-0.5">
                    <span className={`text-[13px] font-semibold ${on ? "text-[var(--op-rust)]" : "text-[var(--op-ink)]"}`}>{u.label}</span>
                    <span className="text-xs leading-snug text-[var(--op-muted)]">{u.sub}</span>
                  </span>
                </button>
              )
            })}
          </div>
          {use === "send" && <span className="text-xs leading-snug text-[var(--op-muted)]">It can only send templates and check if they arrived. It can’t open your contacts or chats.</span>}
        </div>
        {use === "sdk" && (
          <div role="group" aria-label="What it can do" className="flex flex-col gap-1.5">
            <span className="text-xs font-semibold text-[var(--op-ink-2)]">What it can do<Required /></span>
            <span role={noAccess ? "alert" : undefined} className={`text-xs leading-snug ${noAccess ? "text-[var(--op-bad)]" : "text-[var(--op-muted)]"}`}>{noAccess ? "Pick at least one." : "Pick only what your code needs."}</span>
            {scopes.map((s) => <ScopeRow key={s.key} scope={s} on={picked.includes(s.key)} onChange={toggle(s.key)} />)}
          </div>
        )}
        {sends && (
          <div className="flex flex-col gap-1.5">
            <CodePicker country={country} onPick={setCountry} input={`${field} cursor-pointer`} labelCls="flex flex-col gap-1.5 text-xs font-semibold text-[var(--op-ink-2)]" />
            <span className="text-xs leading-snug text-[var(--op-muted)]">If a phone number has no country code, we add +{country.dial}.</span>
          </div>
        )}
        <div className="flex flex-col gap-1.5">
          <span className="text-xs font-semibold text-[var(--op-ink-2)]">Expires</span>
          <div className="self-start">
            <Segmented label="Expires" options={EXPIRY} value={expiry} onChange={setExpiry} />
          </div>
          <span className="text-xs leading-snug text-[var(--op-muted)]">{expiry ? `It stops working on ${lastDay(Number(expiry))}. Make a new one before then.` : "It works until you revoke it."}</span>
        </div>
        {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
      </FormCard>
    </Sheet>
  )
}
