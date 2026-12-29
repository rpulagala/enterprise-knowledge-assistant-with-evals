"use server";
/** The development sign-in. Next.js refuses these calls from other sites by comparing Origin with Host. The API has the final
 *  say: it answers 404 unless ASSISTANT_ENV=development and ASSISTANT_DEV_SIGN_IN=1. */
import { cookies, headers } from "next/headers";
import { redirect } from "next/navigation";
import { insideApp } from "@/lib/address";
import { API_URL } from "@/lib/api/upstream";
import { COOKIE } from "@/lib/session";

export async function signIn(_: string | null, form: FormData): Promise<string | null> {
  let reply: Response;
  try {
    reply = await fetch(`${API_URL}/auth/dev-sign-in`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ subject: String(form.get("subject") ?? "") }),
      cache: "no-store",
    });
  } catch {
    return "The service cannot be reached right now.";
  }
  if (!reply.ok) return "This sign-in is not available.";
  const { token } = (await reply.json()) as { token: string };
  const secure = (await headers()).get("x-forwarded-proto") === "https";
  // Without an end date it goes when the browser closes. The token inside ends on its own after a few hours.
  (await cookies()).set(COOKIE, token, { httpOnly: true, sameSite: "lax", secure, path: "/" });
  redirect(insideApp(form.get("next")) ?? "/overview");
}

export async function signOut(): Promise<void> {
  (await cookies()).delete(COOKIE);
  redirect("/overview");
}
