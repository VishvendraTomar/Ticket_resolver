import { describe, expect, it } from "vitest";

import type { StepAttempt, VersionSummary } from "@/lib/api";
import { stepViews } from "@/lib/steps";

const version = { stalled: false, tags_confirmed_at: null } as VersionSummary;

function attempt(step: StepAttempt["step"], over: Partial<StepAttempt> = {}): StepAttempt {
  return {
    step,
    attempt: 1,
    status: "done",
    summary: {},
    error_kind: null,
    error: null,
    started_at: "2026-01-01T00:00:00Z",
    finished_at: null,
    ...over,
  };
}

describe("stepViews", () => {
  it("shows every step in order, also the ones not reached", () => {
    const views = stepViews([attempt("read")], version);
    expect(views.map((v) => v.state)).toEqual(["done", "waiting", "waiting", "waiting", "waiting"]);
    expect(views[3].name).toBe("Tags confirmed by a person");
  });

  it("shows the last attempt and how many there were", () => {
    const views = stepViews(
      [
        attempt("embed", { status: "failed", error: "503", summary: { embedded: 128 } }),
        attempt("embed", { attempt: 2, summary: { chunks: 150, embedded: 22, already_saved: 128, copied: 0 } }),
      ],
      { ...version, tags_confirmed_at: "2026-01-01T00:00:00Z" },
    );
    expect(views[3].state).toBe("done");
    expect(views[4]).toEqual({
      name: "Index for search",
      state: "done",
      detail: "150 of 150 chunks · 128 were already saved",
      tries: 2,
    });
  });

  it("doesn't call a step running when its worker is gone", () => {
    const running = [attempt("read", { status: "running" })];
    expect(stepViews(running, version)[0].state).toBe("running");
    expect(stepViews(running, { ...version, stalled: true })[0].state).toBe("interrupted");
  });
});
