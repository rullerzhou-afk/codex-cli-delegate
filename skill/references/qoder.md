# Qoder: delegate through qodercli

The `qoder` backend sends one whole responsibility to the local Qoder CLI
(international edition, npm package `@qoder-ai/qodercli`, command `qodercli`).
It was added on 2026-12-02 and run live on qodercli 1.1.73 and 1.1.103 on macOS.
It uses the account already signed in to `qodercli`; this project does not sign
in, copy credentials, or change account settings.

## Fixed profiles

- `qoder_backend.PROFILES`: `Qwen4-Max` → `xhigh` (default), `GLM-5.4` → `high`,
  `Step-5` → `high`, `GLM-5.3-Flash` → `high`, `DeepSeek-Flash` → `max` (added
  2026-12-15). Choose one with `qoder_model`
  (CLI `--qoder-model`). Anything else is refused with `qoder_model_unknown`
  before a job exists; another backend given this option fails with
  `qoder_model_backend`. There is no fallback between profiles.
- Model names are the ones `qodercli --list-models` prints and `--model`
  accepts. The preflight checks that the signed-in account lists the model and
  fails with `qoder_model_missing` otherwise.
- Opaque tiers (Auto, Ultimate, Fast, Efficient) and built-in models whose
  underlying model is not disclosed are not profiled: their routing cannot be
  pinned or verified.
- Qoder's own records (runtime-config, transcript assistant entries, the
  result's `modelUsage`) name models by an internal key rather than the CLI
  name: `Qwen4-Max` → `qmodel_latest`, `GLM-5.4` → `gmodel_latest`, `Step-5` →
  `jmodel`, `GLM-5.3-Flash` → `gfmodel`, `DeepSeek-Flash` → `dfmodel`
  (`qoder_backend.NATIVE_KEYS`, observed live). A different key fails
  verification, for example if Qoder repoints a `latest` alias.
- `DeepSeek-Flash` is Qoder's versionless name for DeepSeek's current Flash
  release. On 2026-12-15 Qoder's model description named it
  DeepSeek-V4.1-Flash-1214. Its internal key `dfmodel` carries no version, so
  verification proves Qoder's DeepSeek-Flash but not which DeepSeek release it
  serves. Qoder bills it by actual consumption rather than a fixed multiplier.
  It is a separate route from the `opencode` backend's DeepSeek model; neither
  stands in for the other.
- The effort is applied, not just requested: given a level the model does not
  support, Qoder does not error but records a null `reasoningEffort`. A
  recorded level that matches the profile therefore shows the level was used.

## Invocation

Each round runs once:

```
qodercli --print --output-format stream-json --model <profile> --reasoning-effort <level>
         --permission-mode dont_ask --tools <selected> --allowed-tools <selected>
         --disallowed-tools mcp_call,mcp_get,mcp_list
         --setting-sources "" --strict-mcp-config
         --settings '{"aiCodeStatistics":{"enabled":false},"general":{"enableAutoUpdate":false}}'
```

- The prompt arrives on stdin behind the round marker `[codex-delegate:<run_token>]`.
- The first round lets Qoder create its session; the id is read from the
  stream's `init` event and saved. Revisions add `--resume <session>`.
- Isolation: no settings sources (user, project and local settings, including
  their hooks, default model and permission rules, are not loaded), no MCP
  servers, and `dont_ask` permissions, so anything not pre-allowed is denied
  instead of waiting for a prompt. Auto-update and AI-code statistics are off
  for the run. Qoder auth and project `AGENTS.md` still apply.
- From 1.1.103, `init` offers three built-in MCP proxy tools (`mcp_call`,
  `mcp_get`, `mcp_list`) even with a restricted `--tools` and no MCP servers;
  delegated runs deny them, after which the offered list equals the selection.
- A built-in SessionStart hook from Qoder's bundled security plugin still runs
  (`Initializing Qoder Security`); it is not a user hook.
- The worker environment drops `QODER_SESSION_ID`, `QODER_MODEL`,
  `QODER_PERMISSION_MODE` and `QODER_WORKING_DIR`.
- The account's data-sharing choice (`/privacy`) is an account setting and is
  not changed here.
- The adapter never runs `qodercli update`. An incompatible CLI fails with
  `qoder_incompatible`; upgrade deliberately and run a smoke round afterwards,
  since verification depends on the internal keys and stream shape.

## Tools

`qoder_tools` (CLI: repeatable `--qoder-tool`) uses Qoder's built-in names:
default `Read` / `Glob` / `Grep`; optional `Edit`, `Write`, `Bash`, `WebFetch`,
`WebSearch`. An explicit list replaces the default. `Bash` grants a whole shell.
Claude `allow_tools` rules do not apply and fail with `qoder_permissions`.

## Verification

A round passes only when all of these hold:

1. Exactly one `init` event with a well-formed session id, equal to the saved
   session on a revision; every event belongs to that session; permission mode
   `dont_ask`; no MCP servers; the offered tool list within the selection; cwd
   equal to the job's.
2. Exactly one `result` event with `subtype` `success` and `is_error` exactly
   `false`; `modelUsage` keyed only by the profile's internal key.
3. Exactly one transcript at `${QODER_CONFIG_DIR:-~/.qoder}/projects/*/<session>.jsonl`.
   On a revision, the earlier prefix (size and SHA-256) is unchanged.
4. Exactly one user prompt carrying this round's marker, in the part written
   this round, with no later prompt; its cwd is the job's.
5. The CLI side names the profile: `init` (case and punctuation ignored), and
   streamed assistant events name the profile or its internal key (1.1.73
   streams the name, 1.1.103 the key). Qoder's own side carries the internal
   key: the effective runtime-config (the last one before the marker plus any
   written this round) and every assistant entry of the round. Its
   `reasoningEffort` (and `generation.reasoning.effort`, when present) equals
   the saved level.
6. The last assistant entry ends with `end_turn`, has text, and matches the
   result text.
7. Every tool actually used is in the selection.

The summary is written to the round's `qoder-native.json`. Receipts report the
round's `total_credits` as `qoder_credits`; it is reported, not enforced.
Qoder reports no token counts, so `usage` stays zero.

## Live runs and limits

- Read-only smoke rounds (sum three numbers from a file): one per profile on
  1.1.73, a same-session revision on Qwen4-Max, then on 1.1.103 one
  Qwen4-Max round with a revision and one GLM-5.3-Flash round, and one
  round through the MCP server. All answers were correct and verified;
  rounds took 5–9 seconds and 0.06–0.57 credits. The first verifier compared
  the internal key with the CLI name and failed all four profiles closed; the
  recorded rounds verify after pinning the keys.
- `DeepSeek-Flash` on 1.1.103 (2026-12-15): a direct probe with the adapter's
  flags recorded `dfmodel` / `max`; then one read-only round with a
  same-session revision, and one round through an installed copy, all
  answered correctly and verified as `dfmodel` / `max`. Rounds took 1–3
  seconds and 0.03–0.09 credits. The MCP path on this profile is covered by
  fixtures only.
- Process identity is verified on macOS only (`qodercli.js` runs under `node`,
  so identity is checked against the node executable).
- Qoder exposes no quota percentage, so there is no 90% pause.
