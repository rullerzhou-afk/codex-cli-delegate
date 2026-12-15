# Changelog

Historical per-feature test counts live here so the README can report one
current, unambiguous repository total. For the current total and the single
command that produces it, see [Tests](README.md#tests).

## Unreleased — optional Qoder profile: DeepSeek-Flash (2026-12-15)

- `qoder_model` (MCP) / `--qoder-model` (CLI) also accepts `DeepSeek-Flash`
  at a fixed `max`. The default stays `Qwen4-Max` / `xhigh`; the other
  profiles are unchanged.
- Qoder's own records name it by the internal key `dfmodel` (pinned in
  `NATIVE_KEYS`). The key carries no version: on 2026-12-15 Qoder's model
  description says DeepSeek-Flash is DeepSeek-V4.1-Flash-1214, but
  verification proves only Qoder's DeepSeek-Flash, not which release it
  serves.
- Only naming Qoder together with DeepSeek selects this profile; it and the
  `opencode` route are separate, and neither stands in for the other.
  `DeepSeek-V4-Pro` stays outside the table.
- Add 1 Python fixture in `test_qoder_backend.py` and extend the profile
  table, internal-key, unknown-model and damaged-profile cases.

## Unreleased — clearer Claude-only input rejection (2026-12-14)

- `read_dirs` / `required_files` (`--read-dir` / `--require-file`) still
  apply only to the Claude backend, and other backends still refuse them with
  `wrong_backend` before a job exists. The shared message now says so and
  points to listing readable absolute paths in the task text; it lives in one
  constant (`delegate_transport.CLAUDE_ONLY_INPUTS_MESSAGE`).
- The MCP `delegate_start` and `delegate_revise` descriptions state that both
  fields are Claude-only, and the MCP error result for this rejection adds a
  `hint`: drop the fields and resubmit with a new `request_id`, or retry the
  original `request_id` unchanged only when the earlier outcome is unknown.
  The CLI message carries no hint; CLI help marks both options Claude-only.
- Request registration is unchanged: a refused request keeps its
  `request_id`, so changed inputs on the same ID still fail with
  `request_conflict`.
- Add 6 Python fixtures (5 in `test_codex_backend.py`, 1 MCP stdio fixture in
  `test_mcp_sdk.py`).

## Unreleased — optional Codex profile: gpt-6.3-astra (2026-12-14)

- `codex_model` (MCP) / `--codex-model` (CLI) also accepts `gpt-6.3-astra`
  at a fixed `xhigh`. The default stays `gpt-6.2-sol` / `xhigh`; the other
  profiles are unchanged.
- Codex 0.177 catalogs list `gpt-6.3-astra` with efforts `low` to `ultra`
  plus a new `persistent` level (a 24-hour budget refreshed every 12 hours,
  with proactive follow-up work). `ultra` (automatic sub-delegation) and
  `persistent` do not fit a fixed, verified one-turn round, so a saved astra
  record at either, or at `max`, is refused with `codex_profile`.
- Add 3 Python fixtures and extend the unknown-model and native-verification
  fixtures.
- Live macOS runs from a Claude Code coordinator (desktop runtime 0.177.4):
  one read-only round and one same-session revision verified as
  `gpt-6.3-astra` / `xhigh`, and one more read-only job through an installed
  copy verified the same. The MCP `codex_model` path for astra is covered by
  fixtures only.

## Unreleased — local Qoder backend (2026-12-02)

- New `qoder` backend runs the local Qoder CLI (`qodercli`, international
  edition) once per round: `--print --output-format stream-json`, the prompt
  on stdin behind the round marker, and `--resume <session>` for revisions.
- Fixed per-model profiles in `qoder_backend.PROFILES`: `Qwen4-Max` / `xhigh`
  (default), `GLM-5.4`, `Step-5` and `GLM-5.3-Flash` / `high`. `qoder_model`
  (CLI `--qoder-model`) selects one; anything else is refused with
  `qoder_model_unknown` before a job exists. The preflight checks the CLI
  options and that the signed-in account lists the model.
- Delegated runs use `--permission-mode dont_ask`, `--tools` and
  `--allowed-tools` from `qoder_tools` (default `Read`/`Glob`/`Grep`),
  `--disallowed-tools` for the built-in MCP proxy tools, `--setting-sources ""`
  and `--strict-mcp-config`, and a per-run settings layer that turns off
  auto-update and AI-code statistics.
- Qoder's own records name models by internal keys (`NATIVE_KEYS`).
  Verification requires one init and one successful result event in one
  session, the CLI name on the stream side, the pinned key in runtime-config,
  transcript assistants and `modelUsage`, the applied reasoning effort, the
  marked prompt in Qoder's transcript, and an offered tool list within the
  selection. The round's `total_credits` is reported as `qoder_credits`.
- MCP `delegate_start` gains `qoder_tools` and `qoder_model`; status, compact
  receipts, evidence export and notifications know the backend.
- Add 26 Python fixtures (`test_qoder_backend.py`) and extend the tool
  catalog, MCP schema and error vocabulary checks.
- Live: one read-only round per profile on qodercli 1.1.73 plus a
  same-session revision; on 1.1.103 a Qwen4-Max round with a revision, a
  GLM-5.3-Flash round and one round through the MCP server. All verified
  (0.06–0.57 credits per round).

## Unreleased — cwd case no longer fails resumed rounds (2026-11-20)

- On a case-insensitive macOS volume a job started with `--cwd .../projects/x`
  saved that spelling, because `realpath` keeps the caller's case. Round 0
  passes it to `codex exec -C` and verifies; a resumed round has no `-C`, so
  Codex records getcwd()'s stored case (for example `.../Projects/x`) and the
  literal comparison failed with `native turn cwd mismatch`, leaving the job
  in `needs_attention` with its checkout reserved.
- `validate_cwd` now saves the directory's on-disk spelling (macOS
  `F_GETPATH`, falling back to `realpath` elsewhere).
- The Codex and Pi cwd checks accept a recorded path that is the same
  directory (realpath equality, else `samefile`); a different directory still
  fails. `same_directory` requires absolute paths and an existing recorded
  directory.
- Compatibility with state saved before this change: checkout lock conflicts
  also compare key paths by on-disk case, required files are scoped by
  on-disk case, and MCP request digests keep the `realpath` spelling so a
  retry of an earlier request still replays.
- Add 10 Python fixtures (`test_cwd_case.py` and 3 in
  `test_codex_backend.py`); case-only ones skip on case-sensitive volumes.

## Unreleased — Codex and Pi model profiles, Codex Fast, recovery fixes (2026-11-18)

- Codex profile table: the `codex` backend defaults to `gpt-6.2-sol` /
  `xhigh`. `codex_model` (MCP) / `--codex-model` (CLI) selects
  `gpt-6.1-sol` / `xhigh`, `gpt-5.6-luna` / `max` or `gpt-6-luna` / `max`.
  An unknown model fails with `codex_model_unknown` before a job exists, and
  other backends reject the option with `codex_model_backend`. The job saves
  its profile; preflight, launch arguments, revisions and native verification
  use the saved values. Jobs saved on the earlier fixed `gpt-6-sol` fail at
  revision with `codex_profile`.
- Codex Fast: `codex_fast` / `--codex-fast` selects
  `service_tier="priority"` for one job, off by default. The catalog must
  advertise the tier for the job's model (`codex_fast_unavailable`), other
  backends reject it (`codex_fast_backend`), and a round whose tier was
  dropped records `service_tier_unverified` and goes to `needs_attention`.
- Codex runtime lookup tries the desktop app's nested
  `codex-cli/CodexCLI.app` binary first, then the older bundled path, then
  `codex` on `PATH`. The shell launcher next to it is never used, because
  process identity is checked against the executable path.
- Pi profile table: `pi_model` / `--pi-model` selects `xai/grok-4.7` with
  thinking `xhigh`; the default stays `openrouter/stealth/union-alpha` /
  `off`. Errors are `pi_model_unknown` and `pi_model_backend`. Auth and model
  preflight run per provider and require catalog thinking support for a
  reasoning profile. Native verification accepts Pi 1.3.0's system message
  and signed thinking parts, and fails a clamped level or another model.
- Recovery: completed historical rounds can prove a recorded PID was reused
  from two stable observations; current or unfinished rounds and uncertain
  identities still block. Claude SDK rounds that failed only on the
  placeholder-record check can be revalidated from a saved successful
  `sdk_result`, and both observed SDK entrypoint markers (`sdk-cli`,
  `sdk-py`) are recognized.
- 53 Python fixture tests were added. Current aggregate: 364 Python and 34
  JavaScript tests pass (portable 279 + 34, process identity 85).
- Live macOS runs from a Claude Code coordinator: `gpt-6.2-sol` / `xhigh`
  (read-only round plus same-thread revision, desktop runtime
  0.169.0-alpha.11.1), `gpt-5.6-luna` / `max` (one read-only round), and Pi
  1.3.0 `xai/grok-4.7` / `xhigh` (round plus revision). Fast has no recorded
  validation run; `gpt-6-luna` and the MCP `codex_model` / `pi_model` paths
  are covered by fixtures only.

## Unreleased — Clawd status hooks for SDK-delegated Claude

- The restricted SDK transport previously inherited none of the user settings'
  command hooks, so none of them ever ran. Before it writes the per-run
  `sdk-settings.json`, it now lifts only Clawd on Desk's status command hooks
  (entries whose command contains `clawd-hook.js`) out of the user settings file
  (`$CLAUDE_CONFIG_DIR/settings.json`, or `~/.claude/settings.json` when unset or
  empty) so the Clawd desktop HUD can show a delegated Claude session. Event
  names, matchers, timeouts, and async flags survive unchanged.
- Excluded on purpose: Clawd's HTTP permission hook (this transport runs with
  `permission_mode="dontAsk"`) and every other program's hooks. A missing,
  unreadable, malformed, or unexpected settings file simply contributes nothing,
  so a dispatch never fails over it. The CLI path is unchanged, and users
  without Clawd see no behavior change.
- 7 Python fixture tests were added, all portable (temporary `CLAUDE_CONFIG_DIR`
  or `HOME`, never the real `~/.claude`). Current aggregate: 311 Python and 34
  JavaScript tests pass (portable 226 + 34, process identity 85).

## Unreleased — extra writable directories for remote Codex

- A Windows Codex task can write one to four directories beyond its workspace
  with `--add-dir`, for example to update Codex's own skills. The site policy
  lists the allowed roots under `add_dirs`; requests must fall inside them and
  use `workspace-write`, which stays without network. The runner re-checks
  realpaths so a junction or symlink cannot widen the scope.
- Both parses of the native log now report `sandbox_policy` network access and
  writable roots. The runner receipt and the observer's second parse must each
  show exactly the requested roots and no network, or the round stays
  incomplete. Jobs created before this change keep working with an empty list.
- 4 Python and 4 JavaScript fixture tests were added. Current aggregate:
  304 Python and 34 JavaScript tests pass (portable 219 + 34,
  process identity 85).
- Live run: a Codex task updated the Windows machine's own copy of this Skill
  through `--add-dir`; see [validation](docs/VALIDATION.md).

## Unreleased — Windows Kimi dispatch

- The remote Windows dispatcher now runs Kimi Code as well as Codex
  (`--agent kimi`). A site opts in with a `kimi` block: the Kimi home, the
  fixed `kimi-code/k3-256k` / `max` profile, and the tools a task may choose.
  Each task picks tools with `--kimi-tool`; the default is read-only (Read,
  ReadMediaFile, Glob, Grep). Kimi has no sandbox on Windows: Write, Edit, or
  Bash act with the remote user's rights, so a failed or timed-out write task
  always carries `partial_write_risk`.
- The runner starts the npm entry script with `node.exe` directly, never
  through `cmd.exe`, which would cut the `-p` task at 8191 characters. It writes
  a per-job agent profile and an empty skills directory. It requires the
  existing `[thinking]` section to be `enabled = true` / `effort = "max"`
  without changing it, enforces the policy's git-only rule itself, and caps
  task text plus marker at 24,000 characters.
- Verification has two layers. The runner finds the session through Kimi's own
  index by exact id and cwd, then checks the marker, model, effort, bound tools,
  ending, and final text. The Mac fetches `state.json` and the main
  `wire.jsonl` in digest-checked chunks and repeats the checks in Python through
  the macOS adapter's `check_turn`. That function was extracted from
  `kimi_backend.verify` without changing its rules.
- `revise` continues a verified Kimi job's native session as a linked job
  (`parent_job`, `round`), with the verified record as its baseline. A session
  continued elsewhere since then is refused (`kimi_session_changed`). A parent
  still awaiting review becomes `superseded`.
- 11 Python and 10 JavaScript fixture tests were added. Current aggregate:
  300 Python and 30 JavaScript tests pass (portable 215 + 30, process identity
  85).
- Live runs on Windows 11 with Kimi Code 0.42.0 are recorded in
  [validation](docs/VALIDATION.md): a read-only task, a same-session revision,
  a write task, and a Codex regression run after the runner change.

## Unreleased — task wording for the Codex backend

- `skill/references/codex.md` adds a "Writing the task" section. Task text from
  a model coordinator such as Claude Code can read as adversarial or emphatic,
  and a provider-side pre-classifier may treat adversarial wording as a request
  for offensive security work. The section keeps every technical requirement,
  replaces adversarial vocabulary with engineering terms, gives an output
  sentence for review tasks, and asks the coordinator to rewrite and revise the
  same job after a refusal instead of switching model or route. `SKILL.md`
  points to it.
- The table sets default wording, not a ceiling: a confirmed security finding
  keeps accurate security terms. A new policy-text test pins that clause, the
  review output sentence, and the no-substitution rule.
- `docs/VALIDATION.md` now reports the current totals; it still showed the
  counts from before the Codex backend. Current aggregate: 289 Python and 20
  JavaScript tests pass (portable 204 + 20, process identity 85).

## Unreleased — Claude profile moves to Opus 5.5

- The fixed Claude profile is now `claude-opus-5-5` / `max` instead of
  `claude-opus-5` / `max`. Effort is still passed explicitly, because Opus 5.5
  defaults to `medium`. Model and per-entry effort verification are unchanged.
- A Claude revision records the current fixed profile on the job. When that
  profile differs from the job's saved one, the job also moves to the
  currently resolved Claude Code CLI, because each job pins a versioned CLI
  path that may predate the model. An idle SDK connection is then refreshed
  before the same session continues, just as it is for authorized additions.
  Same-profile revisions keep the job's pinned CLI.
- The fake Claude CLIs now report the model they were launched with instead of
  a hard-coded one. One new SDK lifecycle test moves an old-profile job to the
  current model and CLI, then checks that a same-profile revision keeps it.
- The executing Claude Code CLI must know `claude-opus-5-5`; 2.1.280 is the
  first version observed with it. The profile has fixture coverage only; no
  real run yet.

## Unreleased — local Codex backend

- Added a native `codex` backend: a separate local `codex exec` session with
  the fixed `gpt-6-sol` / `xhigh` profile. It mainly serves non-Codex
  coordinators such as Claude Code; a coordinating Codex opens it only on an
  explicit request for a separate session.
- Rounds run `codex exec --json`; revisions run `codex exec resume <thread>`,
  so corrections continue the same native thread. The prompt travels on stdin
  behind a per-round marker. Delegated runs pass `--ignore-user-config
  --ignore-rules`, so no MCP servers (including this delegate), notify
  programs, hook trust or day-to-day approvals carry over; only the user's
  `respect_system_proxy` feature is mirrored. `CODEX_THREAD_ID` and
  `CODEX_SQLITE_HOME` are removed from the worker environment.
- The default executable is the ChatGPT desktop app's bundled runtime; `PATH`
  and `--codex-bin` are fallbacks and overrides. Preflight checks the `exec` /
  `exec resume` options and requires the CLI's own `debug models` catalog to
  offer the exact model at `xhigh`; there is no fallback.
- `codex_tools` selects the sandbox: `read` (default, read-only), `write`
  (workspace-write) and `network` (requires write). Approval is fixed at
  `never`. The additive MCP input enters request digests only for Codex
  requests.
- Completion requires exit 0 and exactly one thread and one turn in the JSON
  stream, ending in `turn.completed`. The native rollout, found by thread id
  across day folders, must show the marked turn with the requested model,
  effort, cwd, sandbox, network access and approval.
  `task_complete.last_agent_message`, the last streamed `agent_message` and
  the `-o` file must agree. Revisions also check the pre-revision rollout
  prefix digest, and a later foreign turn fails closed.
- Each round reports the native Codex rate-limit snapshot as `quota`
  (`at_or_above_90`); dispatch is not paused.
- Evidence export understands Codex `agent_message` items, and notifications
  name the backend `Codex`.
- Tests: 17 new Codex backend tests plus catalog coverage. One real macOS
  two-round smoke, driven from Claude Code with desktop runtime
  0.155.0-alpha.9.2, verified the profile, sandbox, same-thread resume, and
  process identity.

## Unreleased — bounded Windows Codex SSH dispatch

- Added a separate, policy-bound `remote_codex_task.py` entry point and a
  content-addressed Windows Node runner. This is a single Codex `exec` carrier,
  not a fifth Claude/Kimi/OpenCode/Pi transport and not a generic remote shell.
- Pinned existing SSH host aliases, cwd roots, `CODEX_HOME`, model, effort,
  sandbox, approval policy, native Windows sandbox implementation, finite
  timeout, prompt hash, owner, and request ID. Prompt/task values travel over
  stdin rather than the PowerShell command string.
- Added request dedupe, one-task-per-cwd locks, private bounded streams,
  heartbeat/receipt state, PID plus process-start identity, conservative
  carrier-loss reconciliation, and exact native session/turn/log verification.
  The existing read-only observer remains the final completion authority.
- Kept the SSH carrier alive for the whole model run after a real Windows probe
  showed detached children die when the SSH session closes. Mac sleep/network
  loss can therefore terminate the task and leave partial writes; this phase
  intentionally has no detach/reconnect, queue, multi-agent, or remote stop.
- Live Windows 11 / Codex CLI 0.155.0 validation exposed a broken elevated
  sandbox that silently produced read-only turns. Completion now fails on
  actual model/effort/sandbox/approval mismatch. A policy-pinned, per-invocation
  `unelevated` fallback completed an exact file-write proof without changing
  persistent Windows or proxy configuration.
- Added a tri-state Windows process probe, partial-write recovery on every
  write-capable failure, and explicit stale-lock reclaim gated by human
  inspection plus exact request/cwd/PID/start-time proof. A controlled carrier
  termination exercised the full wait window and exact-lock reclaim.
- Made the independent native-log observer verify effective sandbox and
  approval policy, reject ambiguous turns and remote terminal-state injection,
  and validate the local exec stream identity before review.
- Current aggregate: 270 Python and 20 JavaScript tests pass across the
  portable and macOS process-identity groups.

## Unreleased — Pi / OpenRouter Union Alpha backend

- Added `pi` as a fourth external backend through the existing transport seam.
  It uses Pi's non-interactive JSON mode, one isolated native session per job,
  exact same-session revisions, and stdin task delivery.
- Fixed the route to OpenRouter `stealth/union-alpha` with thinking `off`.
  Every start/revision checks Pi capabilities, OpenRouter auth, and exact model
  resolution; every completed round verifies native session/cwd, unchanged
  revision prefix, actual provider/model, effective thinking level, completion,
  and visible final-text correspondence. No route/model fallback is accepted.
- Delegated Pi runs disable extensions, skills, prompt templates, themes, and
  project context files. The default tool selection is read/grep/find/ls;
  write/edit and whole-shell tools require explicit selection.
- Added Pi to CLI/MCP, status, notifications, evidence export, English/Chinese
  policy, capability docs, public contracts, architecture, and validation
  boundaries. Existing jobs and schema version remain compatible.
- Real macOS smoke: Pi 0.85.1 completed two rounds in the same isolated native
  session through OpenRouter Union Alpha, with model/effort/session evidence
  passing both times. Future stealth-model availability and pricing remain
  outside this repository's guarantees.
- Follow-up hardening records Pi's Node process through Darwin kernel identity
  after its argv title changes, normalizes malformed auth output, binds
  current-round effort/tool/completion evidence, requires a session header for
  evidence export, removes blocking duplicate revision probes, and documents
  the actual project-trust and offline flag semantics. A follow-up resolves the
  launcher interpreter from its shebang and tests identity through the Pi
  transport itself.
- Historical Pi aggregate at that update: 257 Python and 11 JavaScript tests
  passed across the portable and macOS process-identity groups.

## Unreleased — Phase 2: separate the runtime by responsibility

- Extracted persisted job/round access and schema/migration into
  `delegate_job_store.py`, ownership/reservation/request-dedupe into
  `delegate_ownership.py`, process identity/termination into
  `delegate_process.py`, live-blockers/reconciliation into
  `delegate_recovery.py`, and completion/acceptance transitions into
  `delegate_completion.py`. A shared `delegate_core.CliError` keeps one error
  class across the `claude_task`/`__main__` instances.
- Added `delegate_transport.py`, the provider adapter seam. `cmd_start` and
  `cmd_revise` select provider start/revision preparation through the adapter,
  and the CLI `worker_run` dispatch is provider-neutral; a new adapter (or test
  fake) is registered without editing that dispatch. The Claude Agent SDK
  idle-connection refresh (`sdk_scope_changed`/`close_idle`) remains a disclosed
  compatibility branch outside the adapter. At that phase boundary the public
  CLI/MCP allowlist permitted Claude/Kimi/OpenCode; the later Pi update extends
  it through the same seam.
- Moved the reusable process wait/timeout action into `delegate_process.py`, and
  the provider-neutral stop and acceptance transitions into
  `delegate_recovery.stop_transition` and
  `delegate_completion.apply_acceptance`; `cmd_stop`/`cmd_accept` are thin
  orchestration adapters. Added focused regression tests (never signals an
  arbitrary PID).
- `work/skill-verification/test_transport_seam.py` registers a fake adapter and
  drives `cmd_start` -> detached worker completion -> `cmd_accept` through the
  real provider-independent commands (the worker finds the fake via a test-side
  `sitecustomize`; no product plugin mechanism).
- Phase 2 itself preserved CLI/MCP JSON, tool schema, state directory, job/round
  shape, request receipts, profiles, permissions, quota, and error codes. A
  later additive route-identity fix exposes the saved `backend` in retained CLI
  `start`/`list` replies. Persisted fixtures and schemas remain unchanged; no
  schema bump. See [architecture](docs/ARCHITECTURE.md).
- Historical Phase 2 aggregate: 243 Python + 11 JavaScript tests passed locally
  with fixtures (no paid model call).

## Unreleased — Phase 1: tighten external-delegation policy

- Added the canonical [external delegation policy](skill/references/delegation-policy.md):
  positive and negative triggers, one-worker continuation, independent
  acceptance without a default second reviewer, controls-not-an-OS-sandbox, and
  co-installation precedence.
- Bound established user aliases to their canonical external backends at the
  Skill entry point. A native Codex worker cannot satisfy or impersonate a
  named external route; multiple explicitly named routes are each dispatched,
  while an unavailable route fails closed instead of falling back.
- Canonicalize and deduplicate route names before dispatch, require saved-backend
  and native-completion evidence before identity claims, align the distributed
  default prompt with the two-condition gate, and document that every active
  reservation needs a non-overlapping checkout even for read-only jobs.
- Updated the Skill frontmatter and main instructions, the retained CLI workflow
  reference, README, and README.zh-CN together for user-visible policy.
- Added durable policy-text contract checks. They keep the trigger and
  precedence text present; they do not prove stable model routing or quota
  savings, and they cannot verify the unavailable-route behavior end to end.
- Exposed the saved backend in retained CLI `start` and `list` results, clarified
  that custom state roots disable conflict detection across state roots rather
  than removing reservations, and pinned native model/effort verification across
  the Skill and both public READMEs.
- Historical aggregate for this phase: 240 Python + 11 JavaScript tests passed
  locally with fixtures (no paid model call).

## Unreleased — Phase 0: freeze the observable contract

- Separate job-state (`codex-cli-delegate/job-state`) and evidence-manifest
  (`codex-cli-delegate/evidence-manifest`) schema namespaces, enforced on read
  with fail-closed unknown-version handling.
- Added the `JOB_STATE_MIGRATIONS` mechanism, current-shape fixtures for
  existing/accepted jobs and manifests, and compatibility/rejection tests.
- Added the frozen public black-box suite over `delegate.py` and real stdio
  `delegate_mcp.py`.
- Added `run_tests.py`, a single machine-readable Python + JavaScript aggregate.
- Added portable Python 3.12 fixture CI and a stable, separately labelled
  `macos-process-identity` job. That job is the intended check; selecting it
  under branch protection or a ruleset is a maintainer action and is not
  configured or tested by this repo-only change. Added
  [validation boundaries](docs/VALIDATION.md) and
  [public contracts](docs/CONTRACTS.md).

## Tool capability update (2026-09-13)

Kimi's default read-only selection includes `ReadMediaFile`; `WebSearch`,
`FetchURL`, and `TodoList` are selectable. Claude supports `NotebookEdit` and
explicitly authorized `WebFetch`/`WebSearch`. OpenCode adds
`webfetch`/`websearch`/`todowrite`/`lsp`, with write/apply_patch aliases mapped
to edit. CLI and MCP share one catalog; `scripts/delegate.py capabilities` lists
it offline.

Historical result: **43 focused local checks passed.** One real Kimi 0.42.0
task used `ReadMediaFile`, returned image content, and correctly identified a
synthetic image's colors and shapes without Bash. New web/notebook/LSP tools
were not exercised against their real providers.

## Task-continuation update (2026-09-13)

Historical result: **173 Python and 11 JavaScript checks passed with local
fixtures**, including MCP parameter transport, configuration refresh, preserved
session/acceptance history, checkout conflicts, and long/comma command rules.
The real Claude smoke passed the first round, then the provider rejected the
second message (`reasoning_extraction`) before executing the newly authorized
command. Real execution of the new rule and post-accept continuation remain
**NOT TESTED**; the refusal was retained and the test job stopped without
switching model/account/session to retry it.

## Version compatibility update

Historical result: **five targeted tests** were added. Its **23 OpenCode
tests**, **15 CLI contract tests**, and **11 JavaScript checks** passed. The
installed 1.18.30 executable also passed the real option probe; other version
strings and changed record structures were tested with fixtures, not real
upgraded provider runs.

## Notification return path

Historical result: **31 notification checks** and **15 MCP/SDK checks** passed
with local fixtures. One actual isolated terminal event was received in its
original active Codex task, with a matching queue receipt. Idle-task delivery,
closed-app operation, and reboot recovery were not exercised by that smoke
check.

## Earlier complete suite

Historical result: the previous complete suite passed **164 Python tests and 11
JavaScript tests**, including real MCP protocol connections and the pinned SDK
driven by a fake CLI.
