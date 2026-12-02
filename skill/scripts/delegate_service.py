"""Small application API shared by the MCP entrypoint and integration tests."""
import asyncio
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import claude_task as ct


class DelegateService:
    def __init__(self, state_dir=None, claude_bin=None):
        self.state_dir = state_dir or ct.default_state_dir()
        self.claude_bin = claude_bin

    def context(self, owner):
        # MCP servers may be shared across Codex tasks. Never capture the task
        # that happened to launch the server as owner of all later requests.
        ct.validate_owner(owner)
        return ct.Context(self.state_dir, owner=owner, claude_bin=self.claude_bin)

    def compact(self, ctx, job, replay=False):
        index, record = ct.current_round(job)
        v = record.get("verification") or {}
        root = Path(ctx.job_dir(job["job_id"]))
        data = dict(job_id=job["job_id"], backend=job.get("backend", "claude"),
                    phase=job["phase"], round=index, session_id=job.get("session_id"),
                    transport=job.get("transport", "cli"), timeout=job.get("timeout"), replayed=replay)
        if job.get("backend", "claude") == "claude":
            data["allow_tools"] = job.get("allow_tools", [])
        else:
            data["tools"] = job.get(job["backend"] + "_tools", [])
        if job.get("backend") == "codex":
            data["codex_fast"] = bool(job.get("codex_fast", False))
            data["codex_model"] = job.get("model")
            data["codex_effort"] = job.get("effort")
        if job.get("backend") == "pi":
            data["pi_model"] = job.get("model")
            data["pi_effort"] = job.get("effort")
        if job.get("backend") == "qoder":
            data["qoder_model"] = job.get("model")
            data["qoder_effort"] = job.get("effort")
            if v.get("qoder_credits") is not None:
                # Reported, not enforced: the credits Qoder's result event charged this round.
                data["qoder_credits"] = v["qoder_credits"]
        if v:
            data["verified"] = {k: v.get(k) for k in
                                ("ok", "model_verified", "effort_verified", "session_ok", "completion_basis", "reasons")}
            data["summary"] = ct.clip(job.get("final_report"), 1200)
            data["permission_denials"] = v.get("permission_denials", 0)
            usage = v.get("usage") or {}
            if usage:
                data["usage"] = {k: usage[k] for k in ("input_tokens", "cache_creation_input_tokens",
                    "cache_read_input_tokens", "output_tokens") if k in usage}
        from delegate_notify import summary as notification_summary
        data["notification"] = notification_summary(ctx, job)
        if job.get("attention"):
            data["attention"] = job["attention"]
        data["evidence"] = {"job": str(root / "job.json"), "stream": str(root / record["evidence"]["stdout"])}
        if job.get("backend", "claude") == "claude":
            from claude_quota import status
            q = status(ctx.state_dir, job.get("claude_config_dir"))
            data["quota"] = {k: q[k] for k in ("state", "blocking_windows", "action")}
        elif job.get("backend") == "codex" and v.get("codex_rate_limits"):
            # Reported, not enforced: the round's own native rate-limit snapshot.
            data["quota"] = v["codex_rate_limits"]
        data["next_action"] = (
            "wait" if job["phase"] in ct.BUSY_PHASES else
            "independently_review_then_accept_or_revise" if job["phase"] == ct.PHASE_AWAITING_REVIEW else
            "done" if job["phase"] == ct.PHASE_ACCEPTED else "inspect_evidence_before_recovery")
        return data

    def read(self, owner, job_id, details=False):
        ctx = self.context(owner)
        with ct.StateLock(ctx.state_dir):
            job = ctx.load_owned(job_id)
            job, _ = ct.reconcile(ctx, job)
        return ct.status_payload(ctx, job) if details else self.compact(ctx, job)

    def list(self, owner):
        ctx = self.context(owner)
        with ct.StateLock(ctx.state_dir):
            jobs = [j for j in ctx.all_jobs() if j.get("owner") == owner]
        return [{k: j.get(k) for k in ("job_id", "backend", "phase", "current_round", "session_id", "cwd")}
                for j in jobs]

    def dispatch(self, owner, request_id, operation, spec, callback):
        """Durable replay detection, including crash after job commit / before reply.

        Intent is stored before dispatch; the exact receipt also lives in the
        committed round. A crashed request never silently starts a second run.
        The transaction lives in delegate_ownership; this stays a thin adapter.
        """
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 200:
            raise ct.CliError("bad_request_id", "provide a stable request_id of 1–200 characters")
        from delegate_ownership import dispatch_request
        ctx = self.context(owner)
        return dispatch_request(ctx, owner, request_id, operation, spec, callback,
                                self.compact, self.read)

    def start(self, owner, request_id, cwd, task, backend="claude", allow_tools=None,
              read_dirs=None, required_files=None, timeout=None, max_revisions=None,
              kimi_tools=None, opencode_tools=None, pi_tools=None, codex_tools=None, codex_fast=False,
              codex_model=None, pi_model=None, qoder_tools=None, qoder_model=None):
        if backend not in ("claude", "kimi", "opencode", "pi", "codex", "qoder"):
            raise ct.CliError("unsupported_backend", "supported agents: claude, kimi, opencode, pi, codex, qoder")
        if codex_fast and backend != "codex":
            raise ct.CliError("codex_fast_backend", "codex_fast requires backend codex")
        if codex_model is not None:
            if backend != "codex":
                raise ct.CliError("codex_model_backend", "codex_model requires backend codex")
            import codex_backend
            codex_backend.resolve_profile(codex_model)  # codex_model_unknown before any request or job
        if pi_model is not None:
            if backend != "pi":
                raise ct.CliError("pi_model_backend", "pi_model requires backend pi")
            import pi_backend
            pi_backend.resolve_profile(pi_model)  # pi_model_unknown before any request or job
        if qoder_model is not None:
            if backend != "qoder":
                raise ct.CliError("qoder_model_backend", "qoder_model requires backend qoder")
            import qoder_backend
            qoder_backend.resolve_profile(qoder_model)  # qoder_model_unknown before any request or job
        if not isinstance(task, str) or not task.strip() or len(task.encode()) > ct.PROMPT_MAX_BYTES:
            raise ct.CliError("bad_task", "task must contain 1–1048576 UTF-8 bytes")
        ct.validate_cwd(cwd)
        # The digest keeps realpath's spelling so a request saved before the
        # on-disk-case change still replays; cmd_start saves the on-disk case.
        spec = dict(cwd=os.path.realpath(cwd), task=task, backend=backend,
                    allow_tools=allow_tools or [], read_dirs=read_dirs or [], required_files=required_files or [],
                    timeout=ct.validate_timeout(timeout), max_revisions=ct.validate_max_revisions(max_revisions),
                    kimi_tools=kimi_tools or [], opencode_tools=opencode_tools or [])
        # Preserve request digests for existing non-Pi retries across this
        # additive backend update. Pi requests include their own tool field.
        if backend == "pi" or pi_tools:
            spec["pi_tools"] = pi_tools or []
        if backend == "codex" or codex_tools:
            spec["codex_tools"] = codex_tools or []
        if codex_fast:
            spec["codex_fast"] = True
        # Only an explicit model enters the request digest, so earlier retries match.
        if codex_model is not None:
            spec["codex_model"] = codex_model
        if pi_model is not None:
            spec["pi_model"] = pi_model
        # Qoder fields enter only Qoder requests, so earlier digests still replay.
        if backend == "qoder" or qoder_tools:
            spec["qoder_tools"] = qoder_tools or []
        if qoder_model is not None:
            spec["qoder_model"] = qoder_model

        def launch(ctx, request, prompt):
            ct.atomic_write_bytes(str(prompt), task.encode())
            args = SimpleNamespace(cwd=spec["cwd"], prompt_file=str(prompt), timeout=spec["timeout"],
                                   max_revisions=spec["max_revisions"], allow_tool=spec["allow_tools"],
                                   backend=backend, transport="sdk" if backend == "claude" else "cli",
                                   read_dir=spec["read_dirs"], require_file=spec["required_files"],
                                   kimi_bin=None, kimi_tool=spec["kimi_tools"], opencode_bin=None,
                                   opencode_tool=spec["opencode_tools"], pi_bin=None,
                                   pi_tool=spec.get("pi_tools", []), codex_bin=None,
                                   codex_tool=spec.get("codex_tools", []),
                                   codex_fast=spec.get("codex_fast", False),
                                   codex_model=spec.get("codex_model"), pi_model=spec.get("pi_model"),
                                   qoder_bin=None, qoder_tool=spec.get("qoder_tools", []),
                                   qoder_model=spec.get("qoder_model"), request=request)
            return ct.cmd_start(ctx, args)

        return self.dispatch(owner, request_id, "start", spec, launch)

    def revise(self, owner, request_id, job_id, expected_round, task, recover=False, timeout="inherit",
               allow_tools=None, read_dirs=None, required_files=None):
        if not isinstance(task, str) or not task.strip() or len(task.encode()) > ct.PROMPT_MAX_BYTES:
            raise ct.CliError("bad_task", "provide a nonempty bounded correction")
        spec = dict(job_id=job_id, expected_round=expected_round, task=task, recover=recover)
        # Preserve old request digests when no policy change was requested.
        if timeout != "inherit":
            timeout = ct.validate_timeout(timeout)
            spec["timeout"] = timeout

        for key, value in (("allow_tools", allow_tools), ("read_dirs", read_dirs), ("required_files", required_files)):
            if value:
                spec[key] = value

        def launch(ctx, request, prompt):
            ct.atomic_write_bytes(str(prompt), task.encode())
            return ct.cmd_revise(ctx, SimpleNamespace(job=job_id, prompt_file=str(prompt), recover=recover,
                                                      expected_round=expected_round, request=request, timeout=timeout,
                                                      allow_tool=allow_tools, read_dir=read_dirs, require_file=required_files))

        return self.dispatch(owner, request_id, "revise", spec, launch)

    def stop(self, owner, job_id):
        return ct.cmd_stop(self.context(owner), SimpleNamespace(job=job_id))

    def accept(self, owner, job_id, expected_round, notes, evidence_dir=None):
        if not isinstance(notes, str) or not notes.strip() or len(notes.encode()) > ct.NOTES_MAX_BYTES:
            raise ct.CliError("bad_notes", "describe independent review and verification")
        ctx = self.context(owner)
        with ct.StateLock(ctx.state_dir):
            job = ctx.load_owned(job_id)
            if job["current_round"] != expected_round:
                raise ct.CliError("stale_round", "review refers to an older round")
            if job["phase"] == ct.PHASE_ACCEPTED:
                return self.compact(ctx, job, replay=True)
        path = Path(ctx.job_dir(job_id)) / "notes" / ("r%03d-review-input.md" % expected_round)
        ct.atomic_write_bytes(str(path), notes.encode())
        ct.cmd_accept(ctx, SimpleNamespace(job=job_id, notes_file=str(path), evidence_dir=evidence_dir,
                                          expected_round=expected_round))
        return self.read(owner, job_id)

    async def wait(self, owner, job_id, cursor="-1:0", timeout=600):
        if type(timeout) is not int or not 0 <= timeout <= 1800:
            raise ct.CliError("bad_wait", "timeout must be 0–1800 seconds")
        try:
            after_round, after_seq = map(int, cursor.split(":"))
            if after_round < -1 or after_seq < 0:
                raise ValueError()
        except (ValueError, AttributeError):
            raise ct.CliError("bad_cursor", "cursor must be round:sequence; start with -1:0")
        ctx = self.context(owner)
        deadline = time.monotonic() + timeout
        last_reconcile = -float("inf")
        while True:
            def snapshot():
                with ct.StateLock(ctx.state_dir):
                    job = ctx.load_owned(job_id)
                    if time.monotonic() - last_reconcile >= 5:
                        job, _ = ct.reconcile(ctx, job)
                return job
            job = await asyncio.to_thread(snapshot)
            if time.monotonic() - last_reconcile >= 5:
                last_reconcile = time.monotonic()
            index, record = ct.current_round(job)
            if after_round > index:
                raise ct.CliError("bad_cursor", "cursor refers to a future round")
            try:
                monitor = ct.read_json(os.path.join(ct.round_dir(ctx.job_dir(job_id), index), "monitor.json"))
            except FileNotFoundError:
                monitor = {}
            events = monitor.get("events") or []
            seq = after_seq if after_round == index else 0
            event = None
            settled = job["phase"] not in ct.BUSY_PHASES
            if settled:
                event = {"kind": "settled"} if seq < len(events) + 1 else None
                seq = len(events) + 1
            elif len(events) > seq:
                event = events[-1]
                seq = event["seq"]
            expired = time.monotonic() >= deadline
            if settled or event or expired:
                result = self.compact(ctx, job)
                result.update(cursor="%d:%d" % (index, seq), event=event, wait_expired=expired and not settled and not event)
                return result
            await asyncio.sleep(0.4)
