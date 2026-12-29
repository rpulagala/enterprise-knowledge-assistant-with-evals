/** The only way from a browser to the Python API. It adds the sign-in from the httpOnly cookie, and refuses writes that come
 *  from another site. Roles are checked by the API. */
import { UNREACHABLE } from "@/lib/api/call";
import { API_URL } from "@/lib/api/upstream";
import { token } from "@/lib/session";

const OPEN = new Set(["me", "status", "ask", "sections", "feedback", "escalations", "evaluation", "operations"]);
const LONGEST = 150_000; // ms. An answer has its own, shorter limit in the engine
const refuse = (status: number, detail: string) => Response.json({ detail }, { status });

/** A page of another site can send a form here with the cookie. It cannot set this header, and cannot fake its Origin. */
function fromThisSite(request: Request): boolean {
  const origin = request.headers.get("origin");
  if (!origin || request.headers.get("x-requested-with") !== "fernhollow") return false;
  try {
    return new URL(origin).host === request.headers.get("host");
  } catch {
    return false;
  }
}

async function forward(request: Request, context: RouteContext<"/api/[...path]">) {
  const { path } = await context.params;
  if (!OPEN.has(path[0] ?? "") || path.some((part) => part === "." || part === "..")) return refuse(404, "not available");
  const writes = request.method !== "GET";
  if (writes && !fromThisSite(request)) return refuse(403, "this request did not come from the app");
  const bearer = await token();
  const body = writes ? await request.text() : undefined;
  try {
    const reply = await fetch(`${API_URL}/${path.map(encodeURIComponent).join("/")}${new URL(request.url).search}`, {
      method: request.method,
      headers: { ...(bearer && { Authorization: `Bearer ${bearer}` }), ...(body && { "Content-Type": "application/json" }) },
      body: body || undefined,
      cache: "no-store",
      redirect: "manual",
      signal: AbortSignal.any([request.signal, AbortSignal.timeout(LONGEST)]),
    });
    return new Response(reply.status === 204 ? null : await reply.arrayBuffer(), {
      status: reply.status,
      headers: { "Content-Type": reply.headers.get("content-type") ?? "application/json", "Cache-Control": "no-store" },
    });
  } catch {
    return refuse(503, UNREACHABLE);
  }
}

export { forward as DELETE, forward as GET, forward as POST, forward as PUT };
