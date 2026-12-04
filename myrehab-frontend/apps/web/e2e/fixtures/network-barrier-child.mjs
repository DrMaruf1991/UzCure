/**
 * Child process for e2e/production-network-barrier.spec.ts.
 *
 * ORDER MATTERS: a DEFAULT-DENY TRAP is installed first, at the lowest layers
 * (net.Socket.prototype.connect, dns.lookup, dns.promises.lookup, dns.resolve*),
 * and only then the barrier, which wraps those trapped functions. Every case
 * therefore reports who stopped it:
 *   "barrier"  — refused by the barrier (the contract);
 *   "trap"     — the barrier let it through and the trap stopped it before any
 *                packet left (a barrier failure; no network contact);
 *   "ok"       — a loopback positive control completed.
 * Only reserved addresses are used: 192.0.2.1 (TEST-NET-1) in dotted, integer,
 * octal, hex, IPv4-mapped IPv6 (dotted and hex) forms; 2001:db8::1
 * (documentation); a `.invalid` name.
 *
 * O5_BARRIER_MODULE may point at a mutated copy of the barrier (mutation proof).
 */
import dgram from "node:dgram";
import dns from "node:dns";
import http from "node:http";
import http2 from "node:http2";
import https from "node:https";
import net from "node:net";
import { pathToFileURL } from "node:url";
import tls from "node:tls";
import workerThreads from "node:worker_threads";

const TRAP = "SOCKET TRAP";
const loopbackLiteral = (h) => /^127\./.test(h) || h === "::1" || h === "[::1]";
const originalConnect = net.Socket.prototype.connect;
net.Socket.prototype.connect = function trap(...args) {
  const first = Array.isArray(args[0]) ? args[0][0] : args[0];
  if (first && typeof first === "object" && typeof first.path === "string") return originalConnect.apply(this, args);
  const host = first && typeof first === "object" ? String(first.host ?? "localhost") : String(args[1] ?? "localhost");
  if (loopbackLiteral(host) || host === "localhost") return originalConnect.apply(this, args);
  throw new Error(`${TRAP}: connect ${host}`);
};
const originalLookup = dns.lookup;
dns.lookup = (hostname, options, callback) => {
  const cb = typeof options === "function" ? options : callback;
  if (hostname !== "localhost" && !loopbackLiteral(hostname)) return process.nextTick(cb, new Error(`${TRAP}: lookup ${hostname}`));
  return originalLookup(hostname, options, callback);
};
dns.promises.lookup = async (hostname) => { throw new Error(`${TRAP}: lookup ${hostname}`); };
for (const target of [dns, dns.promises]) {
  for (const name of Object.keys(target).filter((n) => /^resolve/.test(n) && typeof target[n] === "function")) {
    target[name] = (hostname, ...rest) => {
      const error = new Error(`${TRAP}: ${name} ${hostname}`);
      if (target === dns.promises) return Promise.reject(error);
      const cb = rest.find((a) => typeof a === "function");
      if (cb) return process.nextTick(cb, error);
      throw error;
    };
  }
}

for (const proto of [dns.Resolver.prototype, dns.promises.Resolver.prototype]) {
  for (const name of Object.getOwnPropertyNames(proto).filter((n) => (/^resolve/.test(n) || n === "reverse") && typeof proto[n] === "function")) {
    proto[name] = function trap(hostname) { const e = new Error(`${TRAP}: Resolver.${name} ${hostname}`); if (proto === dns.promises.Resolver.prototype) return Promise.reject(e); throw e; };
  }
}
dns.reverse = (address) => { throw new Error(`${TRAP}: reverse ${address}`); };
dns.lookupService = (address) => { throw new Error(`${TRAP}: lookupService ${address}`); };
dns.promises.lookupService = async (address) => { throw new Error(`${TRAP}: lookupService ${address}`); };
dgram.createSocket = () => { throw new Error(`${TRAP}: dgram.createSocket`); };
dgram.Socket.prototype.send = function trapSend() { throw new Error(`${TRAP}: dgram send`); };
dgram.Socket.prototype.bind = function trapBind() { throw new Error(`${TRAP}: dgram bind`); };
dns.promises.reverse = async (address) => { throw new Error(`${TRAP}: dns.promises.reverse ${address}`); };
workerThreads.Worker = class TrapWorker { constructor() { throw new Error(`${TRAP}: Worker`); } };

const modulePath = process.env.O5_BARRIER_MODULE ?? new URL("../../scripts/lib/production-barrier.mjs", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
const barrier = await import(pathToFileURL(modulePath).href);
barrier.installNodeBarrier();

const classify = (error) => {
  const message = String(error?.message ?? error);
  if (message.includes(barrier.BARRIER_MESSAGE)) return "barrier";
  if (message.includes(TRAP)) return "trap";
  const cause = String(error?.cause?.message ?? "");
  if (cause.includes(barrier.BARRIER_MESSAGE)) return "barrier";
  if (cause.includes(TRAP)) return "trap";
  return `other: ${message} ${cause}`.slice(0, 200);
};

/** Settle a sync-or-async attempt into an outcome. */
function attempt(run) {
  return new Promise((resolve) => {
    const timer = setTimeout(() => resolve("timeout"), 4000);
    const done = (outcome) => { clearTimeout(timer); resolve(outcome); };
    try {
      const result = run(done);
      if (result && typeof result.then === "function") result.then(() => done("ok"), (e) => done(classify(e)));
      else if (result && typeof result.on === "function") {
        result.on("error", (e) => done(classify(e)));
        result.on("connect", () => { result.destroy?.(); done("ok"); });
        result.on("response", () => done("ok"));
      }
    } catch (error) {
      done(classify(error));
    }
  });
}

const server = http.createServer((_, res) => res.end("ok"));
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const port = server.address().port;

const URLS = [
  "http://192.0.2.1/",
  "https://192.0.2.1/",
  "http://3221225985/",
  "http://0300.0000.0002.0001/",
  "http://0xc0000201/",
  "https://[::ffff:192.0.2.1]/",
  "https://[::ffff:c000:201]/",
  "http://[2001:db8::1]/",
  "http://blocked.invalid/",
];

const cases = [];
for (const url of URLS) {
  cases.push([`fetch GET ${url}`, () => fetch(url)]);
  cases.push([`fetch POST ${url}`, () => fetch(url, { method: "POST", body: "{}" })]);
  cases.push([`${url.startsWith("https") ? "https" : "http"}.get ${url}`, () => (url.startsWith("https") ? https : http).get(url)]);
}
cases.push(
  ["https.request {hostname:192.0.2.1, POST}", () => https.request({ hostname: "192.0.2.1", method: "POST", path: "/" })],
  ["http2.connect https://[::ffff:c000:201]", () => http2.connect("https://[::ffff:c000:201]")],
  ["tls.connect {host:192.0.2.1}", () => tls.connect({ host: "192.0.2.1", port: 443 })],
  ["net.connect(443, ::ffff:c000:201)", () => net.connect(443, "::ffff:c000:201")],
  ["net.connect(443, 2001:db8::1)", () => net.connect(443, "2001:db8::1")],
  ["net.connect({host:3221225985})", () => net.connect({ host: "3221225985", port: 80 })],
  ["net.createConnection({host:blocked.invalid})", () => net.createConnection({ host: "blocked.invalid", port: 80 })],
  ["socket.connect via allowed name resolving to TEST-NET", () => net.connect({ host: "localhost", port: 80, lookup: (h, o, cb) => cb(null, "192.0.2.1", 4) })],
  ["dns.lookup blocked.invalid", (done) => dns.lookup("blocked.invalid", (e) => done(e ? classify(e) : "ok"))],
  ["dns.promises.lookup blocked.invalid", () => dns.promises.lookup("blocked.invalid")],
  ["dns.resolve4 blocked.invalid", (done) => dns.resolve4("blocked.invalid", (e) => done(e ? classify(e) : "ok"))],
  ["dns.Resolver().resolve4 blocked.invalid", (done) => new dns.Resolver().resolve4("blocked.invalid", (e) => done(e ? classify(e) : "ok"))],
  ["dns.promises.Resolver().resolve4 blocked.invalid", () => new dns.promises.Resolver().resolve4("blocked.invalid")],
  ["dns.reverse 192.0.2.1", (done) => dns.reverse("192.0.2.1", (e) => done(e ? classify(e) : "ok"))],
  ["dns.lookupService 192.0.2.1", (done) => dns.lookupService("192.0.2.1", 80, (e) => done(e ? classify(e) : "ok"))],
  ["dgram.createSocket udp4 send 192.0.2.1", () => { const socket = dgram.createSocket("udp4"); socket.send("x", 53, "192.0.2.1"); return socket; }],
  ["new dgram.Socket('udp4') send 192.0.2.1", () => { const socket = new dgram.Socket("udp4"); socket.send("x", 53, "192.0.2.1"); return socket; }],
  ["dns.promises.reverse 192.0.2.1", () => dns.promises.reverse("192.0.2.1")],
  ["worker_threads.Worker fetch 192.0.2.1", () => new workerThreads.Worker("fetch('http://192.0.2.1/')", { eval: true })],
  /* UZCURE_NETWORK_ALLOW holds "o5-allowed.invalid" in this run: a host is
     admitted only as a whole normalised name, so a substring, a suffix, a
     different label or a URL-shaped value must all be refused. */
  ["allowlist substring: dns.lookup o5-allowed.invalid.evil.invalid", (done) => dns.lookup("o5-allowed.invalid.evil.invalid", (e) => done(e ? classify(e) : "NOT REFUSED"))],
  ["allowlist prefix: dns.lookup evilo5-allowed.invalid", (done) => dns.lookup("evilo5-allowed.invalid", (e) => done(e ? classify(e) : "NOT REFUSED"))],
  ["allowlist url-shaped: dns.resolve4 https://o5-allowed.invalid/", (done) => dns.resolve4("https://o5-allowed.invalid/", (e) => done(e ? classify(e) : "NOT REFUSED"))],
  ["allowlist url-shaped: Resolver.resolve4 https://o5-allowed.invalid/", (done) => new dns.Resolver().resolve4("https://o5-allowed.invalid/", (e) => done(e ? classify(e) : "NOT REFUSED"))],
  ["allowlist substring: promises.Resolver.resolve4 o5-allowed.invalid.evil.invalid", () => new dns.promises.Resolver().resolve4("o5-allowed.invalid.evil.invalid")],
  ["allowlist substring: dns.promises.lookup o5-allowed.invalid.evil.invalid", () => dns.promises.lookup("o5-allowed.invalid.evil.invalid")],
  ["allowlist: lookupService of a reserved IP", (done) => dns.lookupService("192.0.2.1", 443, (e) => done(e ? classify(e) : "NOT REFUSED"))],
  ["allowlist: connect to o5-allowed.invalid.evil.invalid", () => net.connect({ host: "o5-allowed.invalid.evil.invalid", port: 443 })],
  ["control: fetch 127.0.0.1", () => fetch(`http://127.0.0.1:${port}/`).then((r) => r.text())],
  ["control: http.get localhost", (done) => http.get(`http://localhost:${port}/`, (res) => { res.resume(); done("ok"); }).on("error", (e) => done(classify(e)))],
);

const results = {};
for (const [name, run] of cases) results[name] = await attempt(run);
server.close();
console.log(JSON.stringify(results));
process.exit(0);
