import { useId, useRef, useState } from "react";

import { TemplatePreview } from "@/components/template-preview";
import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";

import { field, hintCls, labelCls } from "./-form-parts";
import { exampleVariables, type Template } from "./-template-meta";

const pill = "min-h-11 cursor-pointer rounded-full border-0 px-5 text-sm font-semibold disabled:cursor-default disabled:opacity-50";

/** Sends this template for real to one number, with its approved example values in the blanks. */
export function SendTest({ t, onClose }: { t: Template; onClose: () => void }) {
  const id = useId();
  const [phone, setPhone] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState("");
  // State lands a render late, so a fast second submit needs a ref to be stopped.
  const busy = useRef(false);
  const variables = exampleVariables(t.components);

  async function send(e: React.FormEvent) {
    e.preventDefault();
    if (busy.current) return;
    busy.current = true;
    setError("");
    setState("sending");
    try {
      const res = await fetch(`${API}/broadcasts/test`, {
        method: "POST",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ template_id: t.id, phone, variables }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) setError(formatError(data.detail, "The test wasn't sent. Try again."));
      setState(res.ok ? "sent" : "idle");
    } catch {
      setError("We couldn't confirm that the test was sent. Check the phone before you try again.");
      setState("idle");
    } finally {
      busy.current = false;
    }
  }

  return (
    <form
      aria-label="Send a test"
      onSubmit={send}
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        // Closes this form only, not the details it may be open in.
        e.stopPropagation();
        onClose();
      }}
      className="flex flex-col gap-3"
    >
      <span className="text-[15px] font-semibold">Send a test</span>
      <TemplatePreview components={t.components} values={variables} inbox />
      {state === "sent" ? (
        <p role="status" className="m-0 rounded-xl bg-[var(--op-ok-bg)] px-3.5 py-2.5 text-[13px] text-[var(--op-ok)]">
          Sent to {phone}. It should arrive in a few seconds.
        </p>
      ) : (
        <label htmlFor={id} className="flex flex-col gap-1.5">
          <span className={labelCls}>Phone number</span>
          <input
            id={id}
            type="tel"
            autoFocus
            required
            autoComplete="tel"
            value={phone}
            disabled={state === "sending"}
            onChange={(e) => setPhone(e.target.value)}
            placeholder="+91 98765 43210"
            aria-invalid={!!error}
            aria-describedby={`${id}-help${error ? ` ${id}-error` : ""}`}
            className={`${field} min-h-11`}
          />
          <span className={hintCls}>Include the country code.</span>
        </label>
      )}
      {error && <p id={`${id}-error`} role="alert" className="m-0 rounded-xl bg-[var(--op-bad-bg)] px-3.5 py-2.5 text-[13px] text-[var(--op-bad)]">{error}</p>}
      {state !== "sent" && (
        <p id={`${id}-help`} className={`m-0 leading-normal ${hintCls}`}>
          This sends one real WhatsApp message, and Meta may charge for it. Any blanks are filled with the template&rsquo;s example values.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        {state === "sent" ? (
          <>
            <button type="button" autoFocus onClick={onClose} className={`${pill} flex-1 bg-[#C2410C] text-white`}>Done</button>
            <button type="button" onClick={() => setState("idle")} className={`${pill} flex-1 bg-[var(--op-field)] text-[var(--op-ink)]`}>Send another</button>
          </>
        ) : (
          <>
            <button type="submit" disabled={state === "sending" || !phone.trim()} className={`${pill} flex-1 bg-[#C2410C] text-white`}>
              {state === "sending" ? "Sending…" : "Send"}
            </button>
            <button type="button" disabled={state === "sending"} onClick={onClose} className={`${pill} flex-1 bg-[var(--op-field)] text-[var(--op-ink)]`}>Cancel</button>
          </>
        )}
      </div>
    </form>
  );
}
