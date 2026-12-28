import { createFileRoute } from "@tanstack/react-router"
import { useCallback, useEffect, useState } from "react"
import { toast } from "sonner"

import { PageHeader, PlusDisc, Skeleton, card, outlineBtn, primaryBtn } from "@/components/op"
import { type Catalog, type Product, type Submitted, applied, catalogApi, findProducts, sendJson } from "@/lib/catalog"
import { Badge, field } from "../settings/-parts"
import { ImportProducts } from "./-import-products"
import { ProductSheet } from "./-product-sheet"

export const Route = createFileRoute("/dashboard/catalog/")({ component: CatalogPage })

function CatalogPage() {
  // undefined while loading, null when no catalog is connected.
  const [catalog, setCatalog] = useState<Catalog | null | undefined>()
  const [error, setError] = useState("")
  const [open, setOpen] = useState<Product | "new" | null>(null)
  const [importing, setImporting] = useState(false)
  const [version, setVersion] = useState(0)
  // What the shop's first product uses.
  const [currency, setCurrency] = useState("INR")

  const load = useCallback(() => {
    catalogApi<{ catalog: Catalog | null }>()
      .then((d) => { setCatalog(d.catalog); setError("") })
      .catch((e: Error) => setError(e.message))
  }, [])
  useEffect(load, [load, version])

  // Meta applies a change a little after it takes it.
  async function follow(sent: Submitted, done: string) {
    const wait = toast.loading("Meta is updating your catalog…")
    try {
      const problems = await applied(sent)
      if (problems === null) toast.info("Meta is still working on it. Reload this page in a few minutes.", { id: wait })
      else if (problems.length) toast.error(problems.join(" "), { id: wait, duration: 15_000 })
      else toast.success(done, { id: wait })
    } catch (e) {
      toast.error((e as Error).message, { id: wait })
    }
    setVersion((v) => v + 1)
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      <PageHeader title="Catalog" subtitle="The products you sell on WhatsApp. They live in your Meta catalog, so changes there show here too.">
        {catalog && !error && (
          <>
            <button type="button" className={primaryBtn} onClick={() => setOpen("new")}>
              <PlusDisc />
              Add product
            </button>
            <button type="button" className={outlineBtn} onClick={() => setImporting((v) => !v)} aria-expanded={importing}>Import CSV</button>
          </>
        )}
      </PageHeader>

      {importing && <ImportProducts onSent={(sent, done) => void follow(sent, done)} onClose={() => setImporting(false)} />}

      {error ? (
        <section role="alert" className={`${card} flex flex-col items-start gap-3 p-5`}>
          <p className="m-0 text-sm text-destructive">{error}</p>
          <button type="button" onClick={load} className={`${outlineBtn} min-h-10`}>Try again</button>
        </section>
      ) : catalog === null ? (
        <ConnectCatalog onConnected={setCatalog} />
      ) : (
        <>
          <section aria-label="Key numbers" className="grid grid-cols-[repeat(auto-fit,minmax(220px,1fr))] gap-3.5">
            <div className="op-flame flex flex-col gap-3 rounded-[22px] px-5 pt-5 pb-[18px]">
              <span className="text-base font-semibold">Products</span>
              <div className="op-display text-[50px] leading-none font-semibold tracking-[-0.04em]">{catalog ? (catalog.product_count ?? 0).toLocaleString() : <Skeleton className="my-[5px] h-10 w-24" />}</div>
              <div className="text-[13px] text-[var(--op-peach)]">Ready to send in a chat</div>
            </div>
            <div className={`${card} flex flex-col gap-3 px-5 pt-5 pb-[18px]`}>
              <span className="text-base font-semibold">Connected catalog</span>
              <div className="flex min-h-[50px] items-center text-xl font-semibold tracking-[-0.02em]">{catalog ? catalog.name : <Skeleton className="h-6 w-40" />}</div>
              <div className="text-[13px] text-[var(--op-muted)]">{catalog ? `ID ${catalog.id}` : "\u00a0"}</div>
            </div>
          </section>
          {catalog && <Products version={version} onOpen={setOpen} onCurrency={setCurrency} />}
        </>
      )}
      {open && <ProductSheet product={open === "new" ? undefined : open} currency={currency} onSent={(sent, done) => void follow(sent, done)} onClose={() => setOpen(null)} />}
    </div>
  )
}

function ConnectCatalog({ onConnected }: { onConnected: (catalog: Catalog | null) => void }) {
  const [id, setId] = useState("")
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")
  const valid = /^\d{5,30}$/.test(id.trim())

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError("")
    try {
      const { catalog } = await catalogApi<{ catalog: Catalog | null }>("", sendJson("PUT", { catalog_id: id.trim() }))
      toast.success("Catalog connected.")
      onConnected(catalog)
    } catch (err) {
      setError((err as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section aria-label="Connect a catalog" className={`${card} grid gap-6 p-5 md:grid-cols-2`}>
      <form onSubmit={submit} className="flex flex-col items-start gap-3.5">
        <div>
          <h2 className="m-0 text-[17px] font-semibold">Connect your catalog</h2>
          <p className="m-0 mt-1 text-[13px] text-[var(--op-muted)]">One Meta catalog works with every number in this WhatsApp account.</p>
        </div>
        <label className="flex w-full flex-col gap-1.5 text-[13px] font-medium">
          Catalog ID
          <input required value={id} onChange={(e) => setId(e.target.value)} inputMode="numeric" autoComplete="off" placeholder="1234567890123456" className={field} />
        </label>
        {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
        <button type="submit" disabled={!valid || busy} className={`${primaryBtn} min-h-10 pl-[22px]`}>{busy ? "Connecting…" : "Connect catalog"}</button>
      </form>
      <div className="rounded-2xl bg-[var(--op-peach-3)] px-5 py-4 text-[13px] leading-relaxed shadow-[inset_0_0_0_1px_var(--op-peach-line-2)]">
        <h3 className="m-0 mb-1.5 text-sm font-semibold">Where to find the ID</h3>
        <ol className="m-0 flex list-decimal flex-col gap-1 pl-4">
          <li>Open <a href="https://business.facebook.com/commerce" target="_blank" rel="noreferrer" className="font-semibold text-[#C2410C]">Meta Commerce Manager</a>. Create a catalog there if you don’t have one.</li>
          <li>Pick your catalog, then open Settings to see the catalog ID.</li>
          <li>In Business settings, give the system user of your WhatsApp token full access to the catalog. The token needs the catalog_management permission.</li>
        </ol>
      </div>
    </section>
  )
}

function Products({ version, onOpen, onCurrency }: {
  // Goes up when the catalog changed.
  version: number
  onOpen: (product: Product) => void
  onCurrency: (currency: string) => void
}) {
  const [search, setSearch] = useState("")
  const [q, setQ] = useState("")
  // Kept with the search they answer, so an older answer never shows for newer text.
  const [found, setFound] = useState<{ q: string; products: Product[]; next: string | null } | null>(null)
  const [error, setError] = useState("")
  const [more, setMore] = useState(false)
  const loading = found?.q !== q && !error

  useEffect(() => {
    const t = setTimeout(() => setQ(search.trim()), 300)
    return () => clearTimeout(t)
  }, [search])

  useEffect(() => {
    let live = true
    findProducts(q)
      .then((d) => { if (live) { setFound({ q, products: d.products, next: d.next_cursor }); setError(""); if (d.products[0]?.currency) onCurrency(d.products[0].currency) } })
      .catch((e: Error) => live && setError(e.message))
    return () => { live = false }
  }, [q, version, onCurrency])

  async function loadMore() {
    if (!found) return
    setMore(true)
    try {
      const d = await findProducts(found.q, found.next)
      setFound((now) => (now === found ? { q: found.q, products: [...found.products, ...d.products], next: d.next_cursor } : now))
    } catch (e) {
      toast.error((e as Error).message)
    } finally {
      setMore(false)
    }
  }

  return (
    <section aria-label="Products" className={`${card} flex flex-col gap-4 px-[18px] py-4`}>
      <label className="flex min-h-9 w-full max-w-[280px] items-center gap-2 rounded-full bg-[var(--op-field)] px-3 shadow-[inset_0_1px_2px_rgba(20,20,20,0.07)] focus-within:bg-[var(--op-card)] focus-within:shadow-[0_0_0_1px_#E8A57E,0_0_0_4px_rgba(226,86,15,0.12)]">
        <svg aria-hidden="true" width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted)" strokeWidth="1.7" strokeLinecap="round"><circle cx="11" cy="11" r="6.5" /><path d="m20 20-4-4" /></svg>
        <span className="sr-only">Search products</span>
        <input type="search" placeholder="Search products" value={search} onChange={(e) => setSearch(e.target.value)} className="min-w-0 flex-1 border-0 bg-transparent text-[13px] outline-none" />
      </label>

      {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
      <div className="grid grid-cols-[repeat(auto-fill,minmax(180px,1fr))] gap-3.5">
        {loading
          ? Array.from({ length: 6 }, (_, i) => <Skeleton key={i} className="h-[250px] rounded-2xl" />)
          : found?.products.map((p) => <ProductCard key={p.id} product={p} onOpen={() => onOpen(p)} />)}
      </div>
      {!loading && !error && !found?.products.length && (
        <p className="m-0 py-8 text-center text-[13px] text-[var(--op-muted)]">{q ? "No products match that search." : "No products in this catalog yet."}</p>
      )}
      {!loading && found?.next && (
        <button type="button" onClick={loadMore} disabled={more} className={`${outlineBtn} min-h-10 self-center`}>{more ? "Loading…" : "Load more"}</button>
      )}
    </section>
  )
}

function ProductCard({ product: p, onOpen }: { product: Product; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} className="flex min-w-0 cursor-pointer flex-col overflow-hidden rounded-2xl border border-[var(--op-line)] bg-[var(--op-card)] p-0 text-left text-[var(--op-ink)] hover:border-[#E8A57E]">
      <span className="block aspect-square w-full bg-[var(--op-chip)]">
        {p.image_link && <img src={p.image_link} alt="" loading="lazy" referrerPolicy="no-referrer" className="size-full object-cover" />}
      </span>
      <span className="flex flex-col gap-1 px-3 py-2.5">
        <span className="truncate text-[13px] font-semibold" title={p.name}>{p.name}</span>
        <span className="flex items-center justify-between gap-2 text-[13px]">
          <span className="truncate tabular-nums">{p.price}</span>
          {p.review_status === "rejected" ? <Badge tone="warn">Rejected by Meta</Badge>
            : p.review_status === "pending" ? <Badge tone="neutral">In review</Badge>
            : p.availability === "out of stock" ? <Badge tone="neutral">Out of stock</Badge> : null}
        </span>
      </span>
    </button>
  )
}
