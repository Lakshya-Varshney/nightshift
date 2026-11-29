// Incremental Server-Sent Events parser for fetch() streaming. EventSource is NOT used: it cannot send headers, which
// would force the control-plane token into the URL (design decision, docs/frontend/02-spike-result.md).

export type RawSse = { event: string; data: string };

export class SseParser {
  private buf = "";

  /** Feed a decoded chunk; returns every complete event it finished. */
  push(chunk: string): RawSse[] {
    this.buf += chunk.replace(/\r\n/g, "\n");
    const out: RawSse[] = [];
    let i: number;
    while ((i = this.buf.indexOf("\n\n")) >= 0) {
      const block = this.buf.slice(0, i);
      this.buf = this.buf.slice(i + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith(":")) continue; // comment / keep-alive
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).replace(/^ /, ""));
      }
      if (data.length || event !== "message") out.push({ event, data: data.join("\n") });
    }
    return out;
  }
}
