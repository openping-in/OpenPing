import { Link } from "@tanstack/react-router"
import { useEffect, useRef, useState } from "react"

import { Skeleton } from "@/components/op"
import { TemplatePreview } from "@/components/template-preview"
import { Button } from "@/components/ui/button"
import { Dropdown } from "@/components/ui/dropdown"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"
import { INDIA } from "@/lib/countries"
import { type Filled, type SendVariables, blanks, exampleValues, getRequest, postRequest, sendBody, withPlaceholders } from "@/lib/send-request"
import type { TemplateComponents } from "@/lib/template-preview"

import { Extra, Section, Segmented, hintCls, labelCls } from "../templates/-form-parts"
import { Code, CodePicker, Columns } from "./-parts"

type Sendable = { id: string; name: string; language: string; category: string; sendable: boolean; components: TemplateComponents; variables: SendVariables }
type Upload = { media_id: string; filename: string }
type Test = { id?: string; state: string; error?: string | null }

const titleCase = (text: string) => text.charAt(0) + text.slice(1).toLowerCase()
const wait = (ms: number) => new Promise((done) => setTimeout(done, ms))
const ACCEPT: Record<string, string> = { IMAGE: "image/jpeg,image/png", VIDEO: "video/mp4,video/3gpp", DOCUMENT: "application/pdf" }

// How far a message got, from GET /send/{id}'s state.
const REACHED: Record<string, number> = { QUEUED: 0, IN_FLIGHT: 0, ACCEPTED: 1, SENT: 1, DELIVERED: 2, READ: 2 }
const WATCH_SECONDS = 60

async function call(path: string, init?: RequestInit) {
  const res = await fetch(`${API}${path}`, { credentials: "include", ...init }).catch(() => null)
  if (!res) throw new Error("Could not reach the server")
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(formatError(data.detail, "Something went wrong. Try again."))
  return data
}

function Result({ test, watching }: { test: Test; watching: boolean }) {
  if (test.error || test.state === "FAILED") {
    return <p role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3.5 py-3 text-sm text-[var(--op-bad)]"><strong>Not sent.</strong> {test.error || "WhatsApp refused it."}</p>
  }
  const reached = REACHED[test.state] ?? 0
  return (
    <div role="status" className="flex flex-col gap-2.5 rounded-xl bg-[var(--op-chip)] px-3.5 py-3">
      <ol className="m-0 flex list-none flex-wrap items-center gap-x-5 gap-y-2 p-0">
        {["Accepted", "Sent", "Delivered"].map((name, i) => (
          <li key={name} className={`flex items-center gap-2 text-sm font-medium ${i <= reached ? "text-[var(--op-ok)]" : "text-[var(--op-muted)]"}`}>
            <span aria-hidden="true" className={`flex size-5 items-center justify-center rounded-full text-[11px] ${i <= reached ? "bg-[var(--op-ok-bg)] shadow-[inset_0_0_0_1px_var(--op-ok-line)]" : `shadow-[inset_0_0_0_1.5px_var(--op-line-3)] ${watching && i === reached + 1 ? "animate-pulse" : ""}`}`}>{i <= reached ? "✓" : ""}</span>
            {name}
          </li>
        ))}
      </ol>
      <p className="m-0 text-xs text-[var(--op-muted)]">
        {reached === 2 ? "It works. Now use the same request in your software." : watching ? "Watching where it is…" : "It hasn’t arrived yet. The phone may be off. You can also see it in your inbox."}
      </p>
    </div>
  )
}

export function SendTab({ onTokenMade }: { onTokenMade: () => void }) {
  const [templates, setTemplates] = useState<Sendable[] | null>(null)
  const [failed, setFailed] = useState("")
  const [picked, setPicked] = useState("")
  const [typed, setTyped] = useState<Record<string, Filled>>({})
  const [file, setFile] = useState<Upload | null>(null)
  const [fileError, setFileError] = useState("")
  const [phone, setPhone] = useState("")
  const [busy, setBusy] = useState<"" | "upload" | "send" | "token">("")
  const [test, setTest] = useState<Test | null>(null)
  const [watching, setWatching] = useState(false)
  const [how, setHow] = useState<"POST" | "GET">("POST")
  const [country, setCountry] = useState(INDIA)
  const [token, setToken] = useState("")
  const [tokenDial, setTokenDial] = useState("")
  const [tokenError, setTokenError] = useState("")
  // The test being watched; a newer one, or leaving the page, ends the older watch.
  const watch = useRef(0)
  const picker = useRef<HTMLInputElement>(null)

  useEffect(() => {
    call("/broadcasts/templates")
      .then((d: { templates: Sendable[] }) => setTemplates(d.templates.filter((t) => t.sendable && !t.variables.products?.min)))
      .catch((e: Error) => setFailed(e.message))
    return () => {
      watch.current = -1
    }
  }, [])

  if (failed) return <p role="alert" className="m-0 text-sm text-destructive">Couldn’t load your templates. {failed}</p>
  if (!templates) return <Skeleton className="h-72 w-full rounded-[22px]!" />
  const template = templates.find((t) => t.id === picked) ?? templates[0]
  if (!template) {
    return (
      <Section n={1} title="Make a template first" sub="WhatsApp only lets software send messages it has approved. Write one, wait for approval, then come back here.">
        <Button asChild className="justify-self-start"><Link to="/dashboard/templates/new">Create a template</Link></Button>
      </Section>
    )
  }

  const { variables } = template
  const fields = blanks(variables)
  const filled = typed[template.id] ?? exampleValues(variables, template.components)
  const type = (key: string, value: string) => setTyped((all) => ({ ...all, [template.id]: { ...filled, [key]: value } }))
  const section = (name: string) => Object.fromEntries(Object.entries(filled).filter(([k, v]) => k.startsWith(`${name}.`) && v).map(([k, v]) => [k.slice(name.length + 1), v]))

  const digits = phone.replace(/\D/g, "")
  const missing = fields.find((f) => !f.optional && !filled[f.key]?.trim() && !(f.key === "header.link" && file))
  const hint = missing ? `Step 1 still needs this: ${missing.label.toLowerCase()}.` : digits.length < 7 ? "Use your own number. This sends a real WhatsApp message." : "This sends a real WhatsApp message to this number."

  const base = new URL(API, window.location.origin).href
  const shown = withPlaceholders(variables, filled)
  // A number the token would read as another country's is written out in full.
  const to = !phone.trim() ? "PHONE_NUMBER" : token && tokenDial !== country.dial && !/^\s*(\+|00)/.test(phone) ? `+${country.dial}${digits.replace(/^0/, "")}` : phone.trim()
  const request = (how === "POST" ? postRequest : getRequest)(base, token || "op_pat_your_token", to, template.id, shown)
  const check = how === "POST"
    ? `curl "${base}/send/MESSAGE_ID" -H "Authorization: Bearer ${token || "op_pat_your_token"}"`
    : `${base}/send/MESSAGE_ID?token=${token || "op_pat_your_token"}`

  function pick(id: string) {
    setPicked(id)
    setFile(null)
    setFileError("")
    setTest(null)
    watch.current += 1
    setWatching(false)
  }

  async function upload(chosen: File) {
    setBusy("upload")
    setFileError("")
    try {
      const form = new FormData()
      form.append("file", chosen)
      const made = await call("/broadcasts/media", { method: "POST", body: form })
      if (made.media_type !== variables.header.format?.toLowerCase()) throw new Error("This template needs another kind of file")
      setFile({ media_id: made.media_id, filename: made.filename })
    } catch (e) {
      setFileError((e as Error).message)
    } finally {
      setBusy("")
    }
  }

  async function send() {
    if (busy || missing || digits.length < 7) return
    const mine = ++watch.current
    setBusy("send")
    setTest(null)
    try {
      const values = file && !filled["header.link"]?.trim() ? { ...filled, "header.media_id": file.media_id, "header.filename": file.filename } : filled
      const sent = await call("/send", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...sendBody(phone.trim(), template.id, values), country_code: country.dial }) })
      setTest({ id: sent.message_id, state: sent.state })
      setBusy("")
      setWatching(true)
      for (let s = 0; s < WATCH_SECONDS; s += 2) {
        await wait(2000)
        if (watch.current !== mine) return
        // One missed check isn't a failed message.
        const now: Test | null = await call(`/send/${sent.message_id}`).catch(() => null)
        if (watch.current !== mine) return
        if (now) setTest({ id: sent.message_id, state: now.state, error: now.error })
        if (now && ["DELIVERED", "READ", "FAILED"].includes(now.state)) break
      }
    } catch (e) {
      if (watch.current === mine) setTest({ state: "FAILED", error: (e as Error).message })
    }
    if (watch.current === mine) {
      setBusy("")
      setWatching(false)
    }
  }

  async function makeToken() {
    setBusy("token")
    setTokenError("")
    try {
      const made = await call("/auth/tokens", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "Send API", scopes: ["send"], expires_in_days: null, country_code: country.dial }),
      })
      setToken(made.token)
      setTokenDial(country.dial)
      onTokenMade()
    } catch (e) {
      setTokenError((e as Error).message)
    } finally {
      setBusy("")
    }
  }

  return (
    <Columns
      code={
        <Section n={3} title="Use it in your software" sub="The same message as a request. Give it to your developer, or paste it into your software.">
          <div className="grid justify-items-start gap-2">
            <Segmented label="How your software sends" value={how} onChange={setHow} options={[{ id: "POST", label: "From code (POST)" }, { id: "GET", label: "From a link (GET)" }]} />
            <p className={`m-0 ${hintCls}`}>
              {how === "POST" ? "Best for most software." : "For software that can only open a link. Anyone with the link can send, so keep it private. Opening the same link again within 60 seconds won’t send twice."}
            </p>
          </div>
          {token ? (
            <p role="status" className="m-0 rounded-xl bg-[var(--op-ok-bg)] px-3.5 py-3 text-sm text-[var(--op-ok)]"><strong className="font-medium">Your token is in the request below. Copy it now:</strong> you won’t see it again. It adds +{tokenDial} to numbers without a country code, can only send messages, and works until you revoke it.</p>
          ) : (
            <div className="flex flex-wrap items-end gap-3 rounded-xl border border-[var(--op-line)] px-3.5 py-3">
              <span className="min-w-52 flex-1 self-start">
                <span className="block text-sm font-medium">Access token</span>
                <span className={`block ${hintCls}`}>Works like a password. It adds this country code to numbers that don’t have one.</span>
              </span>
              <div className="w-28"><CodePicker country={country} onPick={setCountry} /></div>
              <Button type="button" variant="outline" onClick={makeToken} disabled={!!busy}>{busy === "token" ? "Creating…" : "Create token"}</Button>
            </div>
          )}
          {tokenError && <p role="alert" className="m-0 text-sm text-destructive">{tokenError}</p>}
          <Code label="Request" text={request} />
          <Extra title="Check if it arrived" hint="Ask with the message_id that every send answers with.">
            <p className={`m-0 ${hintCls}`}>You get SENT, DELIVERED, READ or FAILED.</p>
            <Code label="Status request" text={check} />
          </Extra>
        </Section>
      }
    >
      <Section n={1} title="Choose a message" sub="Pick an approved template. The values are examples: your software puts in the real ones each time.">
        <div className="grid items-start gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,280px)]">
          <div className="grid min-w-0 gap-4">
            <div className="grid gap-2">
              <Label htmlFor="send-template">Template</Label>
              <Dropdown
                id="send-template"
                value={template.id}
                onChange={pick}
                options={templates.map((t) => ({ value: t.id, label: t.name, hint: `${titleCase(t.category)} · ${t.language}` }))}
                menuClassName="max-h-80"
              />
            </div>
            {fields.map((f) => (
              <div key={f.key} className="grid gap-2">
                <Label htmlFor={`send-${f.key}`}>{f.label}</Label>
                <Input id={`send-${f.key}`} value={filled[f.key] ?? ""} onChange={(e) => type(f.key, e.target.value.slice(0, 1000))} placeholder={f.key === "header.link" ? "https://" : ""} autoComplete="off" />
                {f.key === "header.link" && !f.optional && (
                  <div className="flex flex-wrap items-center gap-2.5">
                    <Button type="button" variant="outline" disabled={!!busy} onClick={() => picker.current?.click()}>
                      {busy === "upload" ? "Uploading…" : file ? "Change file" : "Upload a file for the test"}
                    </Button>
                    <input ref={picker} type="file" aria-label="File for the test" accept={ACCEPT[variables.header.format ?? ""]} className="hidden" onChange={(e) => {
                      const chosen = e.target.files?.[0]
                      e.target.value = ""
                      if (chosen) void upload(chosen)
                    }} />
                    <span className={hintCls}>{file ? `${file.filename} is ready. ` : "No link yet? "}Your software still needs a link.</span>
                  </div>
                )}
              </div>
            ))}
            {fileError && <p role="alert" className="m-0 text-sm text-destructive">{fileError}</p>}
          </div>
          <div className="grid min-w-0 gap-2">
            <span className={labelCls}>Preview</span>
            <TemplatePreview components={template.components} values={{ header: section("header"), body: section("body"), media: { url: filled["header.link"], name: file?.filename } }} inbox />
          </div>
        </div>
      </Section>

      <Section n={2} title="Send a test" sub="See it on your phone before you write any code.">
        <form
          className="grid gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            void send()
          }}
        >
          <div className="grid grid-cols-[7rem_minmax(0,1fr)] items-end gap-2 sm:grid-cols-[7rem_minmax(0,1fr)_auto]">
            <CodePicker country={country} onPick={setCountry} />
            <div className="grid gap-2">
              <Label htmlFor="send-phone" className="leading-tight">Your phone number</Label>
              <Input id="send-phone" type="tel" value={phone} onChange={(e) => setPhone(e.target.value.slice(0, 24))} aria-describedby="test-hint" placeholder="98765 43210" autoComplete="tel" />
            </div>
            <Button type="submit" disabled={!!busy || !!missing || digits.length < 7} className="px-4 max-sm:col-span-2">
              {busy === "send" ? "Sending…" : test ? "Send again" : "Send test"}
            </Button>
          </div>
          <p id="test-hint" className={`m-0 ${hintCls}`}>{hint}</p>
        </form>
        {test && <Result test={test} watching={watching} />}
      </Section>
    </Columns>
  )
}
