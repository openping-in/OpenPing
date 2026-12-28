import { useState } from "react"

import { card, outlineBtn, primaryBtn } from "@/components/op"
import { type Submitted, catalogApi } from "@/lib/catalog"

const SAMPLE = `data:text/csv;charset=utf-8,${encodeURIComponent(
  "id,title,description,price,availability,condition,brand,link,image_link\n" +
  'shoe-1,Red running shoe,"Light shoe for daily runs, size 8",1499.00 INR,in stock,new,My Shop,https://example.com/shoe,https://example.com/shoe.jpg\n',
)}`

/** Sends a file of products to Meta. The API checks every row first and imports all of them or none. */
export function ImportProducts({ onSent, onClose }: { onSent: (sent: Submitted, done: string) => void; onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState("")

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!file) return
    setBusy(true)
    setError("")
    try {
      const sent = await catalogApi<Submitted & { count: number }>(`/products/import?${new URLSearchParams({ file_name: file.name.slice(-255) })}`,
        { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file })
      onSent(sent, `${sent.count.toLocaleString()} ${sent.count === 1 ? "product" : "products"} imported.`)
      onClose()
    } catch (err) {
      setError((err as Error).message)
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} aria-label="Import products" className={`${card} flex flex-col items-start gap-4 p-5`}>
      <div>
        <h2 className="m-0 text-[17px] font-semibold">Import products</h2>
        <p className="m-0 mt-1 text-[13px] text-[var(--op-muted)]">
          Upload a CSV or Excel file, one product in each row. A row whose ID is already in the catalog changes that product.{" "}
          <a href={SAMPLE} download="products-sample.csv" className="font-semibold text-[#C2410C]">Download a sample file</a>
        </p>
      </div>
      <input
        type="file"
        aria-label="Products file"
        accept=".csv,.xlsx"
        onChange={(e) => { setFile(e.target.files?.[0] ?? null); setError("") }}
        className="max-w-full text-sm file:mr-4 file:cursor-pointer file:rounded-full file:border-[1.5px] file:border-[var(--op-rust)] file:bg-transparent file:px-4 file:py-1.5 file:text-sm file:font-semibold file:text-[var(--op-rust)]"
      />
      {error && <p role="alert" className="m-0 text-sm text-destructive">{error}</p>}
      <div className="flex gap-2">
        <button type="submit" disabled={!file || busy} className={`${primaryBtn} min-h-10 pl-[22px]`}>{busy ? "Checking the file…" : "Import products"}</button>
        <button type="button" onClick={onClose} className={`${outlineBtn} min-h-10`}>Cancel</button>
      </div>
    </form>
  )
}
