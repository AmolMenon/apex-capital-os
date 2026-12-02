import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

// Phase 0: the previous config contained only ignore patterns, so `eslint`
// checked nothing. This enables the Next.js core-web-vitals and TypeScript
// rule sets (including jsx-a11y rules bundled by eslint-config-next).
const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  globalIgnores([".next/**", "out/**", "build/**", "next-env.d.ts", "coverage/**", "test-results/**", "playwright-report/**"]),
]);

export default eslintConfig;
