"use client";

import React, { useState, useEffect, useMemo } from "react";
import Link from "next/link";
import { gql } from "@apollo/client";
import { useQuery } from "@apollo/client/react";
import ForensicGraph from "../../../components/ForensicGraph";
import ReportModal from "../../../components/ReportModal";
import type { SuspiciousPair } from "@codeguard/types";

// Keep jobStatus first: the gateway reads it from Redis before the pairs, so a
// COMPLETE status guarantees every verdict in the same response is present.
const GET_JOB_DASHBOARD = gql`
  query GetJobDashboard($jobId: ID!) {
    jobStatus(jobId: $jobId) {
      jobId
      status
      progress
      message
      label
      createdAt
      updatedAt
      totalFiles
      skippedFiles
      candidatePairs
      suspiciousPairCount
      pairsAnalyzed
    }
    suspiciousPairs(jobId: $jobId) {
      pairId
      fileA: fileAName
      fileB: fileBName
      similarity: similarityScore
      verdict
      confidence
      needsReview
    }
  }
`;

interface JobStatusData {
  jobId: string;
  status: string;
  progress: number;
  message: string;
  label?: string | null;
  createdAt?: string | null;
  updatedAt?: string | null;
  totalFiles?: number | null;
  skippedFiles?: number | null;
  candidatePairs?: number | null;
  suspiciousPairCount?: number | null;
  pairsAnalyzed?: number | null;
}

function elapsed(job: JobStatusData | null | undefined): string | null {
  if (!job?.createdAt || !job.updatedAt) return null;
  const ms = Date.parse(job.updatedAt) - Date.parse(job.createdAt);
  if (!Number.isFinite(ms) || ms < 0) return null;
  return ms < 60_000 ? `${(ms / 1000).toFixed(1)}s` : `${Math.round(ms / 1000)}s`;
}

export default function JobPage({ params }: { params: { jobId: string } }) {
  const { jobId } = params;
  const [selectedPair, setSelectedPair] = useState<SuspiciousPair | null>(null);

  const { data, loading, error, stopPolling } = useQuery<{
    jobStatus: JobStatusData | null;
    suspiciousPairs: SuspiciousPair[];
  }>(GET_JOB_DASHBOARD, {
    variables: { jobId },
    skip: !jobId,
    pollInterval: 2000,
    fetchPolicy: "network-only",
  });

  const job = data?.jobStatus;
  const rawPairs = data?.suspiciousPairs;
  // Stable identity between polls when nothing changed (Apollo keeps unchanged results)
  const pairs = useMemo(
    () =>
      (rawPairs ?? []).map((p) => ({
        ...p,
        fileA: p.fileA ?? "Unknown_A",
        fileB: p.fileB ?? "Unknown_B",
        similarity: typeof p.similarity === "number" ? p.similarity : 0,
      })),
    [rawPairs],
  );

  const reviewCount = pairs.filter((p) => p.verdict && p.needsReview).length;
  const isTerminal = job?.status === "COMPLETE" || job?.status === "FAILED";
  const took = isTerminal ? elapsed(job) : null;
  const stats: string[] = [];
  if (job?.totalFiles != null) stats.push(`${job.totalFiles} files parsed`);
  if (job?.skippedFiles) stats.push(`${job.skippedFiles} skipped`);
  if (job?.candidatePairs != null) stats.push(`${job.candidatePairs} LSH candidates`);
  if (job?.suspiciousPairCount) stats.push(`${job.pairsAnalyzed ?? 0}/${job.suspiciousPairCount} pairs analysed by AI`);
  if (took) stats.push(`took ${took}`);

  useEffect(() => {
    if (isTerminal) {
      stopPolling();
    }
  }, [isTerminal, stopPolling]);

  return (
    <div className="flex flex-col h-screen bg-black text-zinc-100">
      {/* Top Telemetry & Progress Header */}
      <header className="border-b border-zinc-800 bg-zinc-950 px-6 py-4 flex flex-col md:flex-row md:items-center md:justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-3">
            <Link
              href="/"
              className="text-xs font-mono text-zinc-400 hover:text-emerald-400 transition-colors"
            >
              ← New Scan
            </Link>
            <span className="text-zinc-700">/</span>
            <span className="text-xs font-mono text-emerald-400 uppercase tracking-wider">
              Job {jobId.slice(0, 8)}...
            </span>
            {job?.label && (
              <span className="text-xs font-mono text-zinc-300 truncate max-w-[16rem]" title={job.label}>
                {job.label}
              </span>
            )}
            {job?.status && (
              <span
                className={`px-2.5 py-0.5 rounded-full text-xs font-mono font-semibold ${
                  job.status === "COMPLETE"
                    ? "bg-emerald-500/15 text-emerald-400 border border-emerald-500/30"
                    : job.status === "FAILED"
                    ? "bg-red-500/15 text-red-400 border border-red-500/30"
                    : "bg-amber-500/15 text-amber-400 border border-amber-500/30 animate-pulse"
                }`}
              >
                {job.status}
              </span>
            )}
          </div>
          <p className={`text-sm ${job?.status === "FAILED" || error ? "text-red-400" : "text-zinc-400"}`}>
            {error
              ? `GraphQL Error: ${error.message}`
              : job?.message ||
                (loading
                  ? "Connecting to telemetry stream..."
                  : data && !job
                  ? "Job not found (it may have expired)."
                  : "Waiting for worker status...")}
          </p>
          {stats.length > 0 && (
            <p className="text-xs font-mono text-zinc-500" data-testid="job-stats">
              {stats.join(" · ")}
            </p>
          )}
        </div>

        {/* Progress Bar & Pair Count */}
        <div className="flex items-center gap-6">
          <div className="w-48">
            <div className="flex justify-between text-xs font-mono text-zinc-400 mb-1">
              <span>Progress</span>
              <span>{job?.progress ?? 0}%</span>
            </div>
            <div className="w-full h-2 bg-zinc-800 rounded-full overflow-hidden">
              <div
                className="h-full bg-emerald-500 transition-all duration-500"
                style={{ width: `${Math.min(100, Math.max(0, job?.progress ?? 0))}%` }}
              />
            </div>
          </div>

          <div className="text-right">
            <span className="block text-xs text-zinc-500">Flagged Pairs</span>
            <span className="text-lg font-bold font-mono text-white">
              {pairs.length}
            </span>
          </div>

          {reviewCount > 0 && (
            <div className="text-right" data-testid="needs-review-count">
              <span className="block text-xs text-violet-400">Need Review</span>
              <span className="text-lg font-bold font-mono text-violet-300">
                {reviewCount}
              </span>
            </div>
          )}
        </div>
      </header>

      {/* Main Forensic Graph Canvas */}
      <div className="flex-1 min-h-[600px] relative">
        <ForensicGraph
          jobId={jobId}
          pairs={pairs}
          onEdgeClick={setSelectedPair}
        />
        <ReportModal
          pair={selectedPair}
          jobId={jobId}
          onClose={() => setSelectedPair(null)}
        />
      </div>
    </div>
  );
}