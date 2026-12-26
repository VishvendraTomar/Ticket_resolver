import type { VersionSummary } from "@/lib/api";

type Dated = Pick<VersionSummary, "status" | "effective_from" | "effective_to">;

/** Today where the reader is, as YYYY-MM-DD (dates in this form compare as text). */
export function localToday(now: Date = new Date()): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}

/** `retired` in the API means withdrawn: published by mistake, never used again. */
export function versionLabel(v: Dated, today: string): string {
  if (v.status === "retired") return "Withdrawn";
  if (v.status === "draft") return "Draft";
  if (v.effective_to && v.effective_to <= today) return "Ended";
  if (v.effective_from && v.effective_from > today) return "Published, not started";
  return "Published";
}

/** `effective_to` is the first day without the policy, so never say "until". */
export function period(v: Pick<Dated, "effective_from" | "effective_to">): string {
  if (!v.effective_from) return "";
  const start = `applies from ${v.effective_from}`;
  return v.effective_to ? `${start}, stops on ${v.effective_to}` : start;
}
