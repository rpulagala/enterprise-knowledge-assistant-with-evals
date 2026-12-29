import "@fontsource-variable/archivo/wdth.css";
import "./globals.css";
import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import { Menu } from "@/components/menu";
import { ROLES } from "@/lib/labels";
import { getSession, getStatus } from "@/lib/session";
import { signOut } from "@/lib/session-actions";

export const metadata: Metadata = {
  title: { default: "Fernhollow Knowledge Assistant", template: "%s - Fernhollow Knowledge Assistant" },
  robots: { index: false, follow: false },
};
export const viewport: Viewport = { width: "device-width", initialScale: 1, colorScheme: "light dark" };

export default async function RootLayout({ children }: { children: ReactNode }) {
  const [session, status] = await Promise.all([getSession(), getStatus()]);
  const viewer = session.state === "signed-in" ? session.viewer : null;
  return (
    <html lang="en">
      <body>
        <a className="skip" href="#content">
          Skip to content
        </a>
        <div className="app">
          <Menu role={viewer?.role ?? null} />
          <div>
            {(status?.development_sign_in || status?.stand_in) && (
              <div className="development" role="note" aria-label="Development">
                <strong>Development</strong>
                {viewer && (
                  <span>
                    {viewer.subject}, {ROLES[viewer.role].toLowerCase()}, {viewer.country ?? "no country"}
                  </span>
                )}
                {status.stand_in && <span>Stand-in answers, no model</span>}
                {viewer && (
                  <form action={signOut}>
                    <button type="submit">Sign out</button>
                  </form>
                )}
              </div>
            )}
            {status?.sample_data && (
              <div className="made-up" role="note" aria-label="Sample data">
                <strong>Sample data, not results.</strong> <span>A test program made up the runs, reviews and employee questions on these screens.</span>
              </div>
            )}
            <main id="content" tabIndex={-1}>
              {children}
            </main>
          </div>
        </div>
      </body>
    </html>
  );
}
