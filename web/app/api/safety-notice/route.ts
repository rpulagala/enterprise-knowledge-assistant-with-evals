/** The emergency text for a question, before anything else has answered. It has no sign-in and no check of the origin: it
 *  changes nothing, and it must work when everything else fails. Whatever goes wrong, the reply has the phone numbers. */
import type { SafetyNotice } from "@/lib/api/types";
import { API_URL } from "@/lib/api/upstream";
import { STANDING } from "@/lib/standing";

const FALLBACK: SafetyNotice = { urgent: null, notice: null, standing: STANDING };

export async function POST(request: Request) {
  let notice = FALLBACK;
  try {
    const reply = await fetch(`${API_URL}/safety-notice`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: await request.text(),
      cache: "no-store",
      signal: AbortSignal.timeout(3_000),
    });
    if (reply.ok) notice = (await reply.json()) as SafetyNotice;
  } catch {
    // The fallback is the answer.
  }
  return Response.json(notice, { headers: { "Cache-Control": "no-store" } });
}
