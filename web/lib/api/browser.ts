"use client";
import createClient from "openapi-fetch";
import type { paths } from "./schema";

export { ApiError, call, messageOf } from "./call";

/** For client components: `await call(api.POST("/feedback", { body }))`. It goes to app/api on this site, which adds the
 *  sign-in. The header is part of the protection against requests from other sites. */
export const api = createClient<paths>({ baseUrl: "/api", headers: { "X-Requested-With": "fernhollow" } });
