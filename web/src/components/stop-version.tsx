"use client";

import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useWorkspace } from "@/components/workspace-shell";
import { ApiError, type VersionDetail } from "@/lib/api";
import { useApi } from "@/lib/hooks";

/** Two different things: a policy that ended, and one that should never have been published. */
export function StopVersion({ version, onDone }: { version: VersionDetail; onDone: () => void }) {
  const api = useApi();
  const workspace = useWorkspace();
  const [endsOn, setEndsOn] = useState(version.effective_to ?? "");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<string>) {
    setBusy(true);
    try {
      toast.success(await action());
      onDone();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "That didn't work");
    } finally {
      setBusy(false);
    }
  }

  const end = (date: string | null) =>
    run(async () => {
      await api.endVersion(workspace.id, version.id, date);
      return date ? `Stops applying on ${date}` : "End date removed";
    });

  const withdraw = () =>
    run(async () => {
      const { reopened } = await api.withdrawVersion(workspace.id, version.id, reason);
      const again = reopened.map((v) => `version ${v.version_number}`).join(", ");
      return again ? `Withdrawn. In its place, ${again} applies again.` : "Withdrawn";
    });

  return (
    <Card>
      <CardHeader>
        <CardTitle>Stop using this version</CardTitle>
        <CardDescription>
          If the rules changed, you don&apos;t need this: publish a new version and this one ends by
          itself.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-6 md:grid-cols-2">
        <div className="flex flex-col gap-2">
          <Label htmlFor="ends-on">It ended: first day it no longer applies</Label>
          <div className="flex gap-2">
            <Input
              id="ends-on"
              type="date"
              className="w-44"
              value={endsOn}
              onChange={(e) => setEndsOn(e.target.value)}
            />
            <Button
              variant="outline"
              disabled={busy || !endsOn || endsOn === version.effective_to}
              onClick={() => end(endsOn)}
            >
              Set end date
            </Button>
            {version.effective_to && (
              <Button
                variant="ghost"
                disabled={busy}
                onClick={() => {
                  setEndsOn("");
                  void end(null);
                }}
              >
                Remove
              </Button>
            )}
          </div>
          <p className="text-sm text-muted-foreground">
            Questions about earlier dates still use it.
          </p>
        </div>
        <div className="flex flex-col gap-2">
          <Label htmlFor="withdraw-reason">It was published by mistake: why?</Label>
          <div className="flex gap-2">
            <Input
              id="withdraw-reason"
              value={reason}
              maxLength={500}
              placeholder="e.g. wrong file"
              onChange={(e) => setReason(e.target.value)}
            />
            <Button
              variant="destructive"
              disabled={busy || reason.trim().length < 3}
              onClick={withdraw}
            >
              Withdraw
            </Button>
          </div>
          <p className="text-sm text-muted-foreground">
            Never used again, for any date. This can&apos;t be undone. A version that this one
            replaced applies again.
          </p>
        </div>
      </CardContent>
    </Card>
  );
}
