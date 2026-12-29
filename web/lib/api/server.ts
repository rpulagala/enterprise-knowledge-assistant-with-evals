import "server-only";
import createClient from "openapi-fetch";
import { token } from "@/lib/session";
import type { paths } from "./schema";
import { API_URL } from "./upstream";

export { ApiError, call } from "./call";

/** For server components: `const runs = await call((await api()).GET("/evaluation/runs"))`. Acts as the signed-in person. */
export async function api() {
  const bearer = await token();
  return createClient<paths>({
    baseUrl: API_URL,
    cache: "no-store",
    headers: bearer ? { Authorization: `Bearer ${bearer}` } : {},
  });
}
