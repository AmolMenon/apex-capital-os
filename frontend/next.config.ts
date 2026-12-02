import path from "node:path";
import type { NextConfig } from "next";

// Phase 0: removed `typescript.ignoreBuildErrors` (type errors now fail the
// build), redirects to routes that no longer exist, and the /api rewrite that
// only an unauthenticated axios client relied on.
const nextConfig: NextConfig = {
  // The repository root also has a package-lock.json (Playwright tooling);
  // pin the app root so Next.js does not infer the wrong workspace.
  turbopack: { root: path.join(__dirname) },
};

export default nextConfig;
