// Frontend safety check for CI and for humans. Complements the ESLint rules in web/eslint.config.mjs with a plain grep that
// does not depend on the linter running.
//
//   node scripts/check-frontend.mjs                 scan web/src (source rules)
//   node scripts/check-frontend.mjs --bundle        also scan the built bundle web/.next*/static for the live token
//                                                   (the token comes from NS_TEST_TOKEN or --token-file; never printed)
//
// Exit code 1 on any finding.
import { readFileSync, readdirSync, statSync, existsSync } from "node:fs";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "web", "src");
const args = process.argv.slice(2);

function* walk(dir, exts) {
  for (const f of readdirSync(dir)) {
    const p = join(dir, f);
    const st = statSync(p);
    if (st.isDirectory()) yield* walk(p, exts);
    else if (exts.some((e) => p.endsWith(e))) yield p;
  }
}

const sourceRules = [
  ["dangerouslySetInnerHTML", /dangerouslySetInnerHTML/],
  ["HTML sink (innerHTML / outerHTML / insertAdjacentHTML)", /\.(?:innerHTML|outerHTML|insertAdjacentHTML)\b/],
  ["EventSource (token would have to go in the URL)", /\bEventSource\b/],
  ["browser storage (token and Operator mode must never persist)", /\b(?:localStorage|sessionStorage)\b/],
  ["token in a NEXT_PUBLIC_ variable", /NEXT_PUBLIC_[A-Z0-9_]*(?:TOKEN|SECRET|KEY|PASSWORD)/],
  ["token in a URL", /[?&]token=/],
  ["Next Google font (needs network)", /next\/font\/google/],
  ["zustand persist middleware", /zustand\/middleware/],
];

let bad = 0;
const hit = (what, file, line) => {
  bad++;
  console.log(`FOUND ${what}: ${file.replace(root, "").replace(/\\/g, "/")}:${line}`);
};

let scanned = 0;
for (const f of walk(src, [".ts", ".tsx", ".css"])) {
  scanned++;
  const lines = readFileSync(f, "utf8").split("\n");
  lines.forEach((l, i) => {
    const code = l.replace(/\/\/.*$/, ""); // comments may mention the banned names
    for (const [what, re] of sourceRules) if (re.test(code)) hit(what, f, i + 1);
  });
}
console.log(`source scan: ${scanned} files in web/src`);

if (args.includes("--bundle")) {
  const fi = args.indexOf("--token-file");
  const token = (fi >= 0 ? readFileSync(args[fi + 1], "utf8") : (process.env.NS_TEST_TOKEN ?? "")).trim();
  if (!token) {
    console.log("bundle scan: no token supplied (NS_TEST_TOKEN or --token-file); cannot check for the token");
    bad++;
  } else {
    let files = 0;
    for (const d of readdirSync(join(root, "web")).filter((n) => /^\.next/.test(n))) {
      const base = join(root, "web", d);
      if (!existsSync(base)) continue;
      for (const f of walk(base, [".js", ".css", ".html", ".json", ".map", ".txt", ".rsc"])) {
        files++;
        if (readFileSync(f, "utf8").includes(token)) hit("control-plane token inside the build output", f, 0);
      }
    }
    console.log(`bundle scan: ${files} build files checked for the token value`);
  }
}

console.log(bad ? `\n${bad} problem(s)` : "\nfrontend check passed");
process.exit(bad ? 1 : 0);
