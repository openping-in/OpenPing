import { DocsLink } from "@/components/docs-link"

import { Icon, Panel, PanelHead } from "./-parts"

const tile = "flex items-center gap-3 rounded-2xl bg-[var(--op-chip)] px-3.5 py-3 text-[var(--op-ink)] no-underline hover:bg-[var(--op-peach-2)]"

const GUIDES = [
  { guide: "", title: "Read the documentation", text: "Every page of the app, step by step", icon: "M5 4.5h5a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H5zM19 4.5h-5a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h5z" },
  { guide: "first-campaign", title: "Your first campaign", text: "From zero to sent, in seven steps", icon: "M4 10.5v3A1.5 1.5 0 0 0 5.5 15H8l7 4V5L8 9H5.5A1.5 1.5 0 0 0 4 10.5zM18.5 9.5a3.5 3.5 0 0 1 0 5" },
  { guide: "fix-a-problem", title: "Fix a problem", text: "See what to do, step by step", icon: "M12 3.5a8.5 8.5 0 1 1 0 17 8.5 8.5 0 0 1 0-17zM12 8v4.5M12 16h.01" },
]

function TileBody({ icon, title, text }: { icon: string; title: string; text: string }) {
  return (
    <>
      <span className="flex size-[30px] flex-none items-center justify-center rounded-[10px] bg-[var(--op-peach-2)] text-[#C2410C]"><Icon d={icon} /></span>
      <span className="flex min-w-0 flex-1 flex-col gap-0.5">
        <span className="text-sm font-semibold">{title}</span>
        <span className="text-xs text-[var(--op-muted)]">{text}</span>
      </span>
    </>
  )
}

export function HelpPanel() {
  return (
    <Panel label="Help">
      <PanelHead title="Help" sub="Guides with pictures. They open in a new tab." />
      <div className="grid gap-2.5 pt-1.5 pb-3 sm:grid-cols-2 xl:grid-cols-4">
        {GUIDES.map((g) => (
          <DocsLink key={g.title} guide={g.guide} className={tile}><TileBody {...g} /></DocsLink>
        ))}
        <a href="https://github.com/openping-in/OpenPing/issues" target="_blank" rel="noreferrer" className={tile}>
          <TileBody title="Report a problem" text="Tell us on GitHub" icon="M6.5 4h11A2.5 2.5 0 0 1 20 6.5v8a2.5 2.5 0 0 1-2.5 2.5H12l-4.5 3.5V17h-1A2.5 2.5 0 0 1 4 14.5v-8A2.5 2.5 0 0 1 6.5 4zM12 7.5v3M12 13.5h.01" />
        </a>
      </div>
    </Panel>
  )
}
