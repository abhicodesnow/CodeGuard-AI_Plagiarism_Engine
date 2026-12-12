/**
 * Make an instructor account (there is no sign-up), or reset a password.
 *
 *   node dist/cli/create-user.js --email you@school.edu [--role admin] [--reset]
 *
 * The password comes on stdin (make create-user asks for it without echoing
 * it), so it never shows up in a command line or the shell history.
 */
import { AccountError, createUser, resetPassword, ROLES, type Role } from '../auth/accounts.js';
import { getRedisClient } from '../redis/client.js';

const USAGE =
  'Usage: create-user --email <address> [--role instructor|admin] [--reset]   (password on stdin)';

function option(name: string): string | undefined {
  const i = process.argv.indexOf(`--${name}`);
  return i >= 0 ? process.argv[i + 1] : undefined;
}

async function readPassword(): Promise<string> {
  const chunks: Buffer[] = [];
  for await (const chunk of process.stdin) chunks.push(Buffer.from(chunk));
  return Buffer.concat(chunks).toString('utf8').replace(/\r?\n$/, '');
}

async function main(): Promise<number> {
  const email = option('email');
  const role = (option('role') ?? 'instructor') as Role;
  const reset = process.argv.includes('--reset');
  if (!email || !ROLES.includes(role)) {
    console.error(USAGE);
    return 2;
  }
  if (process.stdin.isTTY) {
    console.error(`${USAGE}\nPipe the password in (make create-user asks for it).`);
    return 2;
  }
  const password = await readPassword();
  try {
    const user = reset ? await resetPassword(email, password) : await createUser(email, password, role);
    console.log(reset
      ? `✓ New password for ${user.email} (signed out everywhere)`
      : `✓ Created ${user.role} account ${user.email}`);
    return 0;
  } catch (err) {
    if (err instanceof AccountError) {
      console.error(`✗ ${err.message}`);
      return 1;
    }
    throw err;
  } finally {
    getRedisClient().disconnect();
  }
}

main().then(
  (code) => process.exit(code),
  (err) => {
    console.error(err);
    process.exit(1);
  },
);
