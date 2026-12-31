---
name: authoring-skills
description: Author new agent skills, improve existing skills, and validate them with evals, following Anthropic best practices and the ai-framework library conventions. Use whenever the user wants to create a skill, turn a workflow or conversation into a skill, edit or optimize a SKILL.md, write skill evals, or asks how a skill should be structured, named, or described — even if they don't say the word "skill" (e.g., "capture this process so agents can reuse it").
metadata:
  library: ai-framework
  phase: "1"
---

# Authoring Skills

Author skills that a mid-tier model can execute reliably. The context window
is a public good: every line must justify its token cost once loaded.

Detailed guidance lives in two references — consult them at the steps below:

- [references/anthropic-best-practices.md](references/anthropic-best-practices.md)
  — distilled authoring guidance: progressive disclosure, descriptions,
  degrees of freedom, patterns, anti-patterns, quality checklist
- [references/opencode-spec.md](references/opencode-spec.md)
  — frontmatter rules, name validation, discovery paths, permissions

## The authoring loop

Copy this checklist and check off items as you complete them:

```
Authoring Progress:
- [ ] Step 1: Capture intent
- [ ] Step 2: Interview for specifics
- [ ] Step 3: Draft evals BEFORE the skill body
- [ ] Step 4: Draft the skill
- [ ] Step 5: Self-review against the checklist
- [ ] Step 6: Test with a fresh agent
- [ ] Step 7: Iterate on observed behavior
- [ ] Step 8: Finalize and install
```

### Step 1: Capture intent

Determine what the skill should enable and when it should trigger. If the
current conversation already contains the workflow (the user says "turn this
into a skill"), extract from history first: tools used, step sequence,
corrections the user made, input/output formats. Confirm the extraction with
the user before proceeding.

### Step 2: Interview for specifics

Ask about edge cases, input/output formats, success criteria, and
dependencies. Do not guess — the cost of one clarifying question is far
below the cost of a skill built on a wrong assumption. Establish:

1. What should the skill enable?
2. What user phrases/contexts should trigger it?
3. What is the expected output format?
4. Is the output objectively verifiable (favors eval assertions) or
   subjective (favors human review)?

### Step 3: Draft evals before the skill body

Write 2–3 realistic test prompts to `evals/evals.json` in the skill
directory — the kind of thing a real user would actually type, concrete and
specific (file paths, situational backstory, casual phrasing), not abstract
requests. Share them with the user for approval. Evals-first keeps the skill
solving real problems instead of documenting imagined ones.

```json
{
  "skill_name": "example-skill",
  "evals": [
    {
      "id": 1,
      "prompt": "Realistic user request here",
      "expected_behavior": [
        "Observable outcome 1",
        "Observable outcome 2"
      ],
      "files": ["fixtures/sample-input.json"]
    }
  ]
}
```

**Evals must be self-contained.** Any file an eval depends on lives in
`evals/fixtures/` inside the skill directory and is listed in `files[]`
(paths relative to `evals/`). Fixtures left in `/tmp` or pointing at a
live repo make the eval unreproducible after the environment resets —
which means no regression testing on the next edit. Embedding fixture
content directly in the prompt is equally valid for text sources.

**Verifiers in fixtures must be able to fail.** When the skill under
test closes its loop on command exit codes, the fixture's verification
commands must actually execute, exit non-zero while the work is absent
or wrong, and exit 0 when it is done correctly (small script stubs that
assert on the produced files are fine). An eval whose verification
cannot fail proves nothing about the skill's feedback loop.

**Batch the first commit to a green validator.** During a new skill's
development, the pre-commit hook assumes complete state — `evals/`
exists, `SKILL.md` exists, the skill dir is registered. Commit the
skill dir only when `python3 skills/authoring-skills/scripts/
validate_skill.py --all` is green. A mid-development commit that lands
earlier (e.g. evals present but the body unregistered) requires
`--no-verify`; that bypass is honest only with a dated record in the
scratch log (the cardinal rule applies — never green a check by
weakening the net). The `facilitating-product-vision` D1/D2 sequence
(2026-10-09, `.scratch/fpv-impl/progress/d1-evals.log`) is the worked
example of the bypass-with-record path.

### Step 4: Draft the skill

Create `skills/<name>/SKILL.md` plus bundled resources as needed. Follow the
library conventions below and the detailed guidance in
[references/anthropic-best-practices.md](references/anthropic-best-practices.md).
Validate frontmatter against
[references/opencode-spec.md](references/opencode-spec.md).

Structure decisions:

- **Body <500 lines** (aim far lower). Approaching the limit means content
  belongs in `references/`.
- **`references/`** for detail loaded only when needed; link each file
  directly from SKILL.md with guidance on *when* to read it; one level deep
  only; TOC at the top of any reference >100 lines.
- **`scripts/`** for repetitive tasks with deterministic output. Signal to
  bundle a script: test runs show the model repeatedly writing the same
  helper. State clearly whether a script is to *execute* or to *read as
  reference*.
- **`assets/`** for templates/files used in output.

### Step 5: Self-review against the checklist

Re-read the draft with fresh eyes against the quality checklist in
[references/anthropic-best-practices.md](references/anthropic-best-practices.md).
Cut anything the model already knows. Challenge every paragraph: "does this
justify its token cost?"

Then run the bundled validator (execute it, do not read it):

```bash
python3 scripts/validate_skill.py <path-to-skill-dir>
```

It enforces the mechanical rules — strict-YAML frontmatter (lenient
loaders accept scalars like an unquoted "Not for: ..." that break other
tools), name regex + directory match, description caps, body length,
mandatory evals with resolving fixture paths, TOCs in long references —
so eval rounds spend their budget on behavior, not formatting. Fix every
error; treat warnings as review prompts. Run it again at Step 8 before
finalizing.

### Step 6: Test with a fresh agent

Run each eval prompt against a fresh agent session with the skill installed
(a background `subagent` handle, or a separate session). The delegation is
observable in the delegation-observer strip (`reference/subagent-supervision.md`
§7); a fresh-agent session is never run foreground. Where feasible, also
run a baseline without the skill for comparison. The author must not grade
its own memory — only the fresh agent's observable behavior counts.

Mid-session installs may not be discoverable: the harness snapshots
available skills at session start, so a skill installed during the
authoring session can be invisible to same-session subagents. If the
subagent cannot see the skill, have it read the SKILL.md (and needed
references) from disk instead, and note the workaround in the report —
what this stops testing is description-based triggering, not the body.

Test with the models that will actually run the skill — at minimum one
Go-tier open model and one Zen-tier model (see
`reference/model-routing.md` at the repo root for current role bindings).
Guidance sufficient for a frontier model may underspecify for a mid-tier
one; that gap is a finding, not an annoyance. If the harness cannot vary
the model (e.g. subagents are pinned to one tier), document the deferred
validation in `evals.json` notes so it is re-run when the harness allows
— a documented deferral is honest; a silent skip looks like coverage.

For skills that must stop and ask the user before proceeding, a
single-turn eval cannot test the full behavior. Use a **two-turn
harness**: turn 1 expects the agent to stop at the gate and ask the
right questions; turn 2 resumes the same session with answers and
expects the answers recorded in the output artifact. Grade both turns.

#### The protocol is wired, not just described

The fresh-agent assertions above are executed automatically by
`skills/authoring-skills/scripts/run_behavioral_eval.py`, gated in the
two CI workflows `.github/workflows/eval-behavioral.yml` (scheduled)
and `.github/workflows/eval-per-change.yml` (per-change matrix). Both
pin the runner to a specific model via `--model` — the actual lane
IDs and dates live in
[references/eval-harness.md](references/eval-harness.md) § Lane & tier
precedence, not here (repo structure is cited; volatile facts are
not). The runner:

- loads every skill's `evals/evals.json`, launches a fresh agent per eval
  with `opencode run --format json`, and fails the build when the eval's
  typed `expect` block does not match (an eval without `expect` falls back
  to its `expected_behavior` substrings, narrowed to the final response —
  see *Typed assertions* below);
- writes one `kind=eval` run-log record per eval via RM-001's
  `log_run.py` (single source of truth — it does **not** redefine the
  schema), so `eval_pass=false` is observable out-of-band;
- supports `--limit` / `--skill` subset sharding, and `--event-fixture
  <path>` to replay a committed event stream through the matcher with
  no model and no network.
- honors a precedence: an explicit `--model` on the runner WINS over a
  manifest's `default_model_tier`. Under a pinned CI lane, the marker is
  INERT — it only steers a manifest-only local run (no `--model` flag).
  Five sibling manifests carry the marker as a tier-intent tag (not a
  steering claim); see `references/eval-harness.md` § Lane & tier
  precedence for the full truth and the sibling audit.

The hermetic per-PR gate (`ci.yml`) runs the structural validators
(`validate_skill.py` + `verify.mjs`) plus the typed-eval gate
(`check_typed_evals.py`); the behavioral fresh-agent evals live in the
separate scheduled workflow. A broken eval is caught red there, not on
every PR.

#### Typed assertions (`expect`)

An eval asserts behavior through exactly **three observable channels** — the
closed taxonomy. The *nature rule* picks the class:

| Behavior the eval checks | Class |
|---|---|
| Performs an action / calls a tool | `action` |
| Produces or edits a file | `artifact` |
| Is literally speech (restates, refuses, asks in prose) | `text` |

- **`action`** — a tool-event predicate over the `opencode run --format json`
  session stream: a V2 tool name plus argument globs (e.g. `edit` with a
  `path` glob, `shell` with a `command` glob). Use when the behavior is
  *doing* something to the environment.
- **`artifact`** — a file the agent wrote (a path glob resolved under the run
  workdir) plus key phrases that must appear in its content. Use when the
  behavior *produces a file*.
- **`text`** — a key phrase in the final response. Use only for behavior that
  is *literally speech*; a semantic outcome asserted as a verbatim substring
  is the classic mismatch this protocol removes.

```json
{
  "id": 1,
  "prompt": "record this eval run and tell me the ROI guardrail",
  "expect": {
    "action": [{"tool": "shell", "args": {"command": "*log_run.py*"}}],
    "artifact": [{"path": "**/SKILL.md", "phrases": ["name:", "description:"]}],
    "text": ["out-of-context"]
  },
  "expected_behavior": ["human-readable intent kept alongside the typed block"]
}
```

`expect` wins when present; `expected_behavior` may stay beside it as
human-readable intent. When `expect` is absent, `expected_behavior` is
required and runs as the legacy text-class path (flagged `legacy_assertion` in
`coverage-gaps`).

**Headless-observability principle.** An eval may assert only what a
single-shot fresh-agent run can exhibit. Such a run has no turn-taking and no
user to interview: restate extracted steps and list unresolved specifics as
open questions instead of inventing an interactive behavior. A predicate may
target only the three observable channels above.

**Migrate on touch.** Any eval that fails, is touched, or is selected as a
canary MUST migrate to a typed `expect` block in the same change. Enforced:
`validate_skill.py` + `scripts/verify.mjs` reject an eval carrying a
`default`/`core` marker without `expect`; `scripts/check_typed_evals.py`
(pre-commit hook + CI quality-gates) rejects a NEW or CHANGED eval without one.
Un-migrated evals are telemetered in `coverage-gaps.legacy_assertion_evals`.

The full JSON schema and the event-stream envelope live in
[references/eval-assertions.md](references/eval-assertions.md).

#### Additive eval markers (`evals.json`)

Three OPTIONAL markers extend the eval protocol (backward-compatible; files
without them default to included / Go-tier):

- `timeout: 600` on an eval — per-eval stall budget in seconds (default
  240, or env `BEVAL_TIMEOUT_SECONDS`). Use it for a known-heavy eval; the
  runner's fresh-retry budget still bounds the total.
- `deferred: true` on an eval — excluded from the default run because it
  needs a real browser / harness unavailable in the headless gate (e.g.
  `writing-e2e-tests`). The runner's `--list` omits it; re-run explicitly
  with `--include-deferred` when the harness allows. A documented deferral
  is honest; a silent skip looks like coverage.
- `default_model_tier` — top-level on `evals.json` (or per-eval override)
  declares the tier the runner pins for a manifest-only local run. The
  `--model` flag WINS over this marker (loader precedence: the runner's
  tier fallback at `run_behavioral_eval.py:99` and the `model or
  e["model_tier"]` resolution); under a pinned CI lane the marker is INERT, and
  it only steers an unflagged local invocation. Five sibling manifests
  carry the marker as a tier-intent tag — see
  [references/eval-harness.md](references/eval-harness.md) § Lane &
  tier precedence for the full truth and the sibling audit.

### Step 7: Iterate on observed behavior

Generalize from feedback — the skill will run against prompts far outside
the eval set, so fix root causes rather than overfitting to eval wording.
Read the transcripts, not just outputs: remove sections that send the model
down unproductive paths; make prominent what it missed. Explain *why* things
matter instead of stacking ALL-CAPS MUSTs — all-caps is a yellow flag that
reasoning is missing. Repeat Steps 6–7 until evals pass and the user is
satisfied.

**Iterate-round quarantine line.** Each new launch in the iterate loop
runs against evals that may already be in `quarantine.json` after three
consecutive failures across prior rounds — and a launch with zero
selected evals is a silent no-op (exit 0, stdout `no evals selected`).
Re-include deliberately re-tested evals with `--include-quarantine`
(the sanctioned authoring-loop path; honest results still recorded).
See [references/eval-harness.md](references/eval-harness.md) §
Quarantine & selection diagnostics for the mid-iteration hazard and
the per-skill manual-reset path.

**Propagate fixes to sibling skills.** When a test round exposes a
defect in wording or structure this library uses in more than one skill
(shared step patterns, shared conventions), check the siblings for the
same latent defect and fix them in the same change — an eval only ran
against one skill, but the defect class rarely lives in just one.

**Propagation completeness includes sibling fixtures, not just sibling
skills.** When several new eval scenarios in the same authoring round
share a boilerplate verifier pattern (e.g. a `type-check.js` regex
checking a module's export shape, copy-pasted into scenario-A,
scenario-B, scenario-C's `scripts/`), a fix discovered while iterating
on one scenario (e.g. loosening the regex to accept both ESM `export`
and CommonJS `module.exports`, because the fixture family's own
convention is CommonJS) must be grepped across every sibling scenario's
copy, not just the one(s) currently being iterated on — `grep -rn
'<the exact pattern>' evals/fixtures/*/scripts/` before finishing the
round. A fixture defect that regresses one scenario in five is easy to
miss because the other four still pass; found during the
`tdd-sequencing` round's independent review (one of four TDD scenario
fixtures still carried the pre-fix ESM-only regex its three siblings had
already been corrected to accept CommonJS too).

**Encode every fix as an eval assertion before declaring stable.** When a
test round finds a defect and you fix it, add an expected_behavior line
that asserts the fixed behavior (tag it, e.g. `[fix-verified]`). The
reports from a test round are ephemeral; `evals.json` is the regression
net. A fix that exists only in the skill body can be silently reverted by
a future edit — a fix that exists as an assertion cannot. Also scan skill
instructions and references for content that gives away eval answers
(project-specific examples mirroring eval scenarios): it inflates eval
results and leaks one project's details into a portable skill. Fixture
data may be project-flavored; instructions must not be.

### Step 8: Finalize and install

1. Offer to optimize the description: draft should-trigger and
   should-not-trigger phrasings and verify the description catches the
   former and excludes the latter. The near-misses matter most — queries
   sharing keywords with the skill that need something else.
2. Run `./install.sh` from the repo root and verify the symlink appears in
   the global skills directory.
3. Commit with a message noting what the skill covers and its eval status.

## Library conventions (ai-framework)

These apply to every skill in this library, on top of the general guidance:

- **Gerund names**: `writing-e2e-tests`, `iterating-on-ui` — never vague
  (`helper`, `utils`).
- **Description headroom**: target ≤900 characters. The hard cap is 1024
  and pushy descriptions grow toward it — a description written at the
  cap leaves no room for the trigger-optimization pass or future
  negative triggers.
- **Skill-relative paths are explicit**: when instructions name a path
  that could be mistaken for a project path (`references/stacks/`),
  say "resolved against this skill's own directory — not the project's".
  A fresh agent operating inside a project repo defaults to project-
  relative reading.
- **Evals are mandatory**: no skill merges without `evals/evals.json`.
- **Use-case inventory mandatory**: every skill carries
  `references/use-cases.md` (the behavior-level requests it serves, mapped to
  evals) and links it from SKILL.md; coverage is mapped rows / total rows, and
  below 80% requires a narrow dated exemption. The format lives in
  [references/use-case-inventory-format.md](references/use-case-inventory-format.md);
  `validate_skill.py` enforces it via `check_use_case_inventories.py`.
- **Roles, not model IDs**: skills say "escalate to the `planner` role",
  never "use glm-5.2". Bindings live only in `reference/model-routing.md`.
- **No volatile facts in skill bodies**: prices, model names, deprecation
  dates, version-specific behavior all belong in dated files under the
  repo-root `reference/` directory.
- **Stack plugin pattern**: skill workflows stay framework-neutral.
  Stack-specific detail goes in `references/stacks/<slice>.md` scoped to
  that skill's discipline. The workflow includes a selection step:
  identify the project stack from its rules file (`AGENTS.md` /
  `.opencode/agents.md`), load the matching stack reference if present,
  proceed generically and flag the gap if not.
- **Loops close on objective signals**: test exit codes, screenshots,
  computed styles — a skill must never declare success from intent alone.
- **Cross-skill contracts have one source of truth**: when a skill
  consumes another skill's output artifact, link the producer's
  reference file (relative sibling path, e.g.
  `../producer-skill/references/format.md`) instead of duplicating the
  format. The library installs as a set, so the sibling resolves in
  both the repo and the symlinked global layout.
- **A bundled script's "run as main" gate must survive a symlinked
  install**: the common ESM pattern `import.meta.url ===
  pathToFileURL(process.argv[1]).href` compares a REAL path
  (`import.meta.url`) against an UN-REALPATH'D one when the skill is
  invoked via its symlinked global location
  (`~/.config/opencode/skills/<name>/scripts/x.mjs` → real file
  elsewhere) — the strings differ, the gate is false, `main()` never
  runs, and the script exits 0 having silently written nothing. Found
  independently in `capturing-ui-evidence/scripts/capture.mjs` and
  `auditing-accessibility/scripts/audit.mjs`; fix both sides:
  `realpathSync(process.argv[1])` before comparing (fall back to the
  un-realpath'd comparison too, so a copied-not-symlinked invocation
  still matches). Any new bundled script with a "run directly vs.
  imported as a module" gate must test this under a symlink, not just
  a plain `node script.mjs` invocation.
- **Maintainer review discipline**: a separate session re-verifies each
  skill before merge — run `python3 skills/authoring-skills/scripts/validate_skill.py --all`,
  a leak scan, and exercise each bundled script/gate directly (re-run the
  evals from a fresh copy, try to break the failable verifier by hand,
  read the produced artifact). Never trust the author's report. The
  single-reviewer posture itself lives in `skills/reviewing-code/SKILL.md`.

## Improving an existing skill

Enter the loop at Step 3: snapshot the current version, confirm or create
evals, then test the existing skill to establish a baseline before editing.
Preserve the skill's `name` (and directory name) unchanged. Diagnose before
rewriting — read transcripts of the skill in use where available.

When this library is consumed via symlinks (`~/.config/opencode/skills/*`
→ this repo), editing a SKILL.md edits the **source repo**, not the
consumer project. Decide per task: edit the source directly (and
commit/PR in the skills repo) when the improvement is independent, or
capture it as a handoff proposal when you are mid-feature-build and want
to keep the feature branch scoped. In a framework exercise (a session
working a target repo), the capture shape and promotion rules are owned
by `reference/self-improvement.md` — candidates are captured, not fixed
inline. Don't let framework tweaks ride along inside a feature PR
unless they are required by that feature.

## Writing style essentials

Imperative form. Third-person descriptions (they inject into the system
prompt). Consistent terminology — one term per concept throughout. Concrete
examples over abstract explanation. Provide one default approach with an
escape hatch, not a menu of options. Forward-slash paths only.

## References

- [references/use-case-inventory-format.md](references/use-case-inventory-format.md) — the canonical use-case inventory format, coverage formula, deferred-mapping rule, dated-gap and exemption contract, valid/invalid examples, and validator command.
- [references/use-cases.md](references/use-cases.md) — this skill's own use-case inventory.
