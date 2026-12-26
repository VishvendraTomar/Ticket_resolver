import { describe, expect, it } from "vitest";

import type { MapOut, QuestionDetail, QuestionStep, VersionSummary } from "@/lib/api";
import { cuts, documentBoxes, overviewBoxes, questionBoxes, STATE_LABELS, took } from "@/lib/map";

function step(name: QuestionStep["step"], over: Partial<QuestionStep> = {}): QuestionStep {
  return {
    step: name,
    attempt: 1,
    status: "done",
    summary: {},
    error_kind: null,
    error: null,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: "2026-01-01T00:00:01Z",
    ...over,
  };
}

function question(status: QuestionDetail["status"], steps: QuestionStep[]): QuestionDetail {
  return {
    id: "q",
    status,
    input: null,
    tries: 1,
    error: null,
    created_at: "",
    finished_at: null,
    steps,
    result: null,
  };
}

const filter = step("filter", {
  summary: {
    places: ["DE", "EU", "GLOBAL"],
    event_date: "2026-05-01",
    chunks: 4,
    cuts: { published: 40, place: 9, date: 6, scope: 4 },
  },
});
const empty: MapOut = {
  hours: 24,
  documents: {},
  questions: {},
  waiting_for_review: 0,
  waiting_for_publishing: 0,
  passages_by_place: {},
};

describe("questionBoxes", () => {
  it("shows where a paused question stopped, and nothing after it", () => {
    const failed = step("search", { status: "failed", error: "EmbeddingUnavailable" });
    const boxes = questionBoxes(question("paused", [filter, step("translate"), failed]));
    expect(boxes.filter).toMatchObject({ state: "done", detail: "4 of 40 passages" });
    expect(boxes.search).toMatchObject({ state: "paused", detail: "EmbeddingUnavailable" });
    expect(boxes.judge?.state).toBe("waiting");
  });

  it("says why a step was skipped, instead of 'not yet'", () => {
    const done = question("done", [filter, step("search", { summary: { found: 3 } })]);
    expect(questionBoxes(done).judge).toEqual({ state: "skipped", detail: "no judge is set up" });
    const nothing = question("done", [filter, step("search", { summary: { found: 0 } })]);
    expect(questionBoxes(nothing).judge?.detail).toBe("nothing to judge");
    const noCountry = question("done", [step("decide", { summary: { status: "needs_context" } })]);
    expect(questionBoxes(noCountry).filter?.detail).toBe("country not known");
  });

  it("uses the last attempt and counts them", () => {
    const steps = [
      step("search", { status: "failed", error: "x" }),
      step("search", { attempt: 2, summary: { found: 7 } }),
    ];
    expect(questionBoxes(question("done", steps)).search).toEqual({
      state: "done",
      detail: "7 found",
      tries: 2,
    });
  });
});

describe("cuts", () => {
  it("lists what was left after each cut", () => {
    const q = question("done", [
      filter,
      step("search", { summary: { found: 4 } }),
      step("judge", { summary: { judged: 4, kept: 1 } }),
      step("decide", { summary: { passages: 1 } }),
    ]);
    expect(cuts(q).map((c) => c.left)).toEqual([40, 9, 6, 4, 4, 1, 1]);
    expect(cuts(q)[1].note).toBe("DE → EU → GLOBAL");
  });

  it("stops where the question stopped", () => {
    const q = question("paused", [filter, step("search", { status: "failed" })]);
    expect(cuts(q)).toHaveLength(4);
    expect(cuts(question("running", []))).toEqual([]);
  });
});

describe("overviewBoxes", () => {
  it("doesn't let successes hide a failure", () => {
    const boxes = overviewBoxes({ ...empty, questions: { search: { done: 99, failed: 1 } } });
    expect(boxes.search).toEqual({ state: "failed", detail: "1 failed · 99 done" });
  });

  it("shows what waits for a person", () => {
    const boxes = overviewBoxes({ ...empty, waiting_for_review: 2 });
    expect(boxes.review).toEqual({ state: "person", detail: "2 waiting" });
    expect(boxes.publish?.state).toBe("idle");
  });
});

it("documentBoxes shows whose turn it is", () => {
  const version = {
    pipeline_status: "ready",
    tags_confirmed_at: "2026-01-01T00:00:00Z",
    published_at: null,
    jurisdiction_code: "DE",
    file_name: "leave.pdf",
    stalled: false,
    status: "draft",
  } as VersionSummary;
  const boxes = documentBoxes([], version);
  expect(boxes.review).toEqual({ state: "done", detail: "DE" });
  expect(boxes.publish?.state).toBe("person");
});

it("every state has its own word", () => {
  const words = Object.values(STATE_LABELS);
  expect(new Set(words).size).toBe(words.length);
});

it("took", () => {
  expect(took("2026-01-01T00:00:00.000Z", "2026-01-01T00:00:00.250Z")).toBe("250 ms");
  expect(took("2026-01-01T00:00:00Z", "2026-01-01T00:00:02.340Z")).toBe("2.3 s");
  expect(took("2026-01-01T00:00:00Z", null)).toBeNull();
});
