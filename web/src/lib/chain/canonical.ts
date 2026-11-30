// Browser re-implementation of src/nightshift/canonical.py (read from the backend, NOT changed). Same rules, line for line:
//   * object keys sorted by Unicode code point (Python's sorted()), no whitespace;
//   * strings as json.dumps(ensure_ascii=True): every character outside space..~ is escaped, so DEL (0x7f) and everything above is
//     \uXXXX (lowercase hex, surrogate pairs for astral characters); JSON.stringify gets us the short escapes, the rest is post-processed;
//   * numbers as plain decimals with no exponent and no trailing zeros (0 for any zero); integers beyond 2^53 are refused, not guessed;
//   * NaN, infinity, undefined and anything that is not plain JSON are rejected.
// No path aliases and no TypeScript-only runtime syntax, so Node can run this file directly (scripts/verify-evidence.mjs).

export const GENESIS_HASH = "0".repeat(64);

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

function compareCodePoints(a: string, b: string): number {
  const x = Array.from(a);
  const y = Array.from(b);
  const n = Math.min(x.length, y.length);
  for (let i = 0; i < n; i++) {
    const d = x[i].codePointAt(0)! - y[i].codePointAt(0)!;
    if (d !== 0) return d;
  }
  return x.length - y.length;
}

function encodeString(s: string): string {
  // JSON.stringify: short escapes and \u00xx for control characters; then escape DEL and everything non-ASCII like Python does
  return JSON.stringify(s).replace(/[\u007f-￿]/g, (c) => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
}

/** A finite number as a plain decimal: no exponent, no trailing zeros ("0" for zero), like Decimal(repr(x)).normalize() in format 'f'. */
export function encodeNumber(n: number): string {
  if (!Number.isFinite(n)) throw new Error(`cannot canonicalise non-finite number: ${n}`);
  if (n === 0) return "0";
  if (Number.isInteger(n)) {
    if (!Number.isSafeInteger(n)) throw new Error(`cannot canonicalise integer beyond 2^53 without losing precision: ${n}`);
    return String(n);
  }
  let s = String(n); // shortest round-trip digits, like Python's repr(float)
  const m = /^(-?)(\d+)(?:\.(\d+))?e([+-]\d+)$/.exec(s);
  if (m) {
    // expand an exponent form (JS uses it below 1e-6) into a plain decimal
    const sign = m[1];
    const digits = m[2] + (m[3] ?? "");
    const pointAt = m[2].length + Number(m[4]);
    s = pointAt <= 0 ? `${sign}0.${"0".repeat(-pointAt)}${digits}` : pointAt >= digits.length ? `${sign}${digits}${"0".repeat(pointAt - digits.length)}` : `${sign}${digits.slice(0, pointAt)}.${digits.slice(pointAt)}`;
  }
  if (s.includes(".")) s = s.replace(/0+$/, "").replace(/\.$/, "");
  return s;
}

export function canonicalJson(value: unknown): string {
  if (value === null) return "null";
  switch (typeof value) {
    case "boolean":
      return value ? "true" : "false";
    case "number":
      return encodeNumber(value);
    case "string":
      return encodeString(value);
    case "object": {
      if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
      const obj = value as Record<string, unknown>;
      const keys = Object.keys(obj).sort(compareCodePoints);
      return "{" + keys.map((k) => `${encodeString(k)}:${canonicalJson(obj[k])}`).join(",") + "}";
    }
    default:
      throw new Error(`cannot canonicalise ${typeof value}`);
  }
}

/** sha256 of the UTF-8 bytes of text, as lowercase hex (Web Crypto: works in the browser and in Node). */
export async function sha256Hex(text: string): Promise<string> {
  const subtle = globalThis.crypto?.subtle;
  if (!subtle) throw new Error("crypto.subtle is unavailable: open this page over https or on localhost");
  const digest = await subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
