"use client";

import { type FormEvent, useState } from "react";

import { JurisdictionField } from "@/components/knowledge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { AskIn, Jurisdiction, ScopeField } from "@/lib/api";

/** Ask as someone else: the way to try the system. */
export function AskForm({
  jurisdictions,
  scopeFields,
  busy,
  onAsk,
}: {
  jurisdictions: Jurisdiction[];
  scopeFields: ScopeField[];
  busy: boolean;
  onAsk: (question: AskIn) => void;
}) {
  const [query, setQuery] = useState("");
  const [place, setPlace] = useState("");
  const [date, setDate] = useState("");
  const [scope, setScope] = useState<Record<string, string>>({});
  const places = jurisdictions.filter((j) => j.level === "country" || j.level === "state");
  const where = places.find((j) => j.code === place);
  const wrongPlace = place !== "" && !where;

  function submit(e: FormEvent) {
    e.preventDefault();
    const inState = where?.level === "state";
    onAsk({
      query: query.trim(),
      requester: {
        country: inState ? (where.parent_code ?? undefined) : where?.code,
        state: inState ? where.code : undefined,
        scope: Object.fromEntries(Object.entries(scope).filter(([, v]) => v)),
        event_date: date || undefined,
      },
    });
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <div className="flex flex-col gap-1">
        <Label htmlFor="ask-query">Question</Label>
        <Input
          id="ask-query"
          value={query}
          maxLength={2000}
          placeholder="How many days of annual leave do I get?"
          onChange={(e) => setQuery(e.target.value)}
        />
      </div>
      <div className="flex flex-wrap gap-3">
        <div className="flex flex-col gap-1">
          <Label htmlFor="ask-place">Country or state</Label>
          <JurisdictionField
            id="ask-place"
            label="Country or state"
            value={place}
            onChange={setPlace}
            jurisdictions={places}
          />
        </div>
        <div className="flex flex-col gap-1">
          <Label htmlFor="ask-date">Date it is about</Label>
          <Input
            id="ask-date"
            type="date"
            className="w-40"
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </div>
        {scopeFields.map((f) => (
          <div key={f.id} className="flex flex-col gap-1">
            <Label htmlFor={`ask-${f.key}`}>{f.name}</Label>
            <select
              id={`ask-${f.key}`}
              value={scope[f.key] ?? ""}
              onChange={(e) => setScope({ ...scope, [f.key]: e.target.value })}
              className="h-9 rounded-md border bg-background px-2 text-sm"
            >
              <option value="">not known</option>
              {f.allowed_values.map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
          </div>
        ))}
      </div>
      {wrongPlace && (
        <p role="alert" className="text-sm text-destructive">
          Pick a country or state from the list, or leave it empty.
        </p>
      )}
      <div>
        <Button type="submit" disabled={busy || !query.trim() || wrongPlace}>
          {busy ? "Working…" : "Ask"}
        </Button>
      </div>
    </form>
  );
}
