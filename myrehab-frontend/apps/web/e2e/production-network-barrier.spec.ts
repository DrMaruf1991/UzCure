/**
 * Recurrence barrier for the DEFAULT-DENY network barrier
 * (scripts/lib/production-barrier.mjs; incidents 1 and 2).
 *
 * This file names no live-site host or address. It uses only reserved
 * addresses — 192.0.2.1 (TEST-NET-1) in dotted, integer, octal, hex and
 * IPv4-mapped IPv6 forms, 2001:db8::1 (documentation) — and `.invalid` names.
 *
 * Node: the cases run in a child process (e2e/fixtures/network-barrier-child.mjs)
 * where a default-deny SOCKET/DNS TRAP is installed BEFORE the barrier. Each
 * case must be stopped by the barrier; a barrier regression is stopped by the
 * trap (the test fails, no packet leaves). O5_BARRIER_MODULE points the child
 * at a mutated copy for the mutation proof.
 *
 * Browser: reserved literals in every form must fail at the dead local proxy;
 * loopback must still load.
 */
import { spawnSync } from "node:child_process";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { pathToFileURL } from "node:url";

import { expect, test } from "@playwright/test";

import type { BrowserContext } from "@playwright/test";

import { BARRIER_MESSAGE, DEPLOY_VERIFY, LIVE_READ, LIVE_SITE_SOURCE, guardLiveReadOnly, liveReadSession, liveReadSessionEnvName } from "./support/production-barrier";

test.skip(LIVE_READ || DEPLOY_VERIFY, "the barrier is deliberately widened in a LIVE-READ or CI deploy-verify run");

const root = process.cwd();

/* The child is given ONE allowlist member so its hostile cases (substring,
   prefix, sub-domain, URL-shaped) are asked against a real member. */
function runChild(extra: Record<string, string>) {
  const env = { ...process.env, UZCURE_LIVE_READ: "", UZCURE_NETWORK_ALLOW: "o5-allowed.invalid", UZCURE_DEPLOY_VERIFY: "", GITHUB_ACTIONS: "", ...extra } as NodeJS.ProcessEnv;
  return spawnSync(process.execPath, ["e2e/fixtures/network-barrier-child.mjs"], { cwd: root, env, encoding: "utf8", timeout: 180_000 });
}

function expectAllRefused(child: ReturnType<typeof runChild>) {
  expect(child.status, child.stderr).toBe(0);
  const results = JSON.parse(child.stdout.trim().split("\n").pop() ?? "{}") as Record<string, string>;
  const cases = Object.entries(results);
  expect(cases.length).toBeGreaterThanOrEqual(50);
  const wrong = cases.filter(([name, outcome]) => (name.startsWith("control:") ? outcome !== "ok" : outcome !== "barrier"));
  expect(wrong, "cases not stopped by the barrier (\"trap\" = barrier failure caught before any packet)").toEqual([]);
}

test.describe("Node: default-deny at socket, DNS, fetch, http(s), http2 and tls", () => {
  test("every reserved non-loopback target is refused by the barrier; loopback works", () => {
    expectAllRefused(runChild({}));
  });

  test("UZCURE_DEPLOY_VERIFY=1 outside GitHub Actions is refused before anything runs", () => {
    const child = runChild({ UZCURE_DEPLOY_VERIFY: "1", GITHUB_ACTIONS: "" });
    expect(child.status).not.toBe(0);
    expect(child.stderr).toContain(`${BARRIER_MESSAGE}: UZCURE_DEPLOY_VERIFY=1 refused outside GitHub Actions`);
    expect(child.stdout).not.toContain("control:");
  });

  test("deploy-verify mode still refuses every IP literal and non-live name", () => {
    expectAllRefused(runChild({ UZCURE_DEPLOY_VERIFY: "1", GITHUB_ACTIONS: "true" }));
  });

  test("Playwright's request fixture is refused", async ({ request }) => {
    await expect(request.get("https://192.0.2.1/"), "APIRequestContext reaches Node's http stack").rejects.toThrow(BARRIER_MESSAGE);
    await expect(request.get("http://o5-probe.invalid/")).rejects.toThrow(BARRIER_MESSAGE);
  });

  test("an allowlist member is matched as a whole host, never by substring, suffix or URL", () => {
    const script = `import { isAllowedHost } from ${JSON.stringify(pathToFileURL(join(root, "scripts/lib/production-barrier.mjs")).href)};
      console.log(JSON.stringify(Object.fromEntries(process.argv.slice(1).map((host) => [host, isAllowedHost(host)]))));`;
    const hosts = [
      "o5-allowed.invalid", "O5-Allowed.INVALID", "o5-allowed.invalid.",
      "o5-allowed.invalid.evil.invalid", "evilo5-allowed.invalid", "o5-allowed.invalidx",
      "sub.o5-allowed.invalid", "https://o5-allowed.invalid/", "o5-allowed.invalid:443",
      "192.0.2.1", "[::ffff:c000:201]", "2001:db8::1", "3221225985", "other.invalid",
      "127.0.0.1", "localhost", "a.localhost",
    ];
    const child = spawnSync(process.execPath, ["--input-type=module", "-e", script, "--", ...hosts], {
      cwd: root,
      env: { ...process.env, UZCURE_NETWORK_ALLOW: "o5-allowed.invalid", UZCURE_LIVE_READ: "", UZCURE_DEPLOY_VERIFY: "", GITHUB_ACTIONS: "" } as NodeJS.ProcessEnv,
      encoding: "utf8",
      timeout: 60_000,
    });
    expect(child.status, child.stderr).toBe(0);
    expect(JSON.parse(child.stdout.trim())).toEqual({
      // the member itself, case-insensitive, trailing dot is the same host
      "o5-allowed.invalid": true,
      "O5-Allowed.INVALID": true,
      "o5-allowed.invalid.": true,
      // loopback is always allowed
      "127.0.0.1": true,
      localhost: true,
      "a.localhost": true,
      // nothing that merely contains, extends or wraps the member
      "o5-allowed.invalid.evil.invalid": false,
      "evilo5-allowed.invalid": false,
      "o5-allowed.invalidx": false,
      "sub.o5-allowed.invalid": false,
      "https://o5-allowed.invalid/": false,
      "o5-allowed.invalid:443": false,
      // reserved literals in every form, and an unrelated name
      "192.0.2.1": false,
      "[::ffff:c000:201]": false,
      "2001:db8::1": false,
      "3221225985": false,
      "other.invalid": false,
    });
  });
});

test.describe("Chrome: a dead local proxy for everything but loopback", () => {
  const RESERVED = [
    "http://192.0.2.1/",
    "http://3221225985/",
    "http://0xc0000201/",
    "http://[::ffff:192.0.2.1]/",
    "http://[::ffff:c000:201]/",
    "http://[2001:db8::1]/",
    "http://blocked.invalid/",
  ];

  test("reserved literals in every form fail at the proxy; loopback loads", async ({ page, browser }) => {
    for (const url of RESERVED) {
      const outcome = await page.goto(url, { timeout: 15_000 }).then(() => "loaded", (error: Error) => error.message);
      expect(outcome, url).toContain("ERR_PROXY_CONNECTION_FAILED");
    }
    const context = await browser.newContext();
    const other = await context.newPage();
    const second = await other.goto("http://[::ffff:c000:201]/", { timeout: 15_000 }).then(() => "loaded", (error: Error) => error.message);
    expect(second, "a second context is covered").toContain("ERR_PROXY_CONNECTION_FAILED");
    await context.close();

    const local = await page.goto("/login");
    expect(local?.status(), "loopback bypasses the proxy").toBe(200);
    const fromPage = await page.evaluate(async () => {
      try {
        await fetch("http://[::ffff:c000:201]/x", { method: "POST", body: "{}", mode: "no-cors" });
        return "sent";
      } catch (error) {
        return String(error);
      }
    });
    expect(fromPage).not.toBe("sent");
  });
});

test.describe("no default API base, and no unguarded launcher", () => {
  const walk = (dir: string): string[] =>
    readdirSync(dir).flatMap((name) => {
      const path = join(dir, name);
      if (["node_modules", "test-results", "playwright-report"].includes(name) || name.startsWith(".")) return [];
      return statSync(path).isDirectory() ? walk(path) : [path];
    });
  const rel = (file: string) => relative(root, file).replaceAll("\\", "/");
  const code = (file: string) => readFileSync(file, "utf8").replace(/\/\*[\s\S]*?\*\//g, (c) => c.replace(/[^\n]/g, ""));

  test("configs and specs carry no `??`/`||` live-site default, direct fetch or navigation", () => {
    const domain = String.raw`https?:\/\/(?:[a-z0-9-]+\.)*${LIVE_SITE_SOURCE}`;
    const patterns = [
      new RegExp(String.raw`\?\?\s*\(?\s*["'\`]${domain}`, "i"),
      new RegExp(String.raw`\|\|\s*["'\`]${domain}`, "i"),
      new RegExp(String.raw`fetch\(\s*["'\`]${domain}`, "i"),
      new RegExp(String.raw`goto\(\s*["'\`]${domain}`, "i"),
    ];
    const files = [...readdirSync(root).filter((f) => /^playwright.*\.config\.ts$/.test(f)).map((f) => join(root, f)), ...walk(join(root, "e2e")).filter((f) => /\.(ts|js|mjs|cjs)$/.test(f))];
    const offenders = files.flatMap((file) =>
      code(file)
        .split("\n")
        .map((line, index) => ({ line, index }))
        .filter(({ line }) => !/^\s*(\*|\/\/)/.test(line) && patterns.some((p) => p.test(line)))
        .map(({ line, index }) => `${rel(file)}:${index + 1}: ${line.trim().slice(0, 140)}`),
    );
    expect(offenders).toEqual([]);
  });

  test("every script or launcher that can reach the network installs the barrier", () => {
    const network = /chromium\.launch|firefox\.launch|webkit\.launch|launchPersistentContext|connectOverCDP|\bfetch\(|https?\.(request|get)\(|net\.connect|tls\.connect|http2\.connect/;
    const candidates = walk(root).filter((f) => /\.(mjs|cjs|js)$/.test(f) && !rel(f).startsWith("e2e/") && !rel(f).startsWith("src/") && !rel(f).startsWith("public/") && rel(f) !== "scripts/lib/production-barrier.mjs" && !/(^|\/)(next|eslint|postcss)\.config/.test(rel(f)));
    const unguarded = candidates.filter((f) => network.test(code(f)) && !/installNodeBarrier\(\)/.test(code(f))).map(rel);
    const unargued = candidates.filter((f) => /chromium\.launch\(\{(?![^}]*browserBarrierArgs\(\))/.test(code(f))).map(rel);
    expect({ unguarded, unargued }).toEqual({ unguarded: [], unargued: [] });
    const python = walk(root).filter((f) => f.endsWith(".py") && /playwright|urllib|requests/.test(readFileSync(f, "utf8")) && !/network barrier \(default-deny\)/.test(readFileSync(f, "utf8"))).map(rel);
    expect(python, "python probes carry the same refusal").toEqual([]);
  });

  const listWith = (env: Record<string, string | undefined>) => {
    const childEnv = {} as NodeJS.ProcessEnv;
    for (const [key, value] of Object.entries({ ...process.env, ...env })) if (value !== undefined) childEnv[key] = value;
    const result = spawnSync(process.execPath, ["node_modules/@playwright/test/cli.js", "test", "--list", "e2e/production-network-barrier.spec.ts"], { cwd: root, env: childEnv, encoding: "utf8", timeout: 120_000 });
    return `${result.stdout}\n${result.stderr}`;
  };

  test("a local Playwright run with UZCURE_DEPLOY_VERIFY=1 refuses to load", () => {
    expect(listWith({ UZCURE_DEPLOY_VERIFY: "1", GITHUB_ACTIONS: "", NEXT_PUBLIC_API_BASE_URL: "http://127.0.0.1:8123/api" })).toContain(`${BARRIER_MESSAGE}: UZCURE_DEPLOY_VERIFY=1 refused outside GitHub Actions`);
  });

  test("a run without NEXT_PUBLIC_API_BASE_URL refuses to load", () => {
    expect(listWith({ NEXT_PUBLIC_API_BASE_URL: undefined, UZCURE_LIVE_READ: undefined })).toContain(`${BARRIER_MESSAGE}: NEXT_PUBLIC_API_BASE_URL is not set`);
  });

  test("a non-loopback API base refuses to load, in any literal form", () => {
    for (const base of ["https://192.0.2.1/api", "https://[::ffff:c000:201]/api", "http://3221225985/api", "https://api.example.invalid/api"]) {
      expect(listWith({ NEXT_PUBLIC_API_BASE_URL: base, PLAYWRIGHT_BASE_URL: "", UZCURE_LIVE_READ: undefined, UZCURE_NETWORK_ALLOW: undefined }), base).toContain(`${BARRIER_MESSAGE}: API base`);
    }
  });
});

/* ---------------------------------------------------------------------------
 * The LIVE-READ sign-in contract (external review finding 1).
 *
 * guardLiveReadOnly aborts EVERY non-GET request to the live site, including a
 * probe's own POST /auth/workspace-access. A live suite that signs itself in
 * can therefore never run: unset UZCURE_LIVE_READ and it skips, set it and it
 * aborts its own sign-in. The guard is NOT widened; instead live suites read an
 * integrator-exported read-only storageState (UZCURE_LIVE_READ_SESSION_*).
 *
 * No network here: the guard's own predicate and handler are exercised against
 * a recorded route, and the live host is assembled from LIVE_SITE_SOURCE so no
 * live name is written in this file.
 * ------------------------------------------------------------------------- */
test.describe("LIVE-READ probes never sign themselves in", () => {
  const liveHost = `api.${LIVE_SITE_SOURCE.replaceAll("\\", "")}`;
  const walk = (dir: string): string[] =>
    readdirSync(dir).flatMap((name) => {
      const path = join(dir, name);
      if (["node_modules", "test-results", "playwright-report"].includes(name) || name.startsWith(".")) return [];
      return statSync(path).isDirectory() ? walk(path) : [path];
    });
  const rel = (file: string) => relative(root, file).replaceAll("\\", "/");

  /** Record what guardLiveReadOnly installs, without a browser. */
  async function recordGuard() {
    let predicate: ((url: URL) => boolean) | undefined;
    let handler: ((route: unknown) => unknown) | undefined;
    const target = {
      route: async (p: (url: URL) => boolean, h: (route: unknown) => unknown) => {
        predicate = p;
        handler = h;
      },
    };
    await guardLiveReadOnly(target as unknown as BrowserContext);
    expect(predicate, "guardLiveReadOnly must install a route").toBeTruthy();
    return async (method: string, url: string) => {
      const matched = predicate!(new URL(url));
      if (!matched) return "not-routed";
      let outcome = "none";
      await handler!({
        request: () => ({ method: () => method }),
        abort: async (reason: string) => { outcome = `abort:${reason}`; },
        continue: async () => { outcome = "continue"; },
      });
      return outcome;
    };
  }

  test("the guard aborts a probe's own sign-in POST and passes reads", async () => {
    const act = await recordGuard();
    expect(await act("POST", `https://${liveHost}/api/auth/workspace-access`)).toBe("abort:blockedbyclient");
    expect(await act("GET", `https://${liveHost}/api/inbox/`)).toBe("continue");
    expect(await act("HEAD", `https://${liveHost}/`)).toBe("continue");
    expect(await act("POST", "http://127.0.0.1:3205/api/auth/workspace-access")).toBe("not-routed");
  });

  test("no live suite signs itself in, so no live suite blocks itself", () => {
    const signIn = /auth\/workspace-access|method:\s*["'`]POST["'`]|loginDoctor/;
    const files = walk(join(root, "e2e")).filter((f) => /\.(ts|mjs)$/.test(f) && /(^|\/)(live-|mandate\/)/.test(rel(f)));
    expect(files.length, "the live suites must be found").toBeGreaterThan(3);
    const offenders = files.flatMap((file) =>
      readFileSync(file, "utf8")
        .split("\n")
        .map((line, index) => ({ line, index }))
        .filter(({ line }) => !/^\s*(\*|\/\/|\/\*)/.test(line) && signIn.test(line))
        .map(({ line, index }) => `${rel(file)}:${index + 1}: ${line.trim().slice(0, 140)}`),
    );
    expect(offenders, "a LIVE-READ probe may not open its own session; use UZCURE_LIVE_READ_SESSION_*").toEqual([]);
  });

  test("a named session file that does not exist is refused, never run unauthenticated", () => {
    const name = liveReadSessionEnvName("doctor", "uz-Cyrl");
    expect(name).toBe("UZCURE_LIVE_READ_SESSION_DOCTOR_UZ_CYRL");
    const previous = process.env[name];
    process.env[name] = join(root, "e2e", "fixtures", "o5-absent-session.invalid.json");
    try {
      let message = "";
      try { liveReadSession("doctor", "uz-Cyrl"); } catch (error) { message = String((error as Error).message); }
      expect(message).toContain(BARRIER_MESSAGE);
      expect(message).toContain("does not exist");
    } finally {
      if (previous === undefined) delete process.env[name]; else process.env[name] = previous;
    }
  });
});
