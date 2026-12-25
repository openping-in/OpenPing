import { useEffect, useState } from "react";

import { API } from "@/lib/api";
import { Icon } from "../templates/-form-parts";

/** The number campaigns go out from, as "+91 98765 43210 (Business name)". Empty until known. */
export function useSendingNumber() {
  const [from, setFrom] = useState("");
  useEffect(() => {
    fetch(`${API}/whatsapp/connection`, { credentials: "include" })
      .then((r) => (r.ok ? r.json() : null))
      .then((c) => {
        const number = c?.connected && (c.display_phone_number || c.phone_number_id);
        if (number) setFrom(c.verified_name ? `${number} (${c.verified_name})` : number);
      })
      .catch(() => undefined);
  }, []);
  return from;
}

/** What is about to be sent, one plain line each. */
export function CampaignSummary({ rows }: { rows: [label: string, value: string, note?: string][] }) {
  return (
    <dl aria-label="Campaign summary" className="m-0 grid divide-y divide-[var(--op-line)] rounded-xl border border-[var(--op-line)] px-3.5">
      {rows.map(([label, value, note]) => (
        <div key={label} className="flex flex-wrap gap-x-4 gap-y-0.5 py-2.5 text-sm">
          <dt className="w-24 flex-none text-[var(--op-muted)]">{label}</dt>
          <dd className="m-0 min-w-0 flex-[1_1_180px] font-medium break-words text-[var(--op-ink)]">
            {value}
            {note && <span className="block text-xs font-normal text-[var(--op-muted)]">{note}</span>}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** What is still missing, so a disabled button always says why. */
export function StillNeeded({ items }: { items: string[] }) {
  if (!items.length) return null;
  return (
    <div role="status" className="rounded-xl bg-[var(--op-warn-bg)] px-3.5 py-3 text-[13px] text-[var(--op-ink)] shadow-[inset_0_0_0_1px_var(--op-warn-line)]">
      <p className="m-0 font-semibold">Still needed</p>
      <ul className="m-0 mt-1.5 flex list-none flex-col gap-1 p-0">
        {items.map((item) => (
          <li key={item} className="flex items-start gap-2">
            <span className="mt-0.5 text-[var(--op-warn)]"><Icon d="M12 7v6M12 16.5v.5" width={3} /></span>
            {item[0].toUpperCase() + item.slice(1)}
          </li>
        ))}
      </ul>
    </div>
  );
}
