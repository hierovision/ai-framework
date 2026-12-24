#!/usr/bin/env node
// Deterministic, dependency-free journey gate + validate-before-write deferral
// CLI for the validating-ui skill.
//
// Commands:
//   node journey-contract.mjs check --journey <file.journey.mjs>
//   node journey-contract.mjs defer --journey <file.journey.mjs> \
//     --target <url> --out <dir> --reason <text>
//
// `check` validates only mechanical prerequisites: a `.journey.mjs` file,
// JavaScript syntax accepted by `node --check`, a named async `run` export,
// at least one actual `getByRole(...)` or `getByTestId(...)` call, and no
// actual `waitForTimeout(...)` call (comments do not count). It never imports
// Playwright, executes the journey, or requires a dev server.
//
// `defer` runs the same check before writing anything; an absent/invalid
// journey exits nonzero and creates no DEFERRED.md. On success it writes only
// the DEFERRED.md record (date, target, journey, reason) plus a machine-
// readable `ok: true` line — never evidence.json, screenshots, an aria
// snapshot, or a clean runtime verdict.
import { mkdirSync, readFileSync, statSync, writeFileSync } from "node:fs";
import { spawnSync } from "node:child_process";
import { join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const USAGE = `usage: node journey-contract.mjs check --journey <path>
       node journey-contract.mjs defer --journey <path> --target <url> --out <dir> --reason <text>`;

class CliError extends Error {
  constructor(message, exitCode = 1) {
    super(message);
    this.exitCode = exitCode;
  }
}

function parseArgs(argv) {
  const args = { _: [] };
  for (let i = 0; i < argv.length; i++) {
    const item = argv[i];
    if (item === "--help" || item === "-h") {
      args.help = true;
    } else if (["--journey", "--target", "--out", "--reason"].includes(item)) {
      if (i + 1 >= argv.length) throw new CliError(`missing value for ${item}`, 2);
      args[item.slice(2)] = argv[++i];
    } else if (item.startsWith("--")) {
      throw new CliError(`unknown argument: ${item}`, 2);
    } else {
      args._.push(item);
    }
  }
  return args;
}

function requireArgs(args, names) {
  const missing = names.filter((name) => !args[name]);
  if (missing.length) {
    throw new CliError("missing required: " + missing.map((n) => `--${n}`).join(", "), 2);
  }
}

// Strip comments and string/template literals so mentions in comments or
// strings cannot satisfy the selector rule or falsely trigger waitForTimeout.
function stripCommentsAndStrings(src) {
  let out = "";
  let i = 0;
  let state = "code";
  let quote = "";
  while (i < src.length) {
    const c = src[i];
    const n = src[i + 1];
    if (state === "code") {
      if (c === "/" && n === "/") {
        state = "line";
        out += "  ";
        i += 2;
      } else if (c === "/" && n === "*") {
        state = "block";
        out += "  ";
        i += 2;
      } else if (c === '"' || c === "'" || c === "`") {
        state = "string";
        quote = c;
        out += " ";
        i++;
      } else {
        out += c;
        i++;
      }
    } else if (state === "line") {
      if (c === "\n") {
        state = "code";
        out += "\n";
      } else {
        out += " ";
      }
      i++;
    } else if (state === "block") {
      if (c === "*" && n === "/") {
        state = "code";
        out += "  ";
        i += 2;
      } else {
        out += c === "\n" ? "\n" : " ";
        i++;
      }
    } else if (state === "string") {
      if (c === "\\") {
        out += "  ";
        i += 2;
      } else if (c === quote) {
        state = "code";
        out += " ";
        i++;
      } else {
        out += c === "\n" ? "\n" : " ";
        i++;
      }
    }
  }
  return out;
}

function syntaxDetail(stderr) {
  const lines = (stderr || "").split(/\r?\n/).map((l) => l.trim()).filter(Boolean);
  const named = lines.find((l) => /SyntaxError|Error:/.test(l));
  return (named || lines[0] || "syntax check failed").slice(0, 240);
}

function checkJourney(journey) {
  if (!journey.endsWith(".journey.mjs")) {
    throw new CliError(`journey must have a .journey.mjs suffix: ${journey}`);
  }
  const abs = resolve(journey);
  let stat;
  try {
    stat = statSync(abs);
  } catch {
    throw new CliError(`missing journey file: ${journey}`);
  }
  if (!stat.isFile()) throw new CliError(`missing journey file: ${journey}`);
  let source;
  try {
    source = readFileSync(abs, "utf-8");
  } catch (e) {
    throw new CliError(`cannot read journey file: ${journey} (${e.message})`);
  }

  const syntax = spawnSync(process.execPath, ["--check", abs], {
    encoding: "utf-8",
    stdio: ["ignore", "pipe", "pipe"],
  });
  if (syntax.error) {
    throw new CliError(`journey syntax check failed to run: ${syntax.error.message}`);
  }
  if (syntax.status !== 0) {
    throw new CliError(`journey syntax error: ${syntaxDetail(syntax.stderr)}`);
  }

  const code = stripCommentsAndStrings(source);
  const namedAsyncRun =
    /\bexport\s+async\s+function\s+run\b/.test(code) ||
    /\bexport\s+(?:const|let|var)\s+run\s*=\s*async\b/.test(code) ||
    (/\basync\s+function\s+run\b/.test(code) &&
      /\bexport\s*\{[^}]*\brun\b[^}]*\}/.test(code));
  if (!namedAsyncRun) {
    throw new CliError(
      `journey must export a named async run(page) function: ${journey}`,
    );
  }

  const hasSelector =
    /\bgetByRole\s*\(/.test(code) || /\bgetByTestId\s*\(/.test(code);
  if (!hasSelector) {
    throw new CliError(
      `journey must call getByRole(...) or getByTestId(...) at least once: ${journey}`,
    );
  }

  if (/\bwaitForTimeout\s*\(/.test(code)) {
    throw new CliError(`journey must not call waitForTimeout(...): ${journey}`);
  }

  return {
    ok: true,
    journey,
    checks: [
      "journey-suffix",
      "syntax",
      "named-async-run-export",
      "role-or-testid-selector",
      "no-waitForTimeout",
    ],
  };
}

function deferRecord(args) {
  const checked = checkJourney(args.journey);
  const outDir = resolve(args.out);
  const recordPath = join(outDir, "DEFERRED.md");
  const date = new Date().toISOString().slice(0, 10);
  const content = [
    "# Runtime UI Validation — DEFERRED (not clean)",
    "",
    `- **Date:** ${date}`,
    `- **Target:** ${args.target}`,
    `- **Journey:** ${args.journey}`,
    `- **Reason:** ${args.reason}`,
    "",
    "## Scope",
    "",
    "Only Step 4's real-browser execution and the runtime-evidence-dependent",
    "Steps 5–6 are DEFERRED. Step 3 journey authoring completed and passed the",
    "bundled `journey-contract.mjs check`.",
    "",
    "This record is not a clean runtime verdict: it does not fabricate",
    "`evidence.json`, screenshots, an aria snapshot, or a net-clean result.",
    "",
  ].join("\n");
  mkdirSync(outDir, { recursive: true });
  writeFileSync(recordPath, content, "utf-8");
  return {
    ok: true,
    deferred: true,
    date,
    target: args.target,
    journey: args.journey,
    reason: args.reason,
    out: recordPath,
    checks: checked.checks,
  };
}

function main(argv) {
  const args = parseArgs(argv);
  if (args.help) {
    process.stdout.write(USAGE + "\n");
    return 0;
  }
  const command = args._[0];
  if (!command) {
    throw new CliError("missing command (check|defer)", 2);
  }
  if (command === "check") {
    requireArgs(args, ["journey"]);
    const result = checkJourney(args.journey);
    process.stdout.write(JSON.stringify(result) + "\n");
    return 0;
  }
  if (command === "defer") {
    requireArgs(args, ["journey", "target", "out", "reason"]);
    const result = deferRecord(args);
    process.stdout.write(JSON.stringify(result) + "\n");
    return 0;
  }
  throw new CliError(`unknown command: ${command}`, 2);
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try {
    process.exitCode = main(process.argv.slice(2));
  } catch (e) {
    if (e instanceof CliError) {
      process.stderr.write(`journey-contract: ${e.message}\n`);
      if (e.exitCode === 2) process.stderr.write(USAGE + "\n");
      process.exitCode = e.exitCode;
    } else {
      process.stderr.write(`journey-contract: internal error: ${e && e.message}\n`);
      process.exitCode = 1;
    }
  }
}

export { checkJourney, stripCommentsAndStrings };
