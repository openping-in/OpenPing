import { Link } from "@tanstack/react-router"

const ICON = {
  team: "M12 5.5a2.5 2.5 0 1 1 0 5 2.5 2.5 0 0 1 0-5zM6 8a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM18 8a2 2 0 1 1 0 4 2 2 0 0 1 0-4zM8 19c.5-2.8 2-4.3 4-4.3s3.5 1.5 4 4.3M2.5 18c.4-2 1.6-3.2 3.3-3.2M21.5 18c-.4-2-1.6-3.2-3.3-3.2",
  numbers: "M12 3.5a8.5 8.5 0 0 1 7.4 12.7l1.1 4.3-4.4-1.1A8.5 8.5 0 1 1 12 3.5zM9 9.2c.3 2.6 2.4 5 5.3 5.6l1-1.4-1.9-1-1 .8a4 4 0 0 1-2-2l.8-1-1-1.9z",
  billing: "M6 3.5h12v17l-2-1.3-2 1.3-2-1.3-2 1.3-2-1.3-2 1.3zM9 8h6M9 11.5h6M9 15h4",
  lock: "M7 10.5V8a5 5 0 0 1 10 0v2.5M6.5 10.5h11a1.5 1.5 0 0 1 1.5 1.5v7a1.5 1.5 0 0 1-1.5 1.5h-11A1.5 1.5 0 0 1 5 19v-7a1.5 1.5 0 0 1 1.5-1.5z",
  next: "M12 3.5l1.8 5.2 5.2 1.8-5.2 1.8-1.8 5.2-1.8-5.2-5.2-1.8 5.2-1.8zM18.5 15.5l.7 1.8 1.8.7-1.8.7-.7 1.8-.7-1.8-1.8-.7 1.8-.7z",
}

// Shown locked so self-hosters know these pages exist in the Enterprise Edition.
const ENTERPRISE = [
  { id: "team", label: "Team" },
  { id: "numbers", label: "WhatsApp accounts" },
  { id: "billing", label: "Billing" },
] as const

// Under the sidebar's menu; `open` while it is expanded.
export function RailFooter({ open }: { open: boolean }) {
  return (
    <>
      <div className="pt-4">
        <div className="px-4 pb-2 text-xs font-semibold text-[var(--op-muted)] transition-opacity duration-200" style={{ opacity: open ? 1 : 0 }}>
          Enterprise Edition only
        </div>
      </div>
      {ENTERPRISE.map((n) => (
        <div
          key={n.id}
          aria-disabled="true"
          aria-label={`${n.label}, available in the Enterprise Edition`}
          title={`${n.label}: available in the Enterprise Edition`}
          className="relative flex min-h-[42px] cursor-not-allowed items-center gap-3 rounded-xl px-4 text-[15px] font-medium text-[var(--op-muted)] opacity-55"
        >
          <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="var(--op-muted-2)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" className="flex-none"><path d={ICON[n.id]} /></svg>
          {open && (
            <>
              <span className="flex-1">{n.label}</span>
              <svg aria-hidden="true" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" className="flex-none"><path d={ICON.lock} /></svg>
            </>
          )}
        </div>
      ))}

      <div className="min-h-5 flex-1" />
      <Link
        to="/roadmap"
        aria-label={open ? undefined : "What's next on the roadmap"}
        title={open ? undefined : "What's next"}
        className={`op-ember flex flex-none no-underline ${open ? "flex-col gap-1.5 rounded-[20px] px-4 pt-[18px] pb-4 whitespace-normal" : "size-12 items-center justify-center self-center rounded-2xl"}`}
      >
        <span className={`flex items-center justify-center ${open ? "size-[30px] rounded-full bg-white/12" : ""}`}>
          <svg aria-hidden="true" width={open ? 16 : 18} height={open ? 16 : 18} viewBox="0 0 24 24" fill="none" stroke="#FFB27A" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round"><path d={ICON.next} /></svg>
        </span>
        {open && (
          <>
            <div className="op-display mt-1 text-lg leading-tight font-semibold tracking-[-0.02em]">What's next<br />for OpenPing</div>
            <div className="text-xs leading-snug text-[#D6CCC6]">See what's shipped and what's coming.</div>
            <span className="mt-2 flex min-h-[38px] items-center justify-center rounded-full bg-white/12 text-[13px] font-semibold">View roadmap</span>
          </>
        )}
      </Link>
    </>
  )
}
