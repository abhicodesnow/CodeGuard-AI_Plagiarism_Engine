"use client";

import React, { useEffect, useState, useCallback, useMemo, useRef } from 'react';
import type { SuspiciousPair, ForensicReport, MatchRange } from '@codeguard/types';
import VerdictBadge from './VerdictBadge';

export const REPORT_NOT_READY =
  'Report not ready yet: the AI analysis of this pair is still running.';

/** What the ai-worker appends when it cuts a document short (services/ai-worker/handler.py) */
export const TRUNCATION_MARKER = '... [truncated]';
/** Header line between the files of a submission's document (services/hash-worker/submissions.py) */
const FILE_HEADER = /^\/\/ ===== (.+) =====$/;

/**
 * Colours of matched passages, cycled by match number, so a passage has the
 * same colour on both sides. Written out in full for Tailwind's class scanner.
 */
const PALETTE = [
  { line: 'bg-rose-500/15',    active: 'bg-rose-500/40',    edge: 'border-rose-400',    chip: 'border-rose-400/60 text-rose-200' },
  { line: 'bg-amber-500/15',   active: 'bg-amber-500/40',   edge: 'border-amber-400',   chip: 'border-amber-400/60 text-amber-200' },
  { line: 'bg-sky-500/15',     active: 'bg-sky-500/40',     edge: 'border-sky-400',     chip: 'border-sky-400/60 text-sky-200' },
  { line: 'bg-emerald-500/15', active: 'bg-emerald-500/40', edge: 'border-emerald-400', chip: 'border-emerald-400/60 text-emerald-200' },
  { line: 'bg-violet-500/15',  active: 'bg-violet-500/40',  edge: 'border-violet-400',  chip: 'border-violet-400/60 text-violet-200' },
  { line: 'bg-lime-500/15',    active: 'bg-lime-500/40',    edge: 'border-lime-400',    chip: 'border-lime-400/60 text-lime-200' },
] as const;

type Side = 'A' | 'B';

const MATCH_KEYS = ['startA', 'endA', 'startB', 'endB'] as const;

/** A report's matches, leaving out any that are not two ranges of line numbers. */
export function validMatches(matches: unknown): MatchRange[] {
  if (!Array.isArray(matches)) return [];
  return matches.filter((m: unknown): m is MatchRange => {
    if (m == null || typeof m !== 'object') return false;
    const r = m as Record<string, unknown>;
    if (!MATCH_KEYS.every(k => Number.isInteger(r[k]) && (r[k] as number) >= 1)) return false;
    const { startA, endA, startB, endB } = r as unknown as MatchRange;
    return startA <= endA && startB <= endB;
  });
}

/** The document's lines (it ends with a newline), and whether the ai-worker cut it short. */
export function documentLines(doc: string): { lines: string[]; truncated: boolean } {
  if (!doc) return { lines: [], truncated: false };
  const lines = doc.split('\n').map(line => line.replace(/\r$/, ''));
  if (lines[lines.length - 1] === '') lines.pop();
  const truncated = lines.length > 1 && lines[lines.length - 1] === TRUNCATION_MARKER;
  if (truncated) lines.pop();
  return { lines, truncated };
}

/**
 * For lines 1..lineCount of one side, the numbers of the matches covering it,
 * in order. A line can be in several: when a student handed in the same code
 * twice, both copies match the one passage of the other submission.
 */
export function matchesByLine(lineCount: number, matches: MatchRange[], side: Side): number[][] {
  const out = Array.from({ length: lineCount + 1 }, () => [] as number[]);
  matches.forEach((m, i) => {
    const [start, end] = side === 'A' ? [m.startA, m.endA] : [m.startB, m.endB];
    for (let line = Math.max(1, start); line <= Math.min(lineCount, end); line++) {
      out[line].push(i);
    }
  });
  return out;
}

/** Whether two matches share lines on either side (code handed in twice). */
export function passagesOverlap(matches: MatchRange[]): boolean {
  for (const side of ['A', 'B'] as const) {
    const ranges = matches
      .map(m => (side === 'A' ? [m.startA, m.endA] : [m.startB, m.endB]))
      .sort((x, y) => x[0] - y[0]);
    let lastEnd = 0;
    for (const [start, end] of ranges) {
      if (start <= lastEnd) return true;
      lastEnd = Math.max(lastEnd, end);
    }
  }
  return false;
}

const percent = (x: number) => `${Math.round(Math.min(1, Math.max(0, x)) * 100)}%`;

interface Active {
  index: number;
  /** Where it was picked: that side is not scrolled */
  from: Side | 'list';
}

interface CodePaneProps {
  side: Side;
  name: string;
  files?: string[];
  doc?: string;
  matches: MatchRange[];
  matchedLines?: number;
  totalLines?: number;
  active: Active | null;
  onPick: (index: number, from: Side) => void;
}

function CodePane({ side, name, files, doc, matches, matchedLines, totalLines, active, onPick }: CodePaneProps) {
  const scroller = useRef<HTMLDivElement>(null);
  const { lines, truncated } = useMemo(() => documentLines(doc ?? ''), [doc]);
  const byLine = useMemo(() => matchesByLine(lines.length, matches, side), [lines.length, matches, side]);

  // Bring the picked passage to the top of this pane (unless it was picked here)
  useEffect(() => {
    if (!active || active.from === side || !scroller.current) return;
    const m = matches[active.index];
    if (!m) return;
    const row = scroller.current.querySelector<HTMLElement>(`[data-line="${side === 'A' ? m.startA : m.startB}"]`);
    if (row) scroller.current.scrollTop = Math.max(0, row.offsetTop - 8);
  }, [active, matches, side]);

  return (
    <div className="bg-slate-950 rounded border border-slate-700 flex flex-col min-w-0" data-pane={side}>
      <div className="px-4 py-2 border-b border-slate-800 text-xs font-mono space-y-0.5">
        <div className="flex justify-between gap-2">
          <span className="text-slate-300 truncate" title={name}>{name}</span>
          {matchedLines != null && totalLines != null && (
            <span className="text-slate-500 shrink-0" data-testid={`matched-lines-${side}`}>
              {matchedLines} of {totalLines} lines match
            </span>
          )}
        </div>
        {files && files.length > 1 && (
          <div className="text-slate-500 truncate" title={files.join('\n')}>
            {files.length} files: {files.join(', ')}
          </div>
        )}
      </div>
      {doc ? (
        <div ref={scroller} className="relative max-h-[28rem] overflow-auto py-2 text-xs font-mono leading-5">
          {/* As wide as the longest line, so highlights run the full width when scrolled */}
          <div className="w-max min-w-full">
          {lines.map((text, i) => {
            const line = i + 1;
            const covering = byLine[line];
            const isActive = active != null && covering.includes(active.index);
            // The picked passage's colour where it is, else the first passage's
            const match = isActive ? active.index : covering.length ? covering[0] : -1;
            const colour = match >= 0 ? PALETTE[match % PALETTE.length] : null;
            // Clicking again moves on to the next passage through this line
            const next = isActive
              ? covering[(covering.indexOf(active.index) + 1) % covering.length]
              : match;
            const header = FILE_HEADER.test(text);
            return (
              <div
                key={line}
                data-line={line}
                data-match={match >= 0 ? match : undefined}
                data-active={isActive || undefined}
                data-file-header={header || undefined}
                title={covering.length > 1
                  ? `In ${covering.length} matching passages: click to go through them`
                  : undefined}
                onClick={match >= 0 ? () => onPick(next, side) : undefined}
                className={`flex border-l-2 ${
                  colour ? `${isActive ? colour.active : colour.line} ${colour.edge} cursor-pointer` : 'border-transparent'
                }`}
              >
                <span className="w-12 shrink-0 select-none pr-3 text-right text-slate-600">{line}</span>
                <span className={`whitespace-pre pr-4 ${header ? 'text-sky-300 font-semibold' : 'text-slate-300'}`}>
                  {text || ' '}
                </span>
              </div>
            );
          })}
          {truncated && (
            <div className="pl-12 pt-1 text-slate-500 italic" data-testid={`truncated-${side}`}>
              The rest of this submission is not shown.
            </div>
          )}
          </div>
        </div>
      ) : (
        <div className="p-4 text-slate-500 italic text-sm">Source not available</div>
      )}
    </div>
  );
}

interface ReportModalProps {
  pair: SuspiciousPair | null;
  jobId: string;
  onClose: () => void;
}

export default function ReportModal({ pair, jobId, onClose }: ReportModalProps) {
  const [report, setReport] = useState<ForensicReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [active, setActive] = useState<Active | null>(null);

  const fetchReport = useCallback(() => {
    if (!pair) return;
    setLoading(true);
    setError(null);
    setActive(null);
    fetch(`/api/reports/${encodeURIComponent(jobId)}/${encodeURIComponent(pair.pairId)}`)
      .then(r => {
        if (r.status === 404) {
          throw new Error(REPORT_NOT_READY);
        }
        if (!r.ok) {
          throw new Error('Failed to load report');
        }
        return r.json();
      })
      .then(setReport)
      .catch(e => setError(e.message))
      .finally(() => setLoading(false));
  }, [jobId, pair]);

  useEffect(() => {
    if (pair) {
      fetchReport();
    } else {
      setReport(null);
      setError(null);
      setLoading(false);
      setActive(null);
    }
  }, [pair, fetchReport]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };
    if (pair) {
      window.addEventListener('keydown', handleKeyDown);
    }
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [pair, onClose]);

  const matches = useMemo(() => validMatches(report?.matches), [report]);
  const overlapping = useMemo(() => passagesOverlap(matches), [matches]);
  const pick = useCallback((index: number, from: Side | 'list') => setActive({ index, from }), []);

  if (!pair) return null;

  const truncateFilename = (filename: string) => {
    const parts = filename.split('/');
    return parts[parts.length - 1];
  };

  const getConfidenceColor = (verdict?: string) => {
    if (verdict === 'LIKELY_PLAGIARISM') return 'bg-red-500';
    if (verdict === 'POSSIBLE_COINCIDENCE') return 'bg-amber-500';
    return 'bg-slate-500';
  };

  const confidencePct = Math.round(Math.min(1, Math.max(0, report?.confidence ?? 0)) * 100);
  const inherited = report?.isRepresentative === false;
  const containment = report?.containmentScore ?? pair.containment;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[rgba(0,0,0,0.7)]"
      onClick={onClose}
    >
      <div
        className="bg-slate-900 border border-slate-700 rounded-lg shadow-xl w-full max-w-[1200px] max-h-[90vh] flex flex-col overflow-hidden text-slate-200"
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between p-4 border-b border-slate-700 bg-slate-800">
          <div className="flex flex-wrap items-center gap-2 font-mono text-sm">
            <span className="text-slate-300">{truncateFilename(pair.fileA)}</span>
            <span className="text-slate-500">↔</span>
            <span className="text-slate-300">{truncateFilename(pair.fileB)}</span>
            <span
              className="ml-4 px-2 py-1 bg-slate-700 rounded text-slate-300"
              title="Share of the two submissions' fingerprints they have in common (starter and common code left out)"
            >
              {percent(pair.similarity)} similar
            </span>
            {typeof containment === 'number' && (
              <span
                className="px-2 py-1 bg-slate-700 rounded text-slate-300"
                title="Share of the smaller submission's fingerprints found in the other one"
                data-testid="containment"
              >
                {percent(containment)} containment
              </span>
            )}
          </div>
          <button
            onClick={onClose}
            className="text-slate-400 hover:text-white text-xl leading-none px-2"
          >
            &times;
          </button>
        </div>

        {/* Body */}
        <div className="p-6 overflow-y-auto flex-1">
          {loading && (
            <div className="flex justify-center items-center h-40">
              <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-500"></div>
            </div>
          )}

          {error && !loading && (
            <div className="flex flex-col items-center justify-center h-40 space-y-4">
              <p className={error === REPORT_NOT_READY ? 'text-slate-300' : 'text-red-400'}>{error}</p>
              <button
                onClick={fetchReport}
                className="px-4 py-2 bg-indigo-600 hover:bg-indigo-700 text-white rounded transition-colors"
              >
                Retry
              </button>
            </div>
          )}

          {report && !loading && !error && (
            <div className="space-y-8">
              {/* Verdict */}
              <div className="flex flex-col items-center space-y-4">
                <VerdictBadge verdict={report.verdict} size="lg" />
              </div>

              {report.needs_review && (
                <div
                  className="rounded border border-violet-600 bg-violet-950/60 p-3 text-sm text-violet-100"
                  data-testid="needs-review"
                  role="alert"
                >
                  <p className="font-semibold">Check this pair by hand before relying on the AI verdict.</p>
                  {report.review_reasons && report.review_reasons.length > 0 && (
                    <ul className="mt-2 list-disc pl-5 space-y-1 text-violet-200">
                      {report.review_reasons.map((reason, i) => (
                        <li key={i}>{reason}</li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              {inherited && (
                <div
                  className="rounded border border-indigo-700 bg-indigo-950/60 p-3 text-sm text-indigo-200"
                  data-testid="inherited-verdict"
                >
                  Verdict inherited from the most similar pair of a group of{' '}
                  {report.groupSize ?? 'several'} closely related submissions
                  {report.representativePairId ? ` (pair ${report.representativePairId})` : ''}.
                  Only that pair was sent to the AI; this pair&apos;s own code is shown below.
                </div>
              )}

              {/* Confidence */}
              <div className="space-y-2">
                <div className="flex justify-between text-sm">
                  <span className="text-slate-400">Confidence</span>
                  <span>{confidencePct}%</span>
                </div>
                <div className="w-full bg-slate-700 h-2 rounded-full overflow-hidden">
                  <div
                    className={`h-full ${getConfidenceColor(report.verdict)}`}
                    style={{ width: `${confidencePct}%` }}
                  ></div>
                </div>
              </div>

              {/* Techniques */}
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-400 uppercase tracking-wider">Techniques detected</h3>
                <div className="flex flex-wrap gap-2">
                  {report.obfuscation_techniques && report.obfuscation_techniques.length > 0 ? (
                    report.obfuscation_techniques.map((tech, i) => (
                      <span key={i} className="px-3 py-1 bg-slate-800 border border-slate-600 rounded-full text-sm">
                        {tech}
                      </span>
                    ))
                  ) : (
                    <span className="text-slate-500 italic">None detected</span>
                  )}
                </div>
              </div>

              {/* Analysis */}
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-400 uppercase tracking-wider">Analysis</h3>
                <p className="text-slate-300 leading-relaxed whitespace-pre-wrap">
                  {report.evidence_summary}
                </p>
              </div>

              {/* Side by side, matched passages highlighted */}
              <div className="space-y-3">
                <h3 className="text-sm font-semibold text-slate-400 uppercase tracking-wider">Code Comparison</h3>
                {matches.length > 0 ? (
                  <div className="space-y-2" data-testid="match-list">
                    <p className="text-xs text-slate-400">
                      {matches.length === 1 ? '1 matching passage' : `${matches.length} matching passages`},
                      highlighted in the same colour on both sides. Click one to line them up.
                      {overlapping && (
                        <span data-testid="overlap-note">
                          {' '}Some lines are in more than one passage, as when the same code was handed in
                          twice. They show the first passage&apos;s colour until you pick another.
                        </span>
                      )}
                    </p>
                    <div className="flex flex-wrap gap-1.5 max-h-24 overflow-y-auto">
                      {matches.map((m, i) => {
                        const colour = PALETTE[i % PALETTE.length];
                        const isActive = active?.index === i;
                        return (
                          <button
                            key={i}
                            type="button"
                            onClick={() => pick(i, 'list')}
                            aria-pressed={isActive}
                            aria-label={`Lines ${m.startA} to ${m.endA} of ${pair.fileA} match lines ${m.startB} to ${m.endB} of ${pair.fileB}`}
                            className={`px-2 py-0.5 rounded border font-mono text-xs ${colour.chip} ${isActive ? colour.active : 'bg-slate-950'}`}
                          >
                            {m.startA}–{m.endA} ↔ {m.startB}–{m.endB}
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  report.matches !== undefined && (
                    <p className="text-xs text-slate-500">No single passage is long enough to show as a match.</p>
                  )
                )}
                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <CodePane
                    side="A"
                    name={pair.fileA}
                    files={report.filesA}
                    doc={report.file_a_diff}
                    matches={matches}
                    matchedLines={report.matchedLinesA}
                    totalLines={report.linesA}
                    active={active}
                    onPick={pick}
                  />
                  <CodePane
                    side="B"
                    name={pair.fileB}
                    files={report.filesB}
                    doc={report.file_b_diff}
                    matches={matches}
                    matchedLines={report.matchedLinesB}
                    totalLines={report.linesB}
                    active={active}
                    onPick={pick}
                  />
                </div>
              </div>
            </div>
          )}
        </div>

        {/* Footer */}
        {report?.is_fallback && !loading && !error && (
          <div className="p-3 bg-amber-900/50 border-t border-amber-700 text-amber-200 text-sm text-center">
            Fallback report — no AI verdict was produced (the reason is in the analysis above)
          </div>
        )}
        {report && !report.is_fallback && !loading && !error && report.model && (
          <div className="px-4 py-2 border-t border-slate-800 text-xs text-slate-500 text-right font-mono">
            {report.model}
            {report.generatedAt ? ` · ${new Date(report.generatedAt).toLocaleString()}` : ''}
          </div>
        )}
      </div>
    </div>
  );
}
