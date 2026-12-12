/**
 * Accounts, sessions and the login/logout mutations against an in-memory Redis.
 */
import { beforeEach, describe, expect, test, vi } from 'vitest';
import { graphql } from 'graphql';
import { makeExecutableSchema } from '@graphql-tools/schema';

const kv = vi.hoisted(() => new Map<string, { value: string; ttl?: number }>());

vi.mock('../src/redis/client.js', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../src/redis/client.js')>();
  const client = {
    get: async (key: string) => kv.get(key)?.value ?? null,
    set: async (key: string, value: string, ...flags: Array<string | number>) => {
      if (flags.includes('NX') && kv.has(key)) return null;
      if (flags.includes('XX') && !kv.has(key)) return null;
      const ex = flags.indexOf('EX');
      kv.set(key, { value, ttl: ex >= 0 ? Number(flags[ex + 1]) : undefined });
      return 'OK';
    },
    del: async (key: string) => Number(kv.delete(key)),
    multi: () => {
      const ops: Array<() => void> = [];
      const tx = {
        incr: (key: string) => {
          ops.push(() => kv.set(key, { ...kv.get(key), value: String(Number(kv.get(key)?.value ?? 0) + 1) }));
          return tx;
        },
        expire: (key: string, ttl: number) => {
          ops.push(() => kv.set(key, { value: kv.get(key)?.value ?? '', ttl }));
          return tx;
        },
        exec: async () => ops.map((op) => op()),
      };
      return tx;
    },
  };
  return { ...actual, getRedisClient: () => client };
});

const accounts = await import('../src/auth/accounts.js');
const { hashPassword, verifyPassword } = await import('../src/auth/passwords.js');
const { typeDefs } = await import('../src/graphql/schema.js');
const { resolvers } = await import('../src/graphql/resolvers/root.js');
const schema = makeExecutableSchema({ typeDefs, resolvers });

const PASSWORD = 'correct horse battery';

beforeEach(() => kv.clear());

describe('passwords', () => {
  test('a hash verifies its password only, and is salted', async () => {
    const hash = await hashPassword(PASSWORD);
    expect(hash).toMatch(/^scrypt\$16384\$8\$1\$/);
    expect(await verifyPassword(PASSWORD, hash)).toBe(true);
    expect(await verifyPassword('correct horse battery!', hash)).toBe(false);
    expect(await hashPassword(PASSWORD)).not.toBe(hash);
    expect(await verifyPassword(PASSWORD, 'not-a-hash')).toBe(false);
  });
});

describe('accounts', () => {
  test('emails are case-insensitive and each has one account', async () => {
    const user = await accounts.createUser('  Alice@School.EDU ', PASSWORD);
    expect(user).toMatchObject({ email: 'alice@school.edu', role: 'instructor' });
    expect(kv.get('user:alice@school.edu')?.ttl).toBeUndefined();     // never evicted
    expect(kv.get('user:alice@school.edu')?.value).not.toContain(PASSWORD);
    await expect(accounts.createUser('alice@school.edu', PASSWORD)).rejects.toThrow('already exists');
  });

  test('bad emails, short passwords and unknown roles are refused', async () => {
    await expect(accounts.createUser('alice', PASSWORD)).rejects.toThrow('Not an email');
    await expect(accounts.createUser('a@b.co', 'short')).rejects.toThrow('10 to 200 characters');
    await expect(accounts.createUser('a@b.co', PASSWORD, 'root' as never)).rejects.toThrow('Unknown role');
  });

  test('signing in opens a session; a wrong password or email does not', async () => {
    const created = await accounts.createUser('alice@school.edu', PASSWORD);

    expect(await accounts.signIn('alice@school.edu', 'wrong password!')).toBeNull();
    expect(await accounts.signIn('nobody@school.edu', PASSWORD)).toBeNull();
    const session = await accounts.signIn('ALICE@school.edu', PASSWORD);

    expect(session?.user).toEqual(created);
    expect(await accounts.userFromToken(session!.token)).toEqual(created);
    expect(await accounts.userFromToken('forged-token')).toBeNull();
    // Only the token's hash is a key, with the session's lifetime
    const [key, entry] = [...kv].find(([k]) => k.startsWith('session:'))!;
    expect(key).not.toContain(session!.token);
    expect(entry.ttl).toBe(accounts.SESSION_TTL);
  });

  test('too many failures lock the account for a while, even with the right password', async () => {
    await accounts.createUser('alice@school.edu', PASSWORD);
    for (let i = 0; i < accounts.MAX_LOGIN_FAILURES; i++) {
      expect(await accounts.signIn('alice@school.edu', `guess number ${i}`)).toBeNull();
    }
    expect(kv.get('login_failures:alice@school.edu')?.ttl).toBe(accounts.LOGIN_LOCK_SECONDS);
    await expect(accounts.signIn('alice@school.edu', PASSWORD)).rejects.toThrow('Too many failed sign-ins');
  });

  test('a password reset or signing out ends sessions', async () => {
    await accounts.createUser('alice@school.edu', PASSWORD);
    const first = await accounts.signIn('alice@school.edu', PASSWORD);
    const second = await accounts.signIn('alice@school.edu', PASSWORD);

    await accounts.signOut(first!.token);
    expect(await accounts.userFromToken(first!.token)).toBeNull();
    expect(await accounts.userFromToken(second!.token)).not.toBeNull();

    await accounts.resetPassword('alice@school.edu', 'a brand new passphrase');
    expect(await accounts.userFromToken(second!.token)).toBeNull();   // signed out everywhere
    expect(await accounts.signIn('alice@school.edu', PASSWORD)).toBeNull();
    expect(await accounts.signIn('alice@school.edu', 'a brand new passphrase')).not.toBeNull();
  });

  test('the cookie is HttpOnly and SameSite=Lax, Secure over HTTPS', () => {
    expect(accounts.sessionCookie('tok', false)).toBe(
      'codeguard_session=tok; Path=/; HttpOnly; SameSite=Lax; Max-Age=604800');
    expect(accounts.sessionCookie('tok', true)).toMatch(/; Secure$/);
    expect(accounts.sessionToken({ headers: { cookie: 'a=1; codeguard_session=tok%2B; b=2' } })).toBe('tok+');
    expect(accounts.sessionToken({ headers: {} })).toBeNull();
    expect(accounts.sessionToken({ headers: { cookie: 'codeguard_session=%E0%A4' } })).toBeNull();
    expect(accounts.isHttps({ headers: { 'x-forwarded-proto': 'https' } })).toBe(true);
  });
});

describe('login and logout', () => {
  async function run(source: string, context: Record<string, unknown>) {
    const cookies: string[] = [];
    const res = { append: (name: string, value: string) => { if (name === 'Set-Cookie') cookies.push(value); } };
    const result = await graphql({
      schema, source, contextValue: { user: null, sessionToken: null, req: { headers: {} }, res, ...context },
    });
    return { result, cookies };
  }

  test('login sets the session cookie; logout ends the session and clears it', async () => {
    await accounts.createUser('alice@school.edu', PASSWORD, 'admin');
    const login = await run(
      `mutation { login(email: "alice@school.edu", password: "${PASSWORD}") { email role } }`, {});

    expect(login.result.errors).toBeUndefined();
    expect(login.result.data?.login).toEqual({ email: 'alice@school.edu', role: 'admin' });
    const token = decodeURIComponent(/codeguard_session=([^;]+)/.exec(login.cookies[0])![1]);
    expect(await accounts.userFromToken(token)).not.toBeNull();

    const logout = await run('mutation { logout }', { sessionToken: token });
    expect(logout.result.data?.logout).toBe(true);
    expect(logout.cookies[0]).toMatch(/^codeguard_session=; .*Max-Age=0/);
    expect(await accounts.userFromToken(token)).toBeNull();
  });

  test('a wrong password is UNAUTHENTICATED and sets no cookie', async () => {
    await accounts.createUser('alice@school.edu', PASSWORD);
    const { result, cookies } = await run(
      'mutation { login(email: "alice@school.edu", password: "not the password") { email } }', {});
    expect(result.errors?.[0].extensions?.code).toBe('UNAUTHENTICATED');
    expect(cookies).toEqual([]);
  });
});
