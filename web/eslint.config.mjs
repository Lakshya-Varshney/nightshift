import { defineConfig, globalIgnores } from "eslint/config";
import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";

const eslintConfig = defineConfig([
  ...nextVitals,
  ...nextTs,
  {
    // NightShift safety rules for the frontend (design/identity.md, .claude/skills/nightshift-design/SKILL.md).
    files: ["src/**/*.{ts,tsx}"],
    rules: {
      "no-restricted-syntax": [
        "error",
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: "Untrusted backend text must render as escaped text. dangerouslySetInnerHTML is banned.",
        },
        {
          selector: "MemberExpression[property.name=/^(innerHTML|outerHTML|insertAdjacentHTML)$/]",
          message: "No HTML sinks: render text through React text nodes.",
        },
        {
          selector: "Identifier[name='EventSource']",
          message: "EventSource cannot send headers, which would put the token in the URL. Use fetch() streaming (src/lib/api/stream.ts).",
        },
        {
          selector: "Identifier[name=/^(localStorage|sessionStorage)$/]",
          message: "The control-plane token and Operator mode must never be persisted.",
        },
      ],
    },
  },
  globalIgnores([".next/**", ".next-*/**", "out/**", "build/**", "next-env.d.ts", "playwright-report/**", "test-results/**"]),
]);

export default eslintConfig;
