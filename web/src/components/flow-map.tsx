"use client";

import "@xyflow/react/dist/style.css";

import {
  Background,
  Controls,
  type Edge,
  Handle,
  type Node,
  type NodeHandle,
  type NodeProps,
  Position,
  ReactFlow,
} from "@xyflow/react";
import {
  Check,
  CircleDashed,
  CirclePause,
  LoaderCircle,
  type LucideIcon,
  Minus,
  SkipForward,
  TriangleAlert,
  Unplug,
  UserRound,
  X,
} from "lucide-react";

import { type Box, BOX_NAMES, type BoxId, type Boxes, type BoxState, STATE_LABELS } from "@/lib/map";
import { cn } from "@/lib/utils";

// Colour is never the only sign: each state also has an icon and a word (map.md #7).
export const LOOKS: Record<BoxState, { icon: LucideIcon; color: string }> = {
  done: { icon: Check, color: "#0aac23" },
  running: { icon: LoaderCircle, color: "#2a78d6" },
  degraded: { icon: TriangleAlert, color: "#fbb315" },
  paused: { icon: CirclePause, color: "#fbb315" },
  person: { icon: UserRound, color: "#fbb315" },
  failed: { icon: X, color: "#dc3c3d" },
  interrupted: { icon: Unplug, color: "#dc3c3d" },
  skipped: { icon: SkipForward, color: "#8a8a8a" },
  waiting: { icon: CircleDashed, color: "#c2c2c2" },
  idle: { icon: Minus, color: "#c2c2c2" },
};

const WIDTH = 164;
const HEIGHT = 92;
const COLUMN = 196;
const at = (column: number, y: number) => ({ x: column * COLUMN, y });

const PLACES: Record<BoxId, { x: number; y: number }> = {
  upload: at(0, 0),
  read: at(1, 0),
  split: at(2, 0),
  tag: at(3, 0),
  review: at(4, 0),
  embed: at(5, 0),
  publish: at(6, 0),
  knowledge: at(3, 150),
  ask: at(0, 300),
  filter: at(1, 300),
  translate: at(2, 300),
  search: at(3, 300),
  judge: at(4, 300),
  decide: at(5, 300),
};
const LINES: [BoxId, BoxId][] = [
  ["upload", "read"],
  ["read", "split"],
  ["split", "tag"],
  ["tag", "review"],
  ["review", "embed"],
  ["embed", "publish"],
  ["publish", "knowledge"],
  ["knowledge", "filter"],
  ["ask", "filter"],
  ["filter", "translate"],
  ["translate", "search"],
  ["search", "judge"],
  ["judge", "decide"],
];

// Known beforehand: measured ones are lost whenever a box changes, and the lines with them.
const dot = { width: 1, height: 1 };
const HANDLES: NodeHandle[] = [
  { ...dot, id: "left", type: "target", position: Position.Left, x: 0, y: HEIGHT / 2 },
  { ...dot, id: "top", type: "target", position: Position.Top, x: WIDTH / 2, y: 0 },
  { ...dot, id: "right", type: "source", position: Position.Right, x: WIDTH, y: HEIGHT / 2 },
  { ...dot, id: "bottom", type: "source", position: Position.Bottom, x: WIDTH / 2, y: HEIGHT },
];

/** Without a box: not part of the run that is shown. */
type BoxNode = Node<{ id: BoxId; box: Box | undefined; open: boolean; onOpen: (id: BoxId) => void }, "box">;

function BoxView({ data: { id, box, open, onOpen } }: NodeProps<BoxNode>) {
  const { icon: Icon, color } = LOOKS[box?.state ?? "idle"];
  const quiet = !box || ["waiting", "skipped", "idle"].includes(box.state);
  return (
    <>
      <Handle type="target" id="left" position={Position.Left} className="opacity-0" />
      <Handle type="target" id="top" position={Position.Top} className="opacity-0" />
      <button
        type="button"
        aria-pressed={open}
        onClick={() => onOpen(id)}
        style={{ borderLeftColor: color, width: WIDTH, height: HEIGHT }}
        className={cn(
          "nodrag nopan flex cursor-pointer flex-col gap-1 rounded-lg border border-l-4 bg-card p-2 text-left text-card-foreground shadow-xs focus-visible:outline-2",
          quiet && "border-dashed text-muted-foreground",
          !box && "opacity-50",
          open && "ring-2 ring-foreground",
        )}
      >
        <span className="text-xs leading-tight font-medium">{BOX_NAMES[id]}</span>
        {box && (
          <span className="flex items-center gap-1 text-[11px]">
            <Icon
              aria-hidden
              style={{ color }}
              className={cn(
                "size-3.5 shrink-0",
                box.state === "running" && "motion-safe:animate-spin",
              )}
            />
            {box.label ?? STATE_LABELS[box.state]}
            {(box.tries ?? 0) > 1 && ` · try ${box.tries}`}
          </span>
        )}
        {box?.detail && (
          <span title={box.detail} className="line-clamp-2 text-[11px] leading-tight text-muted-foreground">
            {box.detail}
          </span>
        )}
      </button>
      <Handle type="source" id="right" position={Position.Right} className="opacity-0" />
      <Handle type="source" id="bottom" position={Position.Bottom} className="opacity-0" />
    </>
  );
}

const nodeTypes = { box: BoxView };

/** The two lines, meeting at the published policies. It shows; it can't be rearranged. */
export function FlowMap({
  boxes,
  open,
  onOpen,
}: {
  boxes: Boxes;
  open: BoxId | null;
  onOpen: (id: BoxId) => void;
}) {
  const ids = Object.keys(PLACES) as BoxId[];
  const nodes: BoxNode[] = ids.map((id) => ({
    id,
    type: "box",
    position: PLACES[id],
    width: WIDTH,
    height: HEIGHT,
    handles: HANDLES,
    focusable: false, // the button inside is
    data: { id, open: open === id, onOpen, box: boxes[id] },
  }));
  const edges: Edge[] = LINES.map(([source, target]) => {
    const across = source === "knowledge" || target === "knowledge";
    return {
      id: `${source}-${target}`,
      source,
      target,
      sourceHandle: across ? "bottom" : "right",
      targetHandle: across ? "top" : "left",
      type: "smoothstep",
      focusable: false,
      animated: boxes[target]?.state === "running",
    };
  });
  return (
    <div id="map" className="h-[440px] scroll-mt-4 overflow-hidden rounded-lg border bg-muted/20" data-testid="map">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        forceColorMode="light" // like the rest of the app
        fitView
        fitViewOptions={{ padding: "16px" }}
        attributionPosition="bottom-left"
        minZoom={0.4}
        nodesDraggable={false}
        nodesConnectable={false}
        zoomOnScroll={false}
        preventScrolling={false}
      >
        <Background />
        <Controls showInteractive={false} position="bottom-right" />
      </ReactFlow>
    </div>
  );
}
