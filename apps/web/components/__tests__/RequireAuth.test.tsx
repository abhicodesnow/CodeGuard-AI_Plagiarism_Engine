import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { beforeEach, expect, test, vi } from 'vitest';

const nav = vi.hoisted(() => {
  const replace = vi.fn();
  return { pathname: '/jobs/job-1', replace, router: { replace } };   // stable, like Next's
});
vi.mock('next/navigation', () => ({
  usePathname: () => nav.pathname,
  useRouter: () => nav.router,
}));

import RequireAuth from '../RequireAuth';

const gateway = (me: unknown) =>
  vi.fn().mockResolvedValue({ json: async () => ({ data: { me, logout: true } }) });

beforeEach(() => {
  nav.pathname = '/jobs/job-1';
  nav.replace.mockReset();
});

test('test_a_signed_in_user_sees_the_page_and_who_they_are', async () => {
  global.fetch = gateway({ email: 'alice@school.edu', role: 'instructor' });
  render(<RequireAuth><p>the page</p></RequireAuth>);

  expect(await screen.findByText('the page')).toBeInTheDocument();
  expect(screen.getByTestId('signed-in-as')).toHaveTextContent('alice@school.edu');
  expect((global.fetch as any).mock.calls[0][1].credentials).toBe('include');
  expect(nav.replace).not.toHaveBeenCalled();
});

test('test_anyone_else_is_sent_to_sign_in_and_back', async () => {
  global.fetch = gateway(null);
  render(<RequireAuth><p>the page</p></RequireAuth>);

  await waitFor(() => expect(nav.replace).toHaveBeenCalledWith('/login?next=%2Fjobs%2Fjob-1'));
  expect(screen.queryByText('the page')).toBeNull();
});

test('test_the_sign_in_page_is_open', () => {
  nav.pathname = '/login';
  global.fetch = vi.fn();
  render(<RequireAuth><p>sign in here</p></RequireAuth>);

  expect(screen.getByText('sign in here')).toBeInTheDocument();
  expect(global.fetch).not.toHaveBeenCalled();
});

test('test_sign_out_ends_the_session', async () => {
  global.fetch = gateway({ email: 'alice@school.edu', role: 'instructor' });
  render(<RequireAuth><p>the page</p></RequireAuth>);

  fireEvent.click(await screen.findByText('Sign out'));

  await waitFor(() => expect(nav.replace).toHaveBeenCalledWith('/login'));
  const queries = (global.fetch as any).mock.calls.map(([, r]: any) => JSON.parse(r.body).query);
  expect(queries).toEqual(['{ me { email role } }', 'mutation { logout }']);
});
