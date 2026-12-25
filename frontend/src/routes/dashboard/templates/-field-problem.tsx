import { useTemplateBuilder } from "@/stores/template-builder";

import { type Check, templateChecks } from "./-template-checks";

/** What is wrong with one part of the template, shown right under that part. */
export function FieldProblem({ area }: { area: NonNullable<Check["area"]> }) {
  const s = useTemplateBuilder();
  const problem = templateChecks(s, false).find((c) => !c.ok && c.area === area);
  if (!problem) return null;
  return <span role="status" className="text-xs text-[var(--op-warn)]">{problem.why}</span>;
}
