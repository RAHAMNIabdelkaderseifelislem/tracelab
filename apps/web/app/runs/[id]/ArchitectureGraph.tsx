/**
 * The declared-vs-observed architecture graph, drawn from the report the API
 * computed — this component only lays out what `compare()` already decided.
 *
 * Node treatment is the finding, not decoration:
 * - solid + filled — declared and observed in this run;
 * - red dashed — declared, never observed anywhere (missing);
 * - amber dashed — declared, observed in another run, absent here
 *   (never exercised: a coverage hole, not a lie);
 * - violet outline — observed but not declared (unexpected).
 * Edges are solid with a call count when observed, dashed when the declared
 * edge never fired. Layout is a deterministic BFS layering — same report,
 * same picture, every render.
 */
import type { ArchitectureReport } from '@/lib/types';

type NodeState = 'ok' | 'missing' | 'never' | 'unexpected';

interface GraphNode {
  id: string;
  kind: string | null;
  name: string | null;
  spanCount: number;
  state: NodeState;
  unlocks: string[];
}

const KIND_FILL: Record<string, string> = {
  agent: 'var(--color-chart-4)',
  llm: 'var(--color-chart-1)',
  tool: 'var(--color-chart-2)',
  retriever: 'var(--color-chart-3)',
  embedding: 'var(--color-chart-2)',
  chain: 'var(--color-chart-5)',
  memory: 'var(--color-chart-3)',
  guardrail: 'var(--color-chart-1)',
  handoff: 'var(--color-chart-5)',
  event: 'var(--color-muted-foreground)',
};

function buildNodes(report: ArchitectureReport): {
  nodes: Map<string, GraphNode>;
  edges: Array<{ from: string; to: string; count: number; observed: boolean }>;
} {
  const missingIds = new Set(report.gaps.missing.map((c) => c.id));
  const neverIds = new Set(report.gaps.neverExercised.map((c) => c.id));
  const nodes = new Map<string, GraphNode>();

  for (const component of report.declared.components) {
    nodes.set(component.id, {
      id: component.id,
      kind: component.kind,
      name: component.name,
      spanCount: component.spanCount,
      unlocks: component.unlocks ?? [],
      state: component.observed
        ? 'ok'
        : neverIds.has(component.id)
          ? 'never'
          : missingIds.has(component.id)
            ? 'missing'
            : 'missing',
    });
  }
  for (const component of report.observed.components) {
    if (!nodes.has(component.id)) {
      nodes.set(component.id, {
        id: component.id,
        kind: component.kind,
        name: component.name ?? component.id,
        spanCount: component.spanCount,
        unlocks: component.unlocks ?? [],
        state: 'unexpected',
      });
    }
  }

  const edges: Array<{ from: string; to: string; count: number; observed: boolean }> = [];
  const seen = new Set<string>();
  for (const edge of report.observed.edges) {
    edges.push({ from: edge.from, to: edge.to, count: edge.count, observed: true });
    seen.add(`${edge.from}->${edge.to}`);
  }
  for (const edge of report.declared.edges) {
    const key = `${edge.from}->${edge.to}`;
    if (!seen.has(key)) {
      edges.push({ from: edge.from, to: edge.to, count: edge.count, observed: false });
    }
  }
  return { nodes, edges };
}

/** BFS levels from in-degree-zero roots; leftovers (cycles) take the last level + 1. */
function layout(
  nodes: Map<string, GraphNode>,
  edges: Array<{ from: string; to: string }>,
): Map<string, { level: number; index: number }> {
  const outgoing = new Map<string, string[]>();
  const indegree = new Map<string, number>();
  for (const id of nodes.keys()) indegree.set(id, 0);
  for (const edge of edges) {
    if (!nodes.has(edge.from) || !nodes.has(edge.to)) continue;
    outgoing.set(edge.from, [...(outgoing.get(edge.from) ?? []), edge.to]);
    indegree.set(edge.to, (indegree.get(edge.to) ?? 0) + 1);
  }

  const levelOf = new Map<string, number>();
  const queue: string[] = [...nodes.keys()].filter((id) => (indegree.get(id) ?? 0) === 0).sort();
  const remaining = new Map(indegree);
  let maxLevel = 0;
  while (queue.length > 0) {
    const id = queue.shift() as string;
    const level = levelOf.get(id) ?? 0;
    maxLevel = Math.max(maxLevel, level);
    for (const next of outgoing.get(id) ?? []) {
      if (!levelOf.has(next)) levelOf.set(next, level + 1);
      remaining.set(next, (remaining.get(next) ?? 0) - 1);
      if ((remaining.get(next) ?? 0) <= 0) queue.push(next);
    }
  }
  for (const id of nodes.keys()) {
    if (!levelOf.has(id)) levelOf.set(id, maxLevel + 1);
  }

  const byLevel = new Map<number, string[]>();
  for (const [id, level] of levelOf) {
    byLevel.set(level, [...(byLevel.get(level) ?? []), id]);
  }
  const positions = new Map<string, { level: number; index: number }>();
  for (const [level, ids] of byLevel) {
    ids.sort().forEach((id, index) => positions.set(id, { level, index }));
  }
  return positions;
}

const NODE_W = 176;
const NODE_H = 42;
const LEVEL_W = 216;
const ROW_H = 58;
const PAD = 16;

function truncate(text: string, max: number): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

export function ArchitectureGraph({ report }: { report: ArchitectureReport }) {
  const { nodes, edges } = buildNodes(report);
  const positions = layout(nodes, edges);

  const levels = [...new Set([...positions.values()].map((p) => p.level))];
  const maxLevel = levels.length > 0 ? Math.max(...levels) : 0;
  const perLevel = new Map<number, number>();
  for (const pos of positions.values()) {
    perLevel.set(pos.level, Math.max(perLevel.get(pos.level) ?? 0, pos.index + 1));
  }
  const maxRows = Math.max(1, ...perLevel.values());
  const width = PAD * 2 + (maxLevel + 1) * LEVEL_W - (LEVEL_W - NODE_W);
  const height = PAD * 2 + maxRows * ROW_H - (ROW_H - NODE_H);

  const xy = (id: string) => {
    const pos = positions.get(id) ?? { level: 0, index: 0 };
    return { x: PAD + pos.level * LEVEL_W, y: PAD + pos.index * ROW_H };
  };

  return (
    <div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-auto w-full"
        role="img"
        aria-label="Declared components compared with observed spans"
      >
        {edges.map((edge) => {
          const from = xy(edge.from);
          if (!positions.has(edge.to)) return null;
          const to = xy(edge.to);
          const x1 = from.x + NODE_W;
          const y1 = from.y + NODE_H / 2;
          const x2 = to.x;
          const y2 = to.y + NODE_H / 2;
          const bend = Math.max(24, (x2 - x1) / 2);
          const path = `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`;
          return (
            <g key={`${edge.from}->${edge.to}`}>
              <path
                d={path}
                fill="none"
                strokeWidth={edge.observed ? 1.6 : 1.2}
                strokeDasharray={edge.observed ? undefined : '5 4'}
                style={{
                  stroke: edge.observed
                    ? 'var(--color-muted-foreground)'
                    : 'var(--color-destructive)',
                  opacity: edge.observed ? 0.75 : 0.9,
                }}
              >
                <title>
                  {`${edge.from} → ${edge.to}: ${edge.observed ? `${edge.count} call(s) observed` : 'declared but never observed'}`}
                </title>
              </path>
              {edge.observed && edge.count > 0 ? (
                <text
                  x={(x1 + x2) / 2}
                  y={(y1 + y2) / 2 - 4}
                  textAnchor="middle"
                  fontSize="10"
                  style={{ fill: 'var(--color-muted-foreground)' }}
                >
                  {edge.count}×
                </text>
              ) : null}
            </g>
          );
        })}

        {[...nodes.values()].map((node) => {
          const { x, y } = xy(node.id);
          const fill = KIND_FILL[node.kind ?? ''] ?? 'var(--color-primary)';
          const stroke =
            node.state === 'missing'
              ? 'var(--color-destructive)'
              : node.state === 'never'
                ? 'var(--color-chart-4)'
                : node.state === 'unexpected'
                  ? 'var(--color-chart-5)'
                  : 'var(--color-border)';
          return (
            <g key={node.id}>
              <rect
                x={x}
                y={y}
                width={NODE_W}
                height={NODE_H}
                rx={8}
                strokeWidth={node.state === 'ok' ? 1.2 : 1.6}
                strokeDasharray={node.state === 'ok' ? undefined : '5 4'}
                style={{
                  fill: node.state === 'ok' ? fill : 'transparent',
                  fillOpacity: node.state === 'ok' ? 0.22 : 0,
                  stroke,
                }}
              >
                <title>{`${node.id} (${node.kind ?? 'kind not declared'}) — ${node.spanCount} span(s)${node.state === 'missing' ? ', never observed' : node.state === 'never' ? ', not exercised in this run' : node.state === 'unexpected' ? ', not declared' : ''}${node.unlocks.length > 0 ? `; unlocks ${node.unlocks.join(', ')}` : ''}`}</title>
              </rect>
              <circle cx={x + 12} cy={y + NODE_H / 2} r={4} style={{ fill }} />
              <text
                x={x + 22}
                y={y + 19}
                fontSize="12"
                fontWeight={600}
                style={{ fill: 'var(--color-foreground)' }}
              >
                {truncate(node.name ?? node.id, 20)}
              </text>
              <text
                x={x + 22}
                y={y + 34}
                fontSize="10"
                style={{ fill: 'var(--color-muted-foreground)' }}
              >
                {node.kind ?? '—'} · {node.spanCount} span{node.spanCount === 1 ? '' : 's'}
                {node.state === 'unexpected' ? ' · not declared' : ''}
              </text>
            </g>
          );
        })}
      </svg>

      <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-muted-foreground">
        <li>
          <span aria-hidden>■</span> declared and observed
        </li>
        <li>
          <span aria-hidden className="text-destructive">
            ■
          </span>{' '}
          missing — declared, never observed
        </li>
        <li>
          <span aria-hidden style={{ color: 'var(--color-chart-4)' }}>
            ■
          </span>{' '}
          never exercised in this run
        </li>
        <li>
          <span aria-hidden style={{ color: 'var(--color-chart-5)' }}>
            ■
          </span>{' '}
          observed, not declared
        </li>
        <li>┄ dashed edge — declared, never fired</li>
      </ul>
    </div>
  );
}
