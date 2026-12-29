import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTypescript from "eslint-config-next/typescript";

export default defineConfig([
  ...nextVitals,
  ...nextTypescript,
  // Playwright fixtures are given a function called use. It is not the one of React.
  { files: ["tests/**"], rules: { "react-hooks/rules-of-hooks": "off" } },
  globalIgnores([".next/**", ".e2e/**", "next-env.d.ts", "lib/api/schema.d.ts", "test-results/**", "playwright-report/**"]),
]);
