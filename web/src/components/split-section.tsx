"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { useWorkspace } from "@/components/workspace-shell";
import { ApiError, type SectionOut } from "@/lib/api";
import { useApi } from "@/lib/hooks";
import { buildParts, initialPlaces, parseCodes } from "@/lib/split";

/** Shown on a section that names other places: tag it, split it, or confirm it when publishing. */
export function MixedPlaces({
  section,
  versionId,
  onSplit,
}: {
  section: SectionOut;
  versionId: string;
  onSplit: () => void;
}) {
  const [open, setOpen] = useState(false);
  const names = [...new Set(section.other_places.map((p) => p.text))];
  const inPieces = section.other_places.some((p) => p.unit !== null);
  return (
    <Alert className="mt-3">
      <AlertTitle>
        Names {names.slice(0, 6).join(", ")}
        {names.length > 6 ? ` and ${names.length - 6} more` : ""}
      </AlertTitle>
      <AlertDescription>
        <p>
          Everyone this section is tagged for sees all of it. If it is for one place, set that
          jurisdiction below.
          {inPieces && section.units.length > 1
            ? " If it holds rules for several places, split it."
            : " If it holds rules for several places, split them in the file and upload it again."}
        </p>
        {inPieces && section.units.length > 1 && !open && (
          <Button type="button" variant="outline" size="sm" onClick={() => setOpen(true)}>
            Split by place
          </Button>
        )}
        {open && (
          <SplitEditor
            section={section}
            versionId={versionId}
            onCancel={() => setOpen(false)}
            onSplit={onSplit}
          />
        )}
      </AlertDescription>
    </Alert>
  );
}

function SplitEditor({
  section,
  versionId,
  onCancel,
  onSplit,
}: {
  section: SectionOut;
  versionId: string;
  onCancel: () => void;
  onSplit: () => void;
}) {
  const api = useApi();
  const workspace = useWorkspace();
  const [places, setPlaces] = useState(() => initialPlaces(section));
  const [busy, setBusy] = useState(false);
  const undecided = places.some((p) => p === null);
  const parts = undecided ? [] : buildParts(places as string[]);

  async function split() {
    setBusy(true);
    try {
      await api.splitSection(workspace.id, versionId, section.id, parts);
      toast.success(`Split into ${parts.length} sections. Check their tags, then confirm.`);
      onSplit();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Couldn't split the section");
      setBusy(false);
    }
  }

  return (
    <div className="mt-2 flex w-full flex-col gap-2">
      <p>
        Give each piece its country code (DE, or AT, DE for two). Leave it empty if it is for
        everyone: it is then repeated in every part. Check the prefilled codes.
      </p>
      <ul className="flex max-h-96 flex-col gap-2 overflow-auto">
        {section.units.map((text, i) => {
          const ambiguous = section.other_places.filter((p) => p.unit === i && p.codes.length > 1);
          return (
            <li key={i} className="flex items-start gap-2">
              <Input
                className="w-28 shrink-0 text-foreground"
                aria-label={`Places for piece ${i + 1}`}
                placeholder={places[i] === null ? "choose" : "everyone"}
                aria-invalid={places[i] === null}
                value={places[i] ?? ""}
                onChange={(e) => {
                  // Emptying an ambiguous piece asks again; it never silently means "everyone".
                  const value = e.target.value || (ambiguous.length ? null : "");
                  setPlaces((all) => all.map((p, j) => (j === i ? value : p)));
                }}
              />
              <span className="line-clamp-3 min-w-0 break-words text-foreground">
                {text}
                {places[i] === null && (
                  <span className="block text-xs">
                    {ambiguous.map((p) => `${p.text}: ${p.codes.join(" or ")}?`).join(" ")}{" "}
                    <button
                      type="button"
                      className="underline"
                      onClick={() => setPlaces((all) => all.map((p, j) => (j === i ? "" : p)))}
                    >
                      Neither, it is for everyone
                    </button>
                  </span>
                )}
              </span>
            </li>
          );
        })}
      </ul>
      <p role="status">
        {undecided
          ? "Choose a place for the marked pieces first."
          : `Result: ${parts
              .map((p) => `${p.jurisdiction_code ?? "everyone"} (${p.units.length})`)
              .join(", ")}`}
      </p>
      <div className="flex gap-2">
        <Button
          type="button"
          size="sm"
          onClick={split}
          disabled={busy || parts.length < 2 || !places.some((p) => p && parseCodes(p).length)}
        >
          {busy ? "Splitting…" : "Split"}
        </Button>
        <Button type="button" size="sm" variant="ghost" onClick={onCancel} disabled={busy}>
          Cancel
        </Button>
      </div>
    </div>
  );
}
