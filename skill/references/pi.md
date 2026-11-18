# Pi: OpenRouter Union Alpha and xAI Grok

The `pi` backend uses the installed Pi coding-agent CLI in non-interactive JSON
mode. It is a native CLI adapter, like Kimi/OpenCode; it does not use the Claude
Agent SDK and installs no hooks.

## Profiles and prerequisites

Every Pi job runs one fixed profile from `pi_backend.PROFILES`. The default is
unchanged; MCP `pi_model` or CLI `--pi-model` selects another listed profile.
Provider and thinking level come from the table and have no separate option.

| `pi_model` | Provider | Pi model id | Thinking level |
| --- | --- | --- | --- |
| omitted / `openrouter/stealth/union-alpha` | `openrouter` | `stealth/union-alpha` | `off` |
| `xai/grok-4.7` | `xai` | `grok-4.7` | `xhigh` |

- A model outside the table fails with `pi_model_unknown` before any probe,
  request or job; passing `pi_model` to another backend fails with
  `pi_model_backend`. There is no fallback between profiles.
- The job saves the chosen model and level. Preflight, launch arguments,
  revisions and native verification all use the saved values, so a revision
  cannot switch profile. Receipts and status report `pi_model` / `pi_effort`.

### OpenRouter Union Alpha (default)

- Provider: `openrouter`
- Model: `stealth/union-alpha`
- Saved profile identity: `openrouter/stealth/union-alpha`
- Thinking level: `off` (the model is published without reasoning support)
- Reference CLI: `@earendil-works/pi-coding-agent` 0.85.1. Other versions are
  capability-checked instead of rejected only for a different version string.

Install and authenticate Pi before delegation. The adapter checks
`pi auth check --provider openrouter --json --no-refresh` and then requires an
exact row for `openrouter stealth/union-alpha` from Pi's offline model list. It
does not edit `~/.pi/agent/settings.json`, `models.json`, credentials, or proxy
configuration. If the installed catalog does not contain Union Alpha, update
Pi's model catalog or add the exact model through Pi's documented custom-model
configuration, then confirm:

```json
{
  "providers": {
    "openrouter": {
      "models": [
        {
          "id": "stealth/union-alpha",
          "name": "Union Alpha",
          "api": "openai-completions",
          "reasoning": false,
          "input": ["text", "image"],
          "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
          "contextWindow": 262144,
          "maxTokens": 131072,
          "compat": {
            "supportsDeveloperRole": false,
            "thinkingFormat": "openrouter",
            "sendSessionAffinityHeaders": true
          }
        }
      ]
    }
  }
}
```

The zero-cost fields reflect the model metadata used for the 2026-09-17 smoke;
verify current OpenRouter pricing before adding them because the adapter checks
route identity, not billing. Merge this model entry into the existing
`~/.pi/agent/models.json`; do not replace unrelated providers or models. Then
confirm:

```sh
pi --offline --list-models stealth/union-alpha
```

The row must name both `openrouter` and `stealth/union-alpha`. A missing model,
missing authentication, or incompatible CLI fails before launch. The adapter
always supplies explicit provider/model flags and verifies the assistant's
actual native provider/model after exit, so Pi's configured default cannot
silently replace Union Alpha.

### xAI Grok 4.7

- Provider: `xai`, through Pi's own xAI login (OAuth on the tested Mac). The
  adapter checks `pi auth check --provider xai --json --no-refresh`; it never
  edits Pi credentials or settings.
- Model: `grok-4.7`; saved profile identity: `xai/grok-4.7`.
- Thinking level: `xhigh`. The exact `xai grok-4.7` row from
  `pi --offline --list-models grok-4.7` must list thinking `yes`; the
  `openrouter x-ai/grok-4.7` row does not satisfy this profile.
- Why `xhigh`: on 2026-10-19 Pi 1.3.0 recorded `thinking_level_change` for
  grok-4.7 unchanged at `medium`, `high` and `xhigh`, but stored a requested
  `off` as `low` and `max` as `xhigh`. `xhigh` is the strongest level that is
  recorded as requested, so it can be pinned and verified. A recorded level
  that differs from the saved one fails `effort_unverified`.
- Grok's assistant messages carry a signed `thinking` part (empty text in the
  tested runs) before the visible text. Thinking content is allowed for this
  profile; only a profile pinned to `off` rejects it. Pi 1.3.0 also records a
  `system` message before the user turn; the verifier ignores it, as it counts
  only user and assistant turns.

## Session and completion evidence

Each job receives a UUID before its first round and an isolated session
directory under the shared delegate state root. Round zero uses
`--session-id`; revisions use `--session` with the same UUID. The task is read
from the saved prompt on stdin rather than placed in the process command line.
A per-round session name and prompt marker bind process identity, JSON output,
and native session entries to the saved round.

The verifier requires all of the following after process exit:

- one matching JSON session header and native session header/cwd;
- an unchanged native-session prefix before every revision;
- exactly one current user turn carrying the round marker;
- assistant messages from the saved profile's provider and model (for
  example `openrouter` / `stealth/union-alpha`, or `xai` / `grok-4.7`);
- effective native `thinkingLevel` equal to the saved level, with no level
  change inside the round; a profile pinned to `off` also allows no thinking
  content;
- a stopped final assistant message, `agent_end` without retry, and
  a later `agent_settled`;
- every observed tool start names one of the job's saved selected tools;
- the same visible final text in Pi's JSON stream and native session.

Failure leaves the round unaccepted for inspection/recovery. `awaiting_review`
still requires Codex to inspect the actual files and tests independently.

## Tools and isolation boundary

The default selection is `read,grep,find,ls`. Add only the built-in tools the
task needs with repeated `--pi-tool` values or MCP `pi_tools`. `edit` and
`write` permit file changes; `bash` and `powershell` grant a whole shell, not a
command-pattern allowlist.

Delegated Pi processes pass `--no-extensions`, `--no-skills`,
`--no-prompt-templates`, `--no-themes`, and `--no-context-files` to disable
resource discovery. `--no-approve` means “ignore project-local files for this
run”; it is not automatic command approval. `--offline` disables Pi's startup
update, package-check, and telemetry network operations, but it does not block
the selected provider's model request. These controls narrow loaded inputs;
they are not an operating-system sandbox. The working checkout, credentials,
and the user's global Pi configuration remain available to the process under
the OS user's permissions.

Pi changes its process title after startup, so argv tokens cannot safely bind a
later stop. On macOS the adapter records the launched Node process by kernel
birth time, executable, uid, and process group before allowing stop or timeout
signals. Other local platforms are refused until they implement equivalent
process identity.

Pi/OpenRouter and xAI quota are not part of the Claude 90% quota gate. The
advertised availability and price of an OpenRouter stealth model, and the
models included in an xAI login, may change; every new start and revision
repeats exact local auth/model preflight and each completed round verifies its
recorded native identity.

Supporting another model means adding a reviewed entry to `PROFILES` that fixes
provider, model and one thinking level, after checking how the installed Pi
records that level for the model (some levels are stored as a different one).
The selected profile is saved in the job, included in request identity only
when given explicitly (so earlier retries keep their digest), remains
unchanged across revisions, and drives preflight, invocation, native
verification, evidence, documentation and fixtures together. Arbitrary
free-form model strings are deliberately not accepted.
