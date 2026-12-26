"use client";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import type { VersionSummary } from "@/lib/api";
import { useApi, useQuery } from "@/lib/hooks";
import { type StepView, stepViews } from "@/lib/steps";
import { usePolling } from "@/lib/use-polling";

const LABELS: Record<StepView["state"], string> = {
  done: "Done",
  running: "Running",
  degraded: "Done, with less",
  failed: "Failed",
  interrupted: "Interrupted",
  waiting: "Not yet",
};

/** What happened at each processing step, and where it stopped. */
export function StepList({
  workspaceId,
  version,
  active,
}: {
  workspaceId: string;
  version: VersionSummary;
  active: boolean;
}) {
  const api = useApi();
  const steps = useQuery(`steps:${version.id}:${version.pipeline_status}`, () =>
    api.steps(workspaceId, version.id),
  );
  usePolling(active, steps.reload);
  if (!steps.data?.length) return null; // processed before steps were recorded
  return (
    <Card>
      <CardHeader>
        <CardTitle>Processing steps</CardTitle>
      </CardHeader>
      <CardContent>
        <ol className="flex flex-col gap-2 text-sm">
          {stepViews(steps.data, version).map((s) => (
            <li key={s.name} className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <Badge
                variant={
                  s.state === "failed" || s.state === "interrupted"
                    ? "destructive"
                    : s.state === "done"
                      ? "default"
                      : s.state === "waiting"
                        ? "outline"
                        : "secondary"
                }
              >
                {LABELS[s.state]}
              </Badge>
              <span className="font-medium">{s.name}</span>
              {s.detail && <span className="text-muted-foreground">{s.detail}</span>}
              {s.tries > 1 && <span className="text-muted-foreground">attempt {s.tries}</span>}
            </li>
          ))}
        </ol>
      </CardContent>
    </Card>
  );
}
