import type { SectionOut, SplitPart } from "@/lib/api";

/**
 * Splitting a section by place. The editor gives each piece (table row, paragraph, list item)
 * one or more country codes, or leaves it empty for "everyone".
 */

/** Codes found in the text, per piece. `null`: the name is ambiguous, so the editor must choose. */
export function initialPlaces(section: SectionOut): (string | null)[] {
  return section.units.map((_, i) => {
    const labels = section.other_places.filter((p) => p.unit === i);
    if (labels.some((p) => p.codes.length > 1)) return null;
    return [...new Set(labels.map((p) => p.codes[0]))].join(", ");
  });
}

export function parseCodes(value: string): string[] {
  const codes = value.split(/[,;\s]+/).map((c) => c.trim().toUpperCase());
  return [...new Set(codes.filter(Boolean))];
}

/**
 * One part per place, plus one for everyone. Pieces for everyone are repeated in each part,
 * so a table row keeps the sentence that explains it.
 */
export function buildParts(places: string[]): SplitPart[] {
  const codes = places.map(parseCodes);
  const shared = codes.flatMap((c, i) => (c.length ? [] : [i]));
  const parts: SplitPart[] = [...new Set(codes.flat())].map((code) => ({
    jurisdiction_code: code,
    units: codes.flatMap((c, i) => (!c.length || c.includes(code) ? [i] : [])),
  }));
  if (shared.length) parts.push({ jurisdiction_code: null, units: shared });
  return parts;
}
