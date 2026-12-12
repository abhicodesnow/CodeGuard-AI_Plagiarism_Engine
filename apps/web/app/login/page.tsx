"use client";

import React, { useState } from "react";
import { useRouter } from "next/navigation";
import { safeNext, signIn } from "../../lib/auth";

export default function LoginPage() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const failure = await signIn(email, password);
      // ?next= is read here, not with useSearchParams, so the form is prerendered
      if (failure) setError(failure);
      else router.replace(safeNext(new URLSearchParams(window.location.search).get("next")));
    } catch {
      setError("Can't reach the API gateway. Is it running?");
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="min-h-screen bg-black text-zinc-100 flex items-center justify-center px-6">
      <form onSubmit={submit} className="w-full max-w-sm space-y-6">
        <div className="space-y-3">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 text-xs font-mono uppercase tracking-wider">
            CodeGuard-AI Forensics
          </div>
          <h1 className="text-3xl font-bold tracking-tight text-white">Sign in</h1>
          <p className="text-sm text-zinc-400">
            Accounts are made by your CodeGuard administrator.
          </p>
        </div>

        <label className="block space-y-1.5">
          <span className="text-sm text-zinc-300">Email</span>
          <input
            type="email"
            required
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-emerald-500/60"
          />
        </label>
        <label className="block space-y-1.5">
          <span className="text-sm text-zinc-300">Password</span>
          <input
            type="password"
            required
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            className="w-full rounded-lg border border-zinc-800 bg-zinc-950 px-3 py-2 text-zinc-100 outline-none focus:border-emerald-500/60"
          />
        </label>

        {error && (
          <p role="alert" className="text-sm text-red-400">
            {error}
          </p>
        )}

        <button
          type="submit"
          disabled={busy}
          className="w-full rounded-lg bg-emerald-500 px-4 py-2 font-medium text-black hover:bg-emerald-400 disabled:opacity-60"
        >
          {busy ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </main>
  );
}
