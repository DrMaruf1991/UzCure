import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  // Override default ignores of eslint-config-next.
  globalIgnores([
    // Default ignores of eslint-config-next:
    ".next/**",
    ".next-*/**",
    "out/**",
    // The static export the deploy script builds. Linting it reported 88 errors
    // and 6,278 warnings from minified bundle code -- 103 of the ~130 offending
    // files -- which buried the two real source findings, one of them a genuine
    // stale-closure bug in the plan screen.
    "out-staging/**",
    "out-bench*/**",
    "build/**",
    "deploy-stage*/**",
    "deploy-runtime-stage*/**",
    "deploy-azure-*/**",
    "deploy-packed-stage*/**",
    "playwright-report/**",
    "test-results/**",
    "*.zip",
    "next-env.d.ts",
  ]),
  {
    /* `.cjs` IS CommonJS. `require()` is not a style choice there, it is the
       only module syntax the format has, and 59 of the 66 lint errors were this
       rule firing on .cjs harness files. Typed-import rules apply to the ES
       modules and TSX that ship; they do not apply to a CommonJS script. */
    files: ["**/*.cjs"],
    rules: {
      "@typescript-eslint/no-require-imports": "off",
      "@typescript-eslint/no-this-alias": "off",
    },
  },
]);

export default eslintConfig;
