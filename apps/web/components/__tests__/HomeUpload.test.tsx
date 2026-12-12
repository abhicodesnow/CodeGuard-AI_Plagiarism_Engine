import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { expect, test, vi, beforeEach } from 'vitest';

const push = vi.fn();
vi.mock('next/navigation', () => ({ useRouter: () => ({ push }) }));

import Home from '../../app/page';

beforeEach(() => {
  push.mockReset();
  global.fetch = vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({ data: { uploadSubmissions: { jobId: 'job-42' } } }),
  });
});

const zip = () => new File([new Uint8Array([0x50, 0x4b, 0x03, 0x04])], 'hw3.zip', { type: 'application/zip' });
const sentForm = () => (global.fetch as any).mock.calls[0][1].body as FormData;

test('test_upload_sends_the_zip_without_a_threshold', async () => {
  render(<Home />);

  fireEvent.change(screen.getByTestId('submissions-input'), { target: { files: [zip()] } });

  await waitFor(() => expect(push).toHaveBeenCalledWith('/jobs/job-42'));
  const form = sentForm();
  const operations = JSON.parse(form.get('operations') as string);
  expect(operations.variables.input).toEqual({ label: 'hw3.zip' });
  expect((form.get('file') as File).name).toBe('hw3.zip');
  expect(form.get('baseCode')).toBeNull();
});

test('test_starter_code_goes_in_the_baseCode_field', async () => {
  render(<Home />);
  const starter = new File(['int main() { return 0; }\n'], 'starter.cpp', { type: 'text/plain' });

  fireEvent.change(screen.getByTestId('starter-input'), { target: { files: [starter] } });
  expect(screen.getByTestId('starter-name')).toHaveTextContent('starter.cpp');
  fireEvent.change(screen.getByTestId('submissions-input'), { target: { files: [zip()] } });

  await waitFor(() => expect(push).toHaveBeenCalledWith('/jobs/job-42'));
  const form = sentForm();
  expect((form.get('baseCode') as File).name).toBe('starter.cpp');
  expect((form.get('file') as File).name).toBe('hw3.zip');
});

test('test_starter_code_can_be_removed', async () => {
  render(<Home />);
  const starter = new File(['x'], 'starter.zip', { type: 'application/zip' });

  fireEvent.change(screen.getByTestId('starter-input'), { target: { files: [starter] } });
  fireEvent.click(screen.getByText('remove'));
  expect(screen.queryByTestId('starter-name')).toBeNull();
  fireEvent.change(screen.getByTestId('submissions-input'), { target: { files: [zip()] } });

  await waitFor(() => expect(push).toHaveBeenCalled());
  expect(sentForm().get('baseCode')).toBeNull();
});

test('test_upload_sends_the_session_and_a_401_leads_to_sign_in', async () => {
  global.fetch = vi.fn().mockResolvedValue({ ok: false, status: 401, json: async () => ({}) });
  render(<Home />);

  fireEvent.change(screen.getByTestId('submissions-input'), { target: { files: [zip()] } });

  await waitFor(() => expect(push).toHaveBeenCalledWith('/login?next=/'));
  expect((global.fetch as any).mock.calls[0][1].credentials).toBe('include');
});
