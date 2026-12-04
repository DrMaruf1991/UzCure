/**
 * NETWORK BARRIER — DEFAULT-DENY. The one policy for every test, probe and
 * verification script in this app (plain Node scripts import this file; the
 * Playwright configs reach it through e2e/support/production-barrier.ts).
 *
 * WHY DEFAULT-DENY. Incident 1: a spec defaulted to the live API and opened
 * sessions there. Incident 2: with a NAME/ADDRESS denylist in place, an
 * IPv4-mapped IPv6 literal normalised to a hex form the list did not recognise,
 * and Node completed two TLS handshakes to the live server. A denylist cannot
 * be complete (mapped/compat IPv6, integer, octal and hex IPv4 forms, new
 * addresses, names that resolve there). Tests and scripts never need the
 * internet, so only these may be reached:
 *   - loopback: 127.0.0.0/8, ::1 (and IPv4-mapped loopback), `localhost`,
 *     `*.localhost`;
 *   - exact hosts listed in UZCURE_NETWORK_ALLOW (comma-separated; empty by
 *     default), e.g. an isolated preview host named by the integrator;
 *   - under UZCURE_LIVE_READ=1 only: the live site's DNS NAMES (never a raw IP),
 *     for GET/HEAD only where the method is visible (fetch, http, https);
 *   - under UZCURE_DEPLOY_VERIFY=1 only, and only when GITHUB_ACTIONS=true: the
 *     live site's DNS NAMES (never a raw IP) with any method. This is the
 *     post-deployment verification of an already-deployed artifact in CI
 *     (ci.yml preview-deploy), whose sign-in checks POST. Outside GitHub
 *     Actions UZCURE_DEPLOY_VERIFY=1 is REFUSED: installNodeBarrier() and the
 *     Playwright config throw, so a local run cannot use it by accident.
 *     GITHUB_ACTIONS is an environment variable, not an identity: this gate
 *     prevents accidents, it does not stop someone who sets both on purpose.
 *
 * WHERE IT IS ENFORCED (Node, once installNodeBarrier() ran in the process)
 *   1. net.Socket.prototype.connect — the choke point every TCP client reaches
 *      (fetch/undici, http, https, http2, tls, net). The target host is checked
 *      before connecting; for a name, a guarding `lookup` is injected so every
 *      RESOLVED address is checked before the socket connects. Local IPC paths
 *      (Unix sockets, Windows named pipes) are allowed.
 *   2. dns.lookup, dns.promises.lookup, dns.resolve* / dns.promises.resolve*,
 *      dns.reverse, dns.lookupService, and the same methods on dns.Resolver and
 *      dns.promises.Resolver instances: a disallowed name or address is refused
 *      before any DNS query; lookup results of allowed names are checked.
 *   4. worker_threads.Worker and dgram.createSocket are refused outright: a
 *      worker thread does not inherit this barrier, and tests need no UDP.
 *   3. fetch, http/https request/get, http2.connect, tls.connect: early refusal
 *      with this message (fetch rejects), and the LIVE_READ method rule.
 *   Chrome, when launched with browserBarrierArgs(): every request goes to a
 *   dead local proxy (127.0.0.1:9) except loopback, so names and IP literals in
 *   any form fail; resolver rules are a second layer. Under LIVE_READ the live
 *   site's names bypass the proxy; IP literals still do not.
 *
 * NOT COVERED — do not rely on this module for these
 *   - A process that never imports it (the census in
 *     e2e/production-network-barrier.spec.ts fails for a network-capable script
 *     without installNodeBarrier()), and child processes (their own Node, curl,
 *     Python, the Next build under Playwright's webServer).
 *   - Native addons, child processes, and sockets opened before install.
 *   - A browser not launched with browserBarrierArgs().
 *   - WebRTC and other UDP from a PAGE: Chrome's proxy applies to HTTP(S) and
 *     WebSocket, not to WebRTC/UDP, and the resolver rules do not stop an IP
 *     literal. No test in this repository uses WebRTC.
 *   - Under UZCURE_LIVE_READ=1 a browser non-GET is blocked only where a spec
 *     calls guardLiveReadOnly(); UZCURE_NETWORK_ALLOW hosts are trusted as given.
 */

/* process.getBuiltinModule (Node >= 22.3) instead of import/createRequire: this
   file is loaded as native ESM by scripts and transpiled to CommonJS by the
   Playwright config loader, and must patch the SAME module objects in both. */
const builtin = (name) => process.getBuiltinModule(name);

export const BARRIER_MESSAGE = "UzCure network barrier (default-deny)";
export const LIVE_READ = process.env.UZCURE_LIVE_READ === "1";
const DEPLOY_VERIFY_REQUESTED = process.env.UZCURE_DEPLOY_VERIFY === "1";
const IN_GITHUB_ACTIONS = process.env.GITHUB_ACTIONS === "true";
/** Post-deployment verification in CI: live-site names, any method. Never outside GitHub Actions. */
export const DEPLOY_VERIFY = DEPLOY_VERIFY_REQUESTED && IN_GITHUB_ACTIONS;
/** The live site's names are reachable in these two modes only. */
const LIVE_NAMES_ALLOWED = LIVE_READ || DEPLOY_VERIFY;

/** Throws when UZCURE_DEPLOY_VERIFY=1 is set outside GitHub Actions. */
export function assertDeployVerifyContext() {
  if (DEPLOY_VERIFY_REQUESTED && !IN_GITHUB_ACTIONS) {
    const error = new Error(`${BARRIER_MESSAGE}: UZCURE_DEPLOY_VERIFY=1 refused outside GitHub Actions (GITHUB_ACTIONS is not "true"). It exists only for the CI post-deployment verification steps; local runs use the isolated stack.`);
    error.code = "UZCURE_NETWORK_BARRIER";
    throw error;
  }
}
export const BARRIER_SENTINEL_HOST = "uzcure-barrier-sentinel.invalid";
export const DEAD_PROXY = "http://127.0.0.1:9";

/* The live site's names, reachable only under UZCURE_LIVE_READ=1. Assembled so
   a scan for the literal in tests does not match this policy file. */
const LIVE_SITE = ["uzcure", "com"].join(".");
/** Regex source for the live site domain, for source scans (no literal needed). */
export const LIVE_SITE_SOURCE = LIVE_SITE.replace(".", "\\.");
export const LIVE_SITE_PATTERN = new RegExp(`(^|\\.)${LIVE_SITE_SOURCE}\\.?$`, "i");

const ALLOW = new Set(
  (process.env.UZCURE_NETWORK_ALLOW ?? "")
    .split(",")
    .map((entry) => entry.trim().toLowerCase().replace(/^\[|\]$/g, ""))
    .filter(Boolean),
);

/** Parse an IPv6 literal into 16 bytes, or null. Handles "::" and an IPv4 tail. */
function ipv6Bytes(input) {
  let text = input.toLowerCase().replace(/^\[|\]$/g, "").replace(/%.*$/, "");
  let tail = [];
  const v4 = text.match(/(\d+)\.(\d+)\.(\d+)\.(\d+)$/);
  if (v4) {
    tail = v4.slice(1).map(Number);
    if (tail.some((n) => n > 255)) return null;
    text = text.slice(0, -v4[0].length) + "0:0";
  }
  const halves = text.split("::");
  if (halves.length > 2) return null;
  const head = halves[0] ? halves[0].split(":") : [];
  const rest = halves.length === 2 && halves[1] ? halves[1].split(":") : [];
  const fill = halves.length === 2 ? 8 - head.length - rest.length : 0;
  if (fill < 0) return null;
  const groups = [...head, ...Array(fill).fill("0"), ...rest];
  if (groups.length !== 8 || groups.some((g) => !/^[0-9a-f]{1,4}$/.test(g))) return null;
  const bytes = groups.flatMap((g) => [parseInt(g, 16) >> 8, parseInt(g, 16) & 255]);
  if (tail.length) bytes.splice(12, 4, ...tail);
  return bytes;
}

/** Is this literal IP address (either family) a loopback address? */
export function isLoopbackAddress(address) {
  const net = builtin("node:net");
  const bare = String(address).replace(/^\[|\]$/g, "");
  if (net.isIPv4(bare)) return bare.split(".")[0] === "127";
  if (net.isIPv6(bare)) {
    const b = ipv6Bytes(bare);
    if (!b) return false;
    const zero = (from, to) => b.slice(from, to).every((x) => x === 0);
    if (zero(0, 15) && b[15] === 1) return true; // ::1
    if (zero(0, 10) && b[10] === 0xff && b[11] === 0xff && b[12] === 127) return true; // ::ffff:127.x.y.z
    return false;
  }
  return false;
}

const normalise = (host) => String(host).trim().toLowerCase().replace(/^\[|\]$/g, "").replace(/\.$/, "");

/** May a connection be opened to this host as written (name or literal)? */
export function isAllowedHost(host) {
  if (typeof host !== "string" || !host.trim()) return false;
  const net = builtin("node:net");
  const bare = normalise(host);
  if (net.isIP(bare)) return isLoopbackAddress(bare) || ALLOW.has(bare);
  if (bare === "localhost" || bare.endsWith(".localhost") || ALLOW.has(bare)) return true;
  return LIVE_NAMES_ALLOWED && LIVE_SITE_PATTERN.test(bare);
}

/** May an address that `host` resolved to be connected to? */
function isAllowedResolution(host, address) {
  if (isLoopbackAddress(address)) return true;
  const bare = normalise(host);
  if (ALLOW.has(bare) || ALLOW.has(normalise(address))) return true;
  return LIVE_NAMES_ALLOWED && LIVE_SITE_PATTERN.test(bare);
}

/** @param {unknown} target @returns {string | null} */
export function hostOf(target) {
  try {
    if (typeof target === "string") return new URL(target).hostname;
    if (target instanceof URL) return target.hostname;
    if (target && typeof target === "object") {
      const t = /** @type {{url?: unknown, hostname?: unknown, host?: unknown}} */ (target);
      if (typeof t.url === "string") return new URL(t.url).hostname;
      if (typeof t.hostname === "string") return t.hostname;
      if (typeof t.host === "string") return t.host.replace(/:\d+$/, "");
    }
  } catch {
    /* not a URL */
  }
  return null;
}

function denied(host, what) {
  const error = new Error(`${BARRIER_MESSAGE}: ${what} ${host} refused. Only loopback${ALLOW.size ? ` and UZCURE_NETWORK_ALLOW (${[...ALLOW].join(", ")})` : ""} may be reached from tests and scripts; UZCURE_LIVE_READ=1 allows integrator-named GET-only probes of the live site by name.`);
  error.code = "UZCURE_NETWORK_BARRIER";
  return error;
}

/** @returns {never} */
export function refuse(host, what) {
  throw denied(host, what);
}

/** Request-level check: host policy plus the LIVE_READ method rule. */
function checkRequest(host, method) {
  if (host === null) return;
  const verb = (method ?? "GET").toUpperCase();
  if (!isAllowedHost(host)) refuse(host, verb);
  if (LIVE_READ && !DEPLOY_VERIFY && LIVE_SITE_PATTERN.test(normalise(host)) && verb !== "GET" && verb !== "HEAD") refuse(host, verb);
}

/** Refuse a URL given on a command line or in the environment unless allowed. */
export function refuseProductionUrl(value, label = "target") {
  if (!value) return value;
  const host = hostOf(value);
  if (host !== null && !isAllowedHost(host)) refuse(host, label);
  return value;
}

export function browserBarrierArgs() {
  const bypass = ["<-loopback>", "127.0.0.1", "localhost", "*.localhost", "[::1]", ...[...ALLOW].map((h) => (h.includes(":") ? `[${h}]` : h))];
  if (LIVE_NAMES_ALLOWED) bypass.push(LIVE_SITE, `*.${LIVE_SITE}`);
  const args = [`--proxy-server=${DEAD_PROXY}`, `--proxy-bypass-list=${bypass.join(";")}`];
  /* A host the integrator NAMES in UZCURE_NETWORK_ALLOW (an isolated staging
     host such as staging.uzcure.com) is excluded from the NOTFOUND mapping;
     before this, the wildcard made every named *.uzcure.com staging host
     unresolvable in Chrome, so no real-browser staging run was possible.
     Production names stay NOTFOUND unless they are named themselves. */
  const exclude = [...ALLOW].filter((h) => !h.includes(":") && LIVE_SITE_PATTERN.test(h)).map((h) => `EXCLUDE ${h}`);
  if (!LIVE_NAMES_ALLOWED) args.push(`--host-resolver-rules=${[...exclude, `MAP ${LIVE_SITE} ~NOTFOUND`, `MAP *.${LIVE_SITE} ~NOTFOUND`, `MAP ${BARRIER_SENTINEL_HOST} 127.0.0.1:9`].join(", ")}`);
  return args;
}

const INSTALLED = Symbol.for("uzcure.networkBarrier");

export function installNodeBarrier() {
  assertDeployVerifyContext();
  if (globalThis[INSTALLED]) return;
  globalThis[INSTALLED] = true;
  const net = builtin("node:net");
  const dns = builtin("node:dns");

  /* ---- 1. the socket choke point ---- */
  const originalLookup = dns.lookup;
  const guardLookup = (host, underlying) => (hostname, options, callback) => {
    const cb = typeof options === "function" ? options : callback;
    const opts = typeof options === "function" ? {} : (options ?? {});
    if (!isAllowedHost(hostname)) return process.nextTick(cb, denied(hostname, "lookup of"));
    return (underlying ?? originalLookup)(hostname, opts, (error, address, family) => {
      if (error) return cb(error);
      const list = Array.isArray(address) ? address.map((a) => a.address) : [address];
      const bad = list.find((a) => !isAllowedResolution(host, a));
      if (bad) return cb(denied(`${hostname} -> ${bad}`, "connection to"));
      return cb(null, address, family);
    });
  };
  const originalConnect = net.Socket.prototype.connect;
  net.Socket.prototype.connect = function barrierConnect(...args) {
    const first = Array.isArray(args[0]) ? args[0][0] : args[0];
    if (first && typeof first === "object" && !(first instanceof URL)) {
      if (typeof first.path === "string") return originalConnect.apply(this, args); // local IPC
      const host = typeof first.host === "string" && first.host ? first.host : "localhost";
      const bare = host.replace(/^\[|\]$/g, "");
      if (!isAllowedHost(bare)) throw denied(bare, "socket to");
      if (!net.isIP(bare)) first.lookup = guardLookup(bare, first.lookup);
      return originalConnect.apply(this, args);
    }
    if (typeof first === "string" && !/^\d+$/.test(first)) return originalConnect.apply(this, args); // connect(path)
    const host = typeof args[1] === "string" ? args[1] : "localhost";
    const bare = host.replace(/^\[|\]$/g, "");
    if (!isAllowedHost(bare)) throw denied(bare, "socket to");
    const callback = args.find((a) => typeof a === "function");
    const options = { port: Number(first), host: bare, ...(net.isIP(bare) ? {} : { lookup: guardLookup(bare) }) };
    return callback ? originalConnect.call(this, options, callback) : originalConnect.call(this, options);
  };

  /* ---- 2. DNS ---- */
  dns.lookup = (hostname, options, callback) => guardLookup(hostname)(hostname, options, callback);
  const originalPromiseLookup = dns.promises.lookup;
  dns.promises.lookup = async (hostname, options = {}) => {
    if (!isAllowedHost(hostname)) throw denied(hostname, "lookup of");
    const result = await originalPromiseLookup(hostname, options);
    const list = Array.isArray(result) ? result.map((r) => r.address) : [result.address];
    const bad = list.find((a) => !isAllowedResolution(hostname, a));
    if (bad) throw denied(`${hostname} -> ${bad}`, "connection to");
    return result;
  };
  for (const target of [dns, dns.promises]) {
    for (const name of Object.keys(target).filter((n) => /^resolve/.test(n) && typeof target[n] === "function")) {
      const original = target[name];
      target[name] = function barrierResolve(hostname, ...rest) {
        if (!isAllowedHost(hostname)) {
          const error = denied(hostname, "DNS query for");
          if (target === dns.promises) return Promise.reject(error);
          const cb = rest.find((a) => typeof a === "function");
          if (cb) return process.nextTick(cb, error);
          throw error;
        }
        return original.call(this, hostname, ...rest);
      };
    }
  }

  const guardDnsMethods = (target, isPromise) => {
    for (const name of Object.getOwnPropertyNames(target).filter((n) => (/^resolve/.test(n) || n === "reverse") && typeof target[n] === "function")) {
      const original = target[name];
      target[name] = function barrierDns(hostname, ...rest) {
        if (!isAllowedHost(hostname)) {
          const error = denied(hostname, `DNS ${name} for`);
          if (isPromise) return Promise.reject(error);
          const cb = rest.find((a) => typeof a === "function");
          if (cb) return process.nextTick(cb, error);
          throw error;
        }
        return original.call(this, hostname, ...rest);
      };
    }
  };
  guardDnsMethods(dns.Resolver.prototype, false);
  guardDnsMethods(dns.promises.Resolver.prototype, true);
  if (typeof dns.reverse === "function") guardDnsMethods(dns, false);
  /* dns.promises.reverse is a separate function from dns.reverse and from the
     Resolver prototypes; without this it reached the resolver unchecked
     (external review, reproduced: only the test trap stopped it). */
  if (typeof dns.promises.reverse === "function") guardDnsMethods(dns.promises, true);
  const originalLookupService = dns.lookupService;
  dns.lookupService = (address, port, callback) => {
    if (!isAllowedHost(address)) return process.nextTick(callback, denied(address, "DNS lookupService for"));
    return originalLookupService(address, port, callback);
  };
  const originalPromiseLookupService = dns.promises.lookupService;
  dns.promises.lookupService = async (address, port) => {
    if (!isAllowedHost(address)) throw denied(address, "DNS lookupService for");
    return originalPromiseLookupService(address, port);
  };

  /* ---- 4. no unguarded execution contexts, no UDP ---- */
  const workers = builtin("node:worker_threads");
  const OriginalWorker = workers.Worker;
  workers.Worker = class BarrierRefusedWorker extends OriginalWorker {
    constructor() {
      throw denied("worker_threads.Worker", "creating");
    }
  };
  /* Both exported ways to make a UDP socket. Replacing only the factory left
     `new dgram.Socket("udp4").send(...)` working (external review, reproduced:
     only the test trap stopped it), and Chrome's proxy does not cover UDP. */
  const dgram = builtin("node:dgram");
  dgram.createSocket = () => {
    throw denied("dgram (UDP) socket", "creating a");
  };
  const OriginalDgramSocket = dgram.Socket;
  dgram.Socket = class BarrierRefusedDgramSocket extends OriginalDgramSocket {
    constructor() {
      throw denied("dgram (UDP) socket", "creating a");
    }
  };

  /* ---- 3. request-level early refusal and the LIVE_READ method rule ---- */
  const originalFetch = globalThis.fetch;
  if (typeof originalFetch === "function") {
    const guarded = (input, init) => {
      try {
        const method = init?.method ?? (input && typeof input === "object" && "method" in input ? input.method : undefined);
        checkRequest(hostOf(input), method);
      } catch (error) {
        return Promise.reject(error);
      }
      return originalFetch(input, init);
    };
    Object.defineProperty(guarded, "uzcureBarrier", { value: true });
    globalThis.fetch = guarded;
  }
  const firstObject = (args) => args.find((a) => a && typeof a === "object" && !(a instanceof URL));
  for (const mod of [builtin("node:http"), builtin("node:https")]) {
    const originalRequest = mod.request;
    const originalGet = mod.get;
    const hostOfArgs = (args) => hostOf(args[0]) ?? hostOf(args[1]) ?? (firstObject(args) ? "localhost" : null);
    mod.request = (...args) => {
      checkRequest(hostOfArgs(args), firstObject(args)?.method);
      return originalRequest(...args);
    };
    mod.get = (...args) => {
      checkRequest(hostOfArgs(args), "GET");
      return originalGet(...args);
    };
  }
  const http2 = builtin("node:http2");
  const originalHttp2Connect = http2.connect;
  http2.connect = (authority, ...rest) => {
    const host = hostOf(authority);
    if (host !== null && !isAllowedHost(host)) refuse(host, "http2 session to");
    return originalHttp2Connect(authority, ...rest);
  };
  const tls = builtin("node:tls");
  const originalTlsConnect = tls.connect;
  tls.connect = (...args) => {
    const first = args[0];
    const wrapsExisting = first && typeof first === "object" && (first.socket || typeof first.path === "string");
    const host = first && typeof first === "object" ? (first.host ?? "localhost") : typeof args[1] === "string" ? args[1] : "localhost";
    if (!wrapsExisting && !isAllowedHost(host)) refuse(host, "tls to");
    return originalTlsConnect(...args);
  };

  /* ESM `import { connect } from "node:net"` bindings follow the patched
     module objects only after this call. */
  builtin("node:module").syncBuiltinESMExports();
}
