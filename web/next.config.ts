import type { NextConfig } from "next";

const config: NextConfig = {
  // The project keeps its own AGENTS.md, and nothing about it is sent anywhere.
  agentRules: false,
  experimental: { agentUpgrade: false, agentFeedback: false },
  devIndicators: false,
  // An address can hold what somebody typed or which policy they read, and an error of the browser can quote the page.
  logging: { incomingRequests: false, browserToTerminal: false },
  poweredByHeader: false,
  // scripts/e2e.mjs runs a copy of the app from a folder inside this one, which shares its node_modules.
  turbopack: { root: process.env.APP_ROOT ?? import.meta.dirname },
  // Here and not in a page: a page is streamed, so its redirect arrives as a broken Suspense boundary in a finished reply.
  async redirects() {
    return [{ source: "/", destination: "/overview", permanent: false }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "same-origin" },
          { key: "Content-Security-Policy", value: "frame-ancestors 'none'; base-uri 'self'; form-action 'self'" },
        ],
      },
    ];
  },
};

export default config;
