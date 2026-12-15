# Codex CLI Delegate

[中文说明](README.zh-CN.md)

A community Codex skill for delegating coding and review work to **Claude Code, Kimi Code, OpenCode, Pi, Qoder, and a separate Codex session**, through a local **MCP server**, with same-session revisions and independent acceptance by Codex. The skill provides operating rules; MCP provides eight delegation tools. The original CLI entry point remains available.

It also dispatches bounded **remote Windows Codex and Kimi turns** over SSH, where Kimi can continue the same session, and observes existing Windows Codex turns. This policy-bound path and local multi-provider delegation are separate capabilities.

## What it does

- Keeps Claude Agent SDK sessions alive between revision rounds; resumes the saved native session after a worker restart.
- Adds authorized command rules and reference inputs to the same Claude job, refreshing an idle connection automatically. Accepted jobs can be continued with their prior acceptance preserved. Long paths and commas in command rules are supported.
- Defaults to no wall-clock termination; explicit runtime limits remain available, and old jobs can remove their limit during same-session recovery.
- Owns jobs by Codex task, locks checkouts, and deduplicates retried MCP requests. Kimi/OpenCode/Pi/Codex/Qoder retain native CLI adapters.
- Delegates to a separate local `codex exec` session (default `gpt-6.2-sol` / `xhigh`, other fixed profiles selectable per job) and resumes the same thread for revisions. This is mainly for non-Codex coordinators such as Claude Code; see [Codex](skill/references/codex.md).
- Delegates to the local Qoder CLI (`qodercli`, default `Qwen4-Max` / `xhigh`, four other fixed profiles selectable per job), verifies each round against Qoder's own transcript, and reports the credits it charged; see [Qoder](skill/references/qoder.md).
- Optionally sends macOS reminders and returns terminal results to the original Codex task for independent review, without model polling while waiting.
- Observes hooks and structured progress without repeated model calls to check status.
- Verifies native session, model, effort, completion, and formal output before handing work back for review.
- Retains local evidence and supports recovery and conservative process stopping.
- Pauses future Claude calls at observed 90% account quota while allowing an active round to finish.
- Dispatches one policy-allowlisted Windows `codex exec` or Kimi `-p` task over a life-support SSH carrier, then verifies the exact native session, turn, log, and artifacts independently. A Windows Kimi job can continue the same native session with `revise`.

`awaiting_review` means the execution evidence passed checks. Codex still needs to inspect the actual work before `accept`.

## When to delegate

This skill acts only on an explicit external route; a host routing skill still owns native-worker decisions. A new external job requires both an explicit request for Claude, Kimi, OpenCode, or Pi and one whole coherent responsibility — investigation, implementation, focused verification, and only the documentation that is tightly coupled — that can be transferred at acceptable coordination cost. Neither condition alone is enough. Continuing an external job this skill started, or recovering it after interruption, are allowed resolution paths that do not need a new explicit request.

Resolve canonical names and established aliases to backends before dispatch. For one responsibility, merge labels that resolve to the same backend and start at most one job per distinct canonical backend. A named route is fulfilled only after its saved `backend` is confirmed from the start record or status; model and effort claims also require native completion verification. The coordinating Codex must not label or report any worker as an external backend unless that saved backend matches, and a native worker cannot satisfy the route.

If you explicitly name multiple distinct external routes, one matching job is dispatched per backend with a self-contained responsibility. Several read-only reviewers may inspect the same subject, but every job holding a reservation occupies its checkout regardless of tool profile. Concurrent jobs, including read-only reviews, require distinct non-overlapping worktrees or clones; the same checkout and nested paths conflict. Those workers are requested participants, not extra reviewers added by default.

Do not start a new external job for native-worker-only requests, explicit solo work, casual explanations, tiny work, or work that is already nearly complete. Use one worker, forward new constraints promptly, and continue the same worker and job for rework instead of creating phase-named jobs. Independent Codex acceptance is mandatory; do not add a second external reviewer by default, and choose adversarial review only when you request it or the risk requires it. Worktrees and tool allowlists are specific controls, not an operating-system sandbox.

Without an explicit external route this skill does not claim routing precedence and does not start a new external job, but it still recovers and resolves jobs its tools previously started. In that no-route case, host routing may select a native worker. Once this skill starts an external job, its job, round, recovery, and acceptance rules apply through release of its reservation. If an explicitly requested external route is unavailable, report it and never silently substitute a route, model, or account, including by using a native worker. See [the delegation policy](skill/references/delegation-policy.md).

An explicit request to dispatch to Codex or Kimi on a Windows machine uses the separate [Remote Windows Codex / Kimi](skill/references/remote-codex.md) entry point. Each job is one bounded `codex exec` or Kimi `-p` task. It is not a local Claude/Kimi/OpenCode/Pi backend, generic remote shell, desktop queue, or detachable service. Host, cwd, model, effort, Codex sandbox (including any extra writable directories) or Kimi tools, native Windows sandbox implementation, and timeout come from a private allowlist. Kimi has no sandbox on Windows.

## Supported scope

| Capability | Current scope |
| --- | --- |
| Local Claude SDK / Kimi CLI / OpenCode CLI / Pi CLI / Codex CLI / Qoder CLI delegation | Validated on macOS; not a supported Windows local runner |
| Remote Codex / Kimi dispatch and Codex observation | One allowlisted macOS → Windows SSH task per checkout at a time, with Node.js, PowerShell, a finite timeout, and exact native-record verification; Kimi can revise the same session |
| OpenCode profile | Reference CLI 1.18.30; capability-checked versions; `deepseek/deepseek-flash`, variant `high` |
| Claude profile | `claude-opus-5-5`, effort `max`; restricted settings require CLI 2.1.248+, and the CLI must know the model (2.1.280 is the first version observed with it) |
| Kimi profile | `kimi-code/k3-256k`, effort `max`; existing thinking settings and managed hooks required |
| Pi profiles | OpenRouter `stealth/union-alpha`, thinking `off` (default); optional `pi_model` `xai/grok-4.7`, thinking `xhigh`; exact model/auth preflight per provider, isolated native session, extensions disabled |
| Codex profiles | `gpt-6.2-sol`, effort `xhigh` (default); optional `codex_model` `gpt-6.3-astra` or `gpt-6.1-sol` (`xhigh`), `gpt-5.6-luna` or `gpt-6-luna` (`max`); optional Fast tier; the ChatGPT desktop runtime by default, or any Codex CLI whose catalog offers the model; user config and rules not loaded; read-only sandbox by default |
| Qoder profiles | `Qwen4-Max`, effort `xhigh` (default); optional `qoder_model` `GLM-5.4`, `Step-5` or `GLM-5.3-Flash` (`high`), or `DeepSeek-Flash` (`max`); qodercli 1.1.73 and 1.1.103 run live; the account must list the model; `dont_ask`, selected built-in tools only, no settings sources or MCP |

Profiles are fixed and verified by the adapters. Codex, Pi and Qoder offer a small table of fixed profiles chosen per job, each with one effort or thinking level; there is no arbitrary model selection and no fallback between profiles. OpenCode records the actual version and checks required CLI options before starting; a different version alone does not block execution. Native session, model, effort, and completion verification remain mandatory after each round. Passing the option check is not proof that every behavior of a new release is compatible.

DeepSeek V4.1 Flash uses the official API name `deepseek-flash`. The provider currently routes its older V4 Flash alias to V4.1 temporarily. [Official announcement](https://deepseek.com/news/deepseek-v4-1-flash/).

## Install

Clone or download this repository, then run from its root:

```sh
skill_root="${CODEX_HOME:-$HOME/.codex}/skills"
skill_target="$skill_root/codex-cli-delegate"
if [ -e "$skill_target" ]; then
  echo "Existing installation found. Back it up and review changes before replacing it."
else
  mkdir -p "$skill_root"
  cp -R skill "$skill_target"
fi
```

The **whole `skill/` folder** is required. MCP/SDK needs **Python 3.12+** and the pinned dependencies; the original CLI path supports Python 3.9+ without them. The selected CLI must already be installed and authenticated. Node.js is needed for remote Windows dispatch/observation and the JavaScript tests. This repository does not install model clients, copy login credentials, or configure providers.

For Kimi, read [the setup reference](skill/references/kimi.md) before installing its three managed hooks from the final installed path. For Pi, read [the Pi reference](skill/references/pi.md); the exact Union Alpha model must resolve before dispatch, and the optional xAI Grok profile needs Pi's own xAI login. For Codex, read [the Codex reference](skill/references/codex.md); the runtime's own model catalog must offer the job's model at its profile effort (`gpt-6.2-sol` at `xhigh` by default), and it describes how a Claude Code coordinator registers the server. OpenCode uses per-process plugin configuration and preserves existing user plugins; Claude uses isolated task settings and task-scoped SDK hooks. Global/project custom hooks are not automatically inherited, except that the SDK path carries over Clawd on Desk's status command hooks (commands containing `clawd-hook.js`) from the user settings file so the desktop HUD can show delegated Claude sessions; Clawd's HTTP permission hook and all other hooks stay excluded.

For MCP, create the environment at the final installed path and install the pinned packages:

```sh
skill_target="${CODEX_HOME:-$HOME/.codex}/skills/codex-cli-delegate"
python3.12 -m venv "$skill_target/.venv"
"$skill_target/.venv/bin/python" -m pip install -r "$skill_target/requirements.txt"
```

Then follow [MCP configuration and connection verification](skill/references/mcp.md#install-and-connect). The configuration must point to this environment and your existing Claude executable. Reload the connection and call `delegate_list` in the intended Codex task to verify availability.

Invoke `$codex-cli-delegate` in Codex, for example:

> Use $codex-cli-delegate to ask OpenCode to review this patch. Keep it read-only, wait for the result, and independently check each finding.

The MCP entry point is `scripts/delegate_mcp.py`; the retained public CLI entry point is `scripts/delegate.py`. The skill prefers MCP and routes CLI diagnostics to [the original workflow](skill/references/cli-workflow.md). The internal `claude_task.py` module and `~/.codex/claude-delegate` state directory retain their legacy names for lock, hook, and recovery compatibility. Existing private installations are not automatically migrated. Do not enable two overlapping skill copies unintentionally or move a running job's state directory.

### Run in the background and notify me

After dispatch or revision, call `delegate_notify` for the returned job and round. Once the detached watcher confirms readiness, Codex can end its turn; a local program watches completion and submits a macOS notification. For automatic continuation, pass `wake_codex=true`: one terminal message enters the original task through the official `codex queue` command. Codex checks current evidence, reviews independently, and re-arms after any same-session revision. `false` selects desktop-only reminders; omission preserves the round's setting, initially false. Waiting makes no model calls; resumed review consumes normal Codex usage.

The notification channel was visibly checked on macOS, separately from an SDK protocol-fake run that completed after its controller exited. An OS submission receipt alone does not prove a visible banner. Normal progress stays quiet; accepted or manually stopped work stays quiet. Notifications are opt-in and bound to one round. See [setup, script fallback, and delivery limits](skill/references/notifications.md).

The return path passed 31 notification checks and 15 MCP/SDK checks with local fixtures. One actual isolated terminal event was received in its original active Codex task, with a matching queue receipt. Idle-task delivery, closed-app operation, and reboot recovery were not exercised by that smoke check. This feature requires local Codex CLI support for `queue --thread --message`.

### Moving or renaming an existing installation

Before an in-place update, back up the skill/configuration. Existing workers and MCP servers may retain loaded code; for these additive revision changes, use the updated CLI fallback without interrupting unrelated jobs. Dependency or incompatible runtime updates require a planned drain of affected jobs. Create virtual environments at their final location; do not move an existing environment. Keep the shared job state and native sessions in place.

Kimi's managed hooks contain the absolute installation path. Wait for active Kimi rounds to finish and back up your Kimi configuration locally. Keep the old skill directory until migration is complete, then run:

```sh
python3 /absolute/old-skill/scripts/kimi_hooks.py remove
python3 /absolute/new-skill/scripts/kimi_hooks.py install
python3 /absolute/new-skill/scripts/kimi_hooks.py check
```

Use the same Kimi configuration directory for every command (`KIMI_CODE_HOME`, or append the same `--kimi-home /absolute/kimi-home`). Only retire the old copy after the new check passes. If the old path is gone, restore the matching old version there first. If a managed block was edited, inspect the differences against your backup; do not remove it solely because it has managed markers. Keep configuration backups private. This migration does not require moving job state.

The Kimi hook receiver requires a working `/usr/bin/python3`; verify it with `/usr/bin/python3 --version`. A Python executable elsewhere on PATH is insufficient. An existing Kimi configuration is required.

## Permissions and evidence

Default OpenCode/Kimi/Pi/Codex profiles are read-only. Opting into a CLI backend's Bash or PowerShell tool grants shell capability, not Claude-style command-pattern filtering. Codex always has a sandboxed shell; `codex_tools` chooses the read-only or workspace-write sandbox and optional network access, with approval fixed at `never`. See the backend references before adding tools. This tool does not create an operating-system sandbox.

Completion hooks and idle events are notifications, not proof of success. The worker checks native records at the SDK result boundary or, for CLI rounds, after process exit. SDK acceptance closes the idle connection; waiting alone makes no new model calls. Automatic task continuation is a separate opt-in notification subscription, not a consequence of waiting or receiving a hook. Closed-app and reboot recovery are not guaranteed.

Quota monitoring uses Claude's native account windows. Missing or stale data remains unknown; this is not a guaranteed hard spending cap. Kimi, DeepSeek, and Pi (OpenRouter or xAI) account quotas are not monitored. Codex reports each round's native rate-limit snapshot as `quota` but does not pause dispatch. Qoder reports the credits each round charged as `qoder_credits` and does not pause dispatch.

Task prompts, CLI streams, credentials, configuration, and task evidence are **not part of this repository**. Exported evidence contains visible model responses and provenance, not private reasoning; review it before sharing. Local routing and file hashes are not a defense against a malicious process running as the same user.

## Tests

All checks use local fixtures and fake CLIs, without calling a paid model. Run the complete repository suite with one command and one machine-readable aggregate:

```sh
export CLAUDE_DELEGATE_PYTHON=/path/to/python3.12   # interpreter with the pinned dependencies
"$CLAUDE_DELEGATE_PYTHON" run_tests.py
```

`run_tests.py` runs every Python and JavaScript test and prints one JSON result (per-suite counts, JavaScript counts, and the exact process-identity modules included or excluded). Add `--json-out aggregate.json` to save it.

Current local aggregate: **410 Python and 34 JavaScript tests pass** with fixtures. The portable split is 324 Python plus 34 JavaScript tests; the macOS process-identity split is 86 Python tests with no skips. This is the only current total; historical per-feature counts are in the [changelog](CHANGELOG.md).

The suite drives the public `scripts/delegate.py` and a real stdio `scripts/delegate_mcp.py`. The frozen black-box contract is described in [public contracts](docs/CONTRACTS.md) and the [freeze marker](work/skill-verification/BLACKBOX_FROZEN.md). Process-identity tests launch real detached workers and need permission to inspect local processes; CI runs portable Python/JavaScript fixtures on Linux and a separately labelled `macos-process-identity` job. That macOS job is the intended required check, but a workflow cannot enforce it: selecting it under branch protection or a ruleset is a maintainer action and is not configured or tested by this repository. Some older white-box tests still inspect `claude_task` internals and are expected to move with the remaining runtime refactor.

Module responsibilities, the provider-transport seam, and the phase roadmap (Phase 0–2 implemented; Phase 3–5 not started) are in [architecture](docs/ARCHITECTURE.md).

Evidence categories and unsupported claims are separated in [validation boundaries](docs/VALIDATION.md). Real macOS provider runs, the bounded Windows 11 dispatch/carrier-loss probes, notification checks, and known limits are recorded there; they do not prove a full Windows port, other machines, or later CLI versions.

## Origins and license

Created and maintained by Ruller_Lulu. Event mapping, plugin coexistence, and exact-turn observation patterns were developed alongside [clawd-on-desk](https://github.com/rullerzhou-afk/clawd-on-desk); that desktop application is not required.

MIT licensed. See [LICENSE](LICENSE). This is an independent community project, not an official product or endorsement from OpenAI, Anthropic, Moonshot AI, DeepSeek, OpenCode, Pi, OpenRouter, or Qoder.

Historical per-feature results and the task-continuation `reasoning_extraction`
limit are recorded in the [changelog](CHANGELOG.md) and
[validation boundaries](docs/VALIDATION.md).

### Tool capability update (2026-09-13)

Kimi's default read-only selection includes ReadMediaFile for image/video input; WebSearch, FetchURL and TodoList are selectable. Claude supports NotebookEdit and explicitly authorized WebFetch/WebSearch. OpenCode adds webfetch/websearch/todowrite/lsp, with write/apply_patch aliases mapped to edit. Pi defaults to read/grep/find/ls and disables extensions, skills, prompt templates, themes, and project context files for delegated runs. CLI and MCP share one catalog; `scripts/delegate.py capabilities` lists it offline. See [capabilities and existing-session limits](skill/references/tools.md).

One real Kimi 0.42.0 task used ReadMediaFile, returned image content, and correctly identified a synthetic image's colors and shapes without Bash. New web/notebook/LSP tools have not been exercised against their real providers. Existing Kimi sessions retain their saved tool profile; this update does not change it.

### Codex backend (2026-09-23)

The new `codex` backend delegates to a separate local `codex exec` session with the fixed `gpt-6-sol` / `xhigh` profile. Revisions use `codex exec resume` on the same thread. Delegated runs load neither the user's `config.toml` nor execpolicy rules, so no MCP servers (including this delegate), notify programs, or hook trust carry over; only the user's `respect_system_proxy` feature is mirrored. Completion is verified from the native rollout's marked turn: model, effort, cwd, sandbox, approval, and final text must all match. Each receipt reports the round's rate-limit snapshot. The backend mainly serves non-Codex coordinators such as Claude Code; see [Codex](skill/references/codex.md) for the Claude Code launcher and wake-up pattern.

One real two-round macOS smoke drove it from Claude Code with the ChatGPT desktop runtime 0.155.0-alpha.9.2: a read-only lookup, then a same-thread rewrite. On the same machine, standalone CLI 0.154.0 could not run `gpt-6-sol`; 0.156.0 lists it in its catalog.

### Model profiles, Codex Fast, and recovery fixes (2026-11-18)

- The `codex` backend now chooses from a fixed profile table. The default is `gpt-6.2-sol` / `xhigh`; `codex_model` (MCP) or `--codex-model` (CLI) selects `gpt-6.1-sol` / `xhigh`, `gpt-5.6-luna` / `max` or `gpt-6-luna` / `max`. The job saves its profile, and revisions and native verification use the saved values. An unknown model is refused before a job exists. Jobs saved on `gpt-6-sol`, the earlier fixed model, are refused at revision.
- The optional Codex Fast tier (`codex_fast` / `--codex-fast`) uses `service_tier="priority"` for one job. It is off by default and is checked against the model catalog before dispatch. A round where Codex drops the tier goes to `needs_attention`.
- The default Codex runtime lookup follows the current ChatGPT desktop app layout (`codex-cli/CodexCLI.app`), then the older location, then `codex` on `PATH`.
- The `pi` backend can select `pi_model` `xai/grok-4.7` with thinking fixed at `xhigh`; the default OpenRouter profile is unchanged. Preflight checks the selected provider's login and the catalog's thinking support.
- Recovery: a completed historical round can prove that its recorded PID was reused, from two stable observations; current or unfinished rounds and uncertain process identities still block, and stop/signal checks are unchanged. Claude SDK rounds that failed only on the placeholder-record check can be revalidated from their saved successful SDK result.

Live macOS runs from a Claude Code coordinator, each a read-only first round plus one same-session revision where noted: `gpt-6.2-sol` / `xhigh` (two rounds, desktop runtime 0.169.0-alpha.11.1), `gpt-5.6-luna` / `max` (one round, 0.162.0-alpha.17.2), and Pi 1.3.0 with `xai/grok-4.7` / `xhigh` (two rounds). Fast was used with `gpt-6.1-sol` in ordinary jobs but has no recorded validation run; `gpt-6-luna` and the MCP `codex_model` / `pi_model` paths are covered by fixtures only.

### Qoder backend (2026-12-02)

- The new `qoder` backend runs the local Qoder CLI (`qodercli`, international edition) once per round with `--print --output-format stream-json`; revisions use `--resume` on the saved session.
- Fixed profiles: `Qwen4-Max` / `xhigh` (default), `GLM-5.4`, `Step-5` and `GLM-5.3-Flash` / `high`, chosen with `qoder_model` (MCP) or `--qoder-model` (CLI). Unknown models are refused before a job exists; the preflight checks that the signed-in account lists the model.
- Delegated runs use `dont_ask`, offer and pre-allow only the selected built-in tools (default Read/Glob/Grep), load no settings sources or MCP servers, deny the built-in MCP proxy tools newer CLIs add, and turn off auto-update and AI-code statistics for the run.
- Verification requires the profile's CLI name on the stream side and its internal model key in Qoder's own transcript and billing, plus the applied reasoning effort; Qoder records a null effort when a level is unsupported, so a matching level shows it was used.

Live macOS runs from a Claude Code coordinator: one read-only round per profile on qodercli 1.1.73 and a same-session revision, then on 1.1.103 a Qwen4-Max round with a revision, a GLM-5.3-Flash round, and one round through the MCP server. All verified; rounds took 5–9 seconds and 0.06–0.57 credits.

### Optional Codex profile: gpt-6.3-astra (2026-12-14)

- `codex_model` (MCP) or `--codex-model` (CLI) also selects `gpt-6.3-astra`, at a fixed `xhigh`. The default stays `gpt-6.2-sol` / `xhigh`.
- Codex 0.177 catalogs also offer `ultra` (automatic sub-delegation) and a new `persistent` level (a 24-hour budget refreshed every 12 hours, with proactive follow-up work) for this model. Neither fits a fixed, verified one-turn round, so only `xhigh` is offered.

Live macOS runs from a Claude Code coordinator with desktop runtime 0.177.4: a read-only first round and one same-session revision, plus one read-only job through an installed copy, all verified as `gpt-6.3-astra` / `xhigh`. The MCP path on this profile is covered by fixtures only.

### Clearer Claude-only input rejection (2026-12-14)

- `read_dirs` and `required_files` (`--read-dir` / `--require-file`) apply only to the Claude backend. Other backends still refuse them with `wrong_backend` before a job exists; the message now says so and suggests listing readable absolute paths in the task text instead.
- The MCP `delegate_start` and `delegate_revise` descriptions state the restriction. For this rejection the MCP error result adds a `hint`: drop the fields and resubmit with a new `request_id` (a refused request keeps its ID, so changed inputs on the same ID fail with `request_conflict`), or retry the original ID unchanged only when the earlier outcome is unknown. The CLI message carries no hint.

### Optional Qoder profile: DeepSeek-Flash (2026-12-15)

- `qoder_model` (MCP) or `--qoder-model` (CLI) also selects `DeepSeek-Flash`, at a fixed `max`. The default stays `Qwen4-Max` / `xhigh`.
- `DeepSeek-Flash` is Qoder's versionless name for DeepSeek's current Flash release; on 2026-12-15 Qoder's model description named it DeepSeek-V4.1-Flash-1214. Qoder's records name it by the internal key `dfmodel`, which carries no version, so verification proves Qoder's DeepSeek-Flash but not which release it serves.
- It is a separate route from the `opencode` backend's DeepSeek model; only naming Qoder together with DeepSeek selects it, and neither route stands in for the other.

Live macOS runs from a Claude Code coordinator on qodercli 1.1.103: a direct probe, a read-only first round with one same-session revision, and one read-only job through an installed copy, all verified as `dfmodel` / `max`. The MCP path on this profile is covered by fixtures only.
