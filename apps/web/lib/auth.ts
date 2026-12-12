/**
 * Sign-in against the gateway. The session is an HttpOnly cookie the gateway
 * sets, so every request to it goes with credentials: 'include'.
 */
export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:4000/graphql";

export interface Me {
  email: string;
  role: string;
}

interface GraphQLResult<T> {
  data?: T | null;
  errors?: { message: string; extensions?: { code?: string } }[];
}

async function gql<T>(query: string, variables?: Record<string, unknown>): Promise<GraphQLResult<T>> {
  const res = await fetch(API_URL, {
    method: "POST",
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ query, variables }),
  });
  return res.json();
}

/** The signed-in user, or null. */
export async function fetchMe(): Promise<Me | null> {
  return (await gql<{ me: Me | null }>("{ me { email role } }")).data?.me ?? null;
}

/** Signs in; the error message to show, or null on success. */
export async function signIn(email: string, password: string): Promise<string | null> {
  const result = await gql<{ login: Me }>(
    "mutation ($email: String!, $password: String!) { login(email: $email, password: $password) { email } }",
    { email, password },
  );
  return result.errors?.length ? result.errors[0].message : null;
}

export async function signOut(): Promise<void> {
  await gql("mutation { logout }");
}

/** Where to go after signing in: a path of this site only (no open redirect). */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/") && !next.startsWith("//") && !next.startsWith("/\\") ? next : "/";
}
