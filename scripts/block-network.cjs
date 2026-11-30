// Preload for proving a build needs no internet: refuses every outbound connection to a non-loopback address.
//   set NODE_OPTIONS=--require <this file>   (child processes inherit it, including Next's build workers)
// Each refused attempt is logged to stderr as "NETWORK BLOCKED host:port" and counted in the exit summary.
const net = require("node:net");
const dns = require("node:dns");

const blocked = [];
const loopback = (h) => !h || h === "localhost" || h === "::1" || /^127\./.test(String(h)) || h === "0.0.0.0";

const origConnect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function (...args) {
  const o = args[0];
  const host = typeof o === "object" && o !== null ? o.host : typeof args[1] === "string" ? args[1] : undefined;
  const port = typeof o === "object" && o !== null ? o.port : o;
  if (typeof o === "object" && o !== null && o.path) return origConnect.apply(this, args); // unix pipe / windows named pipe
  if (!loopback(host)) {
    blocked.push(`${host}:${port}`);
    process.stderr.write(`NETWORK BLOCKED ${host}:${port}\n`);
    const err = Object.assign(new Error(`network blocked by scripts/block-network.cjs: ${host}:${port}`), { code: "ENETUNREACH" });
    process.nextTick(() => this.destroy(err));
    return this;
  }
  return origConnect.apply(this, args);
};

const origLookup = dns.lookup;
dns.lookup = function (hostname, ...rest) {
  if (!loopback(hostname)) {
    blocked.push(`dns:${hostname}`);
    process.stderr.write(`NETWORK BLOCKED dns ${hostname}\n`);
    const cb = rest[rest.length - 1];
    const err = Object.assign(new Error(`network blocked: ${hostname}`), { code: "ENOTFOUND" });
    if (typeof cb === "function") return process.nextTick(cb, err);
  }
  return origLookup.call(this, hostname, ...rest);
};

process.on("exit", () => {
  if (blocked.length) process.stderr.write(`network-block summary: ${blocked.length} attempt(s) refused: ${[...new Set(blocked)].join(", ")}\n`);
});
