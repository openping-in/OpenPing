import { docsUrl } from "@/lib/docs"

export function ExternalIcon({ size = 12 }: { size?: number }) {
  return (
    <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" className="flex-none"><path d="M7 17 17 7M8 7h9v9" /></svg>
  )
}

/** A text link to a guide on the website, such as "inbox" or "inbox#answer-a-customer". */
export function DocsLink({ guide, children }: { guide: string; children: React.ReactNode }) {
  return (
    <a href={docsUrl(guide)} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-semibold whitespace-nowrap text-[var(--op-rust)] no-underline hover:underline">
      {children}
      <ExternalIcon />
      <span className="sr-only">(opens in a new tab)</span>
    </a>
  )
}
