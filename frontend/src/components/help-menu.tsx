import { useRouterState } from "@tanstack/react-router"

import { docsUrl, guideFor } from "@/lib/docs"
import { ExternalIcon } from "@/components/docs-link"
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from "@/components/ui/dropdown-menu"

const BOOK = "M5 4.5h5a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H5zM19 4.5h-5a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h5z"
const PAGE = "M7.5 3.5h9a3 3 0 0 1 3 3v11a3 3 0 0 1-3 3h-9a3 3 0 0 1-3-3v-11a3 3 0 0 1 3-3zM8.5 8.5h7M8.5 12h7M8.5 15.5h4"
const ALERT = "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 8v4.5M12 16h.01"

function HelpItem({ href, icon, title, sub }: { href: string; icon: string; title: string; sub: string }) {
  return (
    <DropdownMenuItem asChild className="cursor-pointer gap-3 rounded-xl px-2.5 py-2 text-[14px] focus:bg-[var(--op-peach-2)]">
      <a href={href} target="_blank" rel="noreferrer" className="text-[var(--op-ink)] no-underline">
        <span className="flex size-8 flex-none items-center justify-center rounded-lg bg-[var(--op-peach)]">
          <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="#C2410C" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={icon} /></svg>
        </span>
        <span className="flex min-w-0 flex-1 flex-col leading-tight">
          <span className="font-medium">{title}</span>
          <span className="text-[12px] text-[var(--op-muted)]">{sub}</span>
        </span>
        <span className="text-[var(--op-muted-2)]"><ExternalIcon size={14} /></span>
        <span className="sr-only">(opens in a new tab)</span>
      </a>
    </DropdownMenuItem>
  )
}

// The top bar's ? button: the guide for the page on screen first, then the rest.
export function HelpMenu() {
  const page = guideFor(useRouterState({ select: (s) => s.location.pathname }))
  return (
    <DropdownMenu>
      <DropdownMenuTrigger aria-label="Help" title="Help" className="flex size-9 flex-none cursor-pointer items-center justify-center rounded-full border-0 bg-[var(--op-card)] shadow-[0_1px_2px_rgba(20,20,20,0.06),0_0_0_1px_rgba(20,20,20,0.05)]">
        <svg aria-hidden="true" width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="var(--op-ink)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round"><path d="M8.5 9a3.5 3.5 0 1 1 5.3 3c-1.1.7-1.8 1.4-1.8 2.8M12 18.5h.01" /></svg>
      </DropdownMenuTrigger>
      {/* Portalled outside .op-app, so it opts back into the dashboard font here. */}
      <DropdownMenuContent align="end" collisionPadding={12} className="op-app min-w-72 rounded-2xl border-[var(--op-line)] p-1.5 shadow-[0_18px_40px_rgba(20,20,20,0.14)]">
        <DropdownMenuLabel className="px-2.5 pt-2 pb-1 text-[11px] font-semibold text-[var(--op-muted)]">Help</DropdownMenuLabel>
        {page && <HelpItem href={docsUrl(page.guide)} icon={PAGE} title="Help with this page" sub={page.title} />}
        <HelpItem href={docsUrl("fix-a-problem")} icon={ALERT} title="Fix a problem" sub="Find it, and see what to do" />
        <HelpItem href={docsUrl()} icon={BOOK} title="All guides" sub="Step by step, with pictures" />
      </DropdownMenuContent>
    </DropdownMenu>
  )
}
