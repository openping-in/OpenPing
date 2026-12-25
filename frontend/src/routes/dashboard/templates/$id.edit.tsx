import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { allTemplates } from "@/lib/all-templates";
import { API } from "@/lib/api";
import { formatError } from "@/lib/api-error";
import { Skeleton } from "@/components/op";
import { useTemplateBuilder } from "@/stores/template-builder";

import { TemplateForm } from "./-template-form";
import { explain, type Template } from "./-template-meta";
import { StatusChip } from "./-template-parts";

export const Route = createFileRoute("/dashboard/templates/$id/edit")({
  component: EditTemplatePage,
});

function EditTemplatePage() {
  const navigate = useNavigate();
  const { id } = Route.useParams();
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [template, setTemplate] = useState<Template | null>(null);
  const status = template?.status ?? "";
  const problem = template && explain(template);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const { buildPayload, hydrate, name } = useTemplateBuilder();

  useEffect(() => {
    // Templates have no detail GET endpoint; read this template from the list.
    allTemplates<Template>()
      .then((list) => {
        const template = list.find((t) => String(t.id) === id);
        if (!template) throw new Error("Template not found");
        hydrate(template);
        setTemplate(template);
      })
      .catch((e) => setLoadError(e instanceof Error ? e.message : "Could not load template"))
      .finally(() => setLoading(false));
  }, [id, hydrate]);

  async function onSave() {
    setError("");
    setSaving(true);
    try {
      const res = await fetch(`${API}/templates/${id}`, {
        method: "PUT",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(buildPayload()),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        setError(formatError(data.detail, "Could not save template"));
        return;
      }
      toast.success(
        data.submitted_to_meta
          ? `${name} was sent back to Meta for review.`
          : `Saved ${name} as a draft. Connect WhatsApp to send it to Meta.`,
      );
      navigate({ to: "/dashboard/templates", ignoreBlocker: true });
    } catch {
      setError("Could not reach the server");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex flex-1 flex-col gap-4 px-6 pt-[26px] pb-6">
      {loading ? (
        <div role="status" aria-label="Loading" className="grid items-start gap-4 lg:grid-cols-[1fr_340px]">
          <div className="flex flex-col gap-4">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-40 rounded-[22px]" />)}</div>
          <Skeleton className="h-[420px] rounded-[22px]" />
        </div>
      ) : loadError ? (
        <p role="alert" className="m-0 text-sm text-[var(--op-bad)]">{loadError}</p>
      ) : (
        <TemplateForm
          title="Edit template"
          badge={status ? <StatusChip status={status} /> : undefined}
          subtitle={<><span className="font-medium text-[var(--op-ink)]">{name}</span> · Change what you need. The whole template is sent to Meta again.</>}
          submitLabel="Resubmit for review"
          saving={saving}
          error={error}
          lockIdentity
          notice={
            status === "APPROVED"
              ? "Editing sends the template back into review. The approved version keeps sending until Meta finishes reviewing this one. Meta allows 10 edits per 30 days, or 1 per 24 hours, on an approved template."
              : problem ? (
                  <div className="flex flex-col gap-1 rounded-2xl border border-[var(--op-bad-line)] bg-[var(--op-bad-bg)] px-4 py-3.5 text-[13px] leading-normal text-[var(--op-ink-2)]">
                    <span className="text-sm font-semibold text-[var(--op-ink)]">{problem.title}</span>
                    <span>{problem.plain}</span>
                    <span><b className="font-semibold">What to do:</b> {problem.next}</span>
                  </div>
                ) : "Fixing sends the template back to Meta for a fresh review."
          }
          onSubmit={onSave}
        />
      )}
    </div>
  );
}
