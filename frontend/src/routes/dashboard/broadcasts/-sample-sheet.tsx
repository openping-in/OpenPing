import { DownloadIcon, FileSpreadsheetIcon } from "lucide-react";
import { Popover } from "radix-ui";
import { useRef, useState } from "react";

import { outlineBtn, primaryBtn } from "@/components/op";

// Same rows as public/sample-contacts.xlsx. The 555-01xx numbers are reserved for examples, so nobody gets a message.
const COLUMNS = ["name", "phone_country_code", "phone_number", "coupon"];
const ROWS = [
  ["Alice Chen", "1", "2025550143", "SAVE10"],
  ["Bob Ray", "1", "2025550178", "SAVE20"],
];

const cell = "border-b border-[var(--op-line-2)] px-2.5 py-2 text-left whitespace-nowrap";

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
              className="z-50 flex w-[440px] max-w-[calc(100vw-24px)] flex-col gap-3 rounded-[18px] border border-[var(--op-line-3)] bg-[var(--op-card)] p-4 text-[13px] text-[var(--op-ink)] shadow-[0_12px_32px_rgba(0,0,0,0.35)]"
            >
              <p className="m-0 text-[15px] font-semibold">How your contact file should look</p>
              <div className="overflow-x-auto rounded-[10px] border border-[var(--op-line-2)]">
                <table className="w-full border-collapse text-xs [&_tr:last-child>td]:border-b-0">
                  <thead className="bg-[var(--op-field)]">
                    <tr>{COLUMNS.map((c) => <th key={c} className={`${cell} font-semibold`}>{c}</th>)}</tr>
                  </thead>
                  <tbody>
                    {ROWS.map((row) => (
                      <tr key={row[0]}>{row.map((v) => <td key={v} className={`${cell} text-[var(--op-muted)]`}>{v}</td>)}</tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <ul className="m-0 flex list-disc flex-col gap-1 pl-4 text-xs text-[var(--op-muted)]">
                <li>The first row holds the column names.</li>
                <li>Name and phone number are required.</li>
                <li>Extra columns, like coupon, can fill template variables.</li>
                <li>Use .xlsx (up to 20 MB) or .csv (up to 500 MB).</li>
              </ul>
              <a href="/sample-contacts.xlsx" download className={`${primaryBtn} self-start pl-[22px]`}>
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
