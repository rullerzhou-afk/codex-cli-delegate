"""Transport adapter registry: the seam between orchestration and providers.

Orchestration resolves exactly one adapter per job backend. The adapter owns
provider-specific start/revision preparation, invocation preparation, native
evidence parsing, and model/effort verification. Provider start/revision
preparation and CLI worker dispatch are adapter-driven.

One Claude Agent SDK compatibility branch remains outside this seam:
`revise_transaction` and `cmd_revise`/`cmd_accept` handle the idle SDK
connection refresh (`sdk_scope_changed` / `claude_sdk_backend.close_idle`)
directly. That is a disclosed remaining refactor, not adapter-routed behavior.

A new adapter (including a test fake) is added by implementing `Transport` and
calling `register(...)` for start/revision/CLI-worker behavior. The public
CLI/MCP backend allowlist is separate from this registry.

Adapters are thin and deliberately call back into `claude_task` and the
provider modules through module attributes, so existing white-box patch points
(e.g. `claude_task.verify_round`, `claude_task.build_claude_argv`) keep working.
That callback is an intentional compatibility seam, not a dependency inversion.
"""
from __future__ import annotations

import os
from typing import NamedTuple

from delegate_core import CliError


class PreparedRound(NamedTuple):
    """Everything the provider-independent lifecycle needs to launch one round."""

    argv: list
    env: dict
    prompt_file: str
    monitor: object


def reject_codex_options(args):
    if getattr(args, "codex_fast", False):
        raise CliError("codex_fast_backend", "--codex-fast requires --backend codex")
    if getattr(args, "codex_model", None) is not None:
        raise CliError("codex_model_backend", "--codex-model requires --backend codex")
    if getattr(args, "codex_bin", None) or getattr(args, "codex_tool", None):
        raise CliError("wrong_backend", "Codex options require --backend codex")


def reject_qoder_options(args):
    if getattr(args, "qoder_model", None) is not None:
        raise CliError("qoder_model_backend", "--qoder-model requires --backend qoder")
    if getattr(args, "qoder_bin", None) or getattr(args, "qoder_tool", None):
        raise CliError("wrong_backend", "Qoder options require --backend qoder")


def reject_pi_model(args):
    if getattr(args, "pi_model", None) is not None:
        raise CliError("pi_model_backend", "--pi-model requires --backend pi")


class Transport:
    """Provider adapter interface used by the provider-independent lifecycle.

    Subclasses override the hooks that differ by provider. The default
    implementations are safe no-ops so a minimal fake adapter only needs
    ``prepare``, ``verify`` and (for start) ``new_session_id``.
    """

    name = "?"
    #: True when a round establishes its session id from native evidence.
    native_session = False

    def new_session_id(self):
        """Session id allocated for a new job, or None when native evidence does."""
        return None

    def transport_preflight(self, transport):
        """Validate the requested CLI/SDK transport for this backend."""
        if transport == "sdk":
            raise CliError("wrong_backend", "SDK transport currently applies to Claude")

    def start_config(self, ctx, args, prompt, read_dirs, required_files):
        """Validate start options; return ``(job_fields, result_extra, session_id)``.

        ``job_fields`` merge into the new job; ``result_extra`` merge into the
        start JSON result. Raise CliError to refuse.
        """
        if getattr(args, "opencode_bin", None) or getattr(args, "opencode_tool", None):
            raise CliError("wrong_backend", "OpenCode options require --backend opencode")
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        if getattr(args, "kimi_bin", None) or getattr(args, "kimi_tool", None):
            raise CliError("wrong_backend", "Kimi options require --backend kimi")
        if getattr(args, "pi_bin", None) or getattr(args, "pi_tool", None):
            raise CliError("wrong_backend", "Pi options require --backend pi")
        reject_pi_model(args)
        reject_codex_options(args)
        reject_qoder_options(args)
        return {}, {}, self.new_session_id()

    def revision_additions(self, additions):
        """Validate added permission rules for a revision."""
        if additions:
            raise CliError("wrong_backend", "Claude permission rules require the Claude backend")

    def revision_prompt_check(self, prompt):
        """Provider-specific size/shape check for a revision prompt."""
        return None

    def revision_config(self, ctx, job, read_dirs, required_files):
        """Validate/prepare a revision; return job fields to update."""
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        return {}

    def baseline(self, job):
        """Return ``(prior_assistant_uuids, baseline_status)`` for a revision."""
        return [], "empty"

    def initial_baseline(self, session_id, cwd):
        """Return the baseline recorded for round 0 at start time."""
        return [], "empty"

    def prepare(self, state_dir, job, record, resume, prompt_file, directory):
        raise NotImplementedError

    def launch_checks(self, ctx, job, record):
        """Provider-specific pre-launch gate; raise CliError to refuse."""
        return None

    def launch_stamp(self, job, stored, stored_record):
        """Persist provider-specific fields immediately before spawning."""
        return None

    def capture_child(self, job, pid, token):
        from claude_task import capture_identity
        return capture_identity(pid, token)

    def verify(self, job, record, stdout_path, exit_code):
        raise NotImplementedError


class ClaudeTransport(Transport):
    """Claude Code CLI adapter (the SDK transport has its own worker)."""

    name = "claude"
    native_session = False

    def new_session_id(self):
        import uuid
        return str(uuid.uuid4())

    def transport_preflight(self, transport):
        if transport == "sdk":
            from claude_sdk_backend import preflight
            preflight()

    def start_config(self, ctx, args, prompt, read_dirs, required_files):
        import claude_task as ct
        if getattr(args, "opencode_bin", None) or getattr(args, "opencode_tool", None):
            raise CliError("wrong_backend", "OpenCode options require --backend opencode")
        if getattr(args, "kimi_bin", None) or getattr(args, "kimi_tool", None):
            raise CliError("wrong_backend", "Kimi options require --backend kimi")
        if getattr(args, "pi_bin", None) or getattr(args, "pi_tool", None):
            raise CliError("wrong_backend", "Pi options require --backend pi")
        reject_pi_model(args)
        reject_codex_options(args)
        reject_qoder_options(args)
        from claude_quota import account_home
        claude_bin = ct.resolve_claude_bin(ctx.claude_bin_raw)
        quota = ct.quota_gate(ctx, account_home(), refresh=True)
        fields = dict(claude_bin=claude_bin, model=ct.MODEL, effort=ct.EFFORT,
                      claude_config_dir=account_home(),
                      claude_config_env=os.environ.get("CLAUDE_CONFIG_DIR"))
        return fields, {"quota": quota}, self.new_session_id()

    def revision_additions(self, additions):
        # Claude's restricted settings accept narrow command rules.
        return None

    def revision_config(self, ctx, job, read_dirs, required_files):
        import claude_task as ct
        ct.quota_gate(ctx, job.get("claude_config_dir"), refresh=True)
        # Revisions always run the current fixed profile; record it so status
        # and acceptance name the model that actually ran.
        fields = {"model": ct.MODEL, "effort": ct.EFFORT}
        if (job.get("model"), job.get("effort")) != (ct.MODEL, ct.EFFORT):
            # The job may pin a CLI version that predates the current model.
            fields["claude_bin"] = ct.resolve_claude_bin(ctx.claude_bin_raw)
        return fields

    def baseline(self, job):
        import claude_task as ct
        return ct.snapshot_assistant_baseline(job["session_id"], job["cwd"], job.get("claude_config_dir"))

    def initial_baseline(self, session_id, cwd):
        import claude_task as ct
        return ct.snapshot_assistant_baseline(session_id, cwd)

    def prepare(self, state_dir, job, record, resume, prompt_file, directory):
        import claude_task as ct
        from claude_events import Monitor, hook_settings
        from claude_quota import Observer, account_home
        settings_path = os.path.join(directory, "hook-settings.json")
        ct.write_json(settings_path, hook_settings(
            os.path.join(os.path.dirname(os.path.realpath(ct.__file__)), "claude_events.py"),
            state_dir, job, record))
        argv = ct.build_claude_argv(job, record["run_token"], resume=resume) + ["--settings", settings_path]
        monitor = Monitor(directory, job["session_id"], record["started_epoch"], ct.write_json,
                          quota_observer=Observer(state_dir, job.get("claude_config_dir") or account_home(),
                                                  job["session_id"]))
        env = ct.job_environment(job, ct.child_env())
        return PreparedRound(argv=argv, env=env, prompt_file=prompt_file, monitor=monitor)

    def launch_checks(self, ctx, job, record):
        import claude_task as ct
        ct.quota_gate(ctx, job.get("claude_config_dir"))
        ct.read_access(job["cwd"], job.get("read_dirs"),
                       [v["path"] for v in job.get("required_files") or []])

    def verify(self, job, record, stdout_path, exit_code):
        import claude_task as ct
        return ct.verify_round(job, stdout_path, exit_code,
                               record.get("prior_assistant_uuids") or [],
                               record.get("baseline_status") or "unknown")


class KimiTransport(Transport):
    name = "kimi"
    native_session = True

    def start_config(self, ctx, args, prompt, read_dirs, required_files):
        if getattr(args, "opencode_bin", None) or getattr(args, "opencode_tool", None):
            raise CliError("wrong_backend", "OpenCode options require --backend opencode")
        if getattr(args, "pi_bin", None) or getattr(args, "pi_tool", None):
            raise CliError("wrong_backend", "Pi options require --backend pi")
        reject_pi_model(args)
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        reject_codex_options(args)
        reject_qoder_options(args)
        if os.path.getsize(prompt) > 64 * 1024:
            raise CliError("kimi_prompt_size", "Kimi prompt must be at most 64 KiB (CLI argument limit)")
        import kimi_backend
        fields = kimi_backend.prepare(args.kimi_bin, args.kimi_tool, args.allow_tool)
        fields.update(model=kimi_backend.MODEL, effort=kimi_backend.EFFORT, claude_bin=None,
                      claude_config_dir=None, claude_config_env=None)
        return fields, {}, None

    def revision_prompt_check(self, prompt):
        if os.path.getsize(prompt) > 64 * 1024:
            raise CliError("kimi_prompt_size", "Kimi prompt must be at most 64 KiB (CLI argument limit)")

    def revision_config(self, ctx, job, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        import kimi_backend
        kimi_backend.require_hooks(job["kimi_home"])
        return {"kimi_hooks": True}

    def baseline(self, job):
        import kimi_backend
        return kimi_backend.baseline(job)

    def prepare(self, state_dir, job, record, resume, prompt_file, directory):
        import claude_task as ct
        import kimi_backend
        from kimi_hooks import ROUTE_ENV, route
        argv = kimi_backend.argv(job, record, resume, prompt_file, directory)
        monitor = kimi_backend.KimiMonitor(directory, job, record, ct.write_json)
        env = dict(os.environ, KIMI_CODE_HOME=job["kimi_home"])
        env[ROUTE_ENV] = route(state_dir, job, record)
        return PreparedRound(argv=argv, env=env, prompt_file=prompt_file, monitor=monitor)

    def capture_child(self, job, pid, token):
        import kimi_backend
        return kimi_backend.capture_identity(pid, token, job["kimi_bin"])

    def verify(self, job, record, stdout_path, exit_code):
        import kimi_backend
        return kimi_backend.verify(job, record, stdout_path, exit_code)


class OpenCodeTransport(Transport):
    name = "opencode"
    native_session = True

    def start_config(self, ctx, args, prompt, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        if getattr(args, "kimi_bin", None) or getattr(args, "kimi_tool", None):
            raise CliError("wrong_backend", "Kimi options require --backend kimi")
        if getattr(args, "pi_bin", None) or getattr(args, "pi_tool", None):
            raise CliError("wrong_backend", "Pi options require --backend pi")
        reject_pi_model(args)
        reject_codex_options(args)
        reject_qoder_options(args)
        import opencode_backend
        fields = opencode_backend.prepare(args.opencode_bin, args.opencode_tool, args.allow_tool)
        fields.update(model=opencode_backend.MODEL, effort=opencode_backend.EFFORT, claude_bin=None,
                      claude_config_dir=None, claude_config_env=None)
        return fields, {}, None

    def baseline(self, job):
        import opencode_backend
        return opencode_backend.baseline(job)

    def prepare(self, state_dir, job, record, resume, prompt_file, directory):
        import claude_task as ct
        import opencode_backend
        argv, env, prompt_file = opencode_backend.setup(job, record, resume, prompt_file, directory)
        monitor = opencode_backend.OpenCodeMonitor(directory, job, record, ct.write_json)
        return PreparedRound(argv=argv, env=env, prompt_file=prompt_file, monitor=monitor)

    def launch_stamp(self, job, stored, stored_record):
        stored["opencode_version"] = job["opencode_version"]
        stored["opencode_compatibility"] = job["opencode_compatibility"]
        stored_record["opencode_version"] = job["opencode_version"]

    def capture_child(self, job, pid, token):
        import opencode_backend
        return opencode_backend.capture_identity(pid, token, job["opencode_bin"])

    def verify(self, job, record, stdout_path, exit_code):
        import opencode_backend
        return opencode_backend.verify(job, record, stdout_path, exit_code)


class PiTransport(Transport):
    """Pi CLI adapter using an isolated native session and JSON events."""

    name = "pi"
    native_session = True

    def new_session_id(self):
        import uuid
        return str(uuid.uuid4())

    def start_config(self, ctx, args, prompt, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        if getattr(args, "kimi_bin", None) or getattr(args, "kimi_tool", None):
            raise CliError("wrong_backend", "Kimi options require --backend kimi")
        if getattr(args, "opencode_bin", None) or getattr(args, "opencode_tool", None):
            raise CliError("wrong_backend", "OpenCode options require --backend opencode")
        reject_codex_options(args)
        reject_qoder_options(args)
        import pi_backend
        session_id = self.new_session_id()
        # An unknown model is refused here, before any CLI probe or job.
        model, _, _, effort = pi_backend.resolve_profile(getattr(args, "pi_model", None))
        fields = pi_backend.prepare(args.pi_bin, args.pi_tool, args.allow_tool, model=model)
        fields.update(model=model, effort=effort,
                      pi_session_dir=os.path.join(ctx.state_dir, "pi-sessions", session_id),
                      claude_bin=None, claude_config_dir=None, claude_config_env=None)
        return fields, {}, session_id

    def revision_config(self, ctx, job, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        import pi_backend
        # Revisions keep the model and thinking level saved by the first round.
        pi_backend.require_profile(job)
        return {}

    def baseline(self, job):
        import pi_backend
        return pi_backend.baseline(job)

    def prepare(self, state_dir, job, record, resume, prompt_file, directory):
        import claude_task as ct
        import pi_backend
        argv, env, prompt_file = pi_backend.setup(job, record, resume, prompt_file, directory)
        monitor = pi_backend.PiMonitor(directory, job["session_id"], record["started_epoch"], ct.write_json)
        return PreparedRound(argv=argv, env=env, prompt_file=prompt_file, monitor=monitor)

    def launch_stamp(self, job, stored, stored_record):
        stored["pi_runtime"] = job["pi_runtime"]
        stored["pi_version"] = job["pi_version"]
        stored["pi_compatibility"] = job["pi_compatibility"]
        stored_record["pi_version"] = job["pi_version"]

    def verify(self, job, record, stdout_path, exit_code):
        import pi_backend
        return pi_backend.verify(job, record, stdout_path, exit_code)

    def capture_child(self, job, pid, token):
        import kimi_backend
        return kimi_backend.capture_identity(pid, token, job["pi_runtime"])


class CodexTransport(Transport):
    """Codex CLI adapter: `codex exec --json`, resumed on the saved native thread."""

    name = "codex"
    native_session = True

    def start_config(self, ctx, args, prompt, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        if getattr(args, "kimi_bin", None) or getattr(args, "kimi_tool", None):
            raise CliError("wrong_backend", "Kimi options require --backend kimi")
        if getattr(args, "opencode_bin", None) or getattr(args, "opencode_tool", None):
            raise CliError("wrong_backend", "OpenCode options require --backend opencode")
        if getattr(args, "pi_bin", None) or getattr(args, "pi_tool", None):
            raise CliError("wrong_backend", "Pi options require --backend pi")
        reject_pi_model(args)
        reject_qoder_options(args)
        import codex_backend
        # An unknown model is refused here, before any catalog probe or job.
        model, effort = codex_backend.resolve_profile(getattr(args, "codex_model", None))
        fields = codex_backend.prepare(getattr(args, "codex_bin", None), getattr(args, "codex_tool", None),
                                       args.allow_tool, codex_fast=getattr(args, "codex_fast", False),
                                       model=model)
        fields.update(model=model, effort=effort, claude_bin=None,
                      claude_config_dir=None, claude_config_env=None)
        return fields, {}, None

    def revision_config(self, ctx, job, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        import codex_backend
        # Revisions keep the model and effort saved by the first round.
        codex_backend.require_profile(job)
        return {}

    def baseline(self, job):
        import codex_backend
        return codex_backend.baseline(job)

    def prepare(self, state_dir, job, record, resume, prompt_file, directory):
        import claude_task as ct
        import codex_backend
        argv, env, prompt_file = codex_backend.setup(job, record, resume, prompt_file, directory)
        monitor = codex_backend.CodexMonitor(directory, job.get("session_id"), record["started_epoch"],
                                             ct.write_json)
        return PreparedRound(argv=argv, env=env, prompt_file=prompt_file, monitor=monitor)

    def launch_stamp(self, job, stored, stored_record):
        stored["codex_version"] = job["codex_version"]
        stored["codex_compatibility"] = job["codex_compatibility"]
        stored["codex_system_proxy"] = job["codex_system_proxy"]
        stored_record["codex_version"] = job["codex_version"]

    def capture_child(self, job, pid, token):
        import kimi_backend
        return kimi_backend.capture_identity(pid, token, job["codex_bin"])

    def verify(self, job, record, stdout_path, exit_code):
        import codex_backend
        return codex_backend.verify(job, record, stdout_path, exit_code)


class QoderTransport(Transport):
    """Qoder CLI adapter: `qodercli --print` stream-json, resumed on the saved native session."""

    name = "qoder"
    native_session = True

    def start_config(self, ctx, args, prompt, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        if getattr(args, "kimi_bin", None) or getattr(args, "kimi_tool", None):
            raise CliError("wrong_backend", "Kimi options require --backend kimi")
        if getattr(args, "opencode_bin", None) or getattr(args, "opencode_tool", None):
            raise CliError("wrong_backend", "OpenCode options require --backend opencode")
        if getattr(args, "pi_bin", None) or getattr(args, "pi_tool", None):
            raise CliError("wrong_backend", "Pi options require --backend pi")
        reject_pi_model(args)
        reject_codex_options(args)
        import qoder_backend
        # An unknown model is refused here, before any CLI probe or job.
        model, effort = qoder_backend.resolve_profile(getattr(args, "qoder_model", None))
        fields = qoder_backend.prepare(getattr(args, "qoder_bin", None), getattr(args, "qoder_tool", None),
                                       args.allow_tool, model=model)
        fields.update(model=model, effort=effort, claude_bin=None,
                      claude_config_dir=None, claude_config_env=None)
        return fields, {}, None

    def revision_config(self, ctx, job, read_dirs, required_files):
        if read_dirs or required_files:
            raise CliError("wrong_backend", "--read-dir/--require-file currently apply to Claude")
        import qoder_backend
        # Revisions keep the model and effort saved by the first round.
        qoder_backend.require_profile(job)
        return {}

    def baseline(self, job):
        import qoder_backend
        return qoder_backend.baseline(job)

    def prepare(self, state_dir, job, record, resume, prompt_file, directory):
        import claude_task as ct
        import qoder_backend
        argv, env, prompt_file = qoder_backend.setup(job, record, resume, prompt_file, directory)
        monitor = qoder_backend.QoderMonitor(directory, job.get("session_id"), record["started_epoch"],
                                             ct.write_json)
        return PreparedRound(argv=argv, env=env, prompt_file=prompt_file, monitor=monitor)

    def launch_stamp(self, job, stored, stored_record):
        stored["qoder_runtime"] = job["qoder_runtime"]
        stored["qoder_version"] = job["qoder_version"]
        stored["qoder_compatibility"] = job["qoder_compatibility"]
        stored_record["qoder_version"] = job["qoder_version"]

    def capture_child(self, job, pid, token):
        import kimi_backend
        return kimi_backend.capture_identity(pid, token, job["qoder_runtime"])

    def verify(self, job, record, stdout_path, exit_code):
        import qoder_backend
        return qoder_backend.verify(job, record, stdout_path, exit_code)


_REGISTRY = {}


def register(transport):
    """Register an adapter by name; returns it for convenience."""
    _REGISTRY[transport.name] = transport
    return transport


def names():
    return sorted(_REGISTRY)


def resolve(name):
    try:
        return _REGISTRY[name]
    except KeyError:
        raise CliError("unsupported_backend",
                       "no transport adapter for backend %r" % (name,), backend=name)


def for_job(job):
    return resolve(job.get("backend", "claude"))


def for_name(name):
    return resolve(name)


register(ClaudeTransport())
register(KimiTransport())
register(OpenCodeTransport())
register(PiTransport())
register(CodexTransport())
register(QoderTransport())
