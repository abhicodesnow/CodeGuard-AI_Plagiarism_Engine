import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import ReportModal, { REPORT_NOT_READY } from '../ReportModal';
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
