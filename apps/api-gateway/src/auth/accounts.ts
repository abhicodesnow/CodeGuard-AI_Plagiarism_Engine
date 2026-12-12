/**
 * Instructor accounts and sign-in sessions, kept in Redis (saved to disk).
 *
 *   user:{email}             JSON account (see StoredUser). No TTL, so Redis'
 *                            volatile-lru eviction never drops an account.
 *   session:{sha256(token)}  JSON {email, stamp}, 7-day TTL. Only the token's
 *                            hash is stored: a copy of Redis signs nobody in.
 *   login_failures:{email}   Failed sign-ins of the last 15 minutes.
 *
 * A session is valid while its stamp matches the account's: resetting the
 * password (or deleting the account) ends every session at once.
 * Accounts are made by an administrator (cli/create-user.ts): no sign-up.
 */
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import type { IncomingHttpHeaders } from 'node:http';
import { getRedisClient, REDIS_KEYS } from '../redis/client.js';
import {
  DUMMY_HASH,
  hashPassword,
  MAX_PASSWORD_LENGTH,
  MIN_PASSWORD_LENGTH,
  verifyPassword,
} from './passwords.js';

export type Role = 'instructor' | 'admin';
export const ROLES: readonly Role[] = ['instructor', 'admin'];

/** Who is signed in: what resolvers see. */
export interface SessionUser {
  id: string;
  email: string;
  role: Role;
}

interface StoredUser extends SessionUser {
  passwordHash: string;
  sessionStamp: string;
  createdAt: string;
}

export const SESSION_COOKIE = 'codeguard_session';
export const SESSION_TTL = 7 * 86_400;
// shortcut: counted per account, so failing on purpose locks a colleague out for
// 15 minutes; count per IP as well if the gateway is ever exposed publicly.
export const MAX_LOGIN_FAILURES = 10;
export const LOGIN_LOCK_SECONDS = 15 * 60;

const EMAIL = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

/** A refusal to show the administrator or the person signing in. */
export class AccountError extends Error {}

export class TooManyAttempts extends Error {
  constructor() {
    super(`Too many failed sign-ins: try again in ${LOGIN_LOCK_SECONDS / 60} minutes`);
  }
}

export const normalizeEmail = (email: string) => email.trim().toLowerCase();
const tokenHash = (token: string) => createHash('sha256').update(token).digest('hex');
const publicUser = ({ id, email, role }: StoredUser): SessionUser => ({ id, email, role });

function checkPassword(password: string): void {
  if (password.length < MIN_PASSWORD_LENGTH || password.length > MAX_PASSWORD_LENGTH) {
    throw new AccountError(
      `The password must be ${MIN_PASSWORD_LENGTH} to ${MAX_PASSWORD_LENGTH} characters long`,
    );
  }
}

async function findUser(email: string): Promise<StoredUser | null> {
  const raw = await getRedisClient().get(REDIS_KEYS.user(normalizeEmail(email)));
  return raw ? (JSON.parse(raw) as StoredUser) : null;
}

export async function createUser(
  email: string,
  password: string,
  role: Role = 'instructor',
): Promise<SessionUser> {
  const normalized = normalizeEmail(email);
  if (!EMAIL.test(normalized) || normalized.length > 254) {
    throw new AccountError(`Not an email address: ${email}`);
  }
  if (!ROLES.includes(role)) throw new AccountError(`Unknown role: ${role}`);
  checkPassword(password);
  const user: StoredUser = {
    id: randomUUID(),
    email: normalized,
    role,
    passwordHash: await hashPassword(password),
    sessionStamp: randomUUID(),
    createdAt: new Date().toISOString(),
  };
  const created = await getRedisClient().set(REDIS_KEYS.user(normalized), JSON.stringify(user), 'NX');
  if (created !== 'OK') throw new AccountError(`An account for ${normalized} already exists`);
  return publicUser(user);
}

/** New password; signs the account out everywhere. */
export async function resetPassword(email: string, password: string): Promise<SessionUser> {
  const user = await findUser(email);
  if (!user) throw new AccountError(`No account for ${normalizeEmail(email)}`);
  checkPassword(password);
  const updated: StoredUser = {
    ...user,
    passwordHash: await hashPassword(password),
    sessionStamp: randomUUID(),
  };
  await getRedisClient().set(REDIS_KEYS.user(user.email), JSON.stringify(updated), 'XX');
  return publicUser(updated);
}

/**
 * Check the credentials and open a session.
 * @returns the user and the session token, or null for a wrong email or password
 * @throws TooManyAttempts after MAX_LOGIN_FAILURES failures in LOGIN_LOCK_SECONDS
 */
export async function signIn(
  email: string,
  password: string,
): Promise<{ user: SessionUser; token: string } | null> {
  const redis = getRedisClient();
  const normalized = normalizeEmail(email);
  const failuresKey = REDIS_KEYS.loginFailures(normalized);
  if (Number((await redis.get(failuresKey)) ?? 0) >= MAX_LOGIN_FAILURES) throw new TooManyAttempts();

  const user = password.length <= MAX_PASSWORD_LENGTH ? await findUser(normalized) : null;
  // Always run scrypt, so a wrong email takes as long as a wrong password
  const matches = await verifyPassword(password.slice(0, MAX_PASSWORD_LENGTH), user?.passwordHash ?? DUMMY_HASH);
  if (!user || !matches) {
    await redis.multi().incr(failuresKey).expire(failuresKey, LOGIN_LOCK_SECONDS).exec();
    return null;
  }
  await redis.del(failuresKey);

  const token = randomBytes(32).toString('base64url');
  await redis.set(
    REDIS_KEYS.session(tokenHash(token)),
    JSON.stringify({ email: user.email, stamp: user.sessionStamp }),
    'EX', SESSION_TTL,
  );
  return { user: publicUser(user), token };
}

/** The signed-in user of a session token, or null (unknown, expired or revoked). */
export async function userFromToken(token: string | null): Promise<SessionUser | null> {
  if (!token) return null;
  const raw = await getRedisClient().get(REDIS_KEYS.session(tokenHash(token)));
  if (!raw) return null;
  const session = JSON.parse(raw) as { email: string; stamp: string };
  const user = await findUser(session.email);
  return user && user.sessionStamp === session.stamp ? publicUser(user) : null;
}

export async function signOut(token: string | null): Promise<void> {
  if (token) await getRedisClient().del(REDIS_KEYS.session(tokenHash(token)));
}

/** Admins see every job; an instructor only the jobs they uploaded. */
export function canSeeJob(user: SessionUser, owner: string | undefined): boolean {
  return user.role === 'admin' || (owner !== undefined && owner === user.id);
}

// ── Cookie ──────────────────────────────────────────────────────────────────

/** The session token in a request's Cookie header, if any. */
export function sessionToken(req?: { headers?: IncomingHttpHeaders }): string | null {
  for (const part of (req?.headers?.cookie ?? '').split(';')) {
    const eq = part.indexOf('=');
    if (eq > 0 && part.slice(0, eq).trim() === SESSION_COOKIE) {
      try {
        return decodeURIComponent(part.slice(eq + 1).trim()) || null;
      } catch {
        return null;   // malformed: as if signed out, never an error on every request
      }
    }
  }
  return null;
}

// shortcut: a host-only cookie, so the web app and the gateway must share a host
// (any ports). Add a Domain attribute to serve them from sibling subdomains.
export function sessionCookie(token: string, secure: boolean, maxAge = SESSION_TTL): string {
  return [
    `${SESSION_COOKIE}=${encodeURIComponent(token)}`,
    'Path=/', 'HttpOnly', 'SameSite=Lax', `Max-Age=${maxAge}`,
    ...(secure ? ['Secure'] : []),
  ].join('; ');
}

/** Whether the browser reached us over HTTPS (directly or behind a proxy). */
export function isHttps(req?: { headers?: IncomingHttpHeaders; protocol?: string }): boolean {
  return req?.protocol === 'https' || req?.headers?.['x-forwarded-proto'] === 'https';
}
