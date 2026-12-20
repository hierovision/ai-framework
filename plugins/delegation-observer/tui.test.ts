/**
 * Pure projection / command tests for the delegation TUI (RM-069 AC4, AC9,
 * AC11). JSX rendering is exercised by the live drill, not a synthetic DOM
 * harness: everything decision-bearing is pure and asserted here.
 *
 * Run: node --test plugins/delegation-observer/tui.test.ts
 */
import assert from "node:assert/strict";
import test from "node:test";

import { associateSessionInfo, associateSessionList, createState, observe, tick } from "./state.ts";
import {
  associationGap,
  createControls,
  degradationBanner,
  footerStatus,
  isChildSession,
  isLiveStatus,
  panelHistoryLine,
  projectDelegate,
  readLiveMap,
  readStatusSnapshot,
  rootLabels,
  selectableRows,
  sidebarLines,
  visibleRows,
} from "./view.ts";
import type { DelegateRow } from "./view.ts";

let clock = 1_000_000;
const now = () => clock;

function seeded() {
  clock = 1_000_000;
  const state = createState({}, now);
  observe(state, {
    type: "session.created",
    data: {
      sessionID: "ses_child", parentID: "ses_parent",
      title: "RM-069 drill", agent: "implementer",
    },
  });
  observe(state, {
    type: "session.message.content.updated",
    data: {
      sessionID: "ses_child", messageID: "m1",
      content: [{
        type: "tool", id: "t1", name: "shell",
        state: { status: "running", input: { command: "pytest -q" } },
      }],
    },
  });
  observe(state, {
    type: "session.usage.updated",
    data: {
      sessionID: "ses_child", cost: 0.42,
      tokens: { input: 1200, output: 300 },
    },
  });
  return state;
}

test("a delegate row carries every decision-grade field", () => {
  const state = seeded();
  clock += 12_500;
  const row = projectDelegate(state.delegates.get("ses_child"), clock);
  assert.equal(row.sessionID, "ses_child");
  assert.equal(row.agent, "implementer");
  assert.equal(row.task, "RM-069 drill");
  assert.equal(row.status, "running");
  assert.equal(row.phase, "shell: pytest -q");
  assert.equal(row.elapsedMs, 12_500);
  assert.equal(row.quietMs, 12_500);
  assert.equal(row.tokensIn, 1200);
  assert.equal(row.tokensOut, 300);
  assert.equal(row.cost, 0.42);
  assert.equal(row.warning, null);
  assert.equal(row.parentID, "ses_parent");
  assert.equal(row.via, "parent");
});

test("status transitions surface in the projection", () => {
  const state = seeded();
  observe(state, {
    type: "permission.asked",
    data: { sessionID: "ses_child", action: "read", resources: ["x"] },
  });
  let row = projectDelegate(state.delegates.get("ses_child"), clock);
  assert.equal(row.status, "waiting");
  assert.match(row.needsInput, /read/);

  clock += 500_000;
  tick(state, clock);
  row = projectDelegate(state.delegates.get("ses_child"), clock);
  assert.equal(row.status, "waiting"); // needs-input outranks stall: no false stall
  assert.match(row.needsInput, /read/);

  observe(state, {
    type: "session.execution.succeeded",
    data: { sessionID: "ses_child" },
  });
  row = projectDelegate(state.delegates.get("ses_child"), clock);
  assert.equal(row.status, "completed");
  assert.equal(row.terminal, "completed");
});

test("rows are ordered attention-first, then newest", () => {
  const state = seeded();
  clock += 1_000;
  observe(state, {
    type: "session.created",
    data: { sessionID: "ses_b", parentID: "ses_parent", title: "b", agent: "planner" },
  });
  // no attention state: newest first
  let rows = visibleRows(state, clock);
  assert.deepEqual(rows.map((r) => r.sessionID), ["ses_b", "ses_child"]);
  observe(state, {
    type: "permission.asked",
    data: { sessionID: "ses_child", action: "read", resources: ["x"] },
  });
  rows = visibleRows(state, clock);
  assert.deepEqual(rows.map((r) => r.sessionID), ["ses_child", "ses_b"]);
});

test("footer and sidebar summaries are compact and countable", () => {
  const state = seeded();
  observe(state, {
    type: "session.created",
    data: { sessionID: "ses_b", parentID: "ses_parent", title: "b", agent: "planner" },
  });
  observe(state, {
    type: "permission.asked",
    data: { sessionID: "ses_b", action: "read", resources: ["x"] },
  });
  const rows = visibleRows(state, clock);
  assert.equal(footerStatus(rows), "delegates 2 · 1 running · 1 waiting");
  const lines = sidebarLines(rows, 6);
  assert.match(lines[0], /planner/);
  assert.match(lines[0], /waiting/);
  assert.match(lines[1], /implementer/);
  assert.ok(lines.every((l) => l.length <= 64));
  assert.ok(lines[0].endsWith(" · 0s · q0s"), lines[0]);
  assert.ok(lines[1].endsWith(" · 0s · q0s"), lines[1]);
});

function sidebarRow(overrides: Partial<DelegateRow> = {}): DelegateRow {
  return {
    sessionID: "ses_08",
    parentID: "ses_08",
    rootID: "ses_08",
    via: "parent",
    agent: "debugger",
    task: "drill",
    status: "running",
    phase: "starting",
    startedAt: 1_000_000,
    elapsedMs: 12_000,
    quietMs: 3_000,
    elapsed: "12s",
    quiet: "3s",
    stale: false,
    tokensIn: 0,
    tokensOut: 0,
    cost: 0,
    warning: null,
    needsInput: null,
    terminal: null,
    terminalAt: null,
    ...overrides,
  };
}

test("sidebar reserves elapsed and quiet when detail is long", () => {
  const phase = `shell: printf ${"detail ".repeat(14)}end`;
  assert.ok(phase.length > 64);
  const row = sidebarRow({ phase, elapsed: "12s", quiet: "3s" });
  const [line] = sidebarLines([row], 8);
  assert.ok(line.length <= 64, line);
  assert.ok(line.endsWith(" · 12s · q3s"), line);
  assert.match(line, /\[ses_08\]/);
  assert.match(line, /\bdebugger\b/);
  assert.match(line, /\brunning:/);
  assert.match(line, /…/);
  assert.doesNotMatch(line, /\.\.\./);
});

test("sidebar keeps fitting rows and needs-input detail intact", () => {
  const short = sidebarRow({
    sessionID: "ses_ro", rootID: "ses_ro", agent: "implementer",
    status: "running", phase: "starting", elapsed: "1m02s", quiet: "3s",
  });
  const [shortLine] = sidebarLines([short], 8);
  assert.equal(shortLine, "· [ses_ro] implementer running: starting · 1m02s · q3s");
  assert.equal(shortLine.length, 54);

  const waiting = sidebarRow({
    sessionID: "ses_wa", rootID: "ses_wa", agent: "reviewer",
    status: "waiting", phase: "shell: competing phase",
    needsInput: "permission: read x", elapsed: "5s", quiet: "2s",
  });
  const [waitLine] = sidebarLines([waiting], 8);
  assert.ok(waitLine.length <= 64, waitLine);
  assert.match(waitLine, /^! \[ses_wa\] reviewer waiting: permission: read x/);
  assert.equal(waitLine.includes("shell: competing phase"), false);
  assert.ok(waitLine.endsWith(" · 5s · q2s"), waitLine);

  const unknown = sidebarRow({
    sessionID: "ses_un", rootID: "ses_un", agent: "debugger",
    status: "running", phase: "starting", elapsed: "—", quiet: "—",
  });
  const [unknownLine] = sidebarLines([unknown], 8);
  assert.ok(unknownLine.endsWith(" · — · q—"), unknownLine);
  assert.match(unknownLine, /q—/);
  assert.doesNotMatch(unknownLine, /q\d/);
});

test("sidebar keeps attention and terminal timing coherent", () => {
  const longDetail = `shell: ${"work ".repeat(20)}done`;
  const cases = [
    { status: "warning", mark: /^! /, elapsed: "45s", quiet: "10s" },
    { status: "failed", mark: /^! /, elapsed: "2m05s", quiet: "1m" },
    { status: "completed", mark: /^· /, elapsed: "3m10s", quiet: "4m30s" },
  ];
  for (const c of cases) {
    const row = sidebarRow({
      sessionID: `ses_${c.status}`, rootID: `ses_${c.status}`,
      agent: "debugger", status: c.status as DelegateRow["status"],
      phase: longDetail, elapsed: c.elapsed, quiet: c.quiet,
    });
    const [line] = sidebarLines([row], 8);
    assert.ok(line.length <= 64, `${c.status}: ${line}`);
    assert.match(line, c.mark, c.status);
    assert.ok(line.includes(` ${c.status}:`), `${c.status}: ${line}`);
    assert.ok(line.endsWith(` · ${c.elapsed} · q${c.quiet}`), `${c.status}: ${line}`);
    assert.match(line, /…/, c.status);
    assert.doesNotMatch(line, /\.\.\./, c.status);
  }
});

test("sidebar bounds adversarial fields without breaking Unicode", () => {
  const longPhase = `phase: ${"p".repeat(120)}`;
  const longAgent = `agent-${"a".repeat(100)}`;
  const longNeeds = `permission: ${"n".repeat(100)}`;
  const sharedRoot = `root-${"r".repeat(80)}`;
  const rootA = `${sharedRoot}-a`;
  const rootB = `${sharedRoot}-b`;
  const emojiPhase = `工具: ${"调试🚀".repeat(30)}`;
  const emojiAgent = "🚀".repeat(40);
  const cases = [
    {
      name: "overlong phase",
      rows: [sidebarRow({
        phase: longPhase, agent: "implementer", rootID: "ses_08",
        elapsed: "12s", quiet: "3s",
      })],
      include: ["[ses_08]", "implementer", "running:", "phase:", "…"],
      exclude: [],
    },
    {
      name: "overlong agent",
      rows: [sidebarRow({
        agent: longAgent, phase: "working", rootID: "ses_0b",
        elapsed: "2m05s", quiet: "1m30s",
      })],
      include: ["[ses_0b]", "agent-", "running:", "…"],
      exclude: [longAgent],
    },
    {
      name: "overlong needs input",
      rows: [sidebarRow({
        status: "waiting", needsInput: longNeeds, phase: "shell: competing",
        agent: "implementer", rootID: "ses_0c", elapsed: "45s", quiet: "10s",
      })],
      include: ["!", "[ses_0c]", "implementer", "waiting:", "permission:", "…"],
      exclude: [longNeeds, "shell: competing"],
    },
    {
      name: "overlong root labels",
      rows: [
        sidebarRow({
          sessionID: "ses_09", rootID: rootA, agent: "implementer",
          phase: "working", elapsed: "2m05s", quiet: "1m30s",
        }),
        sidebarRow({
          sessionID: "ses_0a", rootID: rootB, agent: "implementer",
          phase: "working", elapsed: "2m05s", quiet: "1m30s",
        }),
      ],
      include: ["[root-", "implementer", "running:", "…"],
      exclude: [rootA, rootB],
    },
    {
      name: "longest status and long durations",
      rows: [sidebarRow({
        status: "completed", agent: "reviewer", phase: longPhase,
        rootID: "ses_co", elapsed: "12h05m", quiet: "5h30m",
      })],
      include: ["[ses_co]", "reviewer", "completed:", "…", " · 12h05m · q5h30m"],
      exclude: [],
    },
    {
      name: "CJK and emoji detail",
      rows: [sidebarRow({
        phase: emojiPhase, agent: "debugger", rootID: "ses_0e",
        elapsed: "12s", quiet: "3s",
      })],
      include: ["[ses_0e]", "debugger", "running:", "工具:", "…"],
      exclude: [],
    },
    {
      name: "emoji agent",
      rows: [sidebarRow({
        agent: emojiAgent, phase: "working", rootID: "ses_0f",
        elapsed: "12s", quiet: "3s",
      })],
      include: ["[ses_0f]", "🚀", "running:", "…"],
      exclude: [emojiAgent],
    },
  ];
  for (const c of cases) {
    const lines = sidebarLines(c.rows, 8);
    assert.equal(lines.length, c.rows.length, c.name);
    for (const [i, line] of lines.entries()) {
      const row = c.rows[i];
      assert.ok(line.length <= 64, `${c.name}: ${line}`);
      assert.ok(line.endsWith(` · ${row.elapsed} · q${row.quiet}`),
        `${c.name}: ${line}`);
      assert.ok(line.includes(` ${row.status}:`), `${c.name}: ${line}`);
      assert.equal(line.includes("..."), false, `${c.name}: ${line}`);
      assert.match(line, /…/, c.name);
      for (const text of c.include) {
        assert.ok(line.includes(text), `${c.name}: missing ${text}: ${line}`);
      }
      for (const text of c.exclude) {
        assert.equal(line.includes(text), false, `${c.name}: leaked ${text}: ${line}`);
      }
      assert.equal(Buffer.from(line, "utf8").toString("utf8"), line,
        `${c.name}: invalid UTF-8`);
    }
  }
});

test("sidebar metric reservation preserves cap and stale filtering", () => {
  const rows = [
    sidebarRow({
      sessionID: "e1", rootID: "ses_rt", agent: "first", status: "running",
      phase: "one", elapsed: "10s", quiet: "1s",
    }),
    sidebarRow({
      sessionID: "s1", rootID: "ses_rt", agent: "stale", status: "completed",
      phase: "old", elapsed: "40s", quiet: "4s", stale: true,
    }),
    sidebarRow({
      sessionID: "e2", rootID: "ses_rt", agent: "second", status: "running",
      phase: "two", elapsed: "20s", quiet: "2s",
    }),
    sidebarRow({
      sessionID: "e3", rootID: "ses_rt", agent: "third", status: "running",
      phase: "three", elapsed: "30s", quiet: "3s",
    }),
  ];
  const lines = sidebarLines(rows, 2);
  assert.equal(lines.length, 2);
  assert.match(lines[0], /first/);
  assert.match(lines[1], /second/);
  assert.equal(lines.some((line) => line.includes("stale") || line.includes("third")), false);
  assert.ok(lines[0].endsWith(" · 10s · q1s"), lines[0]);
  assert.ok(lines[1].endsWith(" · 20s · q2s"), lines[1]);
  assert.ok(lines.every((line) => line.length <= 64));
});

test("footer is empty when nothing is delegated", () => {
  const state = createState({}, now);
  assert.equal(footerStatus(visibleRows(state, clock)), "");
  assert.deepEqual(sidebarLines([], 4), []);
});

test("controls stay available while a row is waiting or merely quiet", () => {
  const state = seeded();
  observe(state, {
    type: "permission.asked",
    data: { sessionID: "ses_child", action: "read", resources: ["x"] },
  });
  let byId = Object.fromEntries(createControls(state.delegates.get("ses_child"), {})
    .map((c) => [c.id, c]));
  assert.equal(byId.interrupt.enabled, true, "a waiting child can be interrupted");
  assert.equal(byId.steer.enabled, true, "a waiting child can still be steered");

  // clock-classified failure is not a terminal state: controls remain
  const dead = createState({}, now);
  observe(dead, {
    type: "session.created",
    data: { sessionID: "ses_d", parentID: "ses_parent", title: "d", agent: "x" },
  });
  clock += 1_000_000;
  tick(dead, clock);
  assert.equal(dead.delegates.get("ses_d").status, "failed");
  byId = Object.fromEntries(createControls(dead.delegates.get("ses_d"), {})
    .map((c) => [c.id, c]));
  assert.equal(byId.interrupt.enabled, true, "dead-but-not-terminal stays actionable");

  observe(state, {
    type: "session.execution.succeeded",
    data: { sessionID: "ses_child" },
  });
  const done = Object.fromEntries(createControls(state.delegates.get("ses_child"), {})
    .map((c) => [c.id, c]));
  assert.equal(done.steer.enabled, false);
  assert.match(done.steer.reason, /terminal/);
  assert.equal(done.interrupt.enabled, false);
});

test("control calls are the exact typed client calls", async () => {
  const calls = [];
  const client = {
    session: {
      prompt: async (input) => { calls.push(["prompt", input]); },
      interrupt: async (input) => { calls.push(["interrupt", input]); },
    },
  };
  const ui = { tabs: { focus: (sid) => { calls.push(["focus", sid]); return true; } } };
  const controls = createControls({ sessionID: "ses_child", status: "running", terminal: null }, { client, ui });
  const byId = Object.fromEntries(controls.map((c) => [c.id, c]));
  await byId.focus.run();
  await byId.steer.run("try the other fixture");
  await byId.interrupt.run();
  assert.deepEqual(calls, [
    ["focus", "ses_child"],
    ["prompt", { sessionID: "ses_child", text: "try the other fixture", delivery: "steer" }],
    ["interrupt", { sessionID: "ses_child" }],
  ]);
});

test("steer refuses an empty prompt without calling the client", async () => {
  const calls = [];
  const controls = createControls({ sessionID: "s", status: "running", terminal: null }, {
    client: {
      session: {
        prompt: async (input) => calls.push(input),
        interrupt: async () => {},
      },
    },
    ui: { tabs: { focus: () => true } },
  });
  const steer = controls.find((c) => c.id === "steer");
  const result = await steer.run("   ");
  assert.equal(result.ok, false);
  assert.equal(result.reason, "empty-prompt");
  assert.equal(calls.length, 0);
});

test("degradation banner names the reason and the fallback", () => {
  assert.match(
    degradationBanner({ pluginLoaded: false }),
    /not loaded.*watchdog/,
  );
  assert.match(
    degradationBanner({ pluginLoaded: true, pluginState: "failed: boom" }),
    /load failed.*boom.*watchdog/,
  );
  assert.match(
    degradationBanner({ pluginLoaded: true, connection: "disconnected" }),
    /disconnected.*last known.*watchdog/,
  );
  assert.match(
    degradationBanner({ pluginLoaded: true, disabled: true }),
    /disabled.*watchdog/,
  );
  assert.match(
    degradationBanner({ pluginLoaded: true, serverHealth: "synthetic failed: nope" }),
    /server.*synthetic failed.*watchdog/,
  );
  assert.match(
    degradationBanner({ pluginLoaded: true, runningChildren: 2, associatedActive: 0 }),
    /2 running child.*no delegate association.*watchdog/,
  );
  assert.equal(degradationBanner({
    pluginLoaded: true, runningChildren: 1, associatedActive: 1,
  }), null);
});

test("the orchestrator/root is never counted as an unassociated child", () => {
  const sessions = [
    { id: "ses_root", parentID: undefined, title: "owner session", status: "busy" },
    { id: "ses_child", parentID: "ses_root", title: "worker", status: "running" },
  ];
  assert.deepEqual(associationGap(sessions, [
    { sessionID: "ses_child", status: "running", terminal: null },
    { sessionID: "ses_root", status: "running", terminal: null },
  ]), { runningChildren: 1, associatedActive: 1, unassociated: 0 });
  // a busy root alone is not a gap
  assert.deepEqual(associationGap([sessions[0]], []),
    { runningChildren: 0, associatedActive: 0, unassociated: 0 });
  // an unknown status is not liveness (live defect, 2026-10-30): a store of
  // historical children must not read as "N running, N unassociated"
  assert.deepEqual(associationGap([
    { id: "ses_child", parentID: "ses_root", title: "worker" },
    { id: "ses_child2", parentID: "ses_root", title: "worker 2", status: "idle" },
  ], []), { runningChildren: 0, associatedActive: 0, unassociated: 0 });
  // a run-vehicle child is recognised by its marker
  assert.equal(isChildSession({
    id: "ses_v", title: "[delegate:ses_root] reviewer: review",
  }), true);
  assert.deepEqual(associationGap([
    sessions[1],
    { id: "ses_v", title: "[delegate:ses_root] reviewer: review", status: "running" },
  ], [{ sessionID: "ses_child", status: "running", terminal: null }]),
  { runningChildren: 2, associatedActive: 1, unassociated: 1 });
});

test("two delegates with different last events never share a quiet value", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  associateSessionInfo(state, {
    id: "ses_a", parentID: "ses_p", title: "a",
    time: { created: clock - 3_600_000, updated: clock - 600_000 },
  });
  associateSessionInfo(state, {
    id: "ses_b", parentID: "ses_p", title: "b",
    time: { created: clock - 3_600_000, updated: clock - 60_000 },
  });
  clock += 5_000;
  const a = projectDelegate(state.delegates.get("ses_a"), clock);
  const b = projectDelegate(state.delegates.get("ses_b"), clock);
  assert.notEqual(a.quiet, b.quiet, "quiet is per session, not per observer boot");
  assert.equal(a.quietMs, 605_000);
  assert.equal(b.quietMs, 65_000);
});

test("historical rows collapse to one line and never claim to be running", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  for (const [id, hours] of [["ses_h1", 20], ["ses_h2", 19], ["ses_h3", 18]]) {
    associateSessionInfo(state, {
      id, parentID: "ses_p", title: id, agent: "implementer",
      time: { created: clock - hours * 3_600_000, updated: clock - hours * 3_600_000 + 60_000 },
    });
  }
  // a genuinely live child still renders in full
  observe(state, {
    type: "session.created",
    data: { sessionID: "ses_now", parentID: "ses_p", title: "current", agent: "implementer" },
  });
  // a child that is terminal in the store but was never observed here is
  // history too: it must not sit in the strip as a fresh completion
  associateSessionInfo(state, {
    id: "ses_done", parentID: "ses_p", title: "ses_done", agent: "implementer",
    time: { created: clock - 3_600_000, updated: clock - 50_000 },
    outcome: "succeeded",
  });
  const rows = visibleRows(state, clock);
  assert.equal(rows.length, 5, "the panel keeps every row");
  assert.equal(rows.filter((r) => r.stale).length, 4);
  assert.ok(rows.filter((r) => r.stale).every((r) => r.status !== "running"),
    "a discovered row is never rendered as running");
  const lines = sidebarLines(rows, 8);
  assert.equal(lines.length, 1, "the sidebar shows live work only");
  assert.match(lines[0], /implementer/);
  assert.match(lines[0], /running: starting/);
  assert.equal(panelHistoryLine(rows), "4 stale delegates hidden (alt+g to inspect)");
  assert.equal(footerStatus(rows), "delegates 1 · 1 running");
});

test("the fallback status snapshot is parsed only when it is real", () => {
  const parsed = readStatusSnapshot(JSON.stringify({
    ts: "2026-10-29T20:00:00Z",
    agent: "architect",
    child: "ses_c",
    outcome: "success",
    terminal: true,
    heartbeat: "/tmp/x.log",
  }));
  assert.equal(parsed.agent, "architect");
  assert.equal(parsed.outcome, "success");
  assert.equal(parsed.terminal, true);
  assert.equal(readStatusSnapshot("not json"), null);
  assert.equal(readStatusSnapshot(""), null);
  assert.equal(readStatusSnapshot(JSON.stringify({ outcome: "" })), null);
});

// --- the live status map (liveness source) and its failure mode -----------

test("the live map reads the 2.1.4 status contract and never throws", () => {
  // `ctx.data.session.status` is "idle" | "running" on 2.1.4.
  assert.equal(isLiveStatus("running"), true);
  assert.equal(isLiveStatus("idle"), false);
  // object-shaped status is accepted as defence, anything else is not live
  assert.equal(isLiveStatus({ type: "running" }), true);
  assert.equal(isLiveStatus({ type: "idle" }), false);
  assert.equal(isLiveStatus(undefined), false);
  assert.equal(isLiveStatus(null), false);

  const sessions = [
    { id: "ses_live" },
    { id: "ses_idle" },
    { sessionID: "ses_alias" },
    { id: "" },
  ];
  const statuses: Record<string, string> = {
    ses_live: "running", ses_idle: "idle", ses_alias: "running",
  };
  const map = readLiveMap(() => sessions, (id) => statuses[id] ?? "idle");
  assert.equal(map.available, true);
  assert.deepEqual(map.entries, [
    { sessionID: "ses_live", live: true },
    { sessionID: "ses_idle", live: false },
    { sessionID: "ses_alias", live: true },
  ]);
  assert.equal(map.sessions.length, 4);

  // a throwing list or status is an unavailable map, not an empty one
  assert.deepEqual(readLiveMap(() => { throw new Error("no data"); }, () => "running"),
    { available: false, entries: [], sessions: [] });
  assert.deepEqual(readLiveMap(() => sessions, () => { throw new Error("no status"); }),
    { available: false, entries: [], sessions: [] });
  assert.deepEqual(readLiveMap(() => null, () => "running"),
    { available: false, entries: [], sessions: [] });
});

test("an unavailable live map degrades visibly instead of hiding rows", () => {
  const banner = degradationBanner({ pluginLoaded: true, liveMap: "unavailable" });
  assert.match(banner, /cannot read the live session status map/);
  assert.match(banner, /hidden as stale/);
  assert.match(banner, /watchdog\/observer fallback/);
  assert.equal(degradationBanner({ pluginLoaded: true, liveMap: "ok" }), null);
});

test("stale rows are not selectable and not actionable", async () => {
  clock = 1_000_000;
  const state = createState({}, now);
  observe(state, {
    type: "session.created",
    data: { sessionID: "ses_now", parentID: "ses_p", title: "current", agent: "implementer" },
  });
  associateSessionInfo(state, {
    id: "ses_old", parentID: "ses_p", title: "history", agent: "implementer",
    time: { created: clock - 20 * 3_600_000, updated: clock - 19 * 3_600_000 },
  });
  const rows = visibleRows(state, clock);
  assert.deepEqual(selectableRows(rows).map((r) => r.sessionID), ["ses_now"]);

  const stale = rows.find((r) => r.sessionID === "ses_old");
  const calls = [];
  const byId = Object.fromEntries(createControls(stale, {
    client: {
      session: {
        prompt: async (input) => calls.push(["prompt", input]),
        interrupt: async (input) => calls.push(["interrupt", input]),
      },
    },
  }).map((c) => [c.id, c]));
  assert.equal(byId.steer.enabled, false);
  assert.equal(byId.interrupt.enabled, false);
  assert.match(byId.steer.reason, /collapsed history/);
  const steer = await byId.steer.run("try again");
  assert.equal(steer.ok, false);
  assert.equal(steer.reason, "stale");
  const interrupt = await byId.interrupt.run();
  assert.equal(interrupt.ok, false);
  assert.equal(interrupt.reason, "stale");
  assert.equal(calls.length, 0, "no client call for collapsed history");
  assert.equal(byId.focus.enabled, true, "viewing history stays possible");
});

test("an all-stale set keeps its count only in the panel", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  for (const [id, hours] of [["ses_h1", 20], ["ses_h2", 19]]) {
    associateSessionInfo(state, {
      id, parentID: "ses_p", title: id,
      time: { created: clock - hours * 3_600_000, updated: clock - hours * 3_600_000 },
    });
  }
  const rows = visibleRows(state, clock);
  assert.equal(rows.length, 2);
  assert.equal(footerStatus(rows), "", "the footer never carries history accounting");
  assert.deepEqual(sidebarLines(rows, 8), []);
  assert.equal(panelHistoryLine(rows), "2 stale delegates hidden (alt+g to inspect)");
  assert.deepEqual(selectableRows(rows), []);
  assert.equal(footerStatus([]), "");
});

// --- RM-074: terminal aging, sidebar hygiene, root attribution --------------

test("terminal visibility uses terminal at and outcome grace", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  const observedTerminal = (id, type) => {
    observe(state, {
      type: "session.created",
      data: { sessionID: id, parentID: "ses_p", title: id, agent: "implementer" },
    });
    observe(state, { type, data: { sessionID: id } });
  };
  observedTerminal("ses_done", "session.execution.succeeded");
  observedTerminal("ses_bad", "session.execution.failed");
  const at = clock;

  clock = at + 120_000;
  tick(state, clock);
  let rows = visibleRows(state, clock);
  assert.equal(rows.find((r) => r.sessionID === "ses_done")?.stale, false,
    "a two-minute-old completion is present");
  assert.equal(rows.find((r) => r.sessionID === "ses_bad")?.stale, false);

  clock = at + 300_000;
  tick(state, clock);
  rows = visibleRows(state, clock);
  assert.equal(rows.find((r) => r.sessionID === "ses_done")?.stale, true,
    "five minutes after terminal.at the completion is history");
  assert.equal(rows.find((r) => r.sessionID === "ses_bad")?.stale, false);

  clock = at + 3_600_000;
  tick(state, clock);
  rows = visibleRows(state, clock);
  assert.equal(rows.find((r) => r.sessionID === "ses_bad")?.stale, true,
    "a terminal failure keeps its longer window");

  // A twelve-hour-old observed completion never renders.
  const old = createState({}, now);
  observe(old, {
    type: "session.created",
    data: { sessionID: "ses_ancient", parentID: "ses_p", title: "ancient", agent: "implementer" },
  });
  observe(old, { type: "session.execution.succeeded", data: { sessionID: "ses_ancient" } });
  clock += 12 * 3_600_000;
  tick(old, clock);
  assert.deepEqual(sidebarLines(visibleRows(old, clock), 8), []);
});

test("terminal at is projected without fabrication", () => {
  const state = seeded();
  let row = projectDelegate(state.delegates.get("ses_child"), clock);
  assert.equal(row.terminalAt, null, "a running row has no terminal timestamp");
  clock += 1_000;
  observe(state, {
    type: "session.execution.succeeded",
    data: { sessionID: "ses_child" },
  });
  row = projectDelegate(state.delegates.get("ses_child"), clock);
  assert.equal(row.terminal, "completed");
  assert.equal(row.terminalAt, clock);
});

test("sidebar hides stale rows and keeps history in the panel", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  associateSessionInfo(state, {
    id: "ses_old", parentID: "ses_p", title: "history", agent: "implementer",
    time: { created: clock - 20 * 3_600_000, updated: clock - 19 * 3_600_000 },
  });
  observe(state, {
    type: "session.created",
    data: { sessionID: "ses_now", parentID: "ses_p", title: "current", agent: "implementer" },
  });
  observe(state, {
    type: "session.created",
    data: { sessionID: "ses_recent", parentID: "ses_p", title: "just done", agent: "reviewer" },
  });
  observe(state, { type: "session.execution.succeeded", data: { sessionID: "ses_recent" } });
  clock += 120_000;
  tick(state, clock);

  const rows = visibleRows(state, clock);
  const lines = sidebarLines(rows, 8);
  assert.equal(lines.length, 2, "live work plus the recent completion");
  assert.equal(lines.some((line) => line.includes("history")), false);
  assert.doesNotMatch(lines.join("\n"), /stale delegates hidden/,
    "the sidebar carries signals, not history accounting");
  assert.equal(panelHistoryLine(rows), "1 stale delegates hidden (alt+g to inspect)");
  assert.equal(footerStatus(rows), "delegates 2 · 1 running · 1 completed");
});

test("stale only state has no sidebar or footer count", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  for (const id of ["ses_h1", "ses_h2"]) {
    associateSessionInfo(state, {
      id, parentID: "ses_p", title: id,
      time: { created: clock - 20 * 3_600_000, updated: clock - 19 * 3_600_000 },
    });
  }
  const rows = visibleRows(state, clock);
  assert.deepEqual(sidebarLines(rows, 8), []);
  assert.equal(footerStatus(rows), "");
  assert.equal(panelHistoryLine(rows), "2 stale delegates hidden (alt+g to inspect)");
});

test("rows carry their owning root label", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  associateSessionList(state, [
    { id: "ses_aaaa", parentID: null, title: "root A" },
    { id: "ses_bbbb", parentID: null, title: "root B" },
    { id: "ses_worker", parentID: "ses_aaaa", title: "worker",
      time: { created: clock - 60_000, updated: clock - 30_000 } },
    { id: "ses_direct", parentID: "ses_aaaa", title: "direct", agent: "implementer",
      time: { created: clock - 60_000, updated: clock - 30_000 } },
    { id: "ses_nested", parentID: "ses_worker", title: "nested", agent: "implementer",
      time: { created: clock - 60_000, updated: clock - 30_000 } },
    { id: "ses_vehicle", parentID: null,
      title: "[delegate:ses_bbbb] build: vehicle", agent: "build",
      time: { created: clock - 60_000, updated: clock - 30_000 } },
  ]);
  const rows = visibleRows(state, clock);
  const nested = rows.find((row) => row.sessionID === "ses_nested");
  const vehicle = rows.find((row) => row.sessionID === "ses_vehicle");
  assert.equal(nested.rootID, "ses_aaaa");
  assert.equal(vehicle.rootID, "ses_bbbb");

  const labels = rootLabels(rows);
  assert.equal(labels.get("ses_aaaa"), "ses_aa",
    "the shortest unique prefix of the listed roots");
  assert.equal(labels.get("ses_bbbb"), "ses_bb");

  const lines = sidebarLines(rows, 8);
  assert.ok(lines.some((line) => line.includes("[ses_aa]")), lines.join("\n"));
  assert.ok(lines.some((line) => line.includes("[ses_bb]")), lines.join("\n"));
  assert.ok(lines.every((line) => line.length <= 64));
});

test("a single listed root keeps a readable prefix", () => {
  clock = 1_000_000;
  const state = createState({}, now);
  associateSessionList(state, [
    { id: "ses_root_long", parentID: null, title: "root" },
    {
      id: "ses_child", parentID: "ses_root_long", title: "work", agent: "implementer",
      time: { created: clock - 60_000, updated: clock - 30_000 },
    },
  ]);
  const labels = rootLabels(visibleRows(state, clock));
  assert.equal(labels.get("ses_root_long").length >= 6, true,
    "a lone root does not collapse to a one-character label");
});
