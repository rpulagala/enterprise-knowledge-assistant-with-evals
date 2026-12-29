import "server-only";
import { cookies } from "next/headers";
import { cache } from "react";
import { API_URL } from "@/lib/api/upstream";
import type { Status, Viewer } from "@/lib/api/types";

export const COOKIE = "fernhollow_session";

export async function token(): Promise<string | undefined> {
  return (await cookies()).get(COOKIE)?.value;
}

export type Session = { state: "signed-in"; viewer: Viewer } | { state: "signed-out" } | { state: "unavailable" };

/** Who is signed in. Asked once per request, and always of the API, so a changed role applies at once. */
export const getSession = cache(async (): Promise<Session> => {
  const bearer = await token();
  if (!bearer) return { state: "signed-out" };
  try {
    const reply = await fetch(`${API_URL}/me`, {
      headers: { Authorization: `Bearer ${bearer}` },
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
    if (reply.ok) return { state: "signed-in", viewer: (await reply.json()) as Viewer };
    return { state: reply.status === 401 || reply.status === 403 ? "signed-out" : "unavailable" };
  } catch {
    return { state: "unavailable" };
  }
});

/** Which development switches the API has on. Null if it cannot be reached. */
export const getStatus = cache(async (): Promise<Status | null> => {
  try {
    const reply = await fetch(`${API_URL}/status`, { cache: "no-store", signal: AbortSignal.timeout(5_000) });
    return reply.ok ? ((await reply.json()) as Status) : null;
  } catch {
    return null;
  }
});
