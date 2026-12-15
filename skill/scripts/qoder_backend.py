"""Qoder CLI adapter for fixed per-model profiles (default Qwen4-Max / xhigh).

Qoder (international edition, ``@qoder-ai/qodercli``) runs once per round in
print mode with ``--output-format stream-json``. Each selectable model carries
exactly one reasoning effort (``PROFILES``); a job saves the chosen model and
effort, and every round (including revisions) is launched and verified against
those saved values. An unknown model is refused before a job exists, with no
fallback.

The prompt arrives on stdin behind a per-round marker. The first round lets
Qoder create its own session; the id is read from the stream and revisions run
``--resume`` on it, so corrections keep the same context. Completion is proven
from Qoder's own session transcript (``projects/*/<session>.jsonl`` under the
Qoder config dir): the marked user turn, the runtime-config record that names
the effective model and effort, the assistant entries after it, and the final
text, all cross-checked against the stream's single ``result`` event.

Delegated runs load no settings sources and no MCP servers, run in
``dont_ask`` permission mode with an explicit built-in tool list, and turn off
auto-update and AI-code statistics for the run. Qoder auth and project memory
files (AGENTS.md) still apply. The account's data-sharing choice (``/privacy``)
is an account setting and is not changed here.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from claude_events import Monitor
from delegate_core import CliError
from kimi_backend import error
from pi_backend import digest_prefix, launcher_runtime, rows
from tool_catalog import select

# Selectable Qoder model name -> its one fixed reasoning effort. Names are the
# ones `qodercli --list-models` prints and `--model` accepts. Literals, so the
# policy check can tie the SKILL.md route table to them.
PROFILES = {"Qwen4-Max": "xhigh", "GLM-5.4": "high", "Step-5": "high", "GLM-5.3-Flash": "high",
            "DeepSeek-Flash": "max"}
# Qoder's own records (runtime-config, transcript assistants, result modelUsage)
# name each model by an internal key, not by its CLI name. Observed for each
# profile in live runs with qodercli 1.1.73 on 2026-12-02 (DeepSeek-Flash on
# 1.1.103 on 2026-12-15); a different key fails verification (for example if
# Qoder repoints a "latest" alias).
NATIVE_KEYS = {"Qwen4-Max": "qmodel_latest", "GLM-5.4": "gmodel_latest", "Step-5": "jmodel",
               "GLM-5.3-Flash": "gfmodel", "DeepSeek-Flash": "dfmodel"}
# The default profile; equal to PROFILES[MODEL].
MODEL = "Qwen4-Max"
EFFORT = "xhigh"
PERMISSION_MODE = "dont_ask"
REQUIRED_FLAGS = ("print", "output-format", "model", "reasoning-effort", "permission-mode", "tools",
                  "allowed-tools", "disallowed-tools", "resume", "setting-sources", "strict-mcp-config",
                  "settings")
# Built-in MCP proxy tools that qodercli 1.1.103 offers even with --tools and no
# MCP servers; delegated runs deny them so only the selected tools are offered.
DENIED_TOOLS = ("mcp_call", "mcp_get", "mcp_list")
# Per-run settings layer: never self-update, never upload AI-code statistics.
RUN_SETTINGS = {"general": {"enableAutoUpdate": False}, "aiCodeStatistics": {"enabled": False}}
SESSION_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
# Qoder flushes the transcript as the turn ends; allow a short settle after exit.
NATIVE_SETTLE_SECONDS = 5.0


def norm(name):
    """Model names compare case- and punctuation-insensitively (Qwen4-Max == qwen4_max)."""
    return re.sub(r"[^a-z0-9]", "", name.lower()) if isinstance(name, str) else None


def probe(binary, *args):
    try:
        return subprocess.check_output(
            [str(binary), *args], text=True, stdin=subprocess.DEVNULL, timeout=40,
            stderr=subprocess.STDOUT,
        ).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        error("qoder_probe", "Qoder " + " ".join(args) + " probe failed (" + type(exc).__name__ + ")")


def resolve_profile(model=None):
    """The (model, effort) profile for a requested model; None selects the default."""
    chosen = MODEL if model is None else model
    if not isinstance(chosen, str) or chosen not in PROFILES:
        error("qoder_model_unknown", "Qoder model must be one of " + ", ".join(PROFILES)
              + "; no fallback is allowed")
    return chosen, PROFILES[chosen]


def qoder_home():
    return str(Path(os.environ.get("QODER_CONFIG_DIR") or Path.home() / ".qoder").expanduser().resolve())


def listed_models(text):
    """Model names from `qodercli --list-models` (a MODEL header, one name per line)."""
    names = []
    for line in ANSI_RE.sub("", text).splitlines():
        line = line.strip()
        if line and line != "MODEL":
            names.append(line)
    return names


def prepare(explicit, requested_tools, allow_rules, model=None):
    """Validate the CLI, its options, the account's model list and the tool selection."""
    model, effort = resolve_profile(model)
    chosen = select("qoder", requested_tools)
    if sys.platform != "darwin":
        error("qoder_platform", "Qoder process identity is currently verified on macOS only")
    if allow_rules:
        error("qoder_permissions", "Claude allow rules are not Qoder rules; use --qoder-tool")
    binary = explicit or shutil.which("qodercli")
    if not binary or not os.path.isfile(binary) or not os.access(binary, os.X_OK):
        error("qoder_missing", "Qoder CLI (qodercli) not found; provide --qoder-bin")
    binary = os.path.realpath(binary)
    try:
        # qodercli.js runs under `#!/usr/bin/env node`; identity is checked against node.
        runtime = launcher_runtime(binary)
    except CliError as exc:
        error("qoder_incompatible", "Qoder launcher runtime could not be resolved: " + exc.message)
    version = probe(binary, "--version")
    if not version:
        error("qoder_probe", "Qoder returned an empty version; could not record the executing CLI")
    flags = set(re.findall(r"(?<![\w-])--([a-z][a-z0-9-]*)\b", ANSI_RE.sub("", probe(binary, "--help"))))
    missing = sorted(set(REQUIRED_FLAGS) - flags)
    if missing:
        error("qoder_incompatible", "qodercli is missing required options: "
              + ", ".join("--" + flag for flag in missing))
    if model not in listed_models(probe(binary, "--list-models")):
        error("qoder_model_missing", "this Qoder account does not list " + model
              + "; sign in to the right account or choose another profile. No fallback is allowed")
    return dict(
        qoder_bin=binary,
        qoder_runtime=runtime,
        qoder_home=qoder_home(),
        qoder_tools=chosen,
        qoder_version=version,
        qoder_compatibility=dict(cli_options="checked", model_list="checked",
                                 effort="pending_runtime_verification",
                                 native_evidence="pending_runtime_verification"),
    )


def transcript_file(home, session):
    if not isinstance(session, str) or not SESSION_RE.match(session):
        raise ValueError("Qoder session id is missing or malformed")
    root = (Path(home) / "projects").resolve()
    matches = [path for path in root.glob("*/" + session + ".jsonl")
               if path.is_file() and not path.is_symlink() and path.resolve().parent.parent == root]
    if len(matches) != 1:
        raise ValueError("expected exactly one Qoder transcript for the session")
    return matches[0].resolve()


def baseline(job):
    if not job.get("session_id"):
        error("qoder_session_missing", "Cannot resume without the saved Qoder session id")
    try:
        path = transcript_file(job["qoder_home"], job["session_id"])
        size = path.stat().st_size
    except (OSError, ValueError) as exc:
        error("qoder_session_missing", "Qoder transcript is missing or ambiguous: " + str(exc))
    return [dict(path=str(path), size=size, sha256=digest_prefix(path, size))], "ok"


def saved_profile_ok(job):
    model = job.get("model")
    return isinstance(model, str) and model in PROFILES and job.get("effort") == PROFILES[model]


def require_profile(job):
    if not saved_profile_ok(job):
        error("qoder_profile", "Saved Qoder model/effort is not one of the fixed verified profiles")


def marker_for(record):
    return "[codex-delegate:" + record["run_token"] + "]"


def setup(job, record, resume, prompt_file, directory):
    from claude_task import atomic_write_bytes

    require_profile(job)
    actual = prepare(job["qoder_bin"], job["qoder_tools"], [], model=job["model"])
    if actual["qoder_home"] != job["qoder_home"]:
        error("qoder_home_changed", "QODER_CONFIG_DIR differs from the one holding this job's session")
    for key in ("qoder_runtime", "qoder_version", "qoder_compatibility"):
        job[key] = actual[key]
    record["qoder_version"] = actual["qoder_version"]

    prompt = Path(directory) / "qoder-prompt.txt"
    atomic_write_bytes(str(prompt), (marker_for(record) + "\n").encode() + Path(prompt_file).read_bytes())
    tools = ",".join(job["qoder_tools"])
    argv = [
        job["qoder_bin"], "--print", "--output-format", "stream-json",
        "--model", job["model"], "--reasoning-effort", job["effort"],
        "--permission-mode", PERMISSION_MODE,
        # --tools is variadic; the option after it ends the list.
        "--tools", tools, "--allowed-tools", tools, "--disallowed-tools", ",".join(DENIED_TOOLS),
        "--setting-sources", "", "--strict-mcp-config",
        "--settings", json.dumps(RUN_SETTINGS, separators=(",", ":"), sort_keys=True),
    ]
    if resume:
        argv += ["--resume", job["session_id"]]
    env = dict(os.environ, PWD=job["cwd"])
    # The worker never inherits a coordinator's Qoder session or model choice.
    for name in ("QODER_SESSION_ID", "QODER_MODEL", "QODER_PERMISSION_MODE", "QODER_WORKING_DIR"):
        env.pop(name, None)
    return argv, env, str(prompt)


class QoderMonitor(Monitor):
    """Progress hints from Qoder's stream-json; `verify` alone decides completion."""

    def stream(self, row):
        if (self.session_id is None and row.get("type") == "system" and row.get("subtype") == "init"
                and isinstance(row.get("session_id"), str)):
            self.session_id = row["session_id"]
        super().stream(row)
        if row.get("type") == "result" and row.get("session_id") in (None, self.session_id):
            credits = row.get("total_credits")
            if isinstance(credits, (int, float)) and not isinstance(credits, bool):
                self.credits = credits
            if row.get("is_error") is not False:
                self.error("qoder_result_error", message="Qoder reported an error; inspect private evidence",
                           fatal=True)

    def snapshot(self):
        result = super().snapshot()
        result.update(session_id=self.session_id, credits=getattr(self, "credits", None),
                      notification_mode="qoder_stream_and_native_verification", quota=None)
        return result


def text_of(message):
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(part.get("text", "") for part in content
                   if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str))


def tool_uses(message):
    content = message.get("content") if isinstance(message, dict) else None
    return [part.get("name") for part in content or []
            if isinstance(part, dict) and part.get("type") == "tool_use"] if isinstance(content, list) else []


def is_prompt(entry):
    """A real user prompt: not a tool result and not a meta/system injection."""
    if entry.get("type") != "user" or entry.get("isMeta") is True:
        return False
    content = (entry.get("message") or {}).get("content")
    if isinstance(content, list) and any(isinstance(part, dict) and part.get("type") == "tool_result"
                                         for part in content):
        return False
    return True


def read_stream(path):
    """Parsed stream-json rows plus the number of lines that were not JSON objects."""
    parsed, bad = [], 0
    with Path(path).open("rb") as source:
        for raw in source:
            line = raw.strip()
            if not line:
                continue
            try:
                row = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                bad += 1
                continue
            if isinstance(row, dict):
                parsed.append(row)
            else:
                bad += 1
    return parsed, bad


def revision_offset(record, path):
    if record.get("kind") != "revision":
        return 0
    prior = record.get("prior_assistant_uuids") or []
    if len(prior) != 1 or record.get("baseline_status") != "ok":
        raise ValueError("revision baseline missing")
    saved = prior[0]
    if saved.get("path") != str(path) or digest_prefix(path, saved.get("size", -1)) != saved.get("sha256"):
        raise ValueError("native baseline changed")
    return saved["size"]


def read_transcript(job, session, marker, offset_of, expect_complete):
    """Wait briefly for the marked turn's final assistant entry, then return the records."""
    deadline = time.monotonic() + (NATIVE_SETTLE_SECONDS if expect_complete else 0)
    while True:
        try:
            path = transcript_file(job["qoder_home"], session)
            records = rows(path)
            marked = [i for i, entry in enumerate(records) if is_prompt(entry)
                      and marker in text_of(entry.get("message") or {})]
            done = bool(marked) and any(entry.get("type") == "assistant"
                                        and (entry.get("message") or {}).get("stop_reason") == "end_turn"
                                        for entry in records[marked[-1]:])
            if not expect_complete or done or time.monotonic() >= deadline:
                return path, records, offset_of(path)
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                raise
        time.sleep(0.25)


def verify(job, record, stdout_path, exit_code):
    from claude_task import clip, same_directory, write_json

    reasons, report, session, models, observed = [], "", None, [], []
    effective_model = effective_effort = None
    model_ok = effort_ok = session_ok = False
    usage, credits, denials, entries = {}, None, 0, 0
    native_path = None
    marker = marker_for(record)
    tools = job.get("qoder_tools") or []
    # Verify against the profile this job saved; a damaged record never verifies.
    profile_ok = saved_profile_ok(job)
    want_model, want_effort = job.get("model"), job.get("effort")
    try:
        stream, bad = read_stream(stdout_path)
        if bad:
            reasons.append("stream_parse_errors")
        inits = [row for row in stream if row.get("type") == "system" and row.get("subtype") == "init"]
        results = [row for row in stream if row.get("type") == "result"]
        session = inits[0].get("session_id") if len(inits) == 1 else None
        if not isinstance(session, str) or not SESSION_RE.match(session):
            raise ValueError("Qoder stream must open with exactly one init event naming a session")
        if job.get("session_id") not in (None, session):
            raise ValueError("Qoder resumed a different session")
        if any(row.get("session_id") not in (None, session) for row in stream):
            raise ValueError("Qoder stream contains another session")
        init = inits[0]
        if init.get("permissionMode") not in (PERMISSION_MODE, "dontAsk"):
            reasons.append("permission_mode_unverified")
        if init.get("mcp_servers"):
            reasons.append("mcp_not_isolated")
        offered = init.get("tools")
        if not isinstance(offered, list) or any(name not in tools for name in offered):
            reasons.append("tool_list_unverified")
        if not same_directory(init.get("cwd"), job["cwd"]):
            raise ValueError("Qoder stream cwd mismatch")
        if len(results) != 1:
            reasons.append("result_events:%d" % len(results))
        result = results[-1] if results else {}
        if result.get("subtype") != "success" or result.get("is_error") is not False:
            reasons.append("result_not_success")
        streamed = result.get("result") if isinstance(result.get("result"), str) else ""
        raw = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        usage = {key: raw[key] for key in ("input_tokens", "cache_creation_input_tokens",
                                           "cache_read_input_tokens", "output_tokens")
                 if type(raw.get(key)) is int}
        if isinstance(result.get("total_credits"), (int, float)) and not isinstance(result["total_credits"], bool):
            credits = result["total_credits"]
        denials = len(result["permission_denials"]) if isinstance(result.get("permission_denials"), list) else 0
        stream_assistants = [row.get("message") or {} for row in stream if row.get("type") == "assistant"]
        observed = sorted({name for message in stream_assistants for name in tool_uses(message)
                           if isinstance(name, str)})
        if any(name not in tools for name in observed):
            reasons.append("tool_profile_mismatch")

        native_path, records, offset = read_transcript(
            job, session, marker, lambda path: revision_offset(record, path), bool(results))
        fresh_from = len(records) - len(rows(native_path, offset))
        prompts = [i for i, entry in enumerate(records) if is_prompt(entry)]
        marked = [i for i in prompts if marker in text_of(records[i].get("message") or {})]
        if len(marked) != 1 or marked[0] < fresh_from:
            raise ValueError("current Qoder turn marker missing or ambiguous")
        start = marked[0]
        if prompts[-1] != start:
            raise ValueError("a later foreign prompt follows the delegated round")
        if not same_directory(records[start].get("cwd"), job["cwd"]):
            raise ValueError("native turn cwd mismatch")
        turn = records[start + 1:]
        if any(entry.get("sessionId") not in (None, session) for entry in records):
            raise ValueError("native transcript contains another session")
        configs = [entry for entry in records[:start] if entry.get("type") == "runtime-config"][-1:]
        configs += [entry for entry in turn if entry.get("type") == "runtime-config"]
        assistants = [entry.get("message") or {} for entry in turn if entry.get("type") == "assistant"]
        entries = len(assistants)
        models = sorted({message.get("model") for message in stream_assistants
                         if isinstance(message.get("model"), str)})
        if configs:
            effective_model = configs[-1].get("model")
            effective_effort = configs[-1].get("reasoningEffort")

        def config_effort(entry):
            generation = entry.get("generation") if isinstance(entry.get("generation"), dict) else {}
            nested = (generation.get("reasoning") or {}).get("effort") if isinstance(
                generation.get("reasoning"), dict) else None
            return entry.get("reasoningEffort"), nested

        # The CLI side (init, streamed assistants) names the profile; Qoder's own
        # records (runtime-config, transcript assistants, result modelUsage) carry
        # the internal key pinned for that profile. Both must agree.
        want_key = NATIVE_KEYS.get(want_model) if profile_ok else None
        billed = result.get("modelUsage")
        if (not want_key or not configs or not assistants or not stream_assistants
                or norm(init.get("model")) != norm(want_model)
                # 1.1.73 streams the CLI name, 1.1.103 the internal key.
                or any(norm(message.get("model")) != norm(want_model) and message.get("model") != want_key
                       for message in stream_assistants)
                or any(entry.get("model") != want_key for entry in configs)
                or any(message.get("model") != want_key for message in assistants)
                or not isinstance(billed, dict) or set(billed) != {want_key}):
            reasons.append("model_unverified")
        else:
            model_ok = True
        if (not profile_ok or not configs or not assistants
                or any(config_effort(entry)[0] != want_effort
                       or config_effort(entry)[1] not in (None, want_effort) for entry in configs)):
            reasons.append("effort_unverified")
        else:
            effort_ok = True
        if not assistants or assistants[-1].get("stop_reason") != "end_turn":
            reasons.append("native_completion_missing")
        report = text_of(assistants[-1]) if assistants else ""
        if not report:
            reasons.append("final_report_missing")
        if report.strip() != streamed.strip():
            reasons.append("final_report_mismatch")
        if any(name not in tools for message in assistants for name in tool_uses(message)
               if isinstance(name, str)):
            reasons.append("tool_profile_mismatch")
        session_ok = True
        write_json(str(Path(stdout_path).parent / "qoder-native.json"), dict(
            session_id=session, transcript=str(native_path), marker=marker, cwd=job["cwd"],
            model=effective_model, effort=effective_effort, assistant_models=models,
            native_models=sorted({message.get("model") for message in assistants
                                  if isinstance(message.get("model"), str)}),
            billed_models=sorted(billed) if isinstance(billed, dict) else None,
            permission_mode=init.get("permissionMode"), init_model=init.get("model"),
            entrypoint=records[start].get("entrypoint"), cli_version=init.get("qodercli_version"),
            observed_tools=observed, credits=credits, report=report,
        ))
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        reasons.append("native_evidence_invalid:" + str(exc)[:160])
    if exit_code != 0:
        reasons.insert(0, "exit_nonzero")
    reasons = list(dict.fromkeys(reasons))
    return dict(
        ok=not reasons,
        needs_attention=exit_code == 0 and bool(reasons),
        reasons=reasons,
        report=clip(report),
        exit_code=exit_code,
        native_session_id=session,
        session_ok=session_ok,
        cli_version=job.get("qoder_version"),
        model_verified=model_ok and "model_unverified" not in reasons,
        effort_verified=effort_ok and "effort_unverified" not in reasons,
        assistant_models=models,
        efforts=[effective_effort] if effective_effort else [],
        observed_tools=observed,
        usage=usage,
        qoder_credits=credits,
        permission_denials=denials,
        transcript_lookup=str(Path(stdout_path).parent / "qoder-native.json") if native_path else "missing",
        new_assistant_entries=entries,
    )
