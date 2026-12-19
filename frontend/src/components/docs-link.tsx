import { docsUrl } from "@/lib/docs"

/** A link to a guide on the website, such as "inbox" or "inbox#answer-a-customer". */
export function DocsLink({ guide, className = "font-semibold text-[var(--op-rust)] underline-offset-2 hover:underline", children, ...rest }: { guide?: string } & Omit<React.ComponentProps<"a">, "href">) {
  return (
    <a {...rest} href={docsUrl(guide)} target="_blank" rel="noreferrer" className={className}>
      {children}
      <span className="sr-only"> (opens in a new tab)</span>
    </a>
  )
}
