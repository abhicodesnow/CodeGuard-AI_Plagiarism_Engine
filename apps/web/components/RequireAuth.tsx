"use client";

import React, { useEffect, useState } from "react";
import { usePathname, useRouter } from "next/navigation";
import { fetchMe, signOut, type Me } from "../lib/auth";

/**
 * Every page but /login needs a signed-in user: anyone else is sent to
 * /login?next=<this page>. The gateway enforces it as well; this only spares
 * signed-out visitors a page of errors.
 */
export default function RequireAuth({ children }: { children: React.ReactNode }) {
  const pathname = usePathname();
  const router = useRouter();
  const open = pathname === "/login";
  // undefined: still asking the gateway
  const [me, setMe] = useState<Me | null | undefined>(undefined);

  useEffect(() => {
    if (open) return;
    let current = true;
    fetchMe()
      .catch(() => null)                       // gateway unreachable: the sign-in page says so
      .then((user) => {
        if (!current) return;
        setMe(user);
        if (!user) router.replace(`/login?next=${encodeURIComponent(pathname)}`);
      });
    return () => {
      current = false;
    };
  }, [open, pathname, router]);

  if (open) return <>{children}</>;
  if (!me) return null;

  return (
    <>
      {children}
      <div
        data-testid="signed-in-as"
        className="fixed bottom-8 right-3 z-50 flex items-center gap-2 rounded-full border border-zinc-800 bg-zinc-950/90 px-3 py-1 text-xs text-zinc-400"
      >
        <span>{me.email}</span>
        <span aria-hidden>·</span>
        <button
          type="button"
          className="text-zinc-200 hover:text-white underline-offset-2 hover:underline"
          onClick={async () => {
            await signOut().catch(() => undefined);
            router.replace("/login");
          }}
        >
          Sign out
        </button>
      </div>
    </>
  );
}
