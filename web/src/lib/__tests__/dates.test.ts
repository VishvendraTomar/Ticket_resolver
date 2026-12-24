import { describe, expect, it } from "vitest";

import { localToday, period, versionLabel } from "@/lib/dates";

const v = (status: "draft" | "published" | "retired", from: string, to: string | null) => ({
  status,
  effective_from: from,
  effective_to: to,
});

describe("version dates", () => {
  it("counts the end date as the first day without the policy", () => {
    const ending = v("published", "2026-01-01", "2026-07-01");
    expect(versionLabel(ending, "2026-06-30")).toBe("Published");
    expect(versionLabel(ending, "2026-07-01")).toBe("Ended");
    expect(period(ending)).toBe("applies from 2026-01-01, stops on 2026-07-01");
  });

  it("separates ended, withdrawn and not started", () => {
    expect(versionLabel(v("retired", "2026-01-01", null), "2026-06-01")).toBe("Withdrawn");
    expect(versionLabel(v("published", "2026-09-01", null), "2026-06-01")).toBe(
      "Published, not started",
    );
  });

  it("uses the local calendar day", () => {
    expect(localToday(new Date(2026, 0, 5, 23, 59))).toBe("2026-01-05");
  });
});
