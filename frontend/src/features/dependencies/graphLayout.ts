import type { DependencyGraphNodeDto, DependencyGraphEdgeDto } from '@/lib/api/types';

export interface NodePosition {
  id: string;
  x: number;
  y: number;
}

const ROW_STEP = 76;
const COL_STEP = 204;
const LAYER_GAP = 56;
const MAX_PER_ROW = 4;

export function graphLayout(
  nodes: DependencyGraphNodeDto[],
  edges: DependencyGraphEdgeDto[],
): NodePosition[] {
  if (nodes.length === 0) return [];

  // Build incoming-edge count and adjacency list
  const incomingCount = new Map<string, number>();
  const children = new Map<string, string[]>();

  for (const node of nodes) {
    incomingCount.set(node.id, 0);
    children.set(node.id, []);
  }

  for (const edge of edges) {
    const src = edge.source;
    const tgt = edge.target;
    if (!incomingCount.has(tgt) || !incomingCount.has(src)) continue;
    incomingCount.set(tgt, (incomingCount.get(tgt) ?? 0) + 1);
    const ch = children.get(src) ?? [];
    ch.push(tgt);
    children.set(src, ch);
  }

  // BFS from roots to assign layers
  const layerOf = new Map<string, number>();
  const queue: string[] = [];

  for (const node of nodes) {
    if ((incomingCount.get(node.id) ?? 0) === 0) {
      layerOf.set(node.id, 0);
      queue.push(node.id);
    }
  }

  // If no roots (all in cycles), seed layer 0 with everything
  if (queue.length === 0) {
    for (const node of nodes) {
      layerOf.set(node.id, 0);
      queue.push(node.id);
    }
  }

  let head = 0;
  while (head < queue.length) {
    const current = queue[head++] as string;
    const currentLayer = layerOf.get(current) ?? 0;
    for (const child of children.get(current) ?? []) {
      if (!layerOf.has(child)) {
        layerOf.set(child, currentLayer + 1);
        queue.push(child);
      }
    }
  }

  // Nodes not reached (cycle) go to layer 0
  for (const node of nodes) {
    if (!layerOf.has(node.id)) {
      layerOf.set(node.id, 0);
    }
  }

  // Group nodes by layer
  const byLayer = new Map<number, string[]>();
  for (const node of nodes) {
    const layer = layerOf.get(node.id) ?? 0;
    const arr = byLayer.get(layer) ?? [];
    arr.push(node.id);
    byLayer.set(layer, arr);
  }

  const positions: NodePosition[] = [];
  const sortedLayers = [...byLayer.entries()].sort((a, b) => a[0] - b[0]);
  const maxCols = Math.max(
    1,
    ...sortedLayers.map(([, ids]) => Math.min(MAX_PER_ROW, ids.length)),
  );
  let baseY = 0;
  for (const [, ids] of sortedLayers) {
    const totalRows = Math.max(1, Math.ceil(ids.length / MAX_PER_ROW));
    for (let r = 0; r < totalRows; r++) {
      const rowIds = ids.slice(r * MAX_PER_ROW, (r + 1) * MAX_PER_ROW);
      const rowOffsetX = ((maxCols - rowIds.length) * COL_STEP) / 2;
      rowIds.forEach((id, col) => {
        positions.push({
          id,
          x: Math.round(rowOffsetX + col * COL_STEP),
          y: baseY + r * ROW_STEP,
        });
      });
    }
    baseY += totalRows * ROW_STEP + LAYER_GAP;
  }

  return positions;
}
