import { expect, test } from 'vitest';
import { jobStats } from '../jobStats';

const base = { jobId: 'j', status: 'COMPLETE', progress: 100, message: '' };

test('test_submissions_files_and_filtered_code', () => {
  expect(jobStats({
    ...base,
    totalSubmissions: 6,
    totalFiles: 9,
    skippedFiles: 2,
    baseCodeFingerprints: 79,
    commonFingerprints: 1,
    suspiciousPairCount: 1,
  }, '3.2s', 1)).toEqual([
    '6 submissions (9 files)',
    '2 skipped',
    'starter code: 79 fingerprints ignored',
    'common code: 1 fingerprint ignored',
    '1/1 pairs analysed by AI',
    'took 3.2s',
  ]);
});

test('test_pairs_without_an_ai_verdict_are_not_counted_as_analysed', () => {
  // 3 flagged pairs: 1 reviewed by the AI, 2 reported without an AI verdict
  expect(jobStats({ ...base, suspiciousPairCount: 3 }, null, 1)).toEqual(['1/3 pairs analysed by AI']);
});

test('test_nothing_known_yet', () => {
  expect(jobStats({ ...base, status: 'PENDING' }, null)).toEqual([]);
  expect(jobStats(null, null)).toEqual([]);
});

test('test_no_starter_code_and_no_common_code', () => {
  expect(jobStats({
    ...base, totalSubmissions: 1, totalFiles: 1, skippedFiles: 0, commonFingerprints: 0, suspiciousPairCount: 0,
  }, null)).toEqual(['1 submission (1 file)']);
});

test('test_job_from_before_submissions_were_counted', () => {
  expect(jobStats({ ...base, totalFiles: 4 }, null)).toEqual(['4 files parsed']);
});
