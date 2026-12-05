import React from 'react';
import type { Verdict } from '@codeguard/types';

export interface VerdictBadgeProps {
  /** One of the three known verdicts; anything else is shown as-is in neutral colours. */
  verdict: Verdict | string | null | undefined;
  size?: 'sm' | 'lg';
}

const STYLES: Record<Verdict, { label: string; className: string }> = {
  LIKELY_PLAGIARISM:    { label: 'Likely Plagiarism',    className: 'bg-red-500 text-white' },
  POSSIBLE_COINCIDENCE: { label: 'Possible Coincidence', className: 'bg-amber-500 text-gray-900' },
  INCONCLUSIVE:         { label: 'Inconclusive',         className: 'bg-slate-600 text-white' },
};

export default function VerdictBadge({ verdict, size = 'sm' }: VerdictBadgeProps) {
  const sizeClasses = size === 'sm' ? 'px-2 py-1 text-xs' : 'px-4 py-2 text-lg';
  const known = verdict ? STYLES[verdict as Verdict] : undefined;
  const label = known?.label ?? (verdict ? verdict.replace(/_/g, ' ').toLowerCase() : 'Pending');
  const colorClasses = known?.className ?? 'bg-slate-800 text-slate-300 border border-slate-600';

  return (
    <span className={`inline-flex items-center justify-center font-bold rounded-full ${sizeClasses} ${colorClasses}`}>
      {label}
    </span>
  );
}
