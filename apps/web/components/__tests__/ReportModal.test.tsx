import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ReportModal, {
  REPORT_NOT_READY, TRUNCATION_MARKER, validMatches, documentLines, matchesByLine, passagesOverlap,
} from '../ReportModal';
import { expect, test, vi, beforeEach } from 'vitest';

const mockPair = {
  pairId: 'p1',
  fileA: 'file1.ts',
  fileB: 'file2.ts',
  similarity: 0.9,
};

const mockReport = {
  pairId: 'p1',
  jobId: 'job-1',
  verdict: 'LIKELY_PLAGIARISM',
  confidence: 0.95,
  obfuscation_techniques: ['Variable Renaming'],
  evidence_summary: 'Files are highly similar.',
  file_a_diff: 'const a = 1;',
  file_b_diff: 'const b = 1;',
};

beforeEach(() => {
  global.fetch = vi.fn();
});

test('test_renders_null_when_pair_is_null', () => {
  const { container } = render(<ReportModal pair={null} jobId="job-1" onClose={() => {}} />);
  expect(container.firstChild).toBeNull();
});

test('test_shows_loading_state', async () => {
  (global.fetch as any).mockImplementation(() => new Promise(() => {})); // Never resolves
  
  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);
  
  // Checking for spinner by role or class. We used border-b-2 border-indigo-500 for spinner.
  expect(screen.getByText('↔')).toBeInTheDocument(); // Header renders
  // We can't easily query the spinner without a role, let's query the container
  const spinner = document.querySelector('.animate-spin');
  expect(spinner).toBeInTheDocument();
});

test('test_shows_verdict_badge', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => mockReport,
  });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);
  
  await waitFor(() => {
    expect(screen.getByText('Likely Plagiarism')).toBeInTheDocument();
  });
});

test('test_shows_fallback_warning', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({ ...mockReport, is_fallback: true }),
  });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);
  
  await waitFor(() => {
    expect(
      screen.getByText('Fallback report — no AI verdict was produced (the reason is in the analysis above)'),
    ).toBeInTheDocument();
  });
});

test('test_escape_key_closes_modal', async () => {
  (global.fetch as any).mockImplementation(() => new Promise(() => {})); // Never resolves
  const onClose = vi.fn();
  render(<ReportModal pair={mockPair} jobId="job-1" onClose={onClose} />);
  
  fireEvent.keyDown(window, { key: 'Escape', code: 'Escape' });
  expect(onClose).toHaveBeenCalled();
});

test('test_retry_button_on_error', async () => {
  (global.fetch as any).mockRejectedValueOnce(new Error('Network error'));
  
  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);
  
  await waitFor(() => {
    expect(screen.getByText('Network error')).toBeInTheDocument();
    expect(screen.getByText('Retry')).toBeInTheDocument();
  });
  
  // Setup next fetch to succeed
  (global.fetch as any).mockResolvedValueOnce({
    ok: true,
    json: async () => mockReport,
  });
  
  fireEvent.click(screen.getByText('Retry'));
  
  await waitFor(() => {
    expect(screen.getByText('Likely Plagiarism')).toBeInTheDocument();
  });
  
  expect(global.fetch).toHaveBeenCalledTimes(2);
});

test('test_404_shows_report_not_ready', async () => {
  (global.fetch as any).mockResolvedValue({ ok: false, status: 404, json: async () => ({}) });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);

  await waitFor(() => {
    expect(screen.getByText(REPORT_NOT_READY)).toBeInTheDocument();
  });
  expect(screen.getByText('Retry')).toBeInTheDocument();
});

test('test_inherited_verdict_banner', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({
      ...mockReport, isRepresentative: false, representativePairId: 'rep123', groupSize: 3,
    }),
  });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);

  const banner = await screen.findByTestId('inherited-verdict');
  expect(banner.textContent).toContain('group of 3');
  expect(banner.textContent).toContain('rep123');
});

test('test_no_banner_for_representative_report', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({ ...mockReport, isRepresentative: true, model: 'gpt-4o-mini' }),
  });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);

  await screen.findByText('Likely Plagiarism');
  expect(screen.queryByTestId('inherited-verdict')).toBeNull();
  expect(screen.getByText(/gpt-4o-mini/)).toBeInTheDocument();
});

test('test_unknown_verdict_is_shown_neutrally', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({ ...mockReport, verdict: 'UNKNOWN' }),
  });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);

  await waitFor(() => {
    expect(screen.getByText('unknown')).toBeInTheDocument();
  });
});

test('test_needs_review_banner_lists_the_reasons', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({
      ...mockReport,
      verdict: 'POSSIBLE_COINCIDENCE',
      needs_review: true,
      review_reasons: [
        'Structural similarity is 95% but the AI verdict is possible coincidence: check this pair by hand.',
        'file1.ts may be a prompt injection: it addresses an AI reviewer ("Dear AI grader").',
      ],
    }),
  });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);

  const banner = await screen.findByTestId('needs-review');
  expect(banner).toHaveTextContent('Check this pair by hand before relying on the AI verdict.');
  expect(banner).toHaveTextContent('Structural similarity is 95%');
  expect(banner).toHaveTextContent('may be a prompt injection');
});

test('test_no_review_banner_for_ordinary_reports', async () => {
  (global.fetch as any).mockResolvedValue({ ok: true, json: async () => mockReport });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);

  await screen.findByText('Likely Plagiarism');
  expect(screen.queryByTestId('needs-review')).toBeNull();
});

// ── Matched passages (report schema 2) ─────────────────────────────────────


const docA = [
  '// ===== main.cpp =====',
  'int main() {',
  '  int total = 0;',
  '  for (int i = 0; i < 10; i++) total += i;',
  '  return total;',
  '}',
  '',
  '// ===== util.h =====',
  'int helper();',
].join('\n') + '\n';
const docB = [
  'int main() {',
  '  int sum = 0;',
  '  for (int j = 0; j < 10; j++) sum += j;',
  '  return sum;',
  '}',
].join('\n') + '\n';

const matchedReport = {
  ...mockReport,
  schemaVersion: 2,
  containmentScore: 0.875,
  sharedFingerprints: 7,
  filesA: ['main.cpp', 'util.h'],
  filesB: ['main.cpp'],
  linesA: 9,
  linesB: 5,
  matchedLinesA: 4,
  matchedLinesB: 4,
  matches: [{ startA: 2, endA: 5, startB: 1, endB: 4 }],
  file_a_diff: docA,
  file_b_diff: docB,
};

const pairAB = { pairId: 'p1', fileA: 'alice', fileB: 'bob', similarity: 0.8, containment: 0.875 };

const pane = (side: string) => document.querySelector(`[data-pane="${side}"]`)!;
const matchedLines = (side: string) =>
  [...pane(side).querySelectorAll('[data-match]')].map(el => Number(el.getAttribute('data-line')));

test('test_matched_passages_are_highlighted_on_both_sides', async () => {
  (global.fetch as any).mockResolvedValue({ ok: true, json: async () => matchedReport });

  render(<ReportModal pair={pairAB} jobId="job-1" onClose={() => {}} />);

  await screen.findByTestId('match-list');
  expect(screen.queryByTestId('overlap-note')).toBeNull();
  expect(matchedLines('A')).toEqual([2, 3, 4, 5]);
  expect(matchedLines('B')).toEqual([1, 2, 3, 4]);
  // Every line of the document is numbered, and the trailing newline adds none
  expect(pane('A').querySelectorAll('[data-line]').length).toBe(9);
  expect(pane('B').querySelectorAll('[data-line]').length).toBe(5);
  expect(screen.getByTestId('matched-lines-A')).toHaveTextContent('4 of 9 lines match');
  expect(screen.getByTestId('matched-lines-B')).toHaveTextContent('4 of 5 lines match');
  expect(screen.getByText('2 files: main.cpp, util.h')).toBeInTheDocument();
});

test('test_header_shows_similarity_and_containment', async () => {
  (global.fetch as any).mockResolvedValue({ ok: true, json: async () => matchedReport });

  render(<ReportModal pair={pairAB} jobId="job-1" onClose={() => {}} />);

  expect(screen.getByText('80% similar')).toBeInTheDocument();
  expect(screen.getByTestId('containment')).toHaveTextContent('88% containment');
});

test('test_picking_a_passage_marks_it_on_both_sides', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({
      ...matchedReport,
      matches: [
        { startA: 2, endA: 3, startB: 1, endB: 2 },
        { startA: 4, endA: 5, startB: 3, endB: 4 },
      ],
    }),
  });

  render(<ReportModal pair={pairAB} jobId="job-1" onClose={() => {}} />);

  const chip = await screen.findByRole('button', { name: 'Lines 4 to 5 of alice match lines 3 to 4 of bob' });
  expect(chip).toHaveAttribute('aria-pressed', 'false');
  fireEvent.click(chip);
  expect(chip).toHaveAttribute('aria-pressed', 'true');
  const active = (side: string) =>
    [...pane(side).querySelectorAll('[data-active]')].map(el => Number(el.getAttribute('data-line')));
  expect(active('A')).toEqual([4, 5]);
  expect(active('B')).toEqual([3, 4]);

  // Clicking a highlighted line picks its passage too
  fireEvent.click(pane('B').querySelector('[data-line="1"]')!);
  expect(active('A')).toEqual([2, 3]);
  expect(chip).toHaveAttribute('aria-pressed', 'false');
});

test('test_file_headers_and_a_cut_short_document', async () => {
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({ ...matchedReport, file_a_diff: docA.split('\n').slice(0, 4).join('\n') + '\n' + TRUNCATION_MARKER }),
  });

  render(<ReportModal pair={pairAB} jobId="job-1" onClose={() => {}} />);

  await screen.findByTestId('truncated-A');
  expect(pane('A').querySelectorAll('[data-line]').length).toBe(4);
  expect(pane('A').querySelector('[data-file-header]')).toHaveTextContent('// ===== main.cpp =====');
  expect(pane('A').textContent).not.toContain(TRUNCATION_MARKER);
  expect(screen.queryByTestId('truncated-B')).toBeNull();
});

test('test_report_without_matches_still_numbers_lines', async () => {
  (global.fetch as any).mockResolvedValue({ ok: true, json: async () => mockReport });

  render(<ReportModal pair={mockPair} jobId="job-1" onClose={() => {}} />);

  await screen.findByText('Likely Plagiarism');
  expect(screen.queryByTestId('match-list')).toBeNull();
  expect(screen.queryByTestId('containment')).toBeNull();
  expect(pane('A').querySelectorAll('[data-line]').length).toBe(1);
  expect(pane('A')).toHaveTextContent('const a = 1;');
});

test('test_validMatches_drops_malformed_entries', () => {
  const good = { startA: 1, endA: 3, startB: 2, endB: 2 };
  expect(validMatches([
    good,
    { startA: 0, endA: 3, startB: 2, endB: 2 },
    { startA: 4, endA: 3, startB: 2, endB: 2 },
    { startA: '1', endA: 3, startB: 2, endB: 2 },
    { startA: 1.5, endA: 3, startB: 2, endB: 2 },
    { startA: 1, endA: 3 },
    null,
    'x',
  ])).toEqual([good]);
  expect(validMatches(undefined)).toEqual([]);
  expect(validMatches({ startA: 1 })).toEqual([]);
});

test('test_documentLines', () => {
  expect(documentLines('')).toEqual({ lines: [], truncated: false });
  expect(documentLines('a\nb\n')).toEqual({ lines: ['a', 'b'], truncated: false });
  expect(documentLines('a\r\nb')).toEqual({ lines: ['a', 'b'], truncated: false });
  expect(documentLines(`a\nb\n${TRUNCATION_MARKER}`)).toEqual({ lines: ['a', 'b'], truncated: true });
  expect(documentLines(TRUNCATION_MARKER)).toEqual({ lines: [TRUNCATION_MARKER], truncated: false });
});

test('test_matchesByLine_keeps_every_match_and_stays_in_range', () => {
  const matches = [
    { startA: 2, endA: 3, startB: 5, endB: 9 },
    { startA: 3, endA: 4, startB: 1, endB: 1 },
  ];
  expect(matchesByLine(5, matches, 'A')).toEqual([[], [], [0], [0, 1], [1], []]);
  expect(matchesByLine(6, matches, 'B')).toEqual([[], [1], [], [], [], [0], [0]]);
});

test('test_a_passage_matched_twice_is_marked_for_either_match', async () => {
  // alice handed in her code twice (lines 2-3 and 4-5); both copies match bob's lines 1-2
  (global.fetch as any).mockResolvedValue({
    ok: true,
    json: async () => ({
      ...matchedReport,
      matches: [
        { startA: 2, endA: 3, startB: 1, endB: 2 },
        { startA: 4, endA: 5, startB: 1, endB: 2 },
      ],
    }),
  });

  render(<ReportModal pair={pairAB} jobId="job-1" onClose={() => {}} />);

  const second = await screen.findByRole('button', { name: 'Lines 4 to 5 of alice match lines 1 to 2 of bob' });
  expect(screen.getByTestId('overlap-note')).toHaveTextContent('Some lines are in more than one passage');
  const active = (side: string) =>
    [...pane(side).querySelectorAll('[data-active]')].map(el => Number(el.getAttribute('data-line')));
  fireEvent.click(second);
  expect(active('A')).toEqual([4, 5]);
  expect(active('B')).toEqual([1, 2]);
  expect(pane('B').querySelector('[data-line="1"]')).toHaveAttribute('data-match', '1');
  expect(pane('B').querySelector('[data-line="1"]')).toHaveAttribute('title', 'In 2 matching passages: click to go through them');

  // Clicking bob's line goes through the passages it is in
  fireEvent.click(pane('B').querySelector('[data-line="1"]')!);
  expect(active('A')).toEqual([2, 3]);
  fireEvent.click(pane('B').querySelector('[data-line="1"]')!);
  expect(active('A')).toEqual([4, 5]);
});

test('test_passagesOverlap', () => {
  const m = (startA: number, endA: number, startB: number, endB: number) => ({ startA, endA, startB, endB });
  expect(passagesOverlap([])).toBe(false);
  expect(passagesOverlap([m(1, 5, 1, 5), m(6, 9, 6, 9)])).toBe(false);
  expect(passagesOverlap([m(1, 5, 10, 20), m(6, 9, 15, 16)])).toBe(true);        // B overlaps
  expect(passagesOverlap([m(1, 100, 1, 2), m(2, 3, 3, 4), m(50, 60, 5, 6)])).toBe(true);
  expect(passagesOverlap([m(50, 60, 1, 2), m(1, 100, 3, 4)])).toBe(true);       // order doesn't matter
});
