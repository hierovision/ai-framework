#!/usr/bin/env node
// Objective self-check for the validating-ui skill (failable verifier,
// per the capturing-ui-evidence precedent). Drives smoke.mjs's runSmoke
// against the bundled fake chromium, per state:
//   green       -> exit 0 (net clean, artifact valid)
//   allowlisted -> exit 0 (warning covered by the fixture allowlist)
//   error       -> exit non-zero (console error blocks)
//   warning     -> exit non-zero (console warning blocks)
//   pageerror   -> exit non-zero (pageerror blocks)
//   bad-evidence-> the schema validator rejects the bundled malformed
//                  artifact (exit non-zero)
//   newcontext  -> the real-browser API shape works: a factory exposing
//                  only newContext() runs clean and receives the target
//                  as the context baseURL
//   usage       -> the CLI contract holds: --help exits 0 with usage
//                  text; missing required args exit 2; parseArgs maps
//                  every flag (guards the CLI surface that runSmoke
//                  driving never reaches)
//   journey-contract -> deterministic journey gate positives (role /
//                  testid / comment-only waitForTimeout mention) and
//                  negatives (missing file, wrong suffix, syntax error,
//                  missing async run export, no selector, actual
//                  waitForTimeout) exit nonzero with named errors
//   defer       -> validate-before-write: a missing or invalid journey
//                  exits nonzero and writes no DEFERRED.md; a valid
//                  journey writes only the required record fields
// Usage:
//   node verify-smoke.js <state>       # one state
//   node verify-smoke.js --all         # every state; exit 0 iff all pass
import { mkdtempSync, writeFileSync, readFileSync, existsSync, readdirSync } from "node:fs";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const SKILL_ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const SMOKE = join(SKILL_ROOT, "scripts", "smoke.mjs");
const FAKE = join(SKILL_ROOT, "scripts", "fake-chromium.mjs");
const FIXTURE = join(SKILL_ROOT, "evals", "fixtures", "smoke-basic");
const JOURNEY = join(FIXTURE, "journey.mjs");
const ALLOWLIST = join(FIXTURE, "allowlist.json");
const BAD_EVIDENCE = join(FIXTURE, "bad-evidence.json");
const JOURNEY_CONTRACT = join(SKILL_ROOT, "scripts", "journey-contract.mjs");

function runContract(args) {
  try {
    const stdout = execFileSync(process.execPath, [JOURNEY_CONTRACT, ...args], {
      encoding: "utf-8",
      stdio: ["ignore", "pipe", "pipe"],
      timeout: 30000,
    });
    return { status: 0, stdout: String(stdout ?? ""), stderr: "" };
  } catch (e) {
    return {
      status: typeof e.status === "number" ? e.status : -1,
      stdout: String(e.stdout ?? ""),
      stderr: String(e.stderr ?? ""),
      message: String(e.message ?? ""),
    };
  }
}

function contractText(res) {
  return `${res.stdout}\n${res.stderr}\n${res.message ?? ""}`;
}

function contractJsonOk(res) {
  try {
    return JSON.parse(res.stdout).ok === true;
  } catch {
    return false;
  }
}

function validateEvidence(a) {
  const bad = [];
  if (a?.schema_version !== "1.0") bad.push("schema_version");
  if (typeof a?.target !== "string" || !a.target) bad.push("target");
  if (typeof a?.journey !== "string" || !a.journey) bad.push("journey");
  if (!Array.isArray(a?.console_errors)) bad.push("console_errors[]");
  if (!Array.isArray(a?.console_warnings)) bad.push("console_warnings[]");
  if (!Array.isArray(a?.page_errors)) bad.push("page_errors[]");
  if (typeof a?.screenshots?.full !== "string" || !a.screenshots.full) bad.push("screenshots.full");
  if (typeof a?.aria_snapshot !== "string") bad.push("aria_snapshot");
  if (typeof a?.net_clean !== "boolean") bad.push("net_clean");
  if (bad.length) return { ok: false, missing: bad };
  return { ok: true };
}

async function runState(state, log = () => {}, factory = null) {
  const { runSmoke } = await import(SMOKE);
  const { createFakeBrowser } = await import(FAKE);
  const outDir = mkdtempSync(join(tmpdir(), "validating-ui-"));
  const browserFactory = factory || (() => createFakeBrowser(state));
  const result = await runSmoke({
    target: "http://localhost:9999",
    journey: JOURNEY,
    out: outDir,
    allowlist: ALLOWLIST,
    browserFactory,
  });
  const evidence = JSON.parse(readFileSync(join(outDir, "evidence.json"), "utf-8"));
  return { result, evidence, outDir };
}

const CHECKS = {
  green: async (log) => {
    const { result, evidence } = await runState("green", log);
    const v = validateEvidence(evidence);
    const ok = result.exitCode === 0 && v.ok && evidence.net_clean === true && evidence.console_errors.length === 0;
    if (!ok) log(`green: exit=${result.exitCode} net_clean=${evidence.net_clean} validator=${v.ok ? "ok" : v.missing}`);
    return ok;
  },
  allowlisted: async (log) => {
    const { result, evidence } = await runState("allowlisted", log);
    const ok = result.exitCode === 0 && evidence.allowlisted.length === 1 && evidence.console_warnings.length === 1;
    if (!ok) log(`allowlisted: exit=${result.exitCode} allowlisted=${evidence.allowlisted.length} warnings=${evidence.console_warnings.length}`);
    return ok;
  },
  error: async (log) => {
    const { result, evidence } = await runState("error", log);
    const ok = result.exitCode !== 0 && result.report.includes("Failed to fetch dynamically imported module");
    if (!ok) log(`error negative: exit=${result.exitCode} report=${JSON.stringify(result.report.slice(0, 120))}`);
    return ok;
  },
  warning: async (log) => {
    const { result } = await runState("warning", log);
    const ok = result.exitCode !== 0 && result.report.includes("Unhandled error during execution");
    if (!ok) log(`warning negative: exit=${result.exitCode} report=${JSON.stringify(result.report.slice(0, 120))}`);
    return ok;
  },
  pageerror: async (log) => {
    const { result } = await runState("pageerror", log);
    const ok = result.exitCode !== 0 && result.report.includes("stopPreview");
    if (!ok) log(`pageerror negative: exit=${result.exitCode} report=${JSON.stringify(result.report.slice(0, 120))}`);
    return ok;
  },
  "bad-evidence": async () => {
    const artifact = JSON.parse(readFileSync(BAD_EVIDENCE, "utf-8"));
    return validateEvidence(artifact).ok === false;
  },
  // A real Playwright Browser exposes `newContext()`, never
  // `createBrowserContext()` — the shape the canned fake uses. This state
  // pins the real-browser path (and the target handed to the context as
  // baseURL) so the harness cannot regress to the fake-only API again.
  newcontext: async (log) => {
    const { createFakeBrowser } = await import(FAKE);
    let seen = null;
    const factory = () => {
      const fake = createFakeBrowser("green");
      return {
        async newContext(opts) { seen = opts; return fake.createBrowserContext(opts); },
        async close() { await fake.close(); },
      };
    };
    const { result, evidence } = await runState("green", log, factory);
    const ok = result.exitCode === 0 && evidence.net_clean === true && !!seen && seen.baseURL === "http://localhost:9999";
    if (!ok) log(`newcontext: exit=${result.exitCode} net_clean=${evidence.net_clean} baseURL=${seen && seen.baseURL}`);
    return ok;
  },
  usage: async (log) => {
    // Coverage-gate expansion: the CLI surface (parseArgs / usage /
    // missing-required exit 2) is never reached by runSmoke driving.
    // Both CLI paths exit before runSmoke, so the lazy playwright
    // import is never touched.
    const { parseArgs } = await import(SMOKE);
    const helpOk = (() => {
      try {
        const out = execFileSync(process.execPath, [SMOKE, "--help"], { stdio: ["ignore", "pipe", "pipe"], encoding: "utf-8" });
        return out.includes("usage: node smoke.mjs");
      } catch {
        return false;
      }
    })();
    const missingOk = (() => {
      try {
        execFileSync(process.execPath, [SMOKE], { stdio: ["ignore", "pipe", "pipe"], encoding: "utf-8" });
        return false; // no exit 2 => the harness ran instead of refusing: broken
      } catch (e) {
        return e.status === 2 && String(e.stderr).includes("missing required: --target");
      }
    })();
    const parsed = parseArgs([
      "--target", "http://x", "--journey", "j.mjs", "--out", "d",
      "--allowlist", "w.json", "--no-screenshot",
    ]);
    const parseOk =
      parsed.target === "http://x" && parsed.journey === "j.mjs" &&
      parsed.out === "d" && parsed.allowlist === "w.json" &&
      parsed.noScreenshot === true && parsed.viewport === "1280x720";
    if (!helpOk) log("usage: --help did not print usage / exit 0");
    if (!missingOk) log("usage: missing required args did not exit 2 with a missing list");
    if (!parseOk) log(`usage: parseArgs mis-mapped: ${JSON.stringify(parsed)}`);
    return helpOk && missingOk && parseOk;
  },
  "journey-contract": async (log) => {
    if (!existsSync(JOURNEY_CONTRACT)) {
      log(`journey-contract.mjs capability missing: ${JOURNEY_CONTRACT}`);
      return false;
    }
    const root = mkdtempSync(join(tmpdir(), "validating-ui-journey-"));
    const mk = (name, content) => {
      const p = join(root, name);
      writeFileSync(p, content);
      return p;
    };
    const validRole = mk(
      "role.journey.mjs",
      'export async function run(page) {\n' +
      '  await page.goto("/");\n' +
      '  await page.getByRole("button", { name: "Open" }).click();\n' +
      '}\n',
    );
    const validTestid = mk(
      "testid.journey.mjs",
      'export async function run(page) {\n' +
      '  await page.goto("/");\n' +
      '  await page.getByTestId("save").click();\n' +
      '}\n',
    );
    const commentDelay = mk(
      "comment.journey.mjs",
      '// Never call waitForTimeout(...); condition waits only.\n' +
      'export async function run(page) {\n' +
      '  await page.goto("/");\n' +
      '  await page.getByRole("button", { name: "Open" }).click();\n' +
      '}\n',
    );
    const wrongSuffix = mk(
      "wrong.js",
      'export async function run(page) {\n' +
      '  await page.getByRole("button").click();\n' +
      '}\n',
    );
    const syntaxError = mk(
      "syntax.journey.mjs",
      'export async function run(page) {\n  await page.goto("/" \n}\n',
    );
    const notAsync = mk(
      "not-async.journey.mjs",
      'export function run(page) {\n  return page.goto("/");\n}\n',
    );
    const noSelector = mk(
      "no-selector.journey.mjs",
      'export async function run(page) {\n' +
      '  await page.goto("/");\n' +
      '  await page.locator(".css-only").click();\n' +
      '}\n',
    );
    const fixedDelay = mk(
      "delay.journey.mjs",
      'export async function run(page) {\n' +
      '  await page.goto("/");\n' +
      '  await page.getByRole("button").click();\n' +
      '  await page.waitForTimeout(500);\n' +
      '}\n',
    );
    const missingFile = join(root, "absent.journey.mjs");

    const failures = [];
    const expectOk = (label, journey) => {
      const res = runContract(["check", "--journey", journey]);
      if (res.status !== 0 || !contractJsonOk(res)) {
        failures.push(
          `${label}: expected exit 0 + ok:true, got status=${res.status} output=${contractText(res).slice(0, 200)}`,
        );
      }
    };
    const expectNamedError = (label, journey, needle) => {
      const res = runContract(["check", "--journey", journey]);
      const text = contractText(res);
      if (res.status === 0) failures.push(`${label}: expected nonzero, got 0`);
      if (!text.includes(needle)) {
        failures.push(`${label}: missing named error ${JSON.stringify(needle)} in ${text.slice(0, 200)}`);
      }
    };

    expectOk("valid role selector", validRole);
    expectOk("valid testid selector", validTestid);
    expectOk("comment-only waitForTimeout mention", commentDelay);
    expectNamedError("missing file", missingFile, "missing journey file");
    expectNamedError("wrong suffix", wrongSuffix, ".journey.mjs suffix");
    expectNamedError("syntax error", syntaxError, "journey syntax error");
    expectNamedError("missing async run export", notAsync, "named async run");
    expectNamedError("no role/testid selector", noSelector, "getByRole(...) or getByTestId(...)");
    expectNamedError("actual waitForTimeout call", fixedDelay, "must not call waitForTimeout(...)");

    const noArg = runContract(["check"]);
    if (noArg.status !== 2 || !contractText(noArg).includes("missing required: --journey")) {
      failures.push(
        `missing --journey: expected exit 2 with named missing arg, got status=${noArg.status} output=${contractText(noArg).slice(0, 200)}`,
      );
    }

    for (const f of failures) log(`journey-contract: ${f}`);
    return failures.length === 0;
  },
  defer: async (log) => {
    if (!existsSync(JOURNEY_CONTRACT)) {
      log(`journey-contract.mjs capability missing: ${JOURNEY_CONTRACT}`);
      return false;
    }
    const root = mkdtempSync(join(tmpdir(), "validating-ui-journey-defer-"));
    const validJourney = join(root, "valid.journey.mjs");
    writeFileSync(
      validJourney,
      'export async function run(page) {\n' +
      '  await page.goto("/");\n' +
      '  await page.getByRole("button", { name: "Open" }).click();\n' +
      '}\n',
    );
    const invalidJourney = join(root, "invalid.journey.mjs");
    writeFileSync(
      invalidJourney,
      'export async function run(page) {\n' +
      '  await page.goto("/");\n' +
      '  await page.locator(".css-only").click();\n' +
      '}\n',
    );
    const missingJourney = join(root, "absent.journey.mjs");
    const failures = [];
    const expectRefused = (label, journey, outDir, needle) => {
      const res = runContract([
        "defer", "--journey", journey, "--target", "http://localhost:3001",
        "--out", outDir, "--reason", "self-check refusal case",
      ]);
      const text = contractText(res);
      if (res.status === 0) failures.push(`${label}: expected nonzero, got 0`);
      if (existsSync(join(outDir, "DEFERRED.md"))) {
        failures.push(`${label}: unexpectedly wrote DEFERRED.md`);
      }
      if (!text.includes(needle)) {
        failures.push(`${label}: missing named error ${JSON.stringify(needle)} in ${text.slice(0, 200)}`);
      }
    };

    expectRefused(
      "defer without journey",
      missingJourney,
      join(root, "out-missing"),
      "missing journey file",
    );
    expectRefused(
      "defer with invalid journey",
      invalidJourney,
      join(root, "out-invalid"),
      "getByRole(...) or getByTestId(...)",
    );

    const outValid = join(root, "out-valid");
    const reason = "real browser unavailable in self-check";
    const res = runContract([
      "defer", "--journey", validJourney, "--target", "http://localhost:3001",
      "--out", outValid, "--reason", reason,
    ]);
    if (res.status !== 0 || !contractJsonOk(res)) {
      failures.push(
        `valid defer: expected exit 0 + ok:true, got status=${res.status} output=${contractText(res).slice(0, 200)}`,
      );
    }
    const record = join(outValid, "DEFERRED.md");
    if (!existsSync(record)) {
      failures.push("valid defer: DEFERRED.md not written");
    } else {
      const content = readFileSync(record, "utf-8");
      const today = new Date().toISOString().slice(0, 10);
      for (const [field, value] of [
        ["date", today],
        ["target", "http://localhost:3001"],
        ["journey", validJourney],
        ["reason", reason],
      ]) {
        if (!content.includes(value)) {
          failures.push(`valid defer: DEFERRED.md missing ${field} (${value})`);
        }
      }
      if (!content.toLowerCase().includes("not clean")) {
        failures.push("valid defer: DEFERRED.md must not claim a clean runtime verdict");
      }
      const names = readdirSync(outValid).sort();
      if (names.join(",") !== "DEFERRED.md") {
        failures.push(`valid defer: unexpected artifacts ${JSON.stringify(names)}`);
      }
    }
    for (const f of failures) log(`defer: ${f}`);
    return failures.length === 0;
  },
};

const stateArg = process.argv[2];
const all = stateArg === "--all";

if (all) {
  let failed = 0;
  for (const [state, check] of Object.entries(CHECKS)) {
    try {
      const ok = await check((m) => console.log(`  ${m}`));
      console.log(`${ok ? "PASS" : "FAIL"}  ${state}`);
      if (!ok) failed++;
    } catch (e) {
      failed++;
      console.log(`FAIL  ${state} (threw: ${e.message})`);
    }
  }
  process.exit(failed ? 1 : 0);
}

if (!CHECKS[stateArg]) {
  console.error(`usage: node verify-smoke.js <${Object.keys(CHECKS).join("|")}|--all>`);
  process.exit(2);
}
try {
  const ok = await CHECKS[stateArg]((m) => console.log(`  ${m}`));
  const verdicts = {
    green: "exit 0, net clean, evidence schema-valid",
    allowlisted: "exit 0, warning covered by the allowlist",
    error: "harness blocked (exit non-zero), message text in report",
    warning: "harness blocked (exit non-zero), message text in report",
    pageerror: "harness blocked (exit non-zero), message text in report",
    "bad-evidence": "malformed artifact rejected by the validator",
    usage: "CLI contract holds (--help exit 0, missing-required exit 2, parseArgs mapping)",
    "journey-contract": "journey gate positives pass and each invalid class fails closed with a named error",
    defer: "validate-before-write: invalid journey writes nothing; valid defer writes only the required DEFERRED.md fields",
  };
  console.log(`${ok ? "PASS" : "FAIL"}  ${stateArg} — ${verdicts[stateArg]}`);
  process.exit(ok ? 0 : 1);
} catch (e) {
  console.error(`FAIL ${stateArg}: threw ${e.message}`);
  process.exit(1);
}
