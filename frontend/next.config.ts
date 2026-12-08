import path from "node:path";
import type { NextConfig } from "next";

// Phase 0: removed `typescript.ignoreBuildErrors` (type errors now fail the
// build), redirects to routes that no longer exist, and the /api rewrite that
// only an unauthenticated axios client relied on.
const nextConfig: NextConfig = {
  // The repository root also has a package-lock.json (Playwright tooling);
  // pin the app root so Next.js does not infer the wrong workspace.
  turbopack: { root: path.join(__dirname) },
  // M9: baseline security headers. A Content-Security-Policy needs per-request nonces for Next's inline scripts
  // (docs/SECURITY_ASSESSMENT.md lists it as remaining work).
  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default nextConfig;
