import { Link } from "@tanstack/react-router"
import { useEffect, useState } from "react"
import { Check, Search, ShoppingBag, X } from "lucide-react"

import { Skeleton } from "@/components/op"
import { type Product, type ProductPage, catalogApi, findProducts } from "@/lib/catalog"

// WhatsApp's limit for one message.
const MOST = 30

/** Picks catalog products to send. With `max` 1, picking another replaces the first. */
export function ProductPicker({ picked, disabled, max = MOST, onChange, onClose }: {
  picked: Product[]; disabled: boolean; max?: number; onChange: (picked: Product[]) => void; onClose?: () => void
}) {
  const [query, setQuery] = useState("")
  const [found, setFound] = useState<Product[] | null>(null)
  const [error, setError] = useState("")

  useEffect(() => {
    let live = true
    const timer = setTimeout(() => {
      findProducts(query.trim())
        .then((d) => { if (live) { setFound(d.products); setError("") } })
        .catch((e: Error) => live && setError(e.message))
    }, query ? 300 : 0)
    return () => { live = false; clearTimeout(timer) }
  }, [query])

  const toggle = (p: Product) => onChange(picked.some((x) => x.id === p.id) ? picked.filter((x) => x.id !== p.id) : max === 1 ? [p] : [...picked, p])

  return (
    <div className="flex flex-col gap-2.5 rounded-2xl border border-[var(--op-line-3)] bg-[var(--op-panel)] p-3">
      <div className="flex items-center gap-2">
        <label className="flex min-h-9 min-w-0 flex-1 items-center gap-2 rounded-xl border border-[var(--op-line-3)] bg-[var(--op-card)] px-3 focus-within:border-[#E8A57E]">
          <Search size={15} className="flex-none text-[var(--op-muted)]" />
          <input autoFocus aria-label="Search products" placeholder="Search products" value={query} onChange={(e) => setQuery(e.target.value)} className="min-w-0 flex-1 border-0 bg-transparent text-[13px] text-[var(--op-ink)] outline-none placeholder:text-[var(--op-muted)]" />
        </label>
        {picked.length > 0 && <span className="flex-none text-xs font-semibold text-[var(--op-ink-3)]">{picked.length} of {max}</span>}
        {onClose && <button type="button" onClick={onClose} aria-label="Back to a plain reply" className="flex size-9 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-transparent text-[var(--op-muted)] hover:bg-[var(--op-chip)]"><X size={16} /></button>}
      </div>
      {error ? <p role="alert" className="m-0 text-xs text-destructive">{error} <Link to="/dashboard/catalog" className="font-semibold text-[#C2410C]">Open Catalog</Link></p>
        : !found ? <div className="grid grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-1.5">{[0, 1, 2, 3].map((i) => <Skeleton key={i} className="h-[58px] rounded-xl" />)}</div>
        : !found.length ? <p className="m-0 py-3 text-center text-[13px] text-[var(--op-muted)]">{query ? "No products match." : <>No products yet. Add them in <Link to="/dashboard/catalog" className="font-semibold text-[#C2410C]">Catalog</Link>.</>}</p>
        : <ul aria-label="Products" className="m-0 grid max-h-56 list-none grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-1.5 overflow-y-auto p-0">
          {found.map((p) => {
            const on = picked.some((x) => x.id === p.id)
            return <li key={p.id}>
              <button type="button" aria-pressed={on} disabled={disabled || (!on && max > 1 && picked.length >= max)} onClick={() => toggle(p)}
                className={`flex w-full cursor-pointer items-center gap-2.5 rounded-xl border-0 p-1.5 text-left text-[var(--op-ink)] disabled:cursor-not-allowed disabled:opacity-50 ${on ? "bg-[var(--op-peach-2)] shadow-[inset_0_0_0_1px_var(--op-peach-line)]" : "bg-[var(--op-card)] shadow-[inset_0_0_0_1px_var(--op-line)] hover:bg-[var(--op-chip)]"}`}>
                <span className="size-[46px] flex-none overflow-hidden rounded-lg bg-[var(--op-chip)]">{p.image_link && <img src={p.image_link} alt="" loading="lazy" referrerPolicy="no-referrer" className="size-full object-cover" />}</span>
                <span className="flex min-w-0 flex-1 flex-col"><span className="truncate text-[13px] font-semibold">{p.name}</span><span className="text-xs text-[var(--op-muted)]">{p.price}</span></span>
                {on && <Check size={15} className="mr-1 flex-none text-[var(--op-rust)]" />}
              </button>
            </li>
          })}
        </ul>}
    </div>
  )
}

const line = "flex items-center gap-2.5 border-t border-[var(--wa-line)] py-1.5 text-[13px]"

export type SentProduct = { name: string; price: string }

/** The products of a message we sent. */
export function SentProducts({ products }: { products: SentProduct[] }) {
  return <ul className="m-0 mt-1.5 flex w-[260px] max-w-full list-none flex-col p-0">
    {products.map((p, i) => <li key={i} className={line}>
      <ShoppingBag size={14} className="flex-none opacity-70" />
      <span className="min-w-0 flex-1 truncate font-medium">{p.name}</span>
      <span className="flex-none opacity-75">{p.price}</span>
    </li>)}
  </ul>
}

export type Order = { text?: string; product_items?: { product_retailer_id: string; quantity: number | string; item_price: number | string; currency: string }[] }

function money(value: number, currency: string) {
  try {
    return new Intl.NumberFormat(undefined, { style: "currency", currency }).format(value)
  } catch {
    return `${value} ${currency}` // not a currency code the browser knows
  }
}

/** A cart a customer sent. WhatsApp gives only product IDs, so the names come from the catalog. */
export function OrderCard({ order }: { order: Order }) {
  const items = order.product_items ?? []
  const [names, setNames] = useState<Record<string, string>>({})
  const ids = items.slice(0, 100).map((x) => ["ids", x.product_retailer_id])
  const search = new URLSearchParams([...ids, ["limit", "100"]]).toString()
  const any = ids.length > 0

  useEffect(() => {
    if (!any) return
    let live = true
    catalogApi<ProductPage>(`/products?${search}`)
      .then((d) => live && setNames(Object.fromEntries(d.products.map((p) => [p.id, p.name]))))
      .catch(() => {}) // the IDs stay
    return () => { live = false }
  }, [search, any])

  const total = items.reduce((sum, x) => sum + Number(x.quantity) * Number(x.item_price), 0)
  return <div className="w-[280px] max-w-full">
    <div className="mb-1.5 flex items-center gap-2 text-[14px] font-semibold"><ShoppingBag size={16} className="flex-none" />Order</div>
    <ul className="m-0 flex list-none flex-col p-0">
      {items.map((x, i) => <li key={i} className={line}>
        <span className="min-w-0 flex-1 truncate font-medium" title={x.product_retailer_id}>{names[x.product_retailer_id] ?? x.product_retailer_id}</span>
        <span className="flex-none opacity-75">{x.quantity} × {money(Number(x.item_price), x.currency)}</span>
      </li>)}
    </ul>
    {items.length > 0 && <div className={`${line} font-semibold`}><span className="flex-1">Total</span>{money(total, items[0].currency)}</div>}
    {order.text && <p className="m-0 mt-1 break-words whitespace-pre-wrap">{order.text}</p>}
  </div>
}
