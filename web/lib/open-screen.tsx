import "server-only";
import { cookies } from "next/headers";
import type { ReactElement } from "react";
import { Screen } from "@/components/screen";
import { SignIn } from "@/components/sign-in";
import { ErrorState } from "@/components/states";
import type { Role, Viewer } from "@/lib/api/types";
import { ROLES } from "@/lib/labels";
import { groupOf, type ScreenPath } from "@/lib/screens";
import { getSession, getStatus } from "@/lib/session";
import { setZoneOfRequest, ZONE_COOKIE } from "@/lib/time-zone";

type Opened = { viewer: Viewer; blocked: null } | { viewer: null; blocked: ReactElement };

/** The first line of every page:
 *
 *      const { viewer, blocked } = await openScreen("/console/queries");
 *      if (blocked) return blocked;
 *
 *  It decides what is shown. What may be read is decided by the API, which checks the same role again. */
export async function openScreen(path: ScreenPath): Promise<Opened> {
  setZoneOfRequest((await cookies()).get(ZONE_COOKIE)?.value);
  const session = await getSession();
  const no = (blocked: ReactElement): Opened => ({ viewer: null, blocked });
  if (session.state === "unavailable") {
    return no(
      <Screen title="The service is not available">
        <ErrorState title="Nothing can be loaded right now" message="Reload this page in a minute." standing />
      </Screen>,
    );
  }
  if (session.state === "signed-out") {
    const status = await getStatus();
    return no(
      status?.development_sign_in ? (
        <Screen title="Sign in" intro="Choose who to be. These people are invented." label="Development sign-in. Not for real use.">
          <SignIn />
        </Screen>
      ) : (
        <Screen title="Sign in" intro="No way to sign in is set up on this server.">
          <ErrorState title="You are not signed in" message="Ask the project team to connect the company sign-in." standing />
        </Screen>
      ),
    );
  }
  const roles: readonly Role[] = groupOf(path).roles;
  if (!roles.includes(session.viewer.role)) {
    const allowed = roles.map((role) => ROLES[role].toLowerCase()).join(" and the ");
    return no(
      <Screen title="This screen is not open to you" intro={`It is for the ${allowed}. You are signed in as: ${ROLES[session.viewer.role].toLowerCase()}.`} />,
    );
  }
  return { viewer: session.viewer, blocked: null };
}
