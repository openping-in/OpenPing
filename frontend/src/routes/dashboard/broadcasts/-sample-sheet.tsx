import { DownloadIcon, FileSpreadsheetIcon } from "lucide-react";
import { Popover } from "radix-ui";
import { useRef, useState } from "react";

import { outlineBtn } from "@/components/op";

// Same rows as public/sample-contacts.xlsx. No Indian subscriber number starts with 0, so these reach nobody.
const COLUMNS = [
  { name: "name", need: "Required" },
  { name: "country_code", need: "Optional" },
  { name: "phone", need: "Required" },
  { name: "coupon", need: "Optional" },
];
const ROWS = [
  ["Priya", "91", "1234000001", "SAVE10"],
  ["Rahul", "", "1234000002", "SAVE20"],
];

const cell = "px-2 py-2 text-left align-top whitespace-nowrap first:pl-3 last:pr-3";

/** Hovering the children or the button shows how a contact file should look; a click keeps it open. */
export function SampleSheet({ children }: { children: React.ReactNode }) {
  const [mode, setMode] = useState<"closed" | "hover" | "pinned">("closed");
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  // The delay lets the pointer cross the gap to the pop-up, and ignores one just passing by.
  function hover(e: React.PointerEvent, over: boolean) {
    if (e.pointerType !== "mouse") return;
    clearTimeout(timer.current);
    timer.current = setTimeout(
      () => setMode((m) => (m === "pinned" ? m : over ? "hover" : "closed")),
      150,
    );
  }

  return (
    <Popover.Root open={mode !== "closed"} onOpenChange={(open) => setMode(open ? "pinned" : "closed")}>
      <Popover.Anchor asChild>
        <div className="flex flex-wrap gap-2.5" onPointerEnter={(e) => hover(e, true)} onPointerLeave={(e) => hover(e, false)}>
          {children}
          <Popover.Trigger asChild>
            <button
              type="button"
              className={`${outlineBtn} gap-2`}
              onClick={(e) => {
                if (mode !== "hover") return;
                e.preventDefault(); // Already open from the hover: keep it, don't toggle it shut.
                setMode("pinned");
              }}
            >
              <FileSpreadsheetIcon aria-hidden="true" className="size-4" />
              Sample Excel
            </button>
          </Popover.Trigger>
          <Popover.Portal>
            <Popover.Content
              align="end"
              sideOffset={8}
              collisionPadding={12}
              aria-label="Sample contact file"
              onOpenAutoFocus={(e) => mode === "hover" && e.preventDefault()}
              // Don't pull focus out of a field the user is typing in.
              onCloseAutoFocus={(e) => document.activeElement !== document.body && e.preventDefault()}
              className="z-50 flex w-[348px] max-w-[calc(100vw-24px)] flex-col gap-3 rounded-2xl border border-[var(--op-line-3)] bg-[var(--op-card)] p-3.5 text-xs leading-[18px] text-[var(--op-ink)] shadow-[0_12px_32px_rgba(0,0,0,0.35)]"
            >
              <p className="m-0 text-sm font-semibold">Contact file example</p>
              <div className="overflow-x-auto rounded-[10px] border border-[var(--op-line-2)]">
                <table className="w-full border-collapse">
                  <thead className="bg-[var(--op-field)]">
                    <tr>
                      {COLUMNS.map((c) => (
                        <th key={c.name} className={`${cell} font-semibold`}>
                          {c.name}
                          <span className="block text-[11px] leading-4 font-normal text-[var(--op-muted)]">{c.need}</span>
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {ROWS.map((row) => (
                      <tr key={row[0]} className="border-t border-[var(--op-line-2)]">
                        {row.map((v, i) => <td key={COLUMNS[i].name} className={`${cell} tabular-nums`}>{v || <span className="text-[var(--op-muted)]">empty</span>}</td>)}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="flex flex-col gap-1.5 text-[var(--op-muted)]">
                {/* +91 is the API's DEFAULT_COUNTRY_CODE default, added to 10-digit numbers. */}
                <p className="m-0"><span className="font-medium text-[var(--op-ink)]">No country code? That&rsquo;s fine.</span> We add +91 by default.</p>
                <p className="m-0">Extra columns, like coupon, can fill template variables.</p>
              </div>
              <a
                href="/sample-contacts.xlsx"
                download
                className="flex min-h-9 items-center justify-center gap-2 rounded-full bg-[#C2410C] px-4 text-[13px] font-semibold text-white no-underline"
              >
                <DownloadIcon aria-hidden="true" className="size-4" />
                Download sample
              </a>
            </Popover.Content>
          </Popover.Portal>
        </div>
      </Popover.Anchor>
    </Popover.Root>
  );
}
