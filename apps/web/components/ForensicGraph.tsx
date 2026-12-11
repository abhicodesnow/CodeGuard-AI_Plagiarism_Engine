"use client";

import React, { useMemo } from 'react';
import ReactFlow, { Node, Edge, Background, Controls } from 'reactflow';
import 'reactflow/dist/style.css';
import type { SuspiciousPair, Verdict } from '@codeguard/types';

interface ForensicGraphProps {
  jobId: string;
  pairs: SuspiciousPair[];
  onEdgeClick: (pair: SuspiciousPair) => void;
}

const truncateFilename = (filename: string) => {
  const parts = filename.split('/');
  const base = parts[parts.length - 1];
  if (base.length > 20) {
    return base.substring(0, 17) + '...';
  }
  return base;
};

const VERDICT_COLORS: Record<Verdict, string> = {
  LIKELY_PLAGIARISM:    '#ef4444', // red
  POSSIBLE_COINCIDENCE: '#f59e0b', // amber
  INCONCLUSIVE:         '#94a3b8', // slate-400
};

/** Pairs a person should check before trusting the AI verdict */
export const REVIEW_COLOR = '#a855f7'; // violet

// Pairs are flagged from 0.40 similarity (the hash-worker's calibrated default)
const getSimilarityColor = (similarity: number) => {
  if (similarity >= 0.80) return '#ef4444'; // red
  if (similarity >= 0.60) return '#f59e0b'; // amber
  if (similarity >= 0.40) return '#eab308'; // yellow
  return '#94a3b8'; // default slate-400
};

/**
 * Once the AI verdict is in, the edge takes the verdict's colour, or violet if
 * the pair needs a human check. Until then it is dashed and coloured by
 * structural similarity.
 */
export const getEdgeColor = (pair: Pick<SuspiciousPair, 'similarity' | 'verdict' | 'needsReview'>) => {
  if (pair.verdict && pair.needsReview) return REVIEW_COLOR;
  const byVerdict = pair.verdict ? VERDICT_COLORS[pair.verdict as Verdict] : undefined;
  return byVerdict ?? getSimilarityColor(pair.similarity);
};

// Approximate rendered node size, used to centre nodes on their layout points
export const NODE_W = 170;
export const NODE_H = 42;
const PAIR_GAP = 330;       // centre distance of a two-file group
const SLOT_ARC = 300;       // min arc length between neighbours on a group's circle
const GROUP_GAP = 160;
const MAX_ROW_WIDTH = 1500;

type Point = { x: number; y: number };

/**
 * Top-left node positions. Submissions connected by flagged pairs form a group;
 * each group gets its own circle (a pair sits side by side), so an edge never
 * runs through another submission of its group and edge labels don't stack.
 * The number of slots on a circle is odd: no two submissions are diametrically
 * opposite, so no two edges share a midpoint (where React Flow puts the label).
 */
export function layoutNodes(pairs: Pick<SuspiciousPair, 'fileA' | 'fileB'>[]): Map<string, Point> {
  const parent = new Map<string, string>();
  const order: string[] = [];
  const find = (f: string): string => {
    let root = f;
    while (parent.get(root) !== root) root = parent.get(root)!;
    parent.set(f, root);
    return root;
  };
  for (const p of pairs) {
    for (const f of [p.fileA, p.fileB]) {
      if (!parent.has(f)) { parent.set(f, f); order.push(f); }
    }
    const ra = find(p.fileA);
    const rb = find(p.fileB);
    if (ra !== rb) parent.set(rb, ra);
  }
  const groups = new Map<string, string[]>();
  for (const f of order) {
    const root = find(f);
    groups.set(root, [...(groups.get(root) ?? []), f]);
  }
  // Largest groups first; Array.sort is stable, so ties keep first-seen order
  const components = [...groups.values()].sort((a, b) => b.length - a.length);

  const positions = new Map<string, Point>();
  let cursorX = 0;
  let cursorY = 0;
  let rowHeight = 0;
  for (const files of components) {
    let centres: Point[];
    let width: number;
    let height: number;
    if (files.length <= 2) {
      centres = files.map((_, i) => ({ x: NODE_W / 2 + i * PAIR_GAP, y: NODE_H / 2 }));
      width = NODE_W + (files.length - 1) * PAIR_GAP;
      height = NODE_H;
    } else {
      const slots = files.length % 2 ? files.length : files.length + 1;
      const r = Math.max(170, (slots * SLOT_ARC) / (2 * Math.PI));
      centres = files.map((_, i) => {
        const angle = -Math.PI / 2 + (2 * Math.PI * i) / slots;
        return { x: NODE_W / 2 + r + r * Math.cos(angle), y: NODE_H / 2 + r + r * Math.sin(angle) };
      });
      width = 2 * r + NODE_W;
      height = 2 * r + NODE_H;
    }
    if (cursorX > 0 && cursorX + width > MAX_ROW_WIDTH) {
      cursorX = 0;
      cursorY += rowHeight + GROUP_GAP;
      rowHeight = 0;
    }
    files.forEach((f, i) => positions.set(f, {
      x: Math.round(cursorX + centres[i].x - NODE_W / 2),
      y: Math.round(cursorY + centres[i].y - NODE_H / 2),
    }));
    cursorX += width + GROUP_GAP;
    rowHeight = Math.max(rowHeight, height);
  }
  return positions;
}

const LEGEND: Array<{ label: string; color: string; dashed?: boolean }> = [
  { label: 'Likely plagiarism',    color: VERDICT_COLORS.LIKELY_PLAGIARISM },
  { label: 'Possible coincidence', color: VERDICT_COLORS.POSSIBLE_COINCIDENCE },
  { label: 'Inconclusive',         color: VERDICT_COLORS.INCONCLUSIVE },
  { label: 'Needs human review',   color: REVIEW_COLOR },
  { label: 'Awaiting AI verdict',  color: '#e2e8f0', dashed: true },
];

export default function ForensicGraph({ jobId, pairs, onEdgeClick }: ForensicGraphProps) {
  const { nodes, edges } = useMemo(() => {
    const positions = layoutNodes(pairs);

    const outNodes: Node[] = Array.from(positions, ([file, position]) => {
      return {
        id: file,
        position,
        data: { label: truncateFilename(file) },
        style: {
          background: '#1e293b',
          borderColor: '#334155',
          color: '#f8fafc',
          fontFamily: 'monospace',
          borderWidth: 2,
          borderRadius: 8,
          padding: 10,
        },
      };
    });

    const outEdges: Edge[] = pairs.map((p) => {
      // Default nodes have their source handle at the bottom and the target
      // handle on top: draw each edge from the upper file to the lower one.
      const a = positions.get(p.fileA)!;
      const b = positions.get(p.fileB)!;
      const aFirst = a.y < b.y || (a.y === b.y && a.x <= b.x);
      return {
        id: p.pairId,
        source: aFirst ? p.fileA : p.fileB,
        target: aFirst ? p.fileB : p.fileA,
        label: `${Math.round(p.similarity * 100)}%${p.verdict && p.needsReview ? ' · review' : ''}`,
        labelStyle: { fill: '#e2e8f0', fontFamily: 'monospace', fontSize: 11 },
        labelBgStyle: { fill: '#0f172a' },
        style: {
          strokeWidth: 1 + p.similarity * 8,
          stroke: getEdgeColor(p),
          ...(p.verdict ? {} : { strokeDasharray: '6 4' }),
        },
        type: 'straight',
      };
    });

    return { nodes: outNodes, edges: outEdges };
  }, [pairs]);

  const handleEdgeClick = (event: React.MouseEvent, edge: Edge) => {
    const pair = pairs.find(p => p.pairId === edge.id);
    if (pair) {
      onEdgeClick(pair);
    }
  };

  if (pairs.length === 0) {
    return (
      <div className="w-full h-full flex items-center justify-center bg-slate-900 border border-slate-700 min-h-[400px]">
        <p className="text-slate-400">No suspicious pairs detected</p>
      </div>
    );
  }

  return (
    <div className="w-full h-full min-h-[600px] border border-slate-700 bg-slate-900 relative">
      <ReactFlow
        nodes={nodes}
        edges={edges}
        onEdgeClick={handleEdgeClick}
        fitView
      >
        <Background color="#334155" gap={16} />
        <Controls />
      </ReactFlow>
      <div
        className="absolute top-3 right-3 z-10 rounded-md border border-slate-700 bg-slate-950/90 px-3 py-2 text-xs text-slate-300 space-y-1"
        data-testid="graph-legend"
      >
        {LEGEND.map(item => (
          <div key={item.label} className="flex items-center gap-2">
            <svg width="22" height="6" aria-hidden="true">
              <line
                x1="0" y1="3" x2="22" y2="3"
                stroke={item.color}
                strokeWidth="3"
                strokeDasharray={item.dashed ? '4 3' : undefined}
              />
            </svg>
            <span>{item.label}</span>
          </div>
        ))}
        <div className="pt-1 text-slate-500">Click an edge to open its report</div>
      </div>
      {/* Inject custom CSS for selected node border as tailwind doesn't apply cleanly to react flow internal class without important or specific targeting */}
      <style dangerouslySetInnerHTML={{__html: `
        .react-flow__node.selected {
          border-color: #6366f1 !important;
        }
      `}} />
    </div>
  );
}
