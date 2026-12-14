# Model Routing

**2026-11-30 pass (Go-first):** every role defaults to a live **Go flat-rate**
model (`opencode-go/`). Free use remains an explicit opt-in through
`AI_FRAMEWORK_FREE_TIER=1` or a per-session model switch. The stored OpenCode
key used for the Zen and free probes is expired, so **no free opt-in or Zen
escalation is currently live-verified**. `deepseek/deepseek-flash` is the only
live-verified escalation fallback. These are availability outcomes, not claims
that the underlying models are deprecated.

**2026-12-14 provisional cost rebind (owner directive):** the combined
`triager` / `curator` role defaults to `deepseek-v4.1-flash`. In the 2026-12-14
Go 5-hour window `gemini-4-argon` (13.3×/16.7×/33.3× deepseek-v4.1-flash
input/output/cache-read prices) drew 68.6% ($5.33 of $7.77 list-price-
equivalent) across 102 assistant turns and the Go 5-hour limit tripped at
14:35Z. `gemini-4-argon`'s prior basis (AA Intelligence Index 51; a
`refining-issue-acceptance` improvement on 2026-11-30) is recorded below as
prior evidence; mapped-skill canary re-verification is pending the
cost-aware-model-routing pass. Other defaults remain unchanged. An unchanged
default is an incumbent, not a declaration that every role is fully settled or
uniformly high quality.

Retrieval: catalogs, docs, runtime registry, and routing probes **retrieved
2026-11-28**. Role-specific evidence includes results through **2026-11-30**.
Liveness uses a fresh `opencode run -m <provider>/<model> "Reply with exactly:
OK"`, never `--continue`, with a 25s wall cap. Candidates must also be in the
runtime registry (`opencode models`) and their tier catalog. Access restrictions
(opt-in, consent, region, expired key) fail the gate. Timeouts are never extended
to rescue a candidate, and Extra Usage is never enabled on the user's behalf.

Maps workflow **roles** to recommended models. Skills reference roles only;
this file is the single place model IDs appear.

## Contents

Core routing table — Skill coverage — Benchmark evidence principles — Hard
exclusions — Free opt-in — Provider notes — Vision capability strategy —
Update procedure — Council

## Core routing table

| Role | Default — Go flat-rate (`opencode-go/`) | Free opt-in (`AI_FRAMEWORK_FREE_TIER=1`) | Escalation — live-verified fallback | Bench basis for default |
|---|---|---|---|---|
| `planner` / `architect` | kimi-k3.1-pro (alt gemini-4-argon) | — | deepseek/deepseek-flash | Incumbent retained. Argon wins designing-architecture, securing-ci, and the routing semantic check, but `modeling-threats` remains infrastructure-incomplete and both models fail the Azure case. |
| `implementer` | deepseek-v4.1-flash (alt kimi-k3.1-pro) | — | deepseek/deepseek-flash | Incumbent retained. Hy4 stalled in all three bounded `implementing-features` attempts; it matches on release/observability but cannot replace the incumbent. |
| `triager` / `curator` | **deepseek-v4.1-flash** (alt kimi-k3.1-pro) | — | deepseek/deepseek-flash | 2026-12-14 provisional cost rebind: Argon drew 68.6% ($5.33 of $7.77) of the 2026-12-14 Go 5-hour window at 13.3×/16.7×/33.3× deepseek prices and tripped the Go 429 at 14:35Z. Prior Argon basis: AA Intelligence Index 51 (2026-11-28); `refining-issue-acceptance` improvement. Canary re-verification pending. |
| `test-writer` | deepseek-v4.1-flash (alt kimi-k3.1-pro) | — | deepseek/deepseek-flash | Incumbent retained. Hy4 passes the corrected unit-red-first case, but its e2e case remains infrastructure-incomplete; integration red-first fails on both models. |
| `debugger` | kimi-k3.1-pro (alt gemini-4-argon) | — | deepseek/deepseek-flash | Both models pass all five debugging canaries; no demonstrated advantage. |
| `reviewer` | mimo-v2.6-pro (alt kimi-k3.1-pro) | — | deepseek/deepseek-flash | Incumbent retained because Haiku fails `auditing-accessibility`. Mimo's other review cases are infrastructure-caveated, so the incumbent is not declared fully settled. |
| `skill-reviewer` | kimi-k3.1-pro (alt minimax-m3) | — | deepseek/deepseek-flash | Both models pass `sourcing-external-skills`; no demonstrated advantage. |
| `skill-author` | minimax-m3 (alt minimax-m3.1-flash) | — | deepseek/deepseek-flash | IFBench 82.9% remains the instruction-following basis; both models pass the available authoring canary. |
| `vision-critic-fast` | minimax-m3 (alt gemini-4-argon) | — | deepseek/deepseek-flash | Native image input; M3 and Argon both pass capture/correction canaries. M3's 0.88s routing probe favors iteration latency. |
| `vision-critic-final` | deepseek-v4.1-flash (alt kimi-k3.1-pro, gemini-4-argon) | — | deepseek/deepseek-flash | Both DeepSeek and Argon pass runtime UI validation. Argon's independent MMMU-Pro 88% does not establish a local UI-sign-off advantage over the validated DeepSeek seat. |
| `council-member` | qwen3.8-flash + gpt-5.6-luna + glm-5.3-flash + deepseek-v4.1-flash + minimax-m3.1-flash + mimo-v2.6-pro | — (free cannot serve a nested subagent; see Council) | deepseek/deepseek-flash (single-model fallback only) | Six families in six seats. Qwen4 Max wins architecture and product synthesis but fails the incident case with a forbidden file write; the current chairman also fails the incident's technical-fidelity gate. No promotion. |

## Skill coverage

Every skill maps to one role. Mutation is role-level (the core table and
`agents/*.md`); this table is the coverage check that no skill hides behind
indirection.

| Role | Skills |
|---|---|
| `planner` / `architect` | designing-architecture; facilitating-product-vision; designing-cicd; deploying-to-azure-swa; deploying-with-supabase; securing-ci; modeling-threats; optimizing-model-routing |
| `implementer` | implementing-features; releasing-a-version; observing-runs |
| `triager` / `curator` | triaging-requirements; managing-github-issues; refining-issue-acceptance |
| `test-writer` | writing-unit-tests; writing-integration-tests; writing-e2e-tests |
| `debugger` | debugging-test-failures |
| `reviewer` | reviewing-code; reviewing-security; auditing-accessibility; auditing-supply-chain; validating-against-official-docs; handling-security-incidents |
| `skill-reviewer` | sourcing-external-skills; orchestrator skill verification (no standalone skill) |
| `skill-author` | authoring-skills |
| `vision-critic-fast` | capturing-ui-evidence; correcting-ui |
| `vision-critic-final` | validating-ui |
| `council-member` | council + council-architecture / council-performance / council-product / council-security / council-ux |

## Benchmark evidence principles

**Benchmarks shortlist candidates; role-specific evidence decides bindings.**
Do not use an unrelated aggregate score to compensate for a failed skill case.
Independent reproduction outranks multi-source cross-checking, and vendor-only
scores are tier filters only. Match the benchmark to the work, record source,
date, model/checkpoint, reasoning effort, harness, and benchmark version, and
treat small differences as noise. Harness choice can move results materially.

Current decisive evidence, retrieved 2026-11-28:

- **AA Intelligence Index v5 (independent):** Gemini 4 Argon 51, Kimi K3.1 Pro
  47, Qwen4 Max 43, Hy4 35, Claude Haiku 5.5 36, DeepSeek V4.1 Flash 1017 32,
  MiMo-V2.6-Pro 30, MiniMax M3.1 Flash 29, MiniMax M3 19. This is a generalist
  signal, not a universal role ranking.
- **Terminal-Bench (independent):** Kimi K3.1 Pro 68.2% (4.1), Gemini 4 Argon
  58.1% (4.1), Hy4 37.9% (4.1), MiMo-V2.6-Pro 35.4% (4.1), DeepSeek 1017
  32.3% (4.1), Qwen4 Max 48.5% (4.0). Useful for autonomous-loop work.
- **FrontierCode-AA 2.0 (independent):** Claude Haiku 5.5 34.9%, Hy4 31.2%,
  DeepSeek 1017 28.2%, Qwen4 Max 26.5%, Kimi K3.1 Pro 25.5%, MiMo-V2.6-Pro
  24.0%. Useful for merge-ready implementation and review, but only a proxy for
  test effectiveness and defect-specific review.
- **IFBench (independent):** MiniMax M3 82.9% — top eligible instruction-following
  result; the higher Grok rows remain excluded.
- **MMMU-Pro (independent):** Gemini 4 Argon 88%, Kimi K3.1 Pro 83.9%, DeepSeek
  1017 80.6%, MiniMax M3 78.6%. This is academic multimodal reasoning, not a UI
  judgment substitute.
- **Local role evidence (2026-11-28/30):** use mapped skill fixtures, explicit
  negative cases, executable verification where available, and semantic review
  where typed assertions are insufficient. Provider-limit and other
  infrastructure outcomes remain separate from content failures. No PASS→FAIL
  transition may be hidden by a role-wide average. An incumbent retained on
  incomplete evidence is not thereby certified best.
- **Vendor-only caveat:** LongCat 2.5's relevant results are vendor-reported by
  Meituan and did not decide a binding.

## Hard exclusions

Never bind, recommend, or escalate to these models in any tier, for any
persona or workflow. **Exclusions sit above all scores.**

| Excluded ID | Tier(s) | Reason |
|---|---|---|
| `grok-4.5` | Go, Zen | user directive (2026-08-14): grok family excluded from everything |
| `grok-4.6` | Zen | same |
| `grok-build-0.1` | Zen | same |
| `claude-fable-5` | Zen | user cost directive (2026-09-13): peak-tier pricing ($10/$50) — manual invocation only, never bound in any loop |
| `claude-fable-5-1` | Zen | same |
| `gpt-6-astra` | Zen | same |
| `claude-sonnet-5` (and all sonnet IDs) | Zen | user directive (2026-09-18): eliminated entirely in favor of deepseek/deepseek-flash; not bound in any role or alt list |
| `glm-5.3` | Go, Zen | user cost directive (2026-10-01): never bound in any tier; the flash variant is a separate allowed ID |
| `glm-5.2` | Go, Zen | same directive (2026-10-01) |
| `kimi-k3` | Go, Zen | user cost directive (2026-10-03): console-disabled as too expensive; never bound in any tier |
| `gpt-6-luna` | Go, Zen | rejected on the 2026-09-29 eval-lane pass (3/3 CI canary failures) plus `/responses`-only protocol; excluded 2026-10-03 |

The grok exclusion applies automatically to new grok IDs. The peak-pricing
class covers `gpt-5.5`, `gpt-5.5-pro`, and any new $10/$50-tier ID, including
`gpt-5.4-pro`; the Astra and Claude Fable families are also excluded.
`kimi-k3.1-pro` is a distinct ID from `kimi-k3` and is not covered by the K3
cost directive. These models may be invoked manually by the user for
experiments; they must never be bound by a role, agent, or loop in this repo.

## Free opt-in

Free models are not defaults. The two opt-in paths are the
`AI_FRAMEWORK_FREE_TIER=1` toggle or an explicit per-session `*-free` model
switch. **No free model currently holds a live-verified opt-in binding:** every
free probe on 2026-11-28 failed on the expired OpenCode key. Replace the key and
re-probe before proposing a free model again. `tidepool-alpha-free` also has a
catalog/docs mismatch and is not a candidate.

**Nested-subagent constraint:** free models cannot serve nested Task subagents,
so free use never applies to the council or an in-session dispatch whose target
is free-bound. A framework persona remains Go-bound and does not hit this.

## Provider notes

- **Go / Go Plus (flat-rate):** default tier. Config prefix `opencode-go/`.
  Current bindings and proposed alternatives were live-probed on 2026-11-28.
  Go Plus is $40/month. Usage now shares one allowance across paid models;
  per-model monthly limits determine allowance draw rather than independent
  budgets. After the final throttled comparison on 2026-11-30, the live meters
  were rolling 15%, weekly 6%, monthly 80%. Gemini 4 Argon's 50% discount is
  scheduled to end 2026-11-30 and must be repriced on the next pass.
- **Free tier:** opt-in only, and currently unverified because of the expired
  OpenCode key. Do not substitute Go-only free IDs for the required docs-listed
  Zen free models.
- **Zen (PAYG):** config prefix `opencode/`. Catalog and runtime-registry
  membership do not make a model live when the key is expired. All 19 selected
  Zen escalation probes failed with `api_key_expired` on 2026-11-28, so no Zen
  model is a live-verified escalation in this pass. Replace the key and re-probe
  before restoring frontier alternatives.
- **Direct-key lane:** config prefix `deepseek/`. `deepseek/deepseek-flash`
  (DeepSeek-V4.1-Flash-1017) answered in 0.96s and `deepseek/deepseek-v4-pro`
  in 1.99s on 2026-11-28. The direct lane is an explicit opt-in fallback and is
  billed separately from OpenCode.
- **CI eval lane:** unchanged at **`opencode-go/deepseek-v4.1-flash`** on the Go
  flat-rate lane, authenticated by the repo's `OPENCODE_API_KEY`. Role-binding
  changes do not silently rebind the separately validated CI lane. Weekly runs
  use one default canary per skill; monthly runs use the full included suite.
  The RM-056 fallback switches a log-proven-degraded run to the direct
  `deepseek/deepseek-flash` API and marks the lane in the report. Requires the
  workspace Global region.

## Non-chat models (decision endpoints)

Decision endpoints return typed decisions rather than chat output. Current
catalogs include `jev-1.13` (Zen) and `jev-1.14` (Go), plus Gemini and GPT
decision models. **They are never role-binding candidates** and are not ranked
in this pass. Do not use a decision endpoint as a planner, reviewer, or council
substitute.

## Vision capability strategy

The UI loop requires native image input. Current seats are unchanged:

- **`vision-critic-fast`:** MiniMax M3 on Go (native image input; MMMU-Pro
  78.6%; 0.88s routing probe). Gemini 4 Argon remains the alternative for
  higher-resolution multimodal reasoning when its additional latency and price
  are justified. Its MMMU-Pro is now independently measured at 88%.
- **`vision-critic-final`:** DeepSeek V4.1 Flash on Go (MMMU-Pro 80.6%, plus
  the prior repository UI side-by-side and current runtime-validation pass).
  Gemini 4 Argon (MMMU-Pro 88%) and Kimi K3.1 Pro (83.9%) are alternatives, not
  automatic replacements. A replacement requires a real-page
  `validating-ui`/`correcting-ui` acceptance cycle with a demonstrated
  advantage.
- **Free opt-in:** no currently live-verified free multimodal binding. The
  previous Nemotron option failed on the same expired OpenCode key and must be
  re-probed before restoration.

## Update procedure

0. Run `python3 scripts/model-liveness-check.py` first. A red canary means the
   current bindings are already stale.
1. Fetch the Go and Zen catalogs, runtime registry, docs free list, and pricing
   or deprecation notes. Do not silently mix snapshot and live evidence.
2. Gate candidates on catalog + registry + a fresh live probe on the intended
   tier. Access restrictions and expired keys fail the gate.
3. Match independent benchmarks to each role's dominant trait. Public
   benchmarks shortlist; they do not decide mixed-skill roles alone.
4. Compare incumbent and challenger on every mapped skill canary. Preserve
   per-skill outcomes, explicit negative cases, repeated variability, and
   infrastructure evidence separately from content verdicts. No regression may
   be hidden by another skill's improvement.
5. Advance only with no unexplained regression. Run remaining nondeferred
   cases and environment-specific checks before treating a binding as settled;
   keep deferred/live-browser/live-cloud gaps explicit.
6. Update this core table and the matching council grounding. Commit the
   evidence and applied decisions in the commit message and PR description;
   this file carries current state only, not an in-file changelog.
7. Generate the expectation JSON from the approved table and run
   `skills/optimizing-model-routing/scripts/verify_rebind.py` from the skill's
   own directory with `--repo <repo-root> --expect <file>`. Exit 0 is required.
8. For a changed council seat, rerun the 3-prompt seat validation and revert to
   the recorded alternative on failure. Do not present a one-family result as
   a full council.

## Council

- The Go council remains six families in six seats: `qwen3.8-flash` (chairman),
  `gpt-5.6-luna` (performance), `glm-5.3-flash` (architecture),
  `deepseek-v4.1-flash` (security), `minimax-m3.1-flash` (UX), and
  `mimo-v2.6-pro` (product). No seat changed in this pass.
- Qwen4 Max remains a challenger, not the chairman. It won the architecture and
  product fixed-lens comparisons, but its incident response performed a
  forbidden `INCIDENT-RECORD.md` write. The incumbent's incident response also
  failed, through an invalid package-pinning claim and incomplete required
  structure. Neither chair is certified by the current evidence.
- A frontier multi-family Zen council cannot be live-verified with the expired
  key. The only current escalation is `deepseek/deepseek-flash` as a
  single-model fallback; it is not presented as a full council.
- Council only for planning and review. Raw execution stays single-model.
  Always surface disagreements and never let one model silently override
  another.
