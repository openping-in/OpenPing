import { createFileRoute, useNavigate, useRouterState } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { toast } from "sonner"

import { PageHeader, outlineBtn } from "@/components/op"
import { API } from "@/lib/api"

import { Segmented } from "../templates/-form-parts"
import { SdkTab } from "./-sdk-tab"
import { SendTab } from "./-send-tab"
import { TokensSheet, type ApiToken, type TokenScope } from "./-tokens-sheet"

export const Route = createFileRoute("/dashboard/developers/")({ component: Developers })

const TABS = [{ id: "", label: "Send messages" }, { id: "sdks", label: "SDKs" }]

function Developers() {
  const navigate = useNavigate()
  const [tokens, setTokens] = useState<ApiToken[] | null>(null)
  const [scopes, setScopes] = useState<TokenScope[]>([])
  const loadTokens = () =>
    fetch(`${API}/auth/tokens`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        setTokens(d.tokens)
        setScopes(d.scopes)
      })
      .catch(() => {
        toast.error("Couldn’t load your access tokens")
      })
  useEffect(() => {
    loadTokens()
  }, [])

  // In the address, so the top-bar search and other pages can link to a tab or the tokens.
  const hash = useRouterState({ select: (s) => s.location.hash })
  const [tab, setTab] = useState("")
  if (hash !== tab && TABS.some((t) => t.id === hash)) setTab(hash)
  const show = (next: string) => navigate({ to: "/dashboard/developers", hash: next, replace: true })

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6 max-sm:px-4 max-sm:pt-5">
      <PageHeader title="Developers" subtitle="Let your own software send WhatsApp messages.">
        <a href={`https://openping.in/docs/${tab === "sdks" ? "api" : "send-api"}`} target="_blank" rel="noreferrer" className={outlineBtn}>Read the docs</a>
        <button type="button" onClick={() => show("tokens")} className={outlineBtn}>Access tokens</button>
      </PageHeader>
      <div className="self-start">
        <Segmented label="Show" value={tab} options={TABS} onChange={show} />
      </div>
      {/* Hidden, not removed: a new token and a running test survive a look at the SDKs. */}
      <div hidden={tab === "sdks"}><SendTab onTokenMade={loadTokens} /></div>
      {tab === "sdks" && <SdkTab onTokens={() => show("tokens")} />}
      {hash === "tokens" && tokens && <TokensSheet tokens={tokens} scopes={scopes} startWith={tab === "sdks" ? "sdk" : "send"} onChanged={loadTokens} onClose={() => show(tab)} />}
    </div>
  )
}
