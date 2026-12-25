import { toast } from "sonner"

import { CountryPicker } from "@/components/country-picker"
import { Button } from "@/components/ui/button"
import type { Country } from "@/lib/countries"

import { field } from "../templates/-form-parts"

export function CodePicker({ country, onPick, input = `${field} h-8`, labelCls = "grid gap-2 text-sm leading-none font-medium" }: {
  country: Country; onPick: (c: Country) => void; input?: string; labelCls?: string
}) {
  return (
    <CountryPicker
      label="Country code"
      selected={country}
      onPick={onPick}
      input={`${input} font-normal`}
      labelCls={labelCls}
      show={(c) => <><span className="tabular-nums">+{c.dial}</span> <span className="text-[var(--op-muted)]">{c.iso}</span></>}
    />
  )
}

/** Side by side on a wide screen: what you do on the left, the code on the right. */
export function Columns({ children, code }: { children: React.ReactNode; code: React.ReactNode }) {
  return (
    <div className="grid items-start gap-4 xl:grid-cols-2">
      <div className="flex min-w-0 flex-col gap-4">{children}</div>
      <div className="min-w-0 xl:sticky xl:top-4">{code}</div>
    </div>
  )
}

export function Code({ label, text }: { label: string; text: string }) {
  const copy = () => navigator.clipboard.writeText(text).then(() => toast.success("Copied."), () => toast.error("Couldn’t copy. Select it and copy by hand."))
  return (
    <div className="min-w-0 overflow-hidden rounded-xl border border-[var(--op-line)]">
      <div className="flex items-center justify-between gap-3 border-b border-[var(--op-line)] px-3.5 py-1.5">
        <span className="text-xs font-medium text-[var(--op-muted)]">{label}</span>
        <Button type="button" variant="outline" size="sm" onClick={copy} aria-label={`Copy: ${label}`}>Copy</Button>
      </div>
      <pre tabIndex={0} aria-label={label} className="m-0 bg-[var(--op-chip)] px-3.5 py-3 font-mono text-[12.5px] leading-[1.65] whitespace-pre-wrap text-[var(--op-ink-2)] [overflow-wrap:anywhere]">{text}</pre>
    </div>
  )
}
