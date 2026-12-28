import { useState } from "react"

import { Skeleton, confirmAction } from "@/components/op"
import { Dropdown } from "@/components/ui/dropdown"
import { type Product, type Submitted, catalogApi, sendJson } from "@/lib/catalog"
import { amount } from "@/lib/price"
import { Field, FormCard, Sheet, SheetSave, field, ghostBtn, sheetCancelBtn } from "../settings/-parts"

const AVAILABILITY = [
  { value: "in stock", label: "In stock" },
  { value: "out of stock", label: "Out of stock" },
  { value: "available for order", label: "Available to order" },
  { value: "discontinued", label: "Discontinued" },
]
const CURRENCIES = Intl.supportedValuesOf("currency").map((c) => ({ value: c, label: c }))
const isLink = (s: string) => /^https?:\/\/[^\s.]+\.\S+$/i.test(s.trim())

/** Adds a product, or changes `product`. */
export function ProductSheet({ product, currency, onSent, onClose }: {
  product?: Product
  // For a new product: what the shop's other products use.
  currency: string
  onSent: (sent: Submitted, done: string) => void
  onClose: () => void
}) {
  const [start] = useState(() => ({
    name: product?.name ?? "", description: product?.description ?? "", price: amount(product?.price ?? ""),
    currency: product?.currency || currency, image_link: product?.image_link ?? "", link: product?.link ?? "",
    availability: product?.availability || "in stock", brand: product?.brand ?? "",
  }))
  const [draft, setDraft] = useState(start)
  const [uploading, setUploading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")

  const put = (change: Partial<typeof start>) => setDraft((d) => ({ ...d, ...change }))
  const text = (key: keyof typeof start) => ({
    value: draft[key], className: field,
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => put({ [key]: e.target.value }),
  })
  const dirty = JSON.stringify(draft) !== JSON.stringify(start)
  const price = draft.price.trim()
  const priceOk = /^\d+(\.\d{1,3})?$/.test(price) && Number(price) > 0
  const linkOk = isLink(draft.link)
  const valid = !!draft.name.trim() && !!draft.description.trim() && priceOk && linkOk && isLink(draft.image_link)

  async function close() {
    if (!dirty || (await confirmAction("Discard your changes?", "You made changes but didn’t save them.", "Discard", { cancel: "Keep editing" }))) onClose()
  }

  async function upload(file: File) {
    setUploading(true)
    setError("")
    try {
      const body = new FormData()
      body.append("file", file)
      put(await catalogApi<{ image_link: string }>("/images", { method: "POST", body }))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setUploading(false)
    }
  }

  async function send(call: Promise<Submitted>, done: string) {
    setBusy(true)
    setError("")
    try {
      onSent(await call, done)
      onClose()
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  function save() {
    if (!dirty || !valid || busy || uploading) return
    void send(catalogApi("/products", sendJson("POST", { ...draft, price, id: product?.id, condition: product?.condition || "new" })),
      product ? "Product updated." : "Product added.")
  }

  async function remove() {
    if (!product || !(await confirmAction(`Delete ${product.name}?`, "It leaves your Meta catalog too, so ads and shops that use it stop showing it.", "Delete", { danger: true }))) return
    void send(catalogApi(`/products?${new URLSearchParams({ id: product.id })}`, { method: "DELETE" }), "Product deleted.")
  }

  return (
    <Sheet
      title={product ? "Edit product" : "Add product"}
      sub="Meta reviews each product before customers can see it."
      onRequestClose={close}
      onEnter={save}
      footer={
        <>
          <button type="button" onClick={close} className={sheetCancelBtn}>Cancel</button>
          <SheetSave enabled={dirty && valid && !uploading} busy={busy} onClick={save}>{busy ? "Sending to Meta…" : product ? "Save changes" : "Add product"}</SheetSave>
        </>
      }
    >
      <FormCard className="flex items-center gap-4">
        <span className="block size-24 flex-none overflow-hidden rounded-xl bg-[var(--op-chip)]">
          {uploading ? <Skeleton className="size-full" /> : isLink(draft.image_link) && <img src={draft.image_link} alt="Product photo" referrerPolicy="no-referrer" className="size-full object-cover" />}
        </span>
        <div className="flex min-w-0 flex-1 flex-col items-start gap-2.5">
          <label className={`${ghostBtn} relative focus-within:border-[#C2410C]`}>
            {uploading ? "Uploading…" : draft.image_link ? "Change photo" : "Upload photo"}
            <input type="file" accept="image/*" disabled={uploading || busy} className="sr-only" onChange={(e) => {
              const file = e.target.files?.[0]
              if (file) void upload(file)
              e.target.value = ""
            }} />
          </label>
          <Field label="Or paste an image link" hint="Use a square photo of at least 500 × 500 pixels.">
            <input type="url" placeholder="https://" {...text("image_link")} />
          </Field>
        </div>
      </FormCard>

      <FormCard className="grid grid-cols-2 gap-3">
        <Field label="Name" span2><input maxLength={100} {...text("name")} /></Field>
        <Field label="Price" bad={!!price && !priceOk} hint={price && !priceOk ? "Use a number, like 499 or 499.50." : undefined}>
          <input inputMode="decimal" {...text("price")} />
        </Field>
        <Field label="Currency"><Dropdown aria-label="Currency" value={draft.currency} onChange={(v) => put({ currency: v })} options={CURRENCIES} className="w-full" /></Field>
        <Field label="Description" span2><textarea rows={4} maxLength={5000} {...text("description")} /></Field>
        <Field label="Product page link" span2 bad={!!draft.link && !linkOk} hint={draft.link && !linkOk ? "Use a full link that starts with https://" : "Meta needs one for each product. Your website’s home page also works."}>
          <input type="url" placeholder="https://" {...text("link")} />
        </Field>
        <Field label="Stock"><Dropdown aria-label="Stock" value={draft.availability} onChange={(v) => put({ availability: v })} options={AVAILABILITY} className="w-full" /></Field>
        <Field label="Brand" hint="Leave blank to use your catalog’s name."><input maxLength={100} {...text("brand")} /></Field>
      </FormCard>

      {error && <p role="alert" className="m-0 rounded-2xl bg-[var(--op-bad-bg)] px-4 py-3 text-[13px] text-[var(--op-bad)]">{error}</p>}
      {product && <button type="button" onClick={remove} disabled={busy} className="min-h-8 cursor-pointer self-start border-0 bg-transparent px-1 text-[13px] font-semibold text-[#D70015] disabled:opacity-50">Delete this product</button>}
    </Sheet>
  )
}
