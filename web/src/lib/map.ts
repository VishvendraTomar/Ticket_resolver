/** The live map: turns the logbook into boxes (docs/failure-modes/map.md). */

import type { MapOut, QuestionDetail, QuestionStep, StepAttempt, VersionSummary } from "@/lib/api";
import { stepViews } from "@/lib/steps";

export type BoxState =
  | "done"
  | "running"
  | "degraded"
  | "paused"
  | "failed"
  | "interrupted"
  | "person" // waits for someone to act
  | "skipped"
  | "waiting"
  | "idle"; // everything at once: nothing here at the moment

export const STATE_LABELS: Record<BoxState, string> = {
  done: "Done",
  running: "Running",
  degraded: "Done, with less",
  paused: "Paused, will retry",
  failed: "Failed",
  interrupted: "Interrupted",
  person: "Waits for a person",
  skipped: "Not needed",
  waiting: "Not yet",
  idle: "Quiet",
};

export type BoxId =
  | "upload"
  | "read"
  | "split"
  | "tag"
  | "review"
  | "embed"
  | "publish"
  | "knowledge"
  | "ask"
  | "filter"
  | "translate"
  | "search"
  | "judge"
  | "decide";

export type Box = { state: BoxState; label?: string; detail: string | null; tries?: number };
export type Boxes = Partial<Record<BoxId, Box>>;

export const BOX_NAMES: Record<BoxId, string> = {
  upload: "Document arrives",
  read: "Read the file",
  split: "Split into passages",
  tag: "Suggest country and topic",
  review: "Person confirms tags",
  embed: "Index for search",
  publish: "Person publishes",
  knowledge: "Published policies",
  ask: "Question arrives",
  filter: "What applies to them",
  translate: "Translate the question",
  search: "Search",
  judge: "Judge the passages",
  decide: "Result",
};

export const QUESTION_STEPS = ["filter", "translate", "search", "judge", "decide"] as const;
const DOCUMENT_STEPS = ["read", "split", "tag", "embed"] as const;

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? "" : "s"}`;
const num = (v: unknown): number | null => (typeof v === "number" ? v : null);
const list = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : []);

// --- Everything of the last hours ---

function counted(counts: Record<string, number> | undefined): Box {
  if (!counts) return { state: "idle", detail: null };
  // The worst one decides the colour, or a failure would hide behind a hundred successes.
  const order = ["failed", "interrupted", "running", "degraded", "done"] as const;
  const words = {
    failed: "failed",
    interrupted: "interrupted",
    running: "running",
    degraded: "with less",
    done: "done",
  };
  const seen = order.filter((s) => counts[s]);
  return {
    state: seen[0] ?? "idle",
    detail: seen.map((s) => `${counts[s]} ${words[s]}`).join(" · ") || null,
  };
}

export function overviewBoxes(map: MapOut): Boxes {
  const boxes: Boxes = {};
  for (const s of DOCUMENT_STEPS) boxes[s] = counted(map.documents[s]);
  for (const s of QUESTION_STEPS) boxes[s] = counted(map.questions[s]);
  const people = (n: number): Box =>
    n ? { state: "person", detail: `${n} waiting` } : { state: "idle", detail: null };
  boxes.review = people(map.waiting_for_review);
  boxes.publish = people(map.waiting_for_publishing);
  boxes.upload = { state: "idle", detail: null };
  boxes.ask = { state: "idle", detail: null };
  boxes.knowledge = knowledgeBox(map);
  return boxes;
}

export function knowledgeBox(map: MapOut): Box {
  const places = Object.values(map.passages_by_place);
  const total = places.reduce((a, b) => a + b, 0);
  return {
    state: total ? "done" : "idle",
    label: total ? "Ready" : undefined,
    detail: total ? `${plural(total, "passage")}, ${plural(places.length, "place")}` : "empty",
  };
}

// --- One document ---

export function documentBoxes(attempts: StepAttempt[], version: VersionSummary): Boxes {
  const [read, split, tag, , embed] = stepViews(attempts, version);
  const confirmed = version.tags_confirmed_at !== null;
  const published = version.published_at !== null;
  return {
    upload: { state: "done", detail: version.file_name },
    read,
    split,
    tag,
    review: confirmed
      ? { state: "done", detail: version.jurisdiction_code }
      : { state: version.pipeline_status === "awaiting_review" ? "person" : "waiting", detail: null },
    embed,
    publish: published
      ? { state: "done", detail: version.status === "retired" ? "withdrawn since" : null }
      : { state: version.pipeline_status === "ready" ? "person" : "waiting", detail: null },
  };
}

// --- One question ---

const RESULTS: Record<string, string> = {
  ok: "policy found",
  needs_context: "need to know more",
  no_evidence: "no policy covers this",
  only_overridden: "only a replaced rule",
};

function outcome({ step, summary: s }: QuestionStep): string | null {
  switch (step) {
    case "filter": {
      const all = num((s.cuts as Record<string, unknown> | undefined)?.published);
      return all === null ? plural(num(s.chunks) ?? 0, "passage") : `${num(s.chunks)} of ${all} passages`;
    }
    case "translate": {
      const failed = list(s.untranslated);
      if (failed.length) return `couldn't translate into ${failed.join(", ")}`;
      const into = list(s.into);
      return into.length ? `also in ${into.join(", ")}` : "no other language needed";
    }
    case "search":
      return `${num(s.found) ?? 0} found`;
    case "judge":
      return num(s.kept) === null ? "judge was down" : `${num(s.kept)} of ${num(s.judged)} kept`;
    case "decide":
      return RESULTS[String(s.status)] ?? null;
  }
}

function skipped(step: QuestionStep["step"], q: QuestionDetail): string {
  if (!q.steps.some((s) => s.step === "filter")) return "country not known";
  if (step !== "judge") return "not recorded";
  const found = q.steps.findLast((s) => s.step === "search")?.summary.found;
  return found === 0 ? "nothing to judge" : "no judge is set up";
}

export function questionBoxes(q: QuestionDetail): Boxes {
  const boxes: Boxes = { ask: { state: "done", detail: null } };
  for (const step of QUESTION_STEPS) {
    const mine = q.steps.filter((s) => s.step === step);
    const last = mine.at(-1);
    if (!last) {
      boxes[step] =
        q.status === "done"
          ? { state: "skipped", detail: skipped(step, q) }
          : { state: "waiting", detail: null };
      continue;
    }
    const paused = last.status === "failed" && q.status === "paused";
    boxes[step] = {
      state: paused ? "paused" : last.status,
      detail: last.error ?? (last.finished_at ? outcome(last) : null),
      tries: mine.length,
    };
  }
  return boxes;
}

// --- Inside the filter and the search ---

export type Cut = { label: string; left: number; note: string | null };

/** How many passages were left after each cut, in order. */
export function cuts(q: QuestionDetail): Cut[] {
  const last = (step: QuestionStep["step"]) =>
    q.steps.findLast((s) => s.step === step && s.finished_at && s.status !== "failed")?.summary;
  const filter = last("filter");
  const c = filter?.cuts as Record<string, number> | undefined;
  if (!filter || !c) return [];
  const out: Cut[] = [
    { label: "Published policies", left: c.published, note: null },
    { label: "For their place", left: c.place, note: list(filter.places).join(" → ") },
    { label: "Valid on the date", left: c.date, note: String(filter.event_date) },
    { label: "For their worker type", left: c.scope, note: null },
  ];
  const found = num(last("search")?.found);
  if (found !== null) out.push({ label: "Found by the search", left: found, note: null });
  const kept = num(last("judge")?.kept);
  if (kept !== null) out.push({ label: "Kept by the judge", left: kept, note: null });
  const shown = num(last("decide")?.passages);
  if (shown !== null) out.push({ label: "Returned", left: shown, note: null });
  return out;
}

export function took(started: string, finished: string | null): string | null {
  if (!finished) return null;
  const ms = Date.parse(finished) - Date.parse(started);
  return ms < 1000 ? `${Math.max(0, ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}
