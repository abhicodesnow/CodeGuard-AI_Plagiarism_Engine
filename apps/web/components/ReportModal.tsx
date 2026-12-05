"use client";

import React, { useEffect, useState, useCallback } from 'react';
import type { SuspiciousPair, ForensicReport } from '@codeguard/types';
import VerdictBadge from './VerdictBadge';

export const REPORT_NOT_READY =
  'Report not ready yet: the AI analysis of this pair is still running.';

interface ReportModalProps {
  pair: SuspiciousPair | null;
  jobId: string;
  onClose: () => void;
}

export default function ReportModal({ pair, jobId, onClose }: ReportModalProps) {
  const [report, setReport] = useState<ForensicReport | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchReport = useCallback(() => {
    if (!pair) return;
    setLoading(true);
    setError(null);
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

  return (
    <div 
      className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-[rgba(0,0,0,0.7)]"
      onClick={onClose}
    >
      <div 
        className="bg-slate-900 border border-slate-700 rounded-lg shadow-xl w-full max-w-[860px] max-h-[90vh] flex flex-col overflow-hidden text-slate-200"
        onClick={e => e.stopPropagation()}
      >
        {/* Header */}
        <div className="flex items-center justify-between p-4 border-b border-slate-700 bg-slate-800">
          <div className="flex items-center gap-2 font-mono text-sm">
            <span className="text-slate-300">{truncateFilename(pair.fileA)}</span>
            <span className="text-slate-500">↔</span>
            <span className="text-slate-300">{truncateFilename(pair.fileB)}</span>
            <span className="ml-4 px-2 py-1 bg-slate-700 rounded text-slate-300">
              {Math.round(pair.similarity * 100)}% Match
            </span>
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
                  {report.groupSize ?? 'several'} closely related files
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

              {/* Diff View */}
              <div className="space-y-2">
                <h3 className="text-sm font-semibold text-slate-400 uppercase tracking-wider">Code Comparison</h3>
                <div className="grid grid-cols-2 gap-4">
                  <div className="bg-slate-950 rounded border border-slate-700 p-4 overflow-x-auto">
                    <div className="text-xs text-slate-500 mb-2 font-mono border-b border-slate-800 pb-2">
                      {truncateFilename(pair.fileA)}
                    </div>
                    {report.file_a_diff ? (
                      <pre className="text-sm font-mono text-slate-300"><code>{report.file_a_diff}</code></pre>
                    ) : (
                      <div className="text-slate-500 italic text-sm">Source not available</div>
                    )}
                  </div>
                  <div className="bg-slate-950 rounded border border-slate-700 p-4 overflow-x-auto">
                    <div className="text-xs text-slate-500 mb-2 font-mono border-b border-slate-800 pb-2">
                      {truncateFilename(pair.fileB)}
                    </div>
                    {report.file_b_diff ? (
                      <pre className="text-sm font-mono text-slate-300"><code>{report.file_b_diff}</code></pre>
                    ) : (
                      <div className="text-slate-500 italic text-sm">Source not available</div>
                    )}
                  </div>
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
