import { API } from "@/lib/api"
import { formatError } from "@/lib/api-error"

export type Catalog = { id: string; name: string; product_count?: number }
export type Product = {
  id: string
  name: string
  description: string
  // As Meta writes it, with the currency sign: "₹1,499.00".
  price: string
  currency: string
  image_link: string
  link: string
  availability: string
  condition: string
  brand: string
  review_status: string
}
export type ProductPage = { products: Product[]; next_cursor: string | null }

export async function catalogApi<T>(path = "", init?: RequestInit): Promise<T> {
  const res = await fetch(`${API}/catalog${path}`, { credentials: "include", ...init }).catch(() => {
    throw new Error("Could not reach the server")
  })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error(formatError(data.detail, "The catalog could not be reached. Try again."))
  return data
}

export const sendJson = (method: string, body: unknown): RequestInit => ({
  method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
})

export const findProducts = (q: string, after?: string | null) =>
  catalogApi<ProductPage>(`/products?${new URLSearchParams({ q, ...(after ? { after } : {}) })}`)

export type Submitted = { handle: string; problems: string[] }

/** Waits, up to a minute, for Meta to apply a change. Returns what it refused; null if it isn't done yet. */
export async function applied({ handle, problems }: Submitted): Promise<string[] | null> {
  for (let i = 0; i < 20; i++) {
    await new Promise((resolve) => setTimeout(resolve, 3000))
    const now = await catalogApi<{ done: boolean; problems: string[] }>(`/progress?${new URLSearchParams({ handle })}`)
    if (now.done) return [...new Set([...problems, ...now.problems])]
  }
  return null
}
