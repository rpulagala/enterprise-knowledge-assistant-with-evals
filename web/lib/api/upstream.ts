import "server-only";

/** The Python API. Only the Next.js server talks to it, so its address and the sign-in token never reach a browser. */
export const API_URL = (process.env.ASSISTANT_API_URL ?? "http://127.0.0.1:8000").replace(/\/$/, "");
