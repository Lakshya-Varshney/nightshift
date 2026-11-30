// Frontend script: parity check between the BROWSER canonicaliser (web/src/lib/chain/canonical.ts) and the backend's real
// canonical_json (src/nightshift/canonical.py, imported read-only) on values the committed traces do not contain: astral characters,
// DEL, control characters, exponent-form floats, -0, key order with non-BMP keys, nesting. Prints every difference.
//   NS_PYTHON=<python 3.12 with the repo's dependencies> node scripts/verify-canonical-parity.mjs
// Skips (exit 0, says so) if no Python is available.
import { spawnSync } from "node:child_process";
import { join, resolve, dirname } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const python = process.env.NS_PYTHON;
if (!python) {
  console.log("parity check skipped: set NS_PYTHON to a Python 3.12 that can import nightshift (PYTHONPATH=src)");
  process.exit(0);
}
const { canonicalJson } = await import(pathToFileURL(join(root, "web", "src", "lib", "chain", "canonical.ts")).href);

// raw JSON texts, parsed identically on both sides
const cases = [
  '"plain ascii"', '""', '"quote \\" and backslash \\\\"', '"tab\\tnewline\\nreturn\\rformfeed\\fbackspace\\b"',
  '"control \\u0001\\u001f"', '"DEL \\u007f"', '"latin \\u00e9\\u00a0"', '"bmp \\u2026\\u4e2d"', '"astral \\ud83d\\ude00"',
  '"astral raw \u{1F600} and e-acute é"', '"slash / and unicode separator \\u2028\\u2029"',
  "0", "-0", "-0.0", "1", "-17", "9007199254740991", "0.1", "0.5", "1.5", "100.0", "0.032082", "2.166086",
  "1e-7", "1.5e-10", "12345.678e3", "1e21", "123456789012345680000", "0.000001", "1E5",
  "true", "false", "null", "[]", "{}", "[1,[2,[3]],{}]",
  '{"b":1,"a":2,"A":3,"_":4,"é":5,"z":{"y":1,"x":[{"k":1,"j":2}]}}',
  '{"\\ud83d\\ude00":1,"\\uffff":2,"z":3}',
  '{"nested":{"b":null,"a":[true,false,0.25]},"list":["x","y"]}',
];

const py = spawnSync(
  python,
  ["-c", "import sys, json\nfrom nightshift.canonical import canonical_json\nvals = json.load(sys.stdin)\nprint(json.dumps([canonical_json(json.loads(v)) for v in vals], ensure_ascii=True))"],
  { input: JSON.stringify(cases), encoding: "utf8", env: { ...process.env, PYTHONPATH: join(root, "src"), PYTHONIOENCODING: "utf-8" } },
);
if (py.status !== 0) {
  console.error("python failed:", py.stderr.slice(0, 600));
  process.exit(2);
}
const expected = JSON.parse(py.stdout);
let diffs = 0;
let refused = 0;
cases.forEach((c, i) => {
  let got;
  try {
    got = canonicalJson(JSON.parse(c));
  } catch (e) {
    got = `ERROR: ${e.message}`;
  }
  if (got !== expected[i] && String(got).includes("beyond 2^53")) {
    // by design: JSON.parse in JavaScript would already have lost the exact integer, so the browser refuses rather than guessing
    refused++;
    console.log(`REFUSED by design (integer beyond 2^53)  input ${c}`);
  } else if (got !== expected[i]) {
    diffs++;
    console.log(`DIFF  input ${c}\n   python  ${expected[i]}\n   browser ${got}`);
  }
});
console.log(diffs === 0 ? `PARITY: ${cases.length - refused} of ${cases.length} values canonicalise identically in the browser code and in canonical.py; ${refused} integers beyond 2^53 are refused by the browser by design; 0 differ` : `${diffs} of ${cases.length} values DIFFER`);
process.exit(diffs === 0 ? 0 : 1);
