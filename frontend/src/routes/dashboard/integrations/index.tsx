import { createFileRoute, redirect, useNavigate } from "@tanstack/react-router"
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"

import { PageHeader, Skeleton, confirmAction } from "@/components/op"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

import { Badge, Panel, ghostBtn } from "../settings/-parts"

// What the API's Google callback puts in ?google=.
const FAILED: Record<string, string> = {
  denied: "Google wasn’t connected: the request was cancelled.",
  expired: "That connection request expired. Try again.",
  missing_access: "Google wasn’t connected: the Google Drive permission was left unticked. Try again and tick it.",
  failed: "Google didn’t finish the connection. Try again.",
}

export const Route = createFileRoute("/dashboard/integrations/")({
  validateSearch: (search: Record<string, unknown>): { google?: string } => ({
    google: typeof search.google === "string" ? search.google : undefined,
  }),
  // A preload has no user yet (see requireUser); the click runs this again.
  beforeLoad: ({ context, preload }) => {
    if (!preload && !context.user.integrations_enabled) throw redirect({ to: "/dashboard" })
  },
  component: Integrations,
})

type Connection = { id: string; connector: string; account_email: string; created_at: string }
type Overview = { configured: string[]; connections: Connection[] }

const SheetsLogo = () => (
  <svg aria-hidden="true" width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#fff" strokeWidth="1.8" strokeLinejoin="round">
    <path d="M5.5 4h13A1.5 1.5 0 0 1 20 5.5v13a1.5 1.5 0 0 1-1.5 1.5h-13A1.5 1.5 0 0 1 4 18.5v-13A1.5 1.5 0 0 1 5.5 4zM4 9.5h16M4 14.5h16M10.5 9.5V20" />
  </svg>
)

// Each connector's key matches CONNECTORS in api/app/services/integrations.py.
const CONNECTORS = [
  { key: "google_sheets", name: "Google Sheets", about: "Connect the Google accounts whose sheets you want to use in OpenPing.", color: "#188038", Logo: SheetsLogo },
]

const connectedOn = (iso: string) =>
  new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", year: "numeric", hour: "numeric", minute: "2-digit" })

function Integrations() {
  const navigate = useNavigate()
  const { google } = Route.useSearch()
  const [data, setData] = useState<Overview | null>(null)
  const [failed, setFailed] = useState(false)
  const [busy, setBusy] = useState(false)

  const load = useCallback(
    () =>
      fetch(`${API}/integrations`, { credentials: "include" })
        .then((r) => (r.ok ? r.json() : null))
        .catch(() => null)
        .then((d) => {
          setFailed(!d)
          if (d) setData(d)
        }),
    [],
  )
  useEffect(() => {
    load()
  }, [load])

  // Say how Google's screen ended once, then drop it from the URL so a reload doesn't repeat it.
  useEffect(() => {
    if (!google) return
    if (google === "connected") toast.success("Google account connected.", { id: "google" })
    else toast.error(FAILED[google] ?? FAILED.failed, { id: "google" })
    navigate({ to: "/dashboard/integrations", search: {}, replace: true })
  }, [google, navigate])

  async function connect(connector: string) {
    setBusy(true)
    try {
      const res = await fetch(`${API}/integrations/${connector}/connect`, { method: "POST", credentials: "include" })
      const body = await res.json().catch(() => ({}))
      if (res.ok) window.location.assign(body.url)
      else toast.error(formatError(body.detail, "Could not start the connection"))
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  async function disconnect(c: Connection) {
    if (!(await confirmAction(`Disconnect ${c.account_email}?`, "OpenPing deletes this connection. You can connect the account again later.", "Disconnect", { danger: true }))) return
    setBusy(true)
    try {
      const res = await fetch(`${API}/integrations/connections/${c.id}`, { method: "DELETE", credentials: "include" })
      // 404: already disconnected, which is what was asked for.
      if (!res.ok && res.status !== 404) {
        const body = await res.json().catch(() => ({}))
        toast.error(formatError(body.detail, "Could not disconnect the account"))
        return
      }
      toast.success(`Disconnected ${c.account_email}.`)
      await load()
    } catch {
      toast.error("Could not reach the server")
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6 max-sm:px-4 max-sm:pt-5">
      <PageHeader title="Integrations" subtitle="Bring data from the other tools you use into OpenPing." />

      {CONNECTORS.map(({ key, name, about, color, Logo }) => {
        const connections = data?.connections.filter((c) => c.connector === key) ?? []
        const ready = data?.configured.includes(key)
        return (
          <Panel key={key} label={name}>
            <div className="flex flex-wrap items-center gap-3.5 pb-4">
              <span className="flex size-11 flex-none items-center justify-center rounded-[14px]" style={{ background: color }}>
                <Logo />
              </span>
              <span className="flex min-w-[200px] flex-1 flex-col gap-0.5">
                <span className="flex items-center gap-2">
                  <h2 className="m-0 text-[17px] font-semibold tracking-[-0.01em]">{name}</h2>
                  {connections.length > 0 && <Badge tone="ok">{connections.length} connected</Badge>}
                </span>
                <span className="text-[13px] text-[var(--op-muted)]">{about}</span>
              </span>
              <button
                type="button"
                disabled={busy || !ready}
                onClick={() => connect(key)}
                className="min-h-11 flex-none cursor-pointer rounded-full border-0 bg-[#C2410C] px-5 text-sm font-semibold text-white disabled:cursor-not-allowed disabled:opacity-50"
              >
                {connections.length ? "Connect another" : `Connect ${name}`}
              </button>
            </div>

            {data ? (
              <>
                {!ready && (
                  <p className="m-0 mb-4 rounded-xl bg-[var(--op-warn-bg)] px-3.5 py-2.5 text-[13px] text-[var(--op-warn)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">
                    To connect accounts, set <code className="font-mono">GOOGLE_CLIENT_ID</code> and <code className="font-mono">GOOGLE_CLIENT_SECRET</code> on the API and restart it.
                  </p>
                )}
                {connections.length > 0 && (
                  <ul className="m-0 flex list-none flex-col p-0">
                    {connections.map((c) => (
                      <li key={c.id} className="flex min-h-[58px] items-center gap-3 border-t border-[var(--op-line-2)] py-2">
                        <span className="flex min-w-0 flex-1 flex-col gap-0.5">
                          <span className="truncate text-sm font-semibold">{c.account_email}</span>
                          <span className="text-xs text-[var(--op-muted)]">Connected {connectedOn(c.created_at)}</span>
                        </span>
                        <button type="button" disabled={busy} onClick={() => disconnect(c)} aria-label={`Disconnect ${c.account_email}`} className={ghostBtn}>
                          Disconnect
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </>
            ) : failed ? (
              <div className="flex items-center gap-3 border-t border-[var(--op-line-2)] py-3 text-[13px] text-[var(--op-muted)]">
                Couldn’t load your connections.
                <button type="button" onClick={load} className={ghostBtn}>Try again</button>
              </div>
            ) : (
              <Skeleton className="mb-3.5 h-9 w-full" />
            )}
          </Panel>
        )
      })}
    </div>
  )
}
