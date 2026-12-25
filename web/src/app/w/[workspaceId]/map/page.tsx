"use client";

import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { type ReactNode, useState } from "react";
import { toast } from "sonner";

import { AskForm } from "@/components/ask-form";
import { FlowMap } from "@/components/flow-map";
import { useReference } from "@/components/knowledge";
import { ErrorCard, Loading } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { useWorkspace } from "@/components/workspace-shell";
import {
  ApiError,
  type AskIn,
  type AskOut,
  type MapOut,
  type QuestionDetail,
  type QuestionStep,
  type StepAttempt,
  type VersionSummary,
} from "@/lib/api";
import { useApi, useQuery } from "@/lib/hooks";
import {
  BOX_NAMES,
  type BoxId,
  type Boxes,
  type Cut,
  cuts,
  documentBoxes,
  knowledgeBox,
  overviewBoxes,
  questionBoxes,
  took,
} from "@/lib/map";
import { canEditKnowledge } from "@/lib/roles";
import { usePolling } from "@/lib/use-polling";

type Selected = { kind: "question" | "document"; id: string } | null;

const showMap = () =>
  document.getElementById("map")?.scrollIntoView({ block: "start", behavior: "smooth" });
const visible = () => document.visibilityState === "visible";

export default function MapPage() {
  const api = useApi();
  const workspace = useWorkspace();
  const ws = workspace.id;
  const catalog = useReference(ws);
  const map = useQuery(`map:${ws}`, () => api.map(ws));
  const questions = useQuery(`questions:${ws}`, () => api.questions(ws));
  const documents = useQuery(`documents:${ws}`, () => api.documents(ws));

  const [selected, setSelected] = useState<Selected>(null);
  const [open, setOpen] = useState<BoxId | null>(null);
  /** While our question is being answered: the newest question before it. */
  const [asking, setAsking] = useState<{ newestBefore: string | undefined } | null>(null);
  const [continuing, setContinuing] = useState(false);

  const newest = questions.data?.[0];
  const current: Selected =
    asking && newest && newest.id !== asking.newestBefore
      ? { kind: "question", id: newest.id } // follow it from its first step
      : selected;

  const question = useQuery(
    current?.kind === "question" ? `question:${current.id}` : null,
    () => api.question(ws, current!.id),
  );
  const version = documents.data
    ?.map((d) => d.latest_version)
    .find((v) => current?.kind === "document" && v?.id === current.id);
  const steps = useQuery(version ? `map-steps:${version.id}` : null, () =>
    api.steps(ws, version!.id),
  );

  usePolling(
    true,
    () => {
    if (!visible()) return;
    map.reload();
    questions.reload();
    documents.reload();
    if (question.data?.status !== "done") question.reload();
    steps.reload();
    },
    asking || continuing ? 700 : 2000,
  );

  if (!map.data) return map.error ? <ErrorCard error={map.error} /> : <Loading />;

  const boxes: Boxes =
    current?.kind === "question" && question.data
      ? { ...questionBoxes(question.data), knowledge: knowledgeBox(map.data) }
      : version && steps.data
        ? { ...documentBoxes(steps.data, version), knowledge: knowledgeBox(map.data) }
        : current
          ? {}
          : overviewBoxes(map.data);

  function choose(next: Selected) {
    setSelected(next);
    setOpen(null);
  }

  async function run(work: Promise<AskOut>) {
    try {
      choose({ kind: "question", id: (await work).question_id });
    } catch (e) {
      const id = e instanceof ApiError ? e.details?.question_id : undefined;
      if (typeof id === "string") choose({ kind: "question", id });
      toast.error(e instanceof ApiError ? e.message : String(e));
    } finally {
      questions.reload();
      question.reload();
    }
  }

  async function ask(body: AskIn) {
    setAsking({ newestBefore: newest?.id });
    setOpen(null);
    showMap();
    await run(api.ask(ws, body));
    setAsking(null);
  }

  async function continueQuestion(id: string) {
    setContinuing(true);
    showMap();
    await run(api.continueQuestion(ws, id));
    setContinuing(false);
  }

  async function continueDocument(id: string) {
    try {
      await api.retry(ws, id);
      documents.reload();
    } catch (e) {
      toast.error(e instanceof ApiError ? e.message : String(e));
    }
  }

  return (
    <div data-wide className="flex flex-col gap-4">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight">Live map</h1>
          <p className="text-sm text-muted-foreground">
            {current
              ? "One run. Click a box to see what happened there."
              : `Everything of the last ${map.data.hours} hours. Pick a question or a document below to follow it.`}
          </p>
        </div>
        {current && (
          <Button variant="outline" size="sm" onClick={() => choose(null)}>
            Show everything
          </Button>
        )}
      </div>
      {map.error && (
        <p role="alert" className="rounded-md border border-destructive p-2 text-sm">
          This picture is old: {map.error.message}. Trying again.
        </p>
      )}

      <FlowMap boxes={boxes} open={open} onOpen={(id) => setOpen(open === id ? null : id)} />

      <div className="grid gap-4 lg:grid-cols-[22rem_1fr]">
        <div className="flex flex-col gap-4">
          <Panel title="Ask as someone">
            <AskForm
              jurisdictions={catalog.jurisdictions.data ?? []}
              scopeFields={catalog.scopeFields.data ?? []}
              busy={asking !== null}
              onAsk={(body) => void ask(body)}
            />
          </Panel>
          <Panel title="Questions">
            <Runs
              empty="No questions yet, or none you may see."
              items={(questions.data ?? []).map((q) => ({
                id: q.id,
                title: q.input?.query ?? "(text removed)",
                state: q.status,
              }))}
              selected={current?.kind === "question" ? current.id : null}
              onSelect={(id) => choose({ kind: "question", id })}
            />
          </Panel>
          <Panel title="Documents">
            <Runs
              empty="No documents yet."
              items={(documents.data ?? []).slice(0, 15).flatMap((d) =>
                d.latest_version
                  ? [
                      {
                        id: d.latest_version.id,
                        title: d.title,
                        state: d.latest_version.stalled
                          ? "stopped"
                          : d.latest_version.published_at
                            ? d.latest_version.status
                            : d.latest_version.pipeline_status.replace("_", " "),
                      },
                    ]
                  : [],
              )}
              selected={current?.kind === "document" ? current.id : null}
              onSelect={(id) => choose({ kind: "document", id })}
            />
          </Panel>
        </div>

        <div className="flex min-w-0 flex-col gap-4">
          {open && (
            <BoxPanel
              id={open}
              map={map.data}
              attempts={current?.kind === "question" ? question.data?.steps : steps.data}
              one={current !== null}
            />
          )}
          {current?.kind === "question" &&
            (question.data ? (
              <QuestionPanel
                question={question.data}
                busy={continuing}
                onContinue={() => void continueQuestion(question.data!.id)}
              />
            ) : question.error ? (
              <ErrorCard error={question.error} />
            ) : (
              <Loading />
            ))}
          {version && (
            <DocumentPanel
              workspaceId={ws}
              version={version}
              canEdit={canEditKnowledge(workspace.role)}
              onContinue={() => void continueDocument(version.id)}
            />
          )}
          {!current && !open && <PlacesPanel map={map.data} />}
        </div>
      </div>
    </div>
  );
}

function Panel({ title, children }: { title: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

function Runs({
  items,
  selected,
  empty,
  onSelect,
}: {
  items: { id: string; title: string; state: string }[];
  selected: string | null;
  empty: string;
  onSelect: (id: string) => void;
}) {
  if (!items.length) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return (
    <ul className="flex max-h-72 flex-col gap-1 overflow-y-auto">
      {items.map((r) => (
        <li key={r.id}>
          <button
            type="button"
            aria-pressed={r.id === selected}
            onClick={() => onSelect(r.id)}
            className="flex w-full items-center justify-between gap-2 rounded-md p-2 text-left text-sm hover:bg-muted aria-pressed:bg-muted"
          >
            <span className="truncate">{r.title}</span>
            <Badge variant={/failed|stopped/.test(r.state) ? "destructive" : "secondary"}>
              {r.state}
            </Badge>
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Bars from zero, on one scale. The numbers stand beside them, so the bars are extra. */
function Bars({ rows }: { rows: { key: string; label: string; n: number; note?: string | null }[] }) {
  const most = Math.max(1, ...rows.map((r) => r.n));
  return (
    <table className="w-full text-sm">
      <tbody>
        {rows.map((r) => (
          <tr key={r.key}>
            <th scope="row" className="w-52 py-1 pr-3 text-left align-top font-normal">
              {r.label}
              {r.note && <span className="block text-xs text-muted-foreground">{r.note}</span>}
            </th>
            <td className="w-12 py-1 pr-3 text-right align-top tabular-nums">{r.n}</td>
            <td className="py-1 align-top">
              <div
                aria-hidden
                className="mt-1 h-3 rounded-r-sm bg-[#2a78d6]"
                style={{ width: `${(100 * r.n) / most}%`, minWidth: r.n ? 2 : 0 }}
              />
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function PlacesPanel({ map }: { map: MapOut }) {
  const rows = Object.entries(map.passages_by_place).map(([code, n]) => ({ key: code, label: code, n }));
  return (
    <Panel title="Published passages by place">
      {rows.length ? (
        <Bars rows={rows} />
      ) : (
        <p className="text-sm text-muted-foreground">Nothing is published yet.</p>
      )}
    </Panel>
  );
}

const WHAT_IT_DOES: Record<BoxId, string> = {
  upload: "A file is stored. Nothing is used for answers until a person publishes it.",
  read: "Turns the file into text, headings and tables.",
  split: "Cuts the text at its headings into passages.",
  tag: "A model suggests the country, worker type and topic. It never decides.",
  review: "A policy editor confirms or corrects the suggestions.",
  embed: "Makes the passages searchable by meaning.",
  publish: "A policy editor releases it. From then on it can be found.",
  knowledge: "Where the two lines meet: every published passage, with its place and dates.",
  ask: "The question, with what we know about the person.",
  filter: "Keeps only what applies to this person on this date. The database does this, not a model.",
  translate: "Policies in another language are searched in that language too.",
  search: "By meaning and by words, only inside what the filter kept.",
  judge: "A model drops passages that don't help to answer the question.",
  decide: "Found, need to know more, or no policy covers this.",
};

function BoxPanel({
  id,
  map,
  attempts,
  one,
}: {
  id: BoxId;
  map: MapOut;
  attempts: (QuestionStep | StepAttempt)[] | undefined;
  one: boolean;
}) {
  const mine = (attempts ?? []).filter((a) => a.step === id);
  if (id === "knowledge") return <PlacesPanel map={map} />;
  return (
    <Panel title={BOX_NAMES[id]}>
      <p className="text-sm">{WHAT_IT_DOES[id]}</p>
      {!one && (
        <p className="mt-2 text-sm text-muted-foreground">
          Pick a question or a document to see its attempts here.
        </p>
      )}
      {mine.map((a) => (
        <div key={a.attempt} className="mt-3 border-t pt-2 text-sm">
          <p className="font-medium">
            Try {a.attempt}: {a.status}
            {took(a.started_at, a.finished_at) && ` in ${took(a.started_at, a.finished_at)}`}
          </p>
          {a.error && (
            <p>
              {a.error} ({a.error_kind === "temporary" ? "worth trying again" : "will fail again"})
            </p>
          )}
          <dl className="mt-1 grid grid-cols-[auto_1fr] gap-x-3 text-xs text-muted-foreground">
            {Object.entries(a.summary).map(([k, v]) => (
              <div key={k} className="contents">
                <dt>{k.replaceAll("_", " ")}</dt>
                <dd className="break-words">{show(v)}</dd>
              </div>
            ))}
          </dl>
        </div>
      ))}
    </Panel>
  );
}

function show(v: unknown): string {
  if (Array.isArray(v)) return v.join(", ") || "none";
  if (v && typeof v === "object")
    return Object.entries(v)
      .map(([k, x]) => `${k} ${String(x)}`)
      .join(", ");
  return String(v);
}

const RESULT_TEXT: Record<AskOut["status"], string> = {
  ok: "These policies apply",
  needs_context: "We need to know more about this person first",
  no_evidence: "No policy covers this",
  only_overridden: "Only a replaced rule answers this: a person must check",
};

function QuestionPanel({
  question: q,
  busy,
  onContinue,
}: {
  question: QuestionDetail;
  busy: boolean;
  onContinue: () => void;
}) {
  const funnel: Cut[] = cuts(q);
  const r = q.input?.requester;
  const facts = r
    ? [r.state ?? r.country ?? "country not known", ...Object.values(r.scope), r.event_date]
    : [];
  return (
    <>
      <Panel title={q.input?.query ?? "The text was removed because it was old"}>
        <p className="text-sm text-muted-foreground">{facts.filter(Boolean).join(" · ")}</p>
        {(q.status === "paused" || q.status === "failed") && (
          <div className="mt-3 flex flex-wrap items-center gap-3 text-sm">
            <span>
              {q.status === "paused"
                ? "It stopped because a service didn't answer. It continues by itself."
                : `It stopped: ${q.error ?? "unknown reason"}.`}
            </span>
            <Button size="sm" disabled={busy} onClick={onContinue}>
              {busy ? "Working…" : "Continue from where it stopped"}
            </Button>
          </div>
        )}
        {q.result && (
          <div className="mt-3 flex flex-col gap-3 text-sm">
            <p className="font-medium">
              {RESULT_TEXT[q.result.status]}
            </p>
            {q.result.clarify.length > 0 && (
              <p className="flex items-start gap-2 rounded-md border p-2">
                <TriangleAlert aria-hidden className="mt-0.5 size-4 shrink-0 text-[#fbb315]" />
                <span>
                  Not known: <b>{q.result.clarify.join(", ").replaceAll("_", " ")}</b>. Another
                  policy could apply, so ask for this before answering.
                </span>
              </p>
            )}
            {q.result.hits.slice(0, 5).map((h) => (
              <blockquote key={h.chunk_id} className="border-l-2 pl-3">
                <p className="text-xs text-muted-foreground">
                  {h.jurisdiction_code} · {[h.document_title, ...h.heading_path].join(" › ")}
                </p>
                <p className="line-clamp-4 whitespace-pre-line">{h.text}</p>
              </blockquote>
            ))}
          </div>
        )}
      </Panel>
      {funnel.length > 0 && (
        <Panel title="Passages left after each cut">
          <Bars rows={funnel.map((c) => ({ key: c.label, label: c.label, n: c.left, note: c.note }))} />
        </Panel>
      )}
    </>
  );
}

function DocumentPanel({
  workspaceId,
  version,
  canEdit,
  onContinue,
}: {
  workspaceId: string;
  version: VersionSummary;
  canEdit: boolean;
  onContinue: () => void;
}) {
  const stopped = version.pipeline_status === "failed" || version.stalled;
  return (
    <Panel title={version.file_name}>
      {stopped && <p className="mb-3 text-sm">It stopped: {version.pipeline_error ?? "the worker went away"}.</p>}
      <div className="flex gap-2">
        {stopped && canEdit && (
          <Button size="sm" onClick={onContinue}>
            Continue from where it stopped
          </Button>
        )}
        <Button asChild size="sm" variant="outline">
          <Link href={`/w/${workspaceId}/versions/${version.id}`}>Open the document</Link>
        </Button>
      </div>
    </Panel>
  );
}
