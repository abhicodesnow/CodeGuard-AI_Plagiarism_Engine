import { render, screen, fireEvent } from '@testing-library/react';
import { expect, test, vi } from 'vitest';

// Mock reactflow because jsdom cannot render SVG-based canvas layouts
vi.mock('reactflow', () => {
  const React = require('react');

  function MockReactFlow(props: {
    nodes: Array<{ id: string; data: { label: string }; style?: Record<string, unknown> }>;
    edges: Array<{ id: string; source: string; target: string; style?: Record<string, unknown> }>;
    onEdgeClick?: (event: React.MouseEvent, edge: { id: string }) => void;
    fitView?: boolean;
    children?: React.ReactNode;
  }) {
    return React.createElement('div', { 'data-testid': 'react-flow' }, [
      // Render nodes
      ...props.nodes.map((node: { id: string; data: { label: string }; style?: Record<string, unknown> }) =>
        React.createElement('div', {
          key: node.id,
          className: 'react-flow__node',
          'data-testid': `node-${node.id}`,
        }, node.data.label)
      ),
      // Render edges
      ...props.edges.map((edge: { id: string; source: string; target: string; style?: Record<string, unknown> }) =>
        React.createElement('div', {
          key: edge.id,
          className: 'react-flow__edge',
          'data-testid': `edge-${edge.id}`,
          'data-stroke': (edge.style as Record<string, unknown>)?.stroke,
          'data-stroke-width': (edge.style as Record<string, unknown>)?.strokeWidth,
          'data-dash': (edge.style as Record<string, unknown>)?.strokeDasharray,
          onClick: (e: React.MouseEvent) => props.onEdgeClick?.(e, edge),
        }, `${edge.source} → ${edge.target}`)
      ),
    ]);
  }

  return {
    __esModule: true,
    default: MockReactFlow,
    Background: () => null,
    Controls: () => null,
    useNodesState: vi.fn(),
    useEdgesState: vi.fn(),
  };
});

// Import after mock is set up
import ForensicGraph, { layoutNodes, NODE_W, NODE_H } from '../ForensicGraph';

test('test_renders_empty_state', () => {
  render(<ForensicGraph jobId="job-1" pairs={[]} onEdgeClick={() => {}} />);
  expect(screen.getByText('No suspicious pairs detected')).toBeInTheDocument();
});

test('test_renders_correct_node_count', () => {
  const pairs = [
    { pairId: 'p1', fileA: 'file1.ts', fileB: 'file2.ts', similarity: 0.8 },
    { pairId: 'p2', fileA: 'file2.ts', fileB: 'file3.ts', similarity: 0.9 },
    { pairId: 'p3', fileA: 'file3.ts', fileB: 'file4.ts', similarity: 0.7 },
  ];
  const { container } = render(
    <ForensicGraph jobId="job-1" pairs={pairs} onEdgeClick={() => {}} />
  );

  const nodes = container.querySelectorAll('.react-flow__node');
  expect(nodes.length).toBe(4);
});

test('test_edge_click_calls_callback', () => {
  const onEdgeClick = vi.fn();
  const pairs = [
    { pairId: 'p1', fileA: 'file1.ts', fileB: 'file2.ts', similarity: 0.8 },
  ];

  render(
    <ForensicGraph jobId="job-1" pairs={pairs} onEdgeClick={onEdgeClick} />
  );

  const edge = screen.getByTestId('edge-p1');
  fireEvent.click(edge);

  expect(onEdgeClick).toHaveBeenCalledWith(pairs[0]);
});

test('test_high_similarity_edge_is_red', () => {
  const pairs = [
    { pairId: 'p1', fileA: 'file1.ts', fileB: 'file2.ts', similarity: 0.9 },
  ];

  render(
    <ForensicGraph jobId="job-1" pairs={pairs} onEdgeClick={() => {}} />
  );

  const edge = screen.getByTestId('edge-p1');
  expect(edge.getAttribute('data-stroke')).toBe('#ef4444');
});

test('test_edge_takes_verdict_color_once_analysed', () => {
  const pairs = [
    { pairId: 'p1', fileA: 'a.cpp', fileB: 'b.cpp', similarity: 0.95, verdict: 'POSSIBLE_COINCIDENCE' as const },
    { pairId: 'p2', fileA: 'b.cpp', fileB: 'c.cpp', similarity: 0.65, verdict: 'LIKELY_PLAGIARISM' as const },
  ];

  render(<ForensicGraph jobId="job-1" pairs={pairs} onEdgeClick={() => {}} />);

  expect(screen.getByTestId('edge-p1').getAttribute('data-stroke')).toBe('#f59e0b');
  expect(screen.getByTestId('edge-p2').getAttribute('data-stroke')).toBe('#ef4444');
});

test('test_edge_needing_review_is_violet_and_in_the_legend', () => {
  const pairs = [
    { pairId: 'p1', fileA: 'a.cpp', fileB: 'b.cpp', similarity: 0.95, verdict: 'POSSIBLE_COINCIDENCE' as const, needsReview: true },
    { pairId: 'p2', fileA: 'b.cpp', fileB: 'c.cpp', similarity: 0.65, verdict: 'LIKELY_PLAGIARISM' as const, needsReview: false },
  ];

  render(<ForensicGraph jobId="job-1" pairs={pairs} onEdgeClick={() => {}} />);

  expect(screen.getByTestId('edge-p1').getAttribute('data-stroke')).toBe('#a855f7');
  expect(screen.getByTestId('edge-p2').getAttribute('data-stroke')).toBe('#ef4444');
  expect(screen.getByTestId('graph-legend')).toHaveTextContent('Needs human review');
});

test('test_pending_edge_is_dashed_and_colored_by_similarity', () => {
  const pairs = [
    { pairId: 'p1', fileA: 'a.cpp', fileB: 'b.cpp', similarity: 0.75, verdict: null },
    { pairId: 'p2', fileA: 'c.cpp', fileB: 'd.cpp', similarity: 0.75, verdict: 'INCONCLUSIVE' as const },
  ];

  render(<ForensicGraph jobId="job-1" pairs={pairs} onEdgeClick={() => {}} />);

  const pending = screen.getByTestId('edge-p1');
  expect(pending.getAttribute('data-stroke')).toBe('#f59e0b');
  expect(pending.getAttribute('data-dash')).toBe('6 4');
  const done = screen.getByTestId('edge-p2');
  expect(done.getAttribute('data-stroke')).toBe('#94a3b8');
  expect(done.getAttribute('data-dash')).toBeNull();
});

// ── Layout ──────────────────────────────────────────────────────────────────
type P = { fileA: string; fileB: string };

function checkLayout(pairs: P[]) {
  const pos = layoutNodes(pairs);
  const centre = new Map(
    [...pos].map(([f, p]) => [f, { x: p.x + NODE_W / 2, y: p.y + NODE_H / 2 }]),
  );
  // Node boxes don't overlap
  const files = [...centre.keys()];
  for (let i = 0; i < files.length; i++) {
    for (let j = i + 1; j < files.length; j++) {
      const a = centre.get(files[i])!;
      const b = centre.get(files[j])!;
      expect(
        Math.abs(a.x - b.x) >= NODE_W || Math.abs(a.y - b.y) >= NODE_H,
        `${files[i]} overlaps ${files[j]}`,
      ).toBe(true);
    }
  }
  const mids: Array<{ x: number; y: number }> = [];
  for (const p of pairs) {
    const a = centre.get(p.fileA)!;
    const b = centre.get(p.fileB)!;
    // The edge doesn't run through any other file's box
    for (const [f, c] of centre) {
      if (f === p.fileA || f === p.fileB) continue;
      for (let t = 0.02; t < 1; t += 0.02) {
        const x = a.x + (b.x - a.x) * t;
        const y = a.y + (b.y - a.y) * t;
        expect(
          Math.abs(x - c.x) < NODE_W / 2 && Math.abs(y - c.y) < NODE_H / 2,
          `${p.fileA}–${p.fileB} runs through ${f}`,
        ).toBe(false);
      }
    }
    mids.push({ x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
  }
  // Edge labels (at the midpoints) don't stack
  for (let i = 0; i < mids.length; i++) {
    for (let j = i + 1; j < mids.length; j++) {
      expect(Math.hypot(mids[i].x - mids[j].x, mids[i].y - mids[j].y)).toBeGreaterThan(40);
    }
  }
  return pos;
}

const complete = (names: string[]): P[] =>
  names.flatMap((a, i) => names.slice(i + 1).map((b) => ({ fileA: a, fileB: b })));

test('test_layout_ring_and_separate_pair_are_clear', () => {
  // The fixture's shape: a ring of three plus an unrelated pair
  const pos = checkLayout([
    { fileA: 'alice.cpp', fileB: 'bob.cpp' },
    { fileA: 'charlie.cpp', fileB: 'dave.cpp' },
    { fileA: 'alice.cpp', fileB: 'grace.cpp' },
    { fileA: 'bob.cpp', fileB: 'grace.cpp' },
  ]);
  expect(pos.size).toBe(5);
});

test('test_layout_fully_connected_group_of_four_is_clear', () => {
  checkLayout(complete(['a.cpp', 'b.cpp', 'c.cpp', 'd.cpp']));
});

test('test_layout_group_of_seven_is_clear', () => {
  checkLayout(complete(['a', 'b', 'c', 'd', 'e', 'f', 'g'].map((n) => `${n}.cpp`)));
});

test('test_edges_point_from_upper_to_lower_file', () => {
  const pairs = [
    { pairId: 'p1', fileA: 'a.cpp', fileB: 'b.cpp', similarity: 0.9 },
    { pairId: 'p2', fileA: 'c.cpp', fileB: 'a.cpp', similarity: 0.9 },
    { pairId: 'p3', fileA: 'b.cpp', fileB: 'c.cpp', similarity: 0.9 },
  ];
  const pos = layoutNodes(pairs);
  render(<ForensicGraph jobId="job-1" pairs={pairs} onEdgeClick={() => {}} />);

  for (const p of pairs) {
    const [source, target] = screen.getByTestId(`edge-${p.pairId}`).textContent!.split(' → ');
    const s = pos.get(source)!;
    const t = pos.get(target)!;
    expect(s.y < t.y || (s.y === t.y && s.x <= t.x)).toBe(true);
  }
});
