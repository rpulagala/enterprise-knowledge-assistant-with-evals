/** Names for the shapes of the API. They come from schema.d.ts, which is generated, so a screen never writes its own.
 *  Use Schema<"RunRow"> for any other. */
import type { components } from "./schema";

export type Schema<Name extends keyof components["schemas"]> = components["schemas"][Name];

export type Viewer = Schema<"Employee">;
export type Role = Viewer["role"];
export type Outcome = Schema<"Answer">["outcome"];
export type Status = Schema<"Status">;
export type SafetyNotice = Schema<"SafetyNotice">;
