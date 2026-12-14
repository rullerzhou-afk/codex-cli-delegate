import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import claude_task as ct
import codex_backend as cx
import delegate_transport
from delegate_service import DelegateService

# CI marker: SDK rounds launch detached processes whose identity is observed
# locally, so this module runs in the macOS process-identity CI job.
PROCESS_IDENTITY = True


class SDKLifecycle(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.cwd = self.root / "checkout"
        self.cwd.mkdir()
        fake = self.root / "fake-claude"
        shutil.copyfile(Path(__file__).with_name("fake_sdk_cli.py"), fake)
        fake.chmod(0o700)
        self.home = self.root / "account"
        self.env = patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(self.home)})
        self.env.start()
        self.service = DelegateService(str(self.root / "state"), str(fake))
        self.owner = "sdk-fixture-owner"

    def tearDown(self):
        for job in self.service.list(self.owner):
            self.service.stop(self.owner, job["job_id"])
        self.env.stop()
        self.tmp.cleanup()

    def start(self, request="initial", **task):
        return self.service.start(self.owner, request, str(self.cwd), json.dumps(task), timeout=20)

    def settle(self, job):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            status = self.service.read(self.owner, job)
            if status["phase"] not in ct.BUSY_PHASES:
                if status["phase"] != "awaiting_review":
                    for name in ("sdk-errors.ndjson", "sdk-stderr.ndjson"):
                        errors = self.root / "state" / "jobs" / job / name
                        if errors.exists():
                            status[name] = errors.read_text()
                return status
            time.sleep(0.1)
        self.fail("worker did not settle: " + json.dumps(status))

    def test_same_process_rounds_hooks_and_accept(self):
        first = self.start(tag="first")
        job = first["job_id"]
        settled = self.settle(job)
        self.assertEqual(settled["phase"], "awaiting_review", settled)
        self.service.revise(self.owner, "fix", job, 0, json.dumps({"tag": "second"}))
        second = self.settle(job)
        self.assertEqual(second["phase"], "awaiting_review", second)
        calls = [json.loads(s) for s in (self.home / "calls.ndjson").read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[0]["pid"], calls[1]["pid"])
        self.assertEqual(calls[0]["session"], calls[1]["session"])
        for index in (0, 1):
            hook = self.root / "state" / "jobs" / job / "rounds" / ("r%03d" % index) / "hooks.ndjson"
            self.assertEqual(json.loads(hook.read_text())["hook"], "Stop")
        import review_evidence
        ctx = self.service.context(self.owner)
        evidence = review_evidence.export(ctx, ctx.load_owned(job), 1, str(self.root / "export"),
                                         "Fixture native SDK round 1", ct.iso())
        provenance = json.loads(Path(evidence["provenance"]).read_text())
        self.assertIsNone(provenance["exit_code"])
        self.assertEqual(provenance["completion_basis"], "sdk_result")
        result = self.service.accept(self.owner, job, 1, "Independently checked the two fixture rounds.",
                                     evidence_dir=evidence["directory"])
        self.assertEqual(result["phase"], "accepted")

    def test_add_permissions_and_references_then_reopen_accepted_session(self):
        job = self.start(tag="before")["job_id"]
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        refs = self.root / "reference, files"
        refs.mkdir()
        reference = refs / "input.txt"
        reference.write_text("new authorized reference")
        rule = "Bash(python3 /" + "long-directory/" * 20 + "script,one.py*)"
        revised = self.service.revise(self.owner, "add-access", job, 0, json.dumps({"tag": "after"}),
            allow_tools=[rule], read_dirs=[str(refs)], required_files=[str(reference)])
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        replay = self.service.revise(self.owner, "add-access", job, 0, json.dumps({"tag": "after"}),
            allow_tools=[rule], read_dirs=[str(refs)], required_files=[str(reference)])
        self.assertTrue(replay["replayed"])
        with self.assertRaises(ct.CliError):
            self.service.revise(self.owner, "add-access", job, 0, json.dumps({"tag": "after"}), allow_tools=["Bash(npm test*)"])
        calls = [json.loads(s) for s in (self.home / "calls.ndjson").read_text().splitlines()]
        self.assertEqual(len(calls), 2)
        self.assertNotEqual(calls[0]["pid"], calls[1]["pid"])
        self.assertEqual(calls[0]["session"], calls[1]["session"])
        self.assertIn(rule, calls[1]["settings"]["permissions"]["allow"])
        self.assertIn(str(reference), calls[1]["prompt"])
        self.assertIn(rule, calls[1]["prompt"])
        self.service.accept(self.owner, job, 1, "Verified fixture permission and input handoff.")
        self.service.revise(self.owner, "post-accept", job, 1, json.dumps({"tag": "one-more-change"}))
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        saved = self.service.context(self.owner).load_owned(job)
        self.assertEqual(saved["acceptance_history"][0]["round"], 1)
        self.assertNotIn("accepted", saved)
        self.assertEqual(saved["session_id"], revised["session_id"])
        self.assertEqual(saved["rounds"][0]["access"]["allow_tools"], [])
        self.assertEqual(saved["rounds"][1]["access"]["allow_tools"], [rule])
        self.service.accept(self.owner, job, 2, "Verified continued native fixture session.")

    def test_revision_moves_an_old_profile_job_to_the_current_model_and_cli(self):
        job = self.start(tag="before")["job_id"]
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        ctx = self.service.context(self.owner)
        current = ctx.load_owned(job)["claude_bin"]
        old_cli = self.root / "old-claude"
        shutil.copyfile(Path(__file__).with_name("fake_sdk_cli.py"), old_cli)
        old_cli.chmod(0o700)
        with ct.StateLock(ctx.state_dir):
            saved = ctx.load_owned(job)
            # Saved before the fixed profile moved on, pinned to an older CLI.
            saved.update(model="claude-opus-5", claude_bin=str(old_cli))
            ctx.save(saved)
        self.service.revise(self.owner, "new-profile", job, 0, json.dumps({"tag": "after"}))
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        calls = [json.loads(s) for s in (self.home / "calls.ndjson").read_text().splitlines()]
        self.assertNotEqual(calls[0]["pid"], calls[1]["pid"])
        self.assertEqual(calls[0]["session"], calls[1]["session"])
        self.assertEqual((calls[1]["model"], calls[1]["exe"]), (ct.MODEL, current))
        revised = ctx.load_owned(job)
        self.assertEqual((revised["model"], revised["claude_bin"]), (ct.MODEL, current))
        # A same-profile revision keeps the job's pinned CLI.
        self.service.revise(self.owner, "same-profile", job, 1, json.dumps({"tag": "again"}))
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        self.assertEqual(ctx.load_owned(job)["claude_bin"], current)

    def test_invalid_additions_leave_idle_session_untouched(self):
        job = self.start(tag="before")["job_id"]
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        before = self.service.context(self.owner).load_owned(job)
        for params in ({"allow_tools": ["Bash(*)"]}, {"required_files": [str(self.cwd / "missing")]},
                       {"allow_tools": ["Bash(npm test*)"], "expected_round": 9}):
            options = dict(expected_round=0, task=json.dumps({"tag": "no"}))
            options.update(params)
            with self.assertRaises(ct.CliError):
                self.service.revise(self.owner, "invalid-" + str(len(str(params))), job, **options)
        after = self.service.context(self.owner).load_owned(job)
        self.assertEqual(after["current_round"], 0)
        self.assertEqual(after["sdk_worker"], before["sdk_worker"])
        self.assertFalse(after.get("sdk_closing"))
        self.assertEqual(ct.identity_state(after["sdk_worker"]), "alive")

    def test_reopen_checks_checkout_occupancy_and_round(self):
        job = self.start(tag="complete")["job_id"]
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        self.service.accept(self.owner, job, 0, "Checked fixture completion.")
        other = self.start(request="occupy-checkout", tag="other")["job_id"]
        self.assertEqual(self.settle(other)["phase"], "awaiting_review")
        with self.assertRaises(ct.CliError) as error:
            self.service.revise(self.owner, "cannot-overlap", job, 0, json.dumps({"tag": "later"}))
        self.assertEqual(error.exception.code, "checkout_conflict")
        self.assertEqual(self.service.read(self.owner, job)["phase"], "accepted")
        self.service.accept(self.owner, other, 0, "Checked second fixture completion.")
        with self.assertRaises(ct.CliError) as error:
            self.service.revise(self.owner, "stale", job, 9, json.dumps({"tag": "later"}))
        self.assertEqual(error.exception.code, "stale_round")
        self.service.revise(self.owner, "now-continue", job, 0, json.dumps({"tag": "later"}))
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")

    def test_replay_survives_service_restart_and_collisions_fail(self):
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda _: self.start(tag="once"), range(2)))
        self.assertEqual(replies[0]["job_id"], replies[1]["job_id"])
        job = replies[0]["job_id"]
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        restarted = DelegateService(self.service.state_dir, self.service.claude_bin)
        # A controller can die after committing the job but before replying.
        for receipt in (Path(self.service.state_dir) / "requests").glob("*.json"):
            receipt.unlink()
        replay = restarted.start(self.owner, "initial", str(self.cwd), json.dumps({"tag": "once"}), timeout=20)
        self.assertTrue(replay["replayed"])
        with self.assertRaisesRegex(ct.CliError, "different inputs"):
            self.start(tag="different")
        with self.assertRaises(ct.CliError):
            self.service.read("another-owner", job)
        self.assertEqual(len((self.home / "calls.ndjson").read_text().splitlines()), 1)

    def test_stop_and_recover_original_session(self):
        first = self.start(tag="before")
        job = first["job_id"]
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        self.assertTrue(self.service.stop(self.owner, job)["stopped"])
        self.service.revise(self.owner, "recover", job, 0, json.dumps({"tag": "after"}), recover=True)
        result = self.settle(job)
        self.assertEqual(result["phase"], "awaiting_review", result)
        self.assertEqual(result["session_id"], first["session_id"])
        calls = [json.loads(s) for s in (self.home / "calls.ndjson").read_text().splitlines()]
        self.assertNotEqual(calls[0]["pid"], calls[1]["pid"])
        self.assertEqual(calls[1]["resume"], first["session_id"])

    def test_default_has_no_deadline_and_old_round_limit_can_be_removed(self):
        first = self.service.start(self.owner, "unlimited", str(self.cwd), json.dumps({"tag": "default"}))
        self.assertIsNone(first["timeout"])
        job = first["job_id"]
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        pid = self.service.context(self.owner).load_owned(job)["sdk_worker"]["pid"]
        self.service.revise(self.owner, "limited", job, 0, json.dumps({"tag": "limited"}), timeout=1)
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        self.service.revise(self.owner, "remove-limit", job, 1, json.dumps({"tag": "longer", "delay": 2}), timeout=None)
        self.assertEqual(self.settle(job)["phase"], "awaiting_review")
        saved = self.service.context(self.owner).load_owned(job)
        self.assertEqual(saved["sdk_worker"]["pid"], pid)
        self.assertEqual([r["timeout"] for r in saved["rounds"]], [None, 1, None])
        replay = self.service.revise(self.owner, "remove-limit", job, 1,
                                     json.dumps({"tag": "longer", "delay": 2}), timeout=None)
        self.assertTrue(replay["replayed"])

    def test_recover_timed_out_job_without_its_old_limit(self):
        first = self.service.start(self.owner, "short", str(self.cwd), json.dumps({"delay": 5}), timeout=1)
        job = first["job_id"]
        self.assertEqual(self.settle(job)["phase"], "needs_attention")
        self.service.stop(self.owner, job)
        self.service.revise(self.owner, "recover-unlimited", job, 0,
                            json.dumps({"tag": "recovered", "delay": 2}), recover=True, timeout=None)
        result = self.settle(job)
        self.assertEqual(result["phase"], "awaiting_review", result)
        self.assertEqual(result["session_id"], first["session_id"])
        self.assertIsNone(result["timeout"])

    def test_round_timeout_keeps_evidence_and_stops_child(self):
        first = self.service.start(self.owner, "timeout", str(self.cwd), json.dumps({"delay": 10}), timeout=1)
        result = self.settle(first["job_id"])
        self.assertEqual(result["phase"], "needs_attention")
        self.assertIn("timeout", result["verified"]["reasons"])
        stopped = self.service.stop(self.owner, first["job_id"])
        self.assertTrue(stopped["stopped"], stopped)
        self.assertTrue(Path(result["evidence"]["stream"]).exists())

    def test_spawn_failure_is_saved_and_retry_does_not_redispatch(self):
        with patch.object(ct.subprocess, "Popen", side_effect=OSError(11, "fixture spawn failure")):
            with self.assertRaises(ct.CliError) as error:
                self.start(tag="spawn")
        self.assertEqual(error.exception.code, "worker_spawn_failed")
        replay = self.start(tag="spawn")
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["phase"], "failed")
        self.assertFalse((self.home / "calls.ndjson").exists())

    def test_quota_finishes_current_and_blocks_revision(self):
        first = self.start(tag="quota", quota=0.91)
        result = self.settle(first["job_id"])
        self.assertEqual(result["phase"], "awaiting_review", result)
        with self.assertRaises(ct.CliError) as error:
            self.service.revise(self.owner, "next", first["job_id"], 0, "{}")
        self.assertEqual(error.exception.code, "quota_paused")
        self.assertEqual(len((self.home / "calls.ndjson").read_text().splitlines()), 1)

    def test_wrong_model_never_passes_and_wait_is_read_only(self):
        first = self.start(tag="wrong", model="wrong-model")
        result = self.settle(first["job_id"])
        self.assertEqual(result["phase"], "needs_attention", result)
        waited = asyncio.run(self.service.wait(self.owner, first["job_id"], timeout=0))
        self.assertEqual(waited["event"]["kind"], "settled")
        again = asyncio.run(self.service.wait(self.owner, first["job_id"], waited["cursor"], timeout=0))
        self.assertIsNone(again["event"])
        self.assertEqual(len((self.home / "calls.ndjson").read_text().splitlines()), 1)

    def test_stale_review_and_revision_cannot_affect_new_round(self):
        first = self.start(tag="first")
        job = first["job_id"]
        self.settle(job)
        self.service.revise(self.owner, "r1", job, 0, json.dumps({"tag": "second"}))
        self.settle(job)
        for fn in (lambda: self.service.accept(self.owner, job, 0, "old review"),
                   lambda: self.service.revise(self.owner, "stale", job, 0, "{}")):
            with self.assertRaises(ct.CliError) as error:
                fn()
            self.assertEqual(error.exception.code, "stale_round")


class MCPProtocol(unittest.IsolatedAsyncioTestCase):
    async def test_server_disconnect_and_reconnect_preserve_running_job(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cwd = root / "checkout"
            cwd.mkdir()
            fake = root / "fake-claude"
            shutil.copyfile(Path(__file__).with_name("fake_sdk_cli.py"), fake)
            fake.chmod(0o700)
            account = root / "account"
            params = StdioServerParameters(command=sys.executable, args=[
                str(Path(__file__).resolve().parents[1] / "scripts" / "delegate_mcp.py"),
                "--state-dir", str(root / "state"), "--claude-bin", str(fake)],
                env={**os.environ, "CLAUDE_CONFIG_DIR": str(account)})
            spec = dict(owner="wire-owner", request_id="wire-request", cwd=str(cwd),
                        task=json.dumps({"tag": "wire", "delay": 1}), timeout=20)
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    started = await client.call_tool("delegate_start", spec)
                    self.assertFalse(started.is_error, started)
                    job = started.structured_content["job_id"]
            try:
                async with stdio_client(params) as (read, write):
                    async with ClientSession(read, write) as client:
                        await client.initialize()
                        replay = await client.call_tool("delegate_start", spec)
                        self.assertEqual(replay.structured_content["job_id"], job)
                        self.assertTrue(replay.structured_content["replayed"])
                        cursor = "-1:0"
                        for _ in range(12):
                            result = await client.call_tool("delegate_wait", dict(owner="wire-owner", job_id=job,
                                                                                cursor=cursor, timeout=5))
                            self.assertFalse(result.is_error, result)
                            data = result.structured_content
                            cursor = data["cursor"]
                            if data["phase"] not in ct.BUSY_PHASES:
                                break
                        self.assertEqual(data["phase"], "awaiting_review", data)
                        revised = await client.call_tool("delegate_revise", dict(owner="wire-owner", request_id="wire-revise",
                            job_id=job, expected_round=0, task=json.dumps({"tag": "wire-addition"}),
                            allow_tools=["Bash(python3 /tmp/fixture,only.py)"], read_dirs=[str(root)], required_files=[]))
                        self.assertFalse(revised.is_error, revised)
                        for _ in range(12):
                            result = await client.call_tool("delegate_wait", dict(owner="wire-owner", job_id=job,
                                                                                cursor=cursor, timeout=5))
                            self.assertFalse(result.is_error, result)
                            data = result.structured_content
                            cursor = data["cursor"]
                            if data["phase"] not in ct.BUSY_PHASES:
                                break
                        self.assertEqual(data["phase"], "awaiting_review", data)
                        accepted = await client.call_tool("delegate_accept", dict(owner="wire-owner", job_id=job,
                            expected_round=1, notes="Checked the original job, one native invocation, and successful SDK verification."))
                        self.assertFalse(accepted.is_error, accepted)
                        self.assertEqual(accepted.structured_content["phase"], "accepted")
                self.assertEqual(len((account / "calls.ndjson").read_text().splitlines()), 2)
            finally:
                DelegateService(str(root / "state"), str(fake)).stop("wire-owner", job)

    async def test_stdio_initialize_tools_and_validation(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as directory:
            params = StdioServerParameters(command=sys.executable, args=[
                str(Path(__file__).resolve().parents[1] / "scripts" / "delegate_mcp.py"), "--state-dir", directory])
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    tools = await client.list_tools()
                    self.assertEqual(len(tools.tools), 8)
                    notify_tool = next(t for t in tools.tools if t.name == "delegate_notify")
                    self.assertIn("wake_codex", notify_tool.input_schema["properties"])
                    start_tool = next(t for t in tools.tools if t.name == "delegate_start")
                    self.assertIsNone(start_tool.input_schema["properties"]["timeout"].get("default"))
                    self.assertIn("pi_tools", start_tool.input_schema["properties"])
                    self.assertIn("codex_fast", start_tool.input_schema["properties"])
                    self.assertIn("codex_model", start_tool.input_schema["properties"])
                    self.assertIn("pi_model", start_tool.input_schema["properties"])
                    self.assertIn("qoder_tools", start_tool.input_schema["properties"])
                    self.assertIn("qoder_model", start_tool.input_schema["properties"])
                    notification = await client.call_tool("delegate_notify", {
                        "owner": "protocol-fixture", "job_id": "not-a-job", "expected_round": 0})
                    self.assertTrue(notification.is_error)
                    result = await client.call_tool("delegate_list", {"owner": "protocol-fixture"})
                    self.assertFalse(result.is_error)
                    bad = await client.call_tool("delegate_start", {"owner": "protocol-fixture", "request_id": "bad",
                        "cwd": directory, "task": "test", "backend": "unsupported"})
                    self.assertTrue(bad.is_error)
                    self.assertIn("unsupported_backend", str(bad))
                    wrong_fast = await client.call_tool("delegate_start", {
                        "owner": "protocol-fixture", "request_id": "wrong-fast", "cwd": directory,
                        "task": "test", "backend": "claude", "codex_fast": True})
                    self.assertTrue(wrong_fast.is_error)
                    self.assertEqual(wrong_fast.structured_content["error"], "codex_fast_backend")
                    wrong_model = await client.call_tool("delegate_start", {
                        "owner": "protocol-fixture", "request_id": "wrong-model", "cwd": directory,
                        "task": "test", "backend": "kimi", "codex_model": "gpt-5.6-luna"})
                    self.assertTrue(wrong_model.is_error)
                    self.assertEqual(wrong_model.structured_content["error"], "codex_model_backend")
                    unknown_model = await client.call_tool("delegate_start", {
                        "owner": "protocol-fixture", "request_id": "unknown-model", "cwd": directory,
                        "task": "test", "backend": "codex", "codex_model": "gpt-5.6-sol"})
                    self.assertTrue(unknown_model.is_error)
                    self.assertEqual(unknown_model.structured_content["error"], "codex_model_unknown")
                    wrong_pi_model = await client.call_tool("delegate_start", {
                        "owner": "protocol-fixture", "request_id": "wrong-pi-model", "cwd": directory,
                        "task": "test", "backend": "codex", "pi_model": "xai/grok-4.7"})
                    self.assertTrue(wrong_pi_model.is_error)
                    self.assertEqual(wrong_pi_model.structured_content["error"], "pi_model_backend")
                    unknown_pi_model = await client.call_tool("delegate_start", {
                        "owner": "protocol-fixture", "request_id": "unknown-pi-model", "cwd": directory,
                        "task": "test", "backend": "pi", "pi_model": "xai/grok-4.6"})
                    self.assertTrue(unknown_pi_model.is_error)
                    self.assertEqual(unknown_pi_model.structured_content["error"], "pi_model_unknown")
                    wrong_qoder_model = await client.call_tool("delegate_start", {
                        "owner": "protocol-fixture", "request_id": "wrong-qoder-model", "cwd": directory,
                        "task": "test", "backend": "pi", "qoder_model": "GLM-5.4"})
                    self.assertTrue(wrong_qoder_model.is_error)
                    self.assertEqual(wrong_qoder_model.structured_content["error"], "qoder_model_backend")
                    unknown_qoder_model = await client.call_tool("delegate_start", {
                        "owner": "protocol-fixture", "request_id": "unknown-qoder-model", "cwd": directory,
                        "task": "test", "backend": "qoder", "qoder_model": "Sonus"})
                    self.assertTrue(unknown_qoder_model.is_error)
                    self.assertEqual(unknown_qoder_model.structured_content["error"], "qoder_model_unknown")

    async def test_claude_only_inputs_are_documented_and_mcp_rejection_carries_retry_hint(self):
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            cwd = root / "checkout"
            cwd.mkdir()
            refs = root / "references"
            refs.mkdir()
            (cwd / "input.txt").write_text("input")
            # A finished codex job lets delegate_revise reach its input check.
            owner = "inputs-owner"
            ctx = DelegateService(directory).context(owner)
            prompt = root / "task.md"
            prompt.write_text("scope")
            args = ct.build_parser().parse_args(["start", "--cwd", str(cwd), "--prompt-file", str(prompt),
                                                 "--backend", "codex"])
            with patch.object(cx, "prepare", return_value=dict(codex_bin="/bin/echo", codex_tools=["read"])), \
                    patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
                job = ct.cmd_start(ctx, args)["job_id"]
            saved = ctx.load_owned(job)
            saved["phase"] = ct.PHASE_AWAITING_REVIEW
            saved["rounds"][0].update(status="done", finalized=True)
            ctx.save(saved)
            params = StdioServerParameters(command=sys.executable, args=[
                str(Path(__file__).resolve().parents[1] / "scripts" / "delegate_mcp.py"), "--state-dir", directory])
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as client:
                    await client.initialize()
                    tools = await client.list_tools()
                    for name in ("delegate_start", "delegate_revise"):
                        description = next(t for t in tools.tools if t.name == name).description
                        self.assertIn("read_dirs and required_files apply only to the Claude backend", description)
                    start_call = dict(owner=owner, request_id="start-inputs", cwd=str(cwd), task="test",
                                      backend="codex", read_dirs=[str(refs)])
                    revise_call = dict(owner=owner, request_id="revise-inputs", job_id=job, expected_round=0,
                                       task="test", required_files=[str(cwd / "input.txt")])
                    for name, spec in (("delegate_start", start_call), ("delegate_revise", revise_call)):
                        result = await client.call_tool(name, spec)
                        self.assertTrue(result.is_error, result)
                        data = result.structured_content
                        self.assertEqual(data["error"], "wrong_backend")
                        self.assertEqual(data["message"], delegate_transport.CLAUDE_ONLY_INPUTS_MESSAGE)
                        self.assertIn("new request_id", data["hint"])
                        self.assertIn("original request_id", data["hint"])
                        self.assertEqual(json.loads(result.content[0].text)["hint"], data["hint"])
                    # The same request_id with identical inputs replays the same refusal.
                    replay = await client.call_tool("delegate_start", start_call)
                    self.assertTrue(replay.is_error, replay)
                    self.assertEqual(replay.structured_content["error"], "wrong_backend")
                    # Other rejections keep their shape and carry no hint.
                    other = await client.call_tool("delegate_start", dict(
                        owner=owner, request_id="other", cwd=str(cwd), task="test", backend="claude", codex_fast=True))
                    self.assertEqual(other.structured_content["error"], "codex_fast_backend")
                    self.assertNotIn("hint", other.structured_content)
            self.assertEqual([item["job_id"] for item in DelegateService(directory).list(owner)], [job])


if __name__ == "__main__":
    unittest.main()
