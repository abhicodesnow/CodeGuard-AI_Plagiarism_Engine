import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';

const nav = vi.hoisted(() => ({ replace: vi.fn() }));
vi.mock('next/navigation', () => ({ useRouter: () => ({ replace: nav.replace }) }));

import LoginPage from '../../app/login/page';
import { safeNext } from '../../lib/auth';

beforeEach(() => {
  window.history.replaceState({}, '', '/login?next=%2Fjobs%2Fjob-1');
  nav.replace.mockReset();
});

function signIn(email: string, password: string) {
  fireEvent.change(screen.getByLabelText('Email'), { target: { value: email } });
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: password } });
  fireEvent.click(screen.getByRole('button', { name: 'Sign in' }));
}

test('test_signing_in_returns_to_the_page_asked_for', async () => {
  global.fetch = vi.fn().mockResolvedValue({ json: async () => ({ data: { login: { email: 'a@b.co' } } }) });
  render(<LoginPage />);

  signIn('alice@school.edu', 'correct horse battery');

  await waitFor(() => expect(nav.replace).toHaveBeenCalledWith('/jobs/job-1'));
  const [, request] = (global.fetch as any).mock.calls[0];
  expect(request.credentials).toBe('include');
  expect(JSON.parse(request.body).variables).toEqual({
    email: 'alice@school.edu', password: 'correct horse battery',
  });
});

test('test_a_refusal_is_shown_and_nothing_else_happens', async () => {
  global.fetch = vi.fn().mockResolvedValue({
    json: async () => ({ errors: [{ message: 'Wrong email or password', extensions: { code: 'UNAUTHENTICATED' } }] }),
  });
  render(<LoginPage />);

  signIn('alice@school.edu', 'not the password');

  expect(await screen.findByRole('alert')).toHaveTextContent('Wrong email or password');
  expect(nav.replace).not.toHaveBeenCalled();
});

test('test_next_only_leads_back_into_this_site', () => {
  expect(safeNext('/jobs/job-1')).toBe('/jobs/job-1');
  expect(safeNext(null)).toBe('/');
  expect(safeNext('https://evil.example')).toBe('/');
  expect(safeNext('//evil.example')).toBe('/');
  expect(safeNext('/\\evil.example')).toBe('/');
});
