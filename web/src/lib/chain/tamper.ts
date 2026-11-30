// Tamper demonstration helpers. They work on COPIES of the lines held in memory and return new lines; nothing is ever written.
//   edit     change one event's text and leave every hash alone               -> that event no longer matches its own hash
//   rehash   change it and recompute THAT event's hash                          -> its own hash matches, the NEXT link breaks
//   reseal   change it and recompute every later hash, relinking the chain      -> the chain verifies internally; only the head hash differs
import { canonicalJson, sha256Hex } from "./canonical.ts";

export type TamperMode = "edit" | "rehash" | "reseal";
export const EDIT_SUFFIX = " (edited in this demonstration)";

export const TAMPER_MODES: { key: TamperMode; label: string; explain: string }[] = [
  { key: "edit", label: "Edit only", explain: "the event's text changes, every hash stays: the event no longer matches its own hash" },
  { key: "rehash", label: "Edit and recompute that event's hash", explain: "that event matches itself again, but the next event still points at the old hash: the next link breaks" },
  { key: "reseal", label: "Edit and re-seal every later hash", explain: "every hash is recomputed and relinked, so the chain verifies internally; only the head hash, compared with a copy held elsewhere, differs" },
];

async function seal(o: Record<string, unknown>): Promise<Record<string, unknown>> {
  const { hash: _old, ...body } = o; // eslint-disable-line @typescript-eslint/no-unused-vars
  return { ...body, hash: await sha256Hex((o.prev_hash as string) + canonicalJson(body)) };
}

/** A tampered COPY of `lines`. `index` is the line to edit (0-based). The original array is not modified. */
export async function tamperLines(lines: string[], index: number, mode: TamperMode): Promise<string[]> {
  const out = lines.slice();
  const target = JSON.parse(lines[index]) as Record<string, unknown>;
  target.decided = String(target.decided ?? "") + EDIT_SUFFIX;
  let edited: Record<string, unknown> = target;
  if (mode !== "edit") edited = await seal(target);
  out[index] = canonicalJson(edited);
  if (mode === "reseal") {
    let prevHash = edited.hash as string;
    for (let i = index + 1; i < out.length; i++) {
      const e = JSON.parse(out[i]) as Record<string, unknown>;
      e.prev_hash = prevHash;
      const sealed = await seal(e);
      out[i] = canonicalJson(sealed);
      prevHash = sealed.hash as string;
    }
  }
  return out;
}
