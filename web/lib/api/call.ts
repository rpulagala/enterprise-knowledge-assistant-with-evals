export class ApiError extends Error {
  /** 0 if nothing answered. 409 means that the state of the row does not allow it, and the message says why. */
  constructor(
    readonly status: number,
    message: string,
    /** Fixed text with phone numbers, which every error of /ask brings. Show it whenever it is there. */
    readonly safetyNotice: string | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export const UNREACHABLE = "The service cannot be reached right now.";

/** Wait for a call of openapi-fetch and return its data. Anything else throws an ApiError with a message for people. */
export async function call<T>(request: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
  let result;
  try {
    result = await request;
  } catch {
    throw new ApiError(0, UNREACHABLE);
  }
  if (!result.response.ok) throw new ApiError(result.response.status, messageFrom(result.error, result.response.status), noticeFrom(result.error));
  return result.data as T;
}

function noticeFrom(body: unknown): string | null {
  const notice = body && typeof body === "object" && "safety_notice" in body ? body.safety_notice : null;
  return typeof notice === "string" && notice ? notice : null;
}

function messageFrom(body: unknown, status: number): string {
  const detail = body && typeof body === "object" && "detail" in body ? body.detail : null;
  if (typeof detail === "string" && detail) return `${detail[0]?.toUpperCase()}${detail.slice(1)}${/[.!?]$/.test(detail) ? "" : "."}`;
  if (status === 401) return "Your sign-in has ended. Sign in again.";
  if (status === 422) return "Something in the form is missing or not valid.";
  return UNREACHABLE;
}

/** The text to show for anything that was thrown. */
export function messageOf(error: unknown): string {
  return error instanceof ApiError ? error.message : UNREACHABLE;
}
