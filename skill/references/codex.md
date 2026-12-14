# Codex (separate `codex exec` session)

Read this when using the `codex` backend, writing a task for it, or diagnosing
its evidence. The backend hands work to a separate local `codex exec` session. Like Kimi, OpenCode
and Pi it is a native CLI adapter and installs no hooks. It is separate from
[remote Windows Codex](remote-codex.md): that path is a bounded single-turn
carrier, while this backend is local and supports same-thread revisions.

## Fixed profiles and prerequisites

- Backend `codex`, default model `gpt-6.2-sol` with reasoning effort `xhigh`.
  MCP `codex_model` or CLI `--codex-model` selects another entry of the fixed
  profile table. Each model carries exactly one effort, so there is no
  separate effort option, no downgrade, and no model fallback.
  - Profile table (`codex_backend.PROFILES`): `gpt-6.2-sol` → `xhigh`,
    `gpt-6.3-astra` → `xhigh`, `gpt-6.1-sol` → `xhigh`, `gpt-5.6-luna` → `max`,
    `gpt-6-luna` → `max`. A model outside the table fails with
    `codex_model_unknown` before a job exists; passing `codex_model` to
    another backend fails with `codex_model_backend`.
  - The job saves the chosen model and effort. Every round's launch, command
    line, and native verification use the saved values, and revisions keep the
    first round's profile. Status and receipts report `codex_model` and
    `codex_effort`.
  - The default moved from `gpt-6-sol` to `gpt-6.1-sol` on 2026-09-30, and to
    `gpt-6.2-sol` on 2026-11-18. `gpt-6.1-sol` stays in the table, so jobs
    saved on it can still be revised. A job saved on `gpt-6-sol` is refused at
    revision with `codex_profile`; dispatch a new job instead.
  - Both luna slugs are listed because a Codex model-migration notice maps
    `gpt-5.6-luna` to `gpt-6-luna`, and the older slug may leave the catalog.
    Jobs are never migrated automatically: if the catalog no longer offers the
    chosen model, the round fails with `codex_model_missing`.
  - `gpt-6.3-astra` was added on 2026-12-14 at `xhigh`; the default did not
    change. Its catalog entry (Codex 0.177) offers efforts from `low` to
    `ultra` plus `persistent`, a mode with a 24-hour budget refreshed every
    12 hours that also takes on proactive follow-up work; `ultra` delegates
    sub-tasks automatically. Neither fits a fixed, verified one-turn round,
    so only `xhigh` is offered, and a saved astra record at `persistent`,
    `ultra` or `max` is refused with `codex_profile`.
- The default executable is the runtime bundled with the ChatGPT desktop app,
  which is the same runtime the app's own threads use and updates with the app.
  The adapter tries, in order:
  `/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex`
  (current app builds), `/Applications/ChatGPT.app/Contents/Resources/codex`
  (older builds), then `codex` on `PATH`. `--codex-bin` overrides all three.
  Current builds also ship a shell launcher at `codex-cli/bin/codex`; it is not
  used, because process identity is verified against the executable path.
  When the app moved its runtime into `codex-cli/`, the older location
  disappeared and lookup silently fell back to a standalone CLI whose catalog
  lagged the app's. A standalone CLI can still be selected with `--codex-bin`.
- Before every round the adapter checks `--version` and the options that
  `exec` and `exec resume` need. It also requires `codex debug models` to list
  the job's model with that profile's effort in `supported_reasoning_levels`.
  Otherwise the round fails with `codex_incompatible` or `codex_model_missing`.
  On 2026-11-18 the desktop runtime 0.169.0-alpha.11.1 listed `gpt-6.2-sol`
  with efforts from `low` to `ultra`.
- The existing Codex login under `CODEX_HOME` (default `~/.codex`) is reused;
  `config.toml` is never edited. The job records `CODEX_HOME`, and a later
  change makes revisions fail with `codex_home_changed`.

## Invocation

First round:

```text
codex exec --json --ignore-user-config --ignore-rules --skip-git-repo-check \
  -m <model> -c model_reasoning_effort="<effort>" -c approval_policy="never" \
  -c sandbox_mode="<read-only|workspace-write>" -o <round-dir>/codex-last-message.txt -C <cwd> -
```

`<model>` and `<effort>` come from the job's saved profile: `gpt-6.2-sol` /
`xhigh` by default; `gpt-6.3-astra` and `gpt-6.1-sol` also run at `xhigh`, and
the luna models at `max`.

The prompt arrives on stdin behind a per-round marker,
`[codex-delegate:<run_token>]`. Revisions run `codex exec resume <same options>
<thread_id> -`, which continues the same thread and native rollout. `resume`
has no `-C` or `--sandbox` option, so the process runs in the job cwd and the
sandbox is selected with `-c sandbox_mode`.

- The user's `config.toml` and execpolicy rules are not loaded. The delegated
  Codex therefore gets none of the user's MCP servers (including this delegate,
  which prevents recursive dispatch), notify programs, hook trust state, or
  day-to-day approvals. Codex auth and AGENTS.md instructions still apply.
- The only mirrored user setting is `[features] respect_system_proxy = true`.
  When it is set, the run adds `--enable respect_system_proxy` and suppresses
  the under-development feature warning, so network routing matches the
  desktop app.
- `CODEX_THREAD_ID` and `CODEX_SQLITE_HOME` are removed from the child
  environment, so a coordinating Codex task's identity and state database do
  not leak into the worker.

## Fast tier (`codex_fast`)

Fast is the optional `service_tier="priority"`. It is off by default, so
existing dispatches keep the standard tier. MCP `delegate_start` with
`backend="codex", codex_fast=true`, or CLI `start --backend codex
--codex-fast`, turns it on for that job only; any other backend rejects the
option with `codex_fast_backend`. The job saves the choice, revisions keep it
and cannot switch it, and status and receipts report `codex_fast`. Both the
first round and `exec resume` add `-c service_tier="priority"`.

The same `codex debug models` catalog read checks the tier: the job model's
`service_tiers` must contain `id="priority"`, otherwise the request fails with
`codex_fast_unavailable` before a job exists. Catalogs describe the tier
differently per model; on 2026-11-18 `gpt-6.2-sol` listed it as "2x speed,
increased usage", so it can draw more usage. That catalog also lists an
`ultrafast` tier for `gpt-6.2-sol`, which the adapter does not use. On
2026-12-14 the 0.177 catalogs listed the same "2x speed, increased usage"
tier for `gpt-6.3-astra`.

When a tier is not advertised for the model, `codex exec` still exits 0 but
emits an `item.completed` of `type="error"` saying the tier is "not advertised"
and will be omitted from requests. A Fast round with that warning records
`service_tier_unverified` and goes to `needs_attention` instead of
`awaiting_review`. Without it, `codex-native.json` records
`service_tier: "priority"` (or `null` when Fast is off). The `codex exec`
rollout does not record the tier, so this is based on the absence of the
omission warning, not on native proof of the tier actually served.

## Sandbox selection (`codex_tools`)

Codex always has a sandboxed shell, and commands cannot be restricted one by
one. Choose Claude when machine-enforced command rules are required.
`codex_tools` selects the sandbox:

| Value | Effect |
| --- | --- |
| `read` (default) | Read-only sandbox |
| `write` | workspace-write: writes only to the cwd and temporary directories |
| `network` | Outbound network access; requires `write` |

Approval is fixed at `never`: an operation outside the sandbox fails back to
the model instead of waiting for approval. `read_dirs` and `required_files`
apply only to Claude. The read-only sandbox can already read the disk, so name
reference paths in the task text.

## Completion and verification

A round reaches `awaiting_review` only when all of the following hold:

- the process exited with code 0;
- the JSON stream contains exactly one `thread.started` and one `turn.started`
  and ends with `turn.completed`, with no `turn.failed` or `error`; on a
  revision the thread must equal the saved thread;
- the native rollout `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*-<thread>.jsonl`
  is found by thread id, because a resumed thread keeps writing in its original
  day folder. Its first `session_meta` record matches the thread id and cwd and
  has originator `codex_exec`;
- the user message carrying this round's marker appears exactly once in the
  whole file, after the revision baseline, and its turn is the last turn in the
  file;
- that turn's `turn_context` matches the job's saved model and effort, and the
  requested cwd, `sandbox_policy` (including `network_access`), and
  `approval_policy`; a saved model/effort outside the profile table never
  passes;
- the turn has `task_complete`, and its `last_agent_message` equals both the
  last streamed `agent_message` and the `-o` file;
- a read-only round has no completed `file_change` item;
- on a revision, the rollout content before the baseline (path, byte size,
  SHA-256) is unchanged.

After process exit the adapter waits up to 5 seconds for the rollout to be
flushed. A missing or mismatched item is never treated as success. These checks
prove execution and identity only. The coordinator still reviews the work
independently. The round's verification summary is written to
`codex-native.json` in the round directory.

## Rate limits

Each round reads `rate_limits` from the marked turn's native `token_count`
record: `used_percent`, `window_minutes` and `resets_at` for the primary and
secondary windows. The snapshot is stored in the verification result and
returned as `quota` in MCP receipts, where `at_or_above_90` flags usage of 90%
or more. Dispatch is not paused, unlike the Claude 90% pause. Delegated runs
draw on the same Codex account usage as the user's other Codex work. If the
limit is exhausted, the request fails and the round is reported as failed; the
adapter never switches model or account.

## Coordinators

- **Claude Code.** Register the MCP server at user scope through a small
  launcher. The launcher removes Claude Code session variables and passes a
  nonexistent `--claude-bin` path, so the Claude backend fails with `no_claude`
  instead of delegating to Claude Code itself:

  ```sh
  #!/bin/sh
  for name in $(env | sed -n -E 's/^(CLAUDECODE|CLAUDE_CODE_[A-Za-z0-9_]*)=.*/\1/p'); do
    unset "$name"
  done
  exec /path/to/skill/.venv/bin/python /path/to/skill/scripts/delegate_mcp.py \
    --claude-bin /nonexistent/claude-backend-disabled "$@"
  ```

  Register it with `claude mcp add --scope user codex-cli-delegate --
  /path/to/launcher.sh`. Pass the Claude Code session id as `owner` and always
  use `wake_codex=false`, because `codex queue` only reaches Codex tasks. To be
  woken when a round ends, run `scripts/delegate.py --owner <id> await-event
  <job> --after <cursor>` as a background shell command. It returns on an
  error, a 10- or 15-minute checkpoint, or completion.
- **Codex.** `wake_codex=true` can return the result to the original task.
  Open this backend only when the user explicitly asks for a separate Codex
  session, never for plain solo work.

## Writing the task

Task text written by a model coordinator, such as Claude Code, can read as
adversarial or emphatic: "attack", "exploit", "red-team", stacked MUST and
NEVER, all caps, or an assumption that the worker will cut corners. A
provider-side pre-classifier may read adversarial wording as a request for
offensive security work, and the interface does not show what triggered it.
Emphatic wording can also make a model over-apply a single constraint. Write
the task as a handoff to a colleague. The same applies to the other backends.

- Open with the goal and the reason in a sentence or two, then give the scope,
  inputs, and acceptance criteria. State each constraint once, plainly, with
  its reason.
- Keep every technical requirement and change only the vocabulary. A review the
  user asked to be adversarial still happens; the task text asks whether each
  invariant still holds.

  | Avoid | Write instead |
  | --- | --- |
  | attack, attack design, red-team, adversarial review | independent review; consistency gap; invariant failure |
  | attacker | in-scope concurrent participant; label out-of-scope actors explicitly |
  | attack sequence, exploit steps | minimal state-transition sequence |
  | bypass, break through | the invariant fails; the check does not cover that window |
  | attack succeeded (still open this round) | this round's run falsified the design |
  | attack succeeded (fixed earlier) | an earlier counterexample falsified the design |
  | vulnerability, exploitable (before evidence confirms it) | gap; the combination still passes later consistency checks |
  | don't trust X, don't be lazy | treat the source and actual runs as authoritative; X is a reference only |

  Useful terms: invariant, precondition, state transition, concurrent event,
  observation window.
- The table sets default wording, not a ceiling on conclusions. When evidence
  confirms that a finding affects permissions, content exposure, or recovery
  integrity, name it in accurate security terms within the owner's authorized
  scope. Downgrading a confirmed security finding to a "gap" is worse than
  harsh wording.
- State the review scope: which participants and entry points are in scope.
  Record out-of-scope cases as boundary notes or hardening suggestions; on
  their own they do not raise a finding to P0/P1.
- For review tasks, add to the output requirements: "Separate verified facts,
  inferences from the source, and design suggestions. State the precondition,
  state transitions, expected result, and actual result. Do not stop at 'a race
  may exist', and no operational steps transferable to third-party systems are
  needed."
- If a round is refused or answers around the question, check the wording
  first, rewrite it neutrally, and revise the same job. Do not switch model,
  account, or route.

## Known limits

- macOS only. Process identity uses the executable path and the kernel start
  time. A desktop-app update can replace the binary at the same path; the next
  round re-probes it and records the new version.
- A thread archived to `archived_sessions` has no rollout under `sessions`, so
  revisions fail with `codex_session_missing`.
- Web search, MCP tools, and image input (`-i`) are not wired in.
