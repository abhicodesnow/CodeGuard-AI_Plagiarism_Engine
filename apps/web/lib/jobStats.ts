/** Job fields the job page reads (see the Job type of the gateway's GraphQL schema). */
export interface JobStatusData {
  jobId: string;
  status: string;
  progress: number;
  message: string;
  label?: string | null;
  createdAt?: string | null;
  updatedAt?: string | null;
  totalSubmissions?: number | null;
  totalFiles?: number | null;
  skippedFiles?: number | null;
  baseCodeFingerprints?: number | null;
  commonFingerprints?: number | null;
  suspiciousPairCount?: number | null;
}

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/**
 * The header's one-line summary of what the scan looked at and left out.
 * ``aiVerdicts``: flagged pairs that have a verdict of the AI's own.
 */
export function jobStats(
  job: JobStatusData | null | undefined,
  took: string | null,
  aiVerdicts = 0,
): string[] {
  const stats: string[] = [];
  if (job?.totalSubmissions != null) {
    const files = job.totalFiles != null ? ` (${plural(job.totalFiles, "file")})` : "";
    stats.push(`${plural(job.totalSubmissions, "submission")}${files}`);
  } else if (job?.totalFiles != null) {
    stats.push(`${plural(job.totalFiles, "file")} parsed`);
  }
  if (job?.skippedFiles) stats.push(`${job.skippedFiles} skipped`);
  if (job?.baseCodeFingerprints != null) {
    stats.push(`starter code: ${plural(job.baseCodeFingerprints, "fingerprint")} ignored`);
  }
  if (job?.commonFingerprints) {
    stats.push(`common code: ${plural(job.commonFingerprints, "fingerprint")} ignored`);
  }
  if (job?.suspiciousPairCount) {
    stats.push(`${aiVerdicts}/${job.suspiciousPairCount} pairs analysed by AI`);
  }
  if (took) stats.push(`took ${took}`);
  return stats;
}
