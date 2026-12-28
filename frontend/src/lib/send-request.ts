// The Developers page's form, and the same message as a POST body, a curl command and a GET link.

export type SendVariables = {
  products?: { min: number } | null
  header: { format?: string | null; tokens: string[]; media: boolean; sample: boolean; location: boolean }
  body: { tokens: string[] }
  buttons: { index: number; label?: string; default?: string }[]
}
type Examples = { header?: { example?: unknown } | null; body?: { examples?: unknown } | null } | null

// Values by "section.key", the names GET /send takes.
export type Filled = Record<string, string>
export type Blank = { key: string; label: string; optional?: boolean }

const NAMES: Record<string, string> = { IMAGE: "picture", VIDEO: "video", DOCUMENT: "document" }

const named = (token: string) => (/^\d+$/.test(token) ? `Value ${token}` : token.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase()))

export function blanks(v: SendVariables): Blank[] {
  const file = NAMES[v.header.format ?? ""] ?? "file"
  return [
    ...(v.header.media
      ? [v.header.sample && v.header.format !== "DOCUMENT"
          ? { key: "header.link", label: `Link to another ${file} (optional)`, optional: true }
          : { key: "header.link", label: `Link to the ${file}` }]
      : []),
    ...v.header.tokens.map((t) => ({ key: `header.${t}`, label: `${named(t)} in the title` })),
    ...(v.header.location ? [{ key: "header.latitude", label: "Latitude" }, { key: "header.longitude", label: "Longitude" }] : []),
    ...v.body.tokens.map((t) => ({ key: `body.${t}`, label: named(t) })),
    ...v.buttons.map((b) => ({ key: `buttons.${b.index}`, label: b.label || `Button ${b.index + 1}` })),
  ]
}

/** The example values the template was approved with, so a test needs only a phone number. */
export function exampleValues(v: SendVariables, components: Examples): Filled {
  const filled: Filled = {}
  const put = (key: string, value: unknown) => {
    if (typeof value === "string" && value.trim()) filled[key] = value
  }
  const rows = components?.body?.examples
  const row: unknown = Array.isArray(rows) ? rows[0] : undefined
  if (Array.isArray(row)) v.body.tokens.forEach((t, i) => put(`body.${t}`, row[i]))
  if (v.header.tokens.length === 1) put(`header.${v.header.tokens[0]}`, components?.header?.example)
  for (const b of v.buttons) put(`buttons.${b.index}`, b.default)
  return filled
}

export function sendBody(to: string, templateId: string, filled: Filled) {
  const variables: Record<string, Record<string, string>> = {}
  for (const [name, value] of Object.entries(filled)) {
    if (!value.trim()) continue
    const dot = name.indexOf(".")
    const section = name.slice(0, dot)
    variables[section] = { ...variables[section], [name.slice(dot + 1)]: value.trim() }
  }
  return { to, template_id: templateId, variables }
}

/** What's typed, with something readable where a needed value is still empty. */
export function withPlaceholders(v: SendVariables, filled: Filled): Filled {
  const missing = blanks(v).filter((b) => !b.optional && !filled[b.key]?.trim())
  return { ...filled, ...Object.fromEntries(missing.map((b) => [b.key, b.key === "header.link" ? "https://example.com/your-file.pdf" : "your value"])) }
}

export function postRequest(base: string, token: string, to: string, templateId: string, filled: Filled): string {
  const json = JSON.stringify(sendBody(to, templateId, filled), null, 2).replaceAll("'", "'\\''")
  return `curl -X POST "${base}/send" \\
  -H "Authorization: Bearer ${token}" \\
  -H "Content-Type: application/json" \\
  -d '${json}'`
}

export function getRequest(base: string, token: string, to: string, templateId: string, filled: Filled): string {
  const values = Object.entries(filled).filter(([, value]) => value.trim()).map(([k, value]) => [k, value.trim()])
  // Escaped, or the + of the phone number would arrive as a space.
  const query = [["token", token], ["to", to], ["template_id", templateId], ...values]
  return `${base}/send?${query.map(([k, value]) => `${encodeURIComponent(k)}=${encodeURIComponent(value)}`).join("&")}`
}
