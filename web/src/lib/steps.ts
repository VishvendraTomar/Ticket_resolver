import type { StepAttempt, VersionSummary } from "@/lib/api";

export type StepView = {
  name: string;
  state: "done" | "running" | "degraded" | "failed" | "interrupted" | "waiting";
  /** What came out, or what went wrong. */
  detail: string | null;
  tries: number;
};

const LINE: { step: StepAttempt["step"]; name: string }[] = [
  { step: "read", name: "Read the file" },
  { step: "split", name: "Split into sections" },
  { step: "tag", name: "Suggest tags" },
  { step: "embed", name: "Index for search" },
];

function count(n: unknown, one: string): string | null {
  return typeof n === "number" ? `${n} ${one}${n === 1 ? "" : "s"}` : null;
}

function sum(...values: unknown[]): number {
  return values.reduce<number>((total, v) => total + (typeof v === "number" ? v : 0), 0);
}

function result({ step, summary: s }: StepAttempt): string | null {
  const parts =
    step === "read"
      ? [count(s.pages, "page"), s.parser]
      : step === "split"
        ? [count(s.sections, "section"), count(s.chunks, "chunk")]
        : step === "tag"
          ? [
              s.status === "ok"
                ? `suggestions for ${count(s.sections_with_suggestions, "section")}`
                : s.status,
            ]
          : [
              `${sum(s.embedded, s.copied, s.already_saved)} of ${count(s.chunks, "chunk")}`,
              s.already_saved ? `${s.already_saved} were already saved` : null,
              s.copied ? `${s.copied} reused from the same text` : null,
            ];
  return parts.filter(Boolean).join(" · ") || null;
}

/** The document line: each step's last attempt, with the review by a person in its place. */
export function stepViews(attempts: StepAttempt[], version: VersionSummary): StepView[] {
  const views = LINE.map(({ step, name }): StepView => {
    const mine = attempts.filter((a) => a.step === step);
    const last = mine.at(-1);
    if (!last) return { name, state: "waiting", detail: null, tries: 0 };
    // The worker is gone, but nobody has closed the attempt yet.
    const state = last.status === "running" && version.stalled ? "interrupted" : last.status;
    return { name, state, detail: last.error ?? result(last), tries: mine.length };
  });
  views.splice(3, 0, {
    name: "Tags confirmed by a person",
    state: version.tags_confirmed_at ? "done" : "waiting",
    detail: null,
    tries: version.tags_confirmed_at ? 1 : 0,
  });
  return views;
}
