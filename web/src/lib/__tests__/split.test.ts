import { describe, expect, it } from "vitest";

import type { PlaceLabel, SectionOut } from "@/lib/api";
import { buildParts, initialPlaces, parseCodes } from "@/lib/split";

const row = (text: string, codes: string[], unit: number): PlaceLabel => ({
  where: "row",
  text,
  codes,
  unit,
});

function section(units: string[], other_places: PlaceLabel[]): SectionOut {
  return { units, other_places } as SectionOut;
}

describe("splitting a section by place", () => {
  it("prefills the places that were found", () => {
    const s = section(
      ["Intro", "| Germany |", "| Austria, Germany |"],
      [row("Germany", ["DE"], 1), row("Austria", ["AT"], 2), row("Germany", ["DE"], 2)],
    );
    expect(initialPlaces(s)).toEqual(["", "DE", "AT, DE"]);
  });

  it("doesn't guess when a name has two meanings", () => {
    const s = section(["| Georgia |"], [row("Georgia", ["GE", "US-GA"], 0)]);
    expect(initialPlaces(s)).toEqual([null]);
  });

  it("reads codes the way people type them", () => {
    expect(parseCodes(" de, fr;DE  us-ca ")).toEqual(["DE", "FR", "US-CA"]);
  });

  it("repeats shared pieces in every part and keeps one part for everyone", () => {
    expect(buildParts(["", "DE", "FR", "AT, DE"])).toEqual([
      { jurisdiction_code: "DE", units: [0, 1, 3] },
      { jurisdiction_code: "FR", units: [0, 2] },
      { jurisdiction_code: "AT", units: [0, 3] },
      { jurisdiction_code: null, units: [0] },
    ]);
  });

  it("makes no part for everyone when every piece has a place", () => {
    expect(buildParts(["DE", "FR"]).map((p) => p.jurisdiction_code)).toEqual(["DE", "FR"]);
  });
});
