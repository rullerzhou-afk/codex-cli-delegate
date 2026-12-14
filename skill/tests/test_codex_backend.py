import contextlib
import io
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import claude_task as ct
import codex_backend as cx
import delegate_transport
from delegate_service import DelegateService
from delegate_transport import CodexTransport
from review_evidence import EvidenceError, visible_responses

THREAD = "0a0a0a0a-bbbb-7ccc-8ddd-eeeeeeeeeeee"


class CodexBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        settle = patch.object(cx, "NATIVE_SETTLE_SECONDS", 0)
        settle.start()
        self.addCleanup(settle.stop)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / "codex-home"
        day = self.home / "sessions" / "2026" / "01" / "01"
        day.mkdir(parents=True)
        self.rollout = day / ("rollout-2026-01-01T00-00-00-" + THREAD + ".jsonl")
        self.cwd = self.root / "work"
        self.cwd.mkdir()
        self.round_dir = self.root / "r000"
        self.round_dir.mkdir()
        self.stdout = self.round_dir / "stdout.ndjson"
        self.job = dict(cwd=str(self.cwd), session_id=None, codex_home=str(self.home),
                        codex_bin="/bin/echo", codex_tools=["read"], codex_version="codex-cli 0.155.0",
                        codex_system_proxy=True, model=cx.MODEL, effort=cx.EFFORT)
        self.record = dict(run_token="round-zero", kind="initial", started_epoch=0,
                           prior_assistant_uuids=[], baseline_status="empty")
        self.native = [dict(timestamp="t0", type="session_meta", payload=dict(
            id=THREAD, session_id=THREAD, cwd=str(self.cwd), originator="codex_exec",
            cli_version="0.155.0", source="exec"))]
        self.native += self.native_turn("turn-0", "round-zero", "answer", context_message=True)
        self.stream = self.round_stream("answer")
        self.written = "answer"
        self.save()

    def native_turn(self, turn_id, token, answer, context_message=False, **context):
        settings = dict(turn_id=turn_id, cwd=str(self.cwd), model=cx.MODEL, effort=cx.EFFORT,
                        approval_policy="never", sandbox_policy=dict(type="read-only"))
        settings.update(context)
        rows = [dict(timestamp="t", type="event_msg", payload=dict(type="task_started", turn_id=turn_id))]
        if context_message:
            rows.append(self.message("user", "# AGENTS.md instructions"))
        rows += [
            dict(timestamp="t", type="turn_context", payload=settings),
            self.message("user", "[codex-delegate:" + token + "]\nscope"),
            self.message("assistant", answer),
            dict(timestamp="rate-at", type="event_msg", payload=dict(type="token_count", rate_limits=dict(
                limit_id="codex", plan_type="pro",
                primary=dict(used_percent=42.0, window_minutes=10080, resets_at=1767225600), secondary=None))),
            dict(timestamp="t", type="event_msg", payload=dict(
                type="task_complete", turn_id=turn_id, last_agent_message=answer)),
        ]
        return rows

    @staticmethod
    def message(role, text):
        kind = "output_text" if role == "assistant" else "input_text"
        return dict(timestamp="t", type="response_item",
                    payload=dict(type="message", role=role, content=[dict(type=kind, text=text)]))

    @staticmethod
    def round_stream(answer, *extra):
        return [dict(type="thread.started", thread_id=THREAD), dict(type="turn.started"), *extra,
                dict(type="item.completed", item=dict(id="item_0", type="agent_message", text=answer)),
                dict(type="turn.completed", usage=dict(input_tokens=10, cached_input_tokens=8,
                                                       output_tokens=2, reasoning_output_tokens=0))]

    def save(self):
        self.rollout.write_text("".join(json.dumps(row) + "\n" for row in self.native))
        self.stdout.write_text("".join(json.dumps(row) + "\n" for row in self.stream))
        last = self.round_dir / "codex-last-message.txt"
        if self.written is None:
            last.unlink(missing_ok=True)
        else:
            last.write_text(self.written)

    def verify(self, exit_code=0):
        return cx.verify(self.job, self.record, str(self.stdout), exit_code)

    def test_good_round_verifies_thread_model_effort_sandbox_and_report(self):
        result = self.verify()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["native_session_id"], THREAD)
        self.assertEqual(result["assistant_models"], [cx.MODEL])
        self.assertEqual(result["efforts"], [cx.EFFORT])
        self.assertEqual(result["report"], "answer")
        self.assertEqual(result["usage"], dict(input_tokens=10, cache_read_input_tokens=8,
                                               output_tokens=2, reasoning_output_tokens=0))
        limits = result["codex_rate_limits"]
        self.assertEqual(limits["max_used_percent"], 42.0)
        self.assertFalse(limits["at_or_above_90"])
        self.assertEqual(limits["observed_at"], "rate-at")
        native = json.loads((self.round_dir / "codex-native.json").read_text())
        self.assertEqual((native["turn_id"], native["sandbox"], native["approval"]),
                         ("turn-0", "read-only", "never"))

    def test_revision_resumes_same_thread_on_immutable_prefix(self):
        self.job["session_id"] = THREAD
        prior, status = cx.baseline(self.job)
        self.record = dict(run_token="round-one", kind="revision", started_epoch=0,
                           prior_assistant_uuids=prior, baseline_status=status)
        self.native += [dict(timestamp="t", type="event_msg",
                             payload=dict(type="thread_settings_applied", thread_id=THREAD))]
        self.native += self.native_turn("turn-1", "round-one", "revised")
        self.stream = self.round_stream("revised")
        self.written = "revised\n"
        self.save()
        result = self.verify()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["report"], "revised")
        self.rollout.write_text(self.rollout.read_text().replace("answer", "changed", 1))
        self.assertIn("native baseline changed", " ".join(self.verify()["reasons"]))

    def test_revision_rejects_old_marker_and_a_different_thread(self):
        self.job["session_id"] = THREAD
        prior, status = cx.baseline(self.job)
        self.record = dict(run_token="round-zero", kind="revision", started_epoch=0,
                           prior_assistant_uuids=prior, baseline_status=status)
        self.assertIn("marker missing or ambiguous", " ".join(self.verify()["reasons"]))
        self.job["session_id"] = "0a0a0a0a-0000-7000-8000-000000000000"
        self.assertIn("different thread", " ".join(self.verify()["reasons"]))

    def test_profile_sandbox_approval_cwd_and_report_fail_closed(self):
        cases = [
            (lambda: self.native[3]["payload"].update(model="gpt-5.6-sol"), "model_unverified"),
            (lambda: self.native[3]["payload"].update(effort="high"), "effort_unverified"),
            (lambda: self.native[3]["payload"].update(sandbox_policy=dict(type="workspace-write")),
             "sandbox_unverified"),
            (lambda: self.native[3]["payload"].update(approval_policy="on-request"), "approval_unverified"),
            (lambda: self.native[3]["payload"].update(cwd="/"), "native turn cwd mismatch"),
            (lambda: self.native[0]["payload"].update(cwd="/"), "native session cwd mismatch"),
            (lambda: self.native[0]["payload"].update(originator="codex_work_desktop"), "not created by codex exec"),
            (lambda: self.stream[2]["item"].update(text="invented"), "final_report_mismatch"),
            (lambda: setattr(self, "written", "other"), "final_report_mismatch"),
            (lambda: setattr(self, "written", None), "final_report_file_missing"),
            (lambda: self.native.pop(), "native_completion_missing"),
        ]
        for mutate, reason in cases:
            with self.subTest(reason=reason):
                self.setUp()
                mutate()
                self.save()
                result = self.verify()
                self.assertFalse(result["ok"])
                self.assertIn(reason, " ".join(result["reasons"]))

    def case_alias(self):
        alias = self.cwd.parent / self.cwd.name.upper()
        return alias if alias.exists() else None

    def test_cwd_case_only_difference_verifies_on_case_insensitive_volume(self):
        # Round 0 records the -C spelling; a resumed round records getcwd()'s stored case.
        alias = self.case_alias()
        if alias is None:
            self.skipTest("volume is case-sensitive")
        self.native[3]["payload"].update(cwd=str(alias))
        self.save()
        result = self.verify()
        self.assertTrue(result["ok"], result["reasons"])
        self.job["cwd"] = str(alias)
        self.assertTrue(self.verify()["ok"])

    def test_sibling_directory_cwd_still_fails(self):
        other = self.root / "work-other"
        other.mkdir()
        self.native[3]["payload"].update(cwd=str(other))
        self.save()
        self.assertIn("native turn cwd mismatch", " ".join(self.verify()["reasons"]))

    def test_validate_cwd_saves_the_stored_case(self):
        self.assertEqual(ct.validate_cwd(str(self.cwd)), str(self.cwd))
        alias = self.case_alias()
        if alias is None:
            self.skipTest("volume is case-sensitive")
        self.assertEqual(ct.validate_cwd(str(alias)), ct.validate_cwd(str(self.cwd)))
        self.assertEqual(ct.validate_cwd(str(alias)).rsplit(os.sep, 1)[1], "work")

    def test_failed_turn_and_broken_stream_fail(self):
        self.stream = [dict(type="thread.started", thread_id=THREAD), dict(type="turn.started"),
                       dict(type="error", message="boom"), dict(type="turn.failed", error=dict(message="boom"))]
        self.native.pop()
        self.written = None
        self.save()
        result = self.verify(exit_code=1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["needs_attention"])
        self.assertEqual(result["reasons"][0], "exit_nonzero")
        self.assertIn("turn_failed", result["reasons"])
        self.assertIn("session_error", result["reasons"])
        self.assertEqual(result["native_session_id"], THREAD)

        self.setUp()
        self.stream = self.stream[1:]
        self.save()
        result = self.verify()
        self.assertTrue(result["needs_attention"])
        self.assertIn("thread mismatch", " ".join(result["reasons"]))

    def test_foreign_later_turn_and_aborted_turn_fail(self):
        self.native += [dict(timestamp="t", type="event_msg", payload=dict(type="task_started", turn_id="later"))]
        self.save()
        self.assertIn("later foreign turn", " ".join(self.verify()["reasons"]))
        self.setUp()
        self.native.insert(-1, dict(timestamp="t", type="event_msg",
                                    payload=dict(type="turn_aborted", turn_id="turn-0")))
        self.save()
        self.assertIn("turn_aborted", self.verify()["reasons"])

    def test_read_only_file_change_is_a_profile_mismatch(self):
        change = dict(type="item.completed", item=dict(id="item_1", type="file_change", status="completed",
                                                      changes=[]))
        self.stream = self.round_stream("answer", change)
        self.save()
        result = self.verify()
        self.assertIn("tool_profile_mismatch", result["reasons"])
        self.assertEqual(result["observed_tools"], ["file_change"])
        self.job["codex_tools"] = ["read", "write"]
        self.native[3]["payload"]["sandbox_policy"] = dict(type="workspace-write", network_access=False)
        self.save()
        self.assertTrue(self.verify()["ok"])

    def test_network_requires_workspace_write_with_network_access(self):
        self.job["codex_tools"] = ["network", "read", "write"]
        self.native[3]["payload"]["sandbox_policy"] = dict(type="workspace-write", network_access=False)
        self.save()
        self.assertIn("sandbox_unverified", self.verify()["reasons"])
        self.native[3]["payload"]["sandbox_policy"]["network_access"] = True
        self.save()
        self.assertTrue(self.verify()["ok"])

    def test_setup_exec_and_resume_arguments(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        prepared = dict(codex_home=str(self.home), codex_version="codex-cli 0.155.1",
                        codex_compatibility={"cli_options": "checked"}, codex_system_proxy=True)
        env = dict(os.environ, CODEX_THREAD_ID="coordinator", CODEX_SQLITE_HOME="/elsewhere")
        with patch.object(cx, "prepare", return_value=prepared), patch.dict(os.environ, env, clear=True):
            argv, child_env, saved = cx.setup(self.job, self.record, False, str(prompt), self.round_dir)
        self.assertEqual(argv[1:3], ["exec", "--json"])
        self.assertEqual(argv[argv.index("-m") + 1], cx.MODEL)
        self.assertEqual(argv[argv.index("-C") + 1], str(self.cwd))
        self.assertEqual(argv[-1], "-")
        for flag in ("--ignore-user-config", "--ignore-rules", "--skip-git-repo-check"):
            self.assertIn(flag, argv)
        configs = [argv[i + 1] for i, value in enumerate(argv) if value == "-c"]
        self.assertIn('model_reasoning_effort="xhigh"', configs)
        self.assertIn('approval_policy="never"', configs)
        self.assertIn('sandbox_mode="read-only"', configs)
        self.assertNotIn("sandbox_workspace_write.network_access=true", configs)
        self.assertEqual(argv[argv.index("--enable") + 1], "respect_system_proxy")
        self.assertEqual(argv[argv.index("-o") + 1], str(self.round_dir / "codex-last-message.txt"))
        self.assertNotIn("scope", " ".join(argv))
        self.assertEqual(Path(saved).read_text(), "[codex-delegate:round-zero]\nscope")
        self.assertEqual(child_env["PWD"], str(self.cwd))
        self.assertNotIn("CODEX_THREAD_ID", child_env)
        self.assertNotIn("CODEX_SQLITE_HOME", child_env)
        self.assertEqual(self.job["codex_version"], "codex-cli 0.155.1")

        self.job.update(session_id=THREAD, codex_tools=["network", "read", "write"])
        prepared["codex_system_proxy"] = False
        with patch.object(cx, "prepare", return_value=prepared):
            resumed, _, _ = cx.setup(self.job, self.record, True, str(prompt), self.round_dir)
        self.assertEqual(resumed[1:4], ["exec", "resume", "--json"])
        self.assertEqual(resumed[-2:], [THREAD, "-"])
        self.assertNotIn("-C", resumed)
        self.assertNotIn("--enable", resumed)
        configs = [resumed[i + 1] for i, value in enumerate(resumed) if value == "-c"]
        self.assertIn('sandbox_mode="workspace-write"', configs)
        self.assertIn("sandbox_workspace_write.network_access=true", configs)

    def test_fast_argv_and_default_argv_exactly_match_previous_behavior(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        prepared = dict(codex_home=str(self.home), codex_version="codex-cli 0.156.0",
                        codex_compatibility={}, codex_system_proxy=False)
        output = str(self.round_dir / "codex-last-message.txt")
        base = ["/bin/echo", "exec", "--json", "--ignore-user-config", "--ignore-rules",
                "--skip-git-repo-check", "-m", "gpt-6.2-sol", "-c", 'model_reasoning_effort="xhigh"',
                "-c", 'approval_policy="never"', "-c", 'sandbox_mode="read-only"', "-o", output]
        with patch.object(cx, "prepare", return_value=prepared):
            for fast in (False, True):
                self.job["codex_fast"] = fast
                extra = ["-c", 'service_tier="priority"'] if fast else []
                initial, _, _ = cx.setup(self.job, self.record, False, str(prompt), self.round_dir)
                self.assertEqual(initial, base + extra + ["-C", str(self.cwd), "-"])
                self.job["session_id"] = THREAD
                resumed, _, _ = cx.setup(self.job, self.record, True, str(prompt), self.round_dir)
                self.assertEqual(resumed, base[:2] + ["resume"] + base[2:] + extra + [THREAD, "-"])

    def test_fast_verification_rejects_tier_omission_warning(self):
        self.job["codex_fast"] = True
        warning = dict(type="item.completed", item=dict(type="error", message=(
            "Configured service tier `priority` is not advertised as supported for model "
            "`gpt-6.2-sol` and will be omitted from requests.")))
        self.stream = self.round_stream("answer", warning)
        self.save()
        result = self.verify()
        self.assertFalse(result["ok"])
        self.assertTrue(result["needs_attention"])
        self.assertIn("service_tier_unverified", result["reasons"])
        self.assertIsNone(json.loads((self.round_dir / "codex-native.json").read_text())["service_tier"])
        self.job["codex_fast"] = False
        self.assertTrue(self.verify()["ok"])
        self.assertIsNone(json.loads((self.round_dir / "codex-native.json").read_text())["service_tier"])
        self.job["codex_fast"] = True
        self.stream = self.round_stream("answer")
        self.save()
        self.assertTrue(self.verify()["ok"])
        self.assertEqual(json.loads((self.round_dir / "codex-native.json").read_text())["service_tier"], "priority")

    def test_setup_refuses_changed_profile_or_codex_home(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        with patch.object(cx, "prepare", return_value=dict(codex_home="/other")):
            with self.assertRaises(ct.CliError) as got:
                cx.setup(self.job, self.record, False, str(prompt), self.round_dir)
        self.assertEqual(got.exception.code, "codex_home_changed")
        self.job["model"] = "gpt-5.6-sol"
        with self.assertRaises(ct.CliError) as got:
            cx.setup(self.job, self.record, False, str(prompt), self.round_dir)
        self.assertEqual(got.exception.code, "codex_profile")
        with self.assertRaises(ct.CliError) as got:
            CodexTransport().revision_config(None, self.job, [], [])
        self.assertEqual(got.exception.code, "codex_profile")

    def catalog(self, slug=cx.MODEL, efforts=("low", "xhigh"), tiers=()):
        levels = [dict(effort=effort, description="") for effort in efforts]
        return json.dumps(dict(models=[dict(slug=slug, supported_reasoning_levels=levels,
                                            service_tiers=[dict(id=tier) for tier in tiers])]))

    def test_fast_preflight_checks_same_catalog_before_job_creation(self):
        exec_help = "\n".join("--" + flag for flag in cx.EXEC_FLAGS)
        resume_help = "\n".join("--" + flag for flag in cx.RESUME_FLAGS)
        for tiers, expected in (((), "codex_fast_unavailable"), (("priority",), None)):
            with self.subTest(tiers=tiers), patch.object(cx.sys, "platform", "darwin"), \
                    patch.dict(os.environ, {"CODEX_HOME": str(self.home)}), \
                    patch.object(cx.subprocess, "check_output", side_effect=[
                        "codex-cli 0.156.0", exec_help, resume_help, self.catalog(tiers=tiers)]) as probe:
                if expected:
                    with self.assertRaises(ct.CliError) as got:
                        cx.prepare("/bin/echo", None, [], codex_fast=True)
                    self.assertEqual(got.exception.code, expected)
                else:
                    self.assertTrue(cx.prepare("/bin/echo", None, [], codex_fast=True)["codex_fast"])
                self.assertEqual(probe.call_count, 4)

    def test_preflight_checks_flags_and_exact_model_catalog(self):
        exec_help = "\n".join("--" + flag for flag in cx.EXEC_FLAGS)
        resume_help = "\n".join("--" + flag for flag in cx.RESUME_FLAGS)
        (self.home / "config.toml").write_text('model = "x"\n[features]\nrespect_system_proxy = true\n')
        with patch.object(cx.sys, "platform", "darwin"), patch.dict(os.environ, {"CODEX_HOME": str(self.home)}), \
                patch.object(cx.subprocess, "check_output",
                             side_effect=["codex-cli 0.155.0", exec_help, resume_help, self.catalog()]):
            result = cx.prepare("/bin/echo", None, [])
        self.assertEqual(result["codex_tools"], ["read"])
        self.assertEqual(result["codex_home"], str(self.home))
        self.assertTrue(result["codex_system_proxy"])
        self.assertEqual(result["codex_version"], "codex-cli 0.155.0")
        for catalog in (self.catalog(slug="gpt-5.6-sol"), self.catalog(efforts=("low", "high"))):
            with self.subTest(catalog=catalog), patch.object(cx.sys, "platform", "darwin"), patch.object(
                    cx.subprocess, "check_output",
                    side_effect=["codex-cli 0.154.0", exec_help, resume_help, catalog]):
                with self.assertRaises(ct.CliError) as got:
                    cx.prepare("/bin/echo", None, [])
                self.assertEqual(got.exception.code, "codex_model_missing")
        with patch.object(cx.sys, "platform", "darwin"), patch.object(
                cx.subprocess, "check_output", side_effect=["codex-cli 0.1.0", "--json", resume_help]):
            with self.assertRaises(ct.CliError) as got:
                cx.prepare("/bin/echo", None, [])
        self.assertEqual(got.exception.code, "codex_incompatible")

    def test_preflight_validates_tools_permissions_and_platform(self):
        for tools, code in ((["network"], "codex_tools"), (["bash"], "unsupported_tools"),
                            ("read", "bad_tools")):
            with self.subTest(tools=tools), patch.object(cx.sys, "platform", "darwin"):
                with self.assertRaises(ct.CliError) as got:
                    cx.prepare("/bin/echo", tools, [])
                self.assertEqual(got.exception.code, code)
        with patch.object(cx.sys, "platform", "darwin"):
            with self.assertRaises(ct.CliError) as got:
                cx.prepare("/bin/echo", None, ["Bash(ls)"])
        self.assertEqual(got.exception.code, "codex_permissions")
        with patch.object(cx.sys, "platform", "linux"):
            with self.assertRaises(ct.CliError) as got:
                cx.prepare("/bin/echo", None, [])
        self.assertEqual(got.exception.code, "codex_platform")

    def test_default_binary_prefers_the_app_runtime_then_path(self):
        new_app, old_app = cx.APP_BINARIES
        self.assertTrue(new_app.endswith("/codex-cli/CodexCLI.app/Contents/MacOS/codex"))
        self.assertTrue(old_app.endswith("/ChatGPT.app/Contents/Resources/codex"))
        for present, expected in (({new_app, old_app}, new_app), ({old_app}, old_app),
                                  (set(), "/opt/bin/codex")):
            with self.subTest(present=sorted(present)), \
                    patch.object(cx.os.path, "isfile", side_effect=lambda path: path in present), \
                    patch.object(cx.os, "access", side_effect=lambda path, mode: path in present), \
                    patch.object(cx.shutil, "which", return_value="/opt/bin/codex"):
                self.assertEqual(cx.default_binary(), expected)
        # The launcher script next to the runtime is never chosen: identity is
        # verified against the executable path of the running process.
        self.assertFalse(any(path.endswith("/codex-cli/bin/codex") for path in cx.APP_BINARIES))
        with patch.object(cx.os.path, "isfile", return_value=False), \
                patch.object(cx.shutil, "which", return_value=None), \
                patch.object(cx.sys, "platform", "darwin"):
            with self.assertRaises(ct.CliError) as got:
                cx.prepare(None, None, [])
        self.assertEqual(got.exception.code, "codex_missing")

    def test_preflight_rejects_a_catalog_with_only_the_previous_model(self):
        exec_help = "\n".join("--" + flag for flag in cx.EXEC_FLAGS)
        resume_help = "\n".join("--" + flag for flag in cx.RESUME_FLAGS)
        self.assertEqual((cx.MODEL, cx.EFFORT), ("gpt-6.2-sol", "xhigh"))
        for previous in ("gpt-6.1-sol", "gpt-6-sol"):
            with self.subTest(catalog=previous), patch.object(cx.sys, "platform", "darwin"), patch.object(
                    cx.subprocess, "check_output",
                    side_effect=["codex-cli 0.156.0", exec_help, resume_help, self.catalog(slug=previous)]):
                with self.assertRaises(ct.CliError) as got:
                    cx.prepare("/bin/echo", None, [])
            self.assertEqual(got.exception.code, "codex_model_missing")
        # A job saved on the previous default stays revisable; the one before it does not.
        self.job.update(model="gpt-6.1-sol", effort="xhigh")
        cx.require_profile(self.job)
        self.job["model"] = "gpt-6-sol"
        with self.assertRaises(ct.CliError) as got:
            cx.require_profile(self.job)
        self.assertEqual(got.exception.code, "codex_profile")

    def test_system_proxy_mirrors_only_the_features_flag(self):
        config = self.home / "config.toml"
        for text, expected in (('[features]\nrespect_system_proxy = true\n', True),
                               ('[features]\nrespect_system_proxy = false\n', False),
                               ('[other]\nrespect_system_proxy = true\n', False),
                               ('[features]\nhooks = true\n\n[x]\nrespect_system_proxy = true\n', False)):
            with self.subTest(text=text):
                config.write_text(text)
                self.assertEqual(cx.system_proxy(str(self.home)), expected)
        config.unlink()
        self.assertFalse(cx.system_proxy(str(self.home)))

    def test_monitor_tracks_thread_tools_and_failures(self):
        monitor = cx.CodexMonitor(self.round_dir, None, 0, ct.write_json, clock=lambda: 1.0)
        monitor.stream(dict(type="thread.started", thread_id=THREAD))
        monitor.stream(dict(type="item.started", item=dict(id="c1", type="command_execution")))
        self.assertEqual(monitor.tools, {"c1": "command_execution"})
        monitor.stream(dict(type="item.completed", item=dict(id="c1", type="command_execution", exit_code=2,
                                                              status="failed")))
        monitor.stream(dict(type="item.completed", item=dict(id="w", type="error", message="warning")))
        monitor.stream(dict(type="turn.completed", usage=dict(input_tokens=5, output_tokens=3)))
        snap = monitor.snapshot()
        self.assertEqual(snap["session_id"], THREAD)
        self.assertEqual((snap["input_tokens"], snap["output_tokens"]), (5, 3))
        self.assertEqual([event["error"]["source"] for event in monitor.events if event["kind"] == "error"],
                         ["tool_result"])
        monitor.stream(dict(type="turn.failed", error=dict(message="x")))
        self.assertTrue(monitor.events[-1]["error"]["fatal"])

    def test_export_includes_agent_messages_from_exactly_one_thread(self):
        data = "".join(json.dumps(row) + "\n" for row in self.stream).encode()
        self.assertEqual([item["text"] for item in visible_responses(data, "codex", THREAD)], ["answer"])
        with self.assertRaises(EvidenceError):
            visible_responses(data, "codex", "0a0a0a0a-0000-7000-8000-000000000000")
        doubled = "".join(json.dumps(row) + "\n" for row in [self.stream[0], *self.stream]).encode()
        with self.assertRaises(EvidenceError):
            visible_responses(doubled, "codex", THREAD)

    def test_codex_tools_only_enter_codex_request_digests(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        captured = []

        def collect(_owner, _request, _operation, spec, _callback):
            captured.append(spec)
            return spec
        with patch.object(service, "dispatch", side_effect=collect):
            service.start("owner", "old-shape", str(self.cwd), "scope", backend="kimi")
            service.start("owner", "codex-shape", str(self.cwd), "scope", backend="codex")
        self.assertNotIn("codex_tools", captured[0])
        self.assertEqual(captured[1]["codex_tools"], [])

    def test_codex_fast_only_enters_enabled_request_digest(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        captured = []

        def collect(_owner, _request, _operation, spec, _callback):
            captured.append(spec)
            return spec
        with patch.object(service, "dispatch", side_effect=collect):
            service.start("owner", "old", str(self.cwd), "scope", backend="codex")
            service.start("owner", "off", str(self.cwd), "scope", backend="codex", codex_fast=False)
            service.start("owner", "on", str(self.cwd), "scope", backend="codex", codex_fast=True)
        self.assertEqual(captured[0], captured[1])
        self.assertNotIn("codex_fast", captured[0])
        self.assertIs(captured[2]["codex_fast"], True)
        with self.assertRaises(ct.CliError) as got:
            service.start("owner", "wrong", str(self.cwd), "scope", backend="claude", codex_fast=True)
        self.assertEqual(got.exception.code, "codex_fast_backend")

    def test_fast_status_and_compact_receipt_show_saved_choice(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        job = dict(job_id="0a0a0a0a-bbbb-7ccc-8ddd-eeeeeeeeeeee", owner="owner", backend="codex", codex_fast=True,
                   phase="awaiting_review", current_round=0,
                   rounds=[dict(status="done", evidence=dict(stdout="rounds/r000/stdout.ndjson"))])
        self.assertTrue(ct.status_payload(ctx, job)["codex_fast"])
        self.assertTrue(service.compact(ctx, job)["codex_fast"])
        job.pop("codex_fast")
        self.assertFalse(ct.status_payload(ctx, job)["codex_fast"])
        self.assertFalse(service.compact(ctx, job)["codex_fast"])

    def test_fast_choice_is_saved_and_revision_keeps_it(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        args = ct.build_parser().parse_args(["start", "--cwd", str(self.cwd), "--prompt-file", str(prompt),
                                              "--backend", "codex", "--codex-fast"])
        fields = dict(codex_fast=True, codex_bin="/bin/echo", codex_home=str(self.home), codex_tools=["read"])
        with patch.object(cx, "prepare", return_value=fields), \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            started = ct.cmd_start(ctx, args)
        self.assertTrue(started["codex_fast"])
        job = ctx.load_owned(started["job_id"])
        self.assertTrue(job["codex_fast"])
        job["phase"] = ct.PHASE_AWAITING_REVIEW
        job["rounds"][0].update(status="done", finalized=True)
        ctx.save(job)
        prompt.write_text("correction")
        revision = ct.build_parser().parse_args(["revise", started["job_id"], "--prompt-file", str(prompt),
                                                  "--expected-round", "0"])
        with patch.object(cx, "baseline", return_value=([], "ok")), \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            revised = ct.cmd_revise(ctx, revision)
        self.assertTrue(revised["codex_fast"])
        self.assertTrue(ctx.load_owned(started["job_id"])["codex_fast"])

    def test_fast_cli_and_other_backend_rejection(self):
        parser = ct.build_parser()
        args = parser.parse_args(["start", "--cwd", str(self.cwd), "--prompt-file", "/tmp/task",
                                  "--backend", "codex", "--codex-fast"])
        self.assertTrue(args.codex_fast)
        for backend in ("claude", "kimi", "opencode", "pi"):
            args.backend = backend
            with self.subTest(backend=backend), self.assertRaises(ct.CliError) as got:
                delegate_transport.for_name(backend).start_config(None, args, "/tmp/task", [], [])
            self.assertEqual(got.exception.code, "codex_fast_backend")

    def test_other_backends_reject_codex_options(self):
        parser = ct.build_parser()
        for backend in ("claude", "kimi", "opencode", "pi"):
            args = parser.parse_args(["start", "--cwd", "/tmp", "--prompt-file", "/tmp/task",
                                      "--backend", backend, "--codex-tool", "write"])
            with self.subTest(backend=backend), self.assertRaises(ct.CliError) as got:
                delegate_transport.for_name(backend).start_config(None, args, "/tmp/task", [], [])
            self.assertEqual(got.exception.code, "wrong_backend")
        args = parser.parse_args(["start", "--cwd", "/tmp", "--prompt-file", "/tmp/task",
                                  "--backend", "codex", "--pi-tool", "read"])
        with self.assertRaises(ct.CliError) as got:
            CodexTransport().start_config(None, args, "/tmp/task", [], [])
        self.assertEqual(got.exception.code, "wrong_backend")

    # --- Claude-only input fields (read_dirs / required_files) ---

    def test_non_claude_backends_reject_claude_only_inputs_before_any_job(self):
        refs = self.root / "references"
        refs.mkdir()
        (self.cwd / "input.txt").write_text("input")
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        for backend in ("codex", "kimi", "opencode", "pi", "qoder"):
            for field, value in (("read_dirs", [str(refs)]),
                                 ("required_files", [str(self.cwd / "input.txt")])):
                with self.subTest(backend=backend, field=field), self.assertRaises(ct.CliError) as got:
                    service.start("owner", backend + "-" + field, str(self.cwd), "scope",
                                  backend=backend, **{field: value})
                self.assertEqual(got.exception.code, "wrong_backend")
                self.assertEqual(got.exception.message, delegate_transport.CLAUDE_ONLY_INPUTS_MESSAGE)
                self.assertNotIn("request_id", got.exception.message)
                self.assertNotIn("hint", got.exception.extra)
        self.assertEqual(service.list("owner"), [])

    def test_codex_revise_rejects_claude_only_inputs_without_a_new_round(self):
        refs = self.root / "references"
        refs.mkdir()
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        started, _ = self.start_codex(ctx)
        job = ctx.load_owned(started["job_id"])
        job["phase"] = ct.PHASE_AWAITING_REVIEW
        job["rounds"][0].update(status="done", finalized=True)
        ctx.save(job)
        with self.assertRaises(ct.CliError) as got:
            service.revise("owner", "rev-inputs", started["job_id"], 0, "correction", read_dirs=[str(refs)])
        self.assertEqual(got.exception.code, "wrong_backend")
        self.assertEqual(got.exception.message, delegate_transport.CLAUDE_ONLY_INPUTS_MESSAGE)
        saved = ctx.load_owned(started["job_id"])
        self.assertEqual((saved["current_round"], len(saved["rounds"])), (0, 1))

    def test_empty_and_cwd_only_inputs_do_not_trigger_the_rejection(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        other = self.root / "other-work"
        other.mkdir()
        fields = dict(codex_bin="/bin/echo", codex_home=str(self.home), codex_tools=["read"])
        for request, cwd, extra in (("empty", self.cwd, {"read_dirs": [], "required_files": []}),
                                    ("cwd-only", other, {"read_dirs": [str(other)], "required_files": []})):
            with self.subTest(request=request), \
                    patch.object(cx, "prepare", return_value=dict(fields)), \
                    patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
                started = service.start("owner", request, str(cwd), "scope", backend="codex", **extra)
            job = service.context("owner").load_owned(started["job_id"])
            self.assertEqual((job["backend"], job["read_dirs"], job["required_files"]), ("codex", [], []))

    def test_rejected_inputs_request_receipt_conflicts_and_new_request_dispatches(self):
        refs = self.root / "references"
        refs.mkdir()
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        with self.assertRaises(ct.CliError) as got:
            service.start("owner", "inputs", str(self.cwd), "scope", backend="codex", read_dirs=[str(refs)])
        self.assertEqual(got.exception.code, "wrong_backend")
        # The refused request was registered: changed inputs on the same request_id conflict.
        with self.assertRaises(ct.CliError) as got:
            service.start("owner", "inputs", str(self.cwd), "scope", backend="codex")
        self.assertEqual(got.exception.code, "request_conflict")
        # Identical inputs on the same request_id replay the same refusal.
        with self.assertRaises(ct.CliError) as got:
            service.start("owner", "inputs", str(self.cwd), "scope", backend="codex", read_dirs=[str(refs)])
        self.assertEqual(got.exception.code, "wrong_backend")
        self.assertEqual(got.exception.message, delegate_transport.CLAUDE_ONLY_INPUTS_MESSAGE)
        self.assertEqual(service.list("owner"), [])
        # A new request_id without the fields dispatches normally.
        fields = dict(codex_bin="/bin/echo", codex_home=str(self.home), codex_tools=["read"])
        with patch.object(cx, "prepare", return_value=dict(fields)), \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            started = service.start("owner", "inputs-fixed", str(self.cwd), "read " + str(refs), backend="codex")
        self.assertEqual([job["job_id"] for job in service.list("owner")], [started["job_id"]])

    def test_cli_rejection_keeps_the_shared_text_without_request_id_hint(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = ct.main(["--state-dir", str(self.root / "cli-state"), "--owner", "owner", "start",
                            "--cwd", str(self.cwd), "--prompt-file", str(prompt), "--backend", "codex",
                            "--read-dir", str(self.root)])
        self.assertEqual(code, 1)
        body = json.loads(output.getvalue())
        self.assertEqual(body, {"ok": False, "error": "wrong_backend",
                                "message": delegate_transport.CLAUDE_ONLY_INPUTS_MESSAGE})
        self.assertNotIn("request_id", output.getvalue())


    # --- Optional model profile (codex_model) ---

    def start_codex(self, ctx, *extra):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        args = ct.build_parser().parse_args(["start", "--cwd", str(self.cwd), "--prompt-file", str(prompt),
                                              "--backend", "codex", *extra])
        fields = dict(codex_bin="/bin/echo", codex_home=str(self.home), codex_tools=["read"])
        with patch.object(cx, "prepare", return_value=fields) as prepare, \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            started = ct.cmd_start(ctx, args)
        return started, prepare

    def test_profile_table_and_default_stay_sol_xhigh(self):
        self.assertEqual(cx.PROFILES, {"gpt-6.2-sol": "xhigh", "gpt-6.3-astra": "xhigh", "gpt-6.1-sol": "xhigh",
                                       "gpt-5.6-luna": "max", "gpt-6-luna": "max"})
        self.assertEqual(cx.resolve_profile(), ("gpt-6.2-sol", "xhigh"))
        self.assertEqual(cx.resolve_profile(None), (cx.MODEL, cx.EFFORT))
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_codex(ctx)
        self.assertEqual(prepare.call_args.kwargs["model"], "gpt-6.2-sol")
        self.assertEqual((started["codex_model"], started["codex_effort"]), ("gpt-6.2-sol", "xhigh"))
        job = ctx.load_owned(started["job_id"])
        self.assertEqual((job["model"], job["effort"]), ("gpt-6.2-sol", "xhigh"))
        self.assertIsNone(ct.build_parser().parse_args(
            ["start", "--cwd", "/tmp", "--prompt-file", "/tmp/task", "--backend", "codex"]).codex_model)

    def test_previous_sol_stays_selectable_at_xhigh(self):
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_codex(ctx, "--codex-model", "gpt-6.1-sol")
        self.assertEqual(prepare.call_args.kwargs["model"], "gpt-6.1-sol")
        self.assertEqual((started["codex_model"], started["codex_effort"]), ("gpt-6.1-sol", "xhigh"))
        job = ctx.load_owned(started["job_id"])
        self.assertEqual((job["model"], job["effort"]), ("gpt-6.1-sol", "xhigh"))

    def test_astra_is_saved_with_xhigh_and_reaches_the_command_line(self):
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_codex(ctx, "--codex-model", "gpt-6.3-astra")
        self.assertEqual(prepare.call_args.kwargs["model"], "gpt-6.3-astra")
        self.assertEqual((started["codex_model"], started["codex_effort"]), ("gpt-6.3-astra", "xhigh"))
        job = ctx.load_owned(started["job_id"])
        self.assertEqual((job["model"], job["effort"]), ("gpt-6.3-astra", "xhigh"))

        prompt = self.root / "task.md"
        prepared = dict(codex_home=str(self.home), codex_version="codex-cli 0.177.4",
                        codex_compatibility={}, codex_system_proxy=False)
        self.job.update(model=job["model"], effort=job["effort"])
        output = str(self.round_dir / "codex-last-message.txt")
        base = ["/bin/echo", "exec", "--json", "--ignore-user-config", "--ignore-rules",
                "--skip-git-repo-check", "-m", "gpt-6.3-astra", "-c", 'model_reasoning_effort="xhigh"',
                "-c", 'approval_policy="never"', "-c", 'sandbox_mode="read-only"', "-o", output]
        with patch.object(cx, "prepare", return_value=prepared) as probe:
            initial, _, _ = cx.setup(self.job, self.record, False, str(prompt), self.round_dir)
            self.assertEqual(probe.call_args.kwargs["model"], "gpt-6.3-astra")
            self.assertEqual(initial, base + ["-C", str(self.cwd), "-"])
            self.job["session_id"] = THREAD
            resumed, _, _ = cx.setup(self.job, self.record, True, str(prompt), self.round_dir)
            self.assertEqual(resumed, base[:2] + ["resume"] + base[2:] + [THREAD, "-"])
        # Only xhigh is a verified astra profile; the catalog's ultra and
        # persistent levels (and max) are refused on a saved record.
        for effort in ("persistent", "ultra", "max"):
            with self.subTest(effort=effort), self.assertRaises(ct.CliError) as got:
                CodexTransport().revision_config(None, dict(self.job, effort=effort), [], [])
            self.assertEqual(got.exception.code, "codex_profile")

    def test_astra_preflight_checks_its_own_catalog_entry(self):
        exec_help = "\n".join("--" + flag for flag in cx.EXEC_FLAGS)
        resume_help = "\n".join("--" + flag for flag in cx.RESUME_FLAGS)
        levels = ("low", "medium", "high", "xhigh", "max", "ultra", "persistent")
        for catalog, expected in (
                (self.catalog(slug="gpt-6.3-astra", efforts=levels), None),
                (self.catalog(slug="gpt-6.3-astra", efforts=("max", "ultra", "persistent")), "codex_model_missing"),
                (self.catalog(slug="gpt-6.2-astra", efforts=levels), "codex_model_missing")):
            with self.subTest(catalog=catalog), patch.object(cx.sys, "platform", "darwin"), \
                    patch.dict(os.environ, {"CODEX_HOME": str(self.home)}), \
                    patch.object(cx.subprocess, "check_output",
                                 side_effect=["codex-cli 0.177.4", exec_help, resume_help, catalog]):
                if expected:
                    with self.assertRaises(ct.CliError) as got:
                        cx.prepare("/bin/echo", None, [], model="gpt-6.3-astra")
                    self.assertEqual(got.exception.code, expected)
                    self.assertIn("gpt-6.3-astra at xhigh", got.exception.message)
                else:
                    self.assertEqual(cx.prepare("/bin/echo", None, [], model="gpt-6.3-astra")["codex_tools"], ["read"])

    def test_luna_is_saved_with_max_and_reaches_the_command_line(self):
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_codex(ctx, "--codex-model", "gpt-5.6-luna")
        self.assertEqual(prepare.call_args.kwargs["model"], "gpt-5.6-luna")
        self.assertEqual((started["codex_model"], started["codex_effort"]), ("gpt-5.6-luna", "max"))
        job = ctx.load_owned(started["job_id"])
        self.assertEqual((job["model"], job["effort"]), ("gpt-5.6-luna", "max"))

        prompt = self.root / "task.md"
        prepared = dict(codex_home=str(self.home), codex_version="codex-cli 0.156.0",
                        codex_compatibility={}, codex_system_proxy=False)
        self.job.update(model=job["model"], effort=job["effort"])
        output = str(self.round_dir / "codex-last-message.txt")
        base = ["/bin/echo", "exec", "--json", "--ignore-user-config", "--ignore-rules",
                "--skip-git-repo-check", "-m", "gpt-5.6-luna", "-c", 'model_reasoning_effort="max"',
                "-c", 'approval_policy="never"', "-c", 'sandbox_mode="read-only"', "-o", output]
        with patch.object(cx, "prepare", return_value=prepared) as probe:
            initial, _, _ = cx.setup(self.job, self.record, False, str(prompt), self.round_dir)
            self.assertEqual(probe.call_args.kwargs["model"], "gpt-5.6-luna")
            self.assertEqual(initial, base + ["-C", str(self.cwd), "-"])
            self.job["session_id"] = THREAD
            resumed, _, _ = cx.setup(self.job, self.record, True, str(prompt), self.round_dir)
            self.assertEqual(resumed, base[:2] + ["resume"] + base[2:] + [THREAD, "-"])

    def test_unknown_model_is_refused_before_any_probe_request_or_job(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        for model in ("gpt-5.6-sol", "gpt-6-sol", "GPT-5.6-LUNA", "gpt-6.2-astra", "GPT-6.3-Astra", ""):
            with self.subTest(model=model):
                with patch.object(cx.subprocess, "check_output") as probe:
                    with self.assertRaises(ct.CliError) as got:
                        self.start_codex(ctx, "--codex-model", model)
                    self.assertEqual(got.exception.code, "codex_model_unknown")
                    with self.assertRaises(ct.CliError) as got:
                        cx.prepare("/bin/echo", None, [], model=model)
                    self.assertEqual(got.exception.code, "codex_model_unknown")
                    probe.assert_not_called()
                with patch.object(service, "dispatch") as dispatch:
                    with self.assertRaises(ct.CliError) as got:
                        service.start("owner", "unknown", str(self.cwd), "scope", backend="codex",
                                      codex_model=model)
                    self.assertEqual(got.exception.code, "codex_model_unknown")
                    dispatch.assert_not_called()
        self.assertFalse(os.path.isdir(ctx.jobs_dir) and os.listdir(ctx.jobs_dir))

    def test_codex_model_only_enters_explicit_request_digest_and_codex_backend(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        captured = []

        def collect(_owner, _request, _operation, spec, _callback):
            captured.append(spec)
            return spec
        with patch.object(service, "dispatch", side_effect=collect):
            service.start("owner", "old", str(self.cwd), "scope", backend="codex")
            service.start("owner", "none", str(self.cwd), "scope", backend="codex", codex_model=None)
            service.start("owner", "luna", str(self.cwd), "scope", backend="codex", codex_model="gpt-5.6-luna")
        self.assertEqual(captured[0], captured[1])
        self.assertNotIn("codex_model", captured[0])
        self.assertEqual(captured[2]["codex_model"], "gpt-5.6-luna")
        for backend in ("claude", "kimi", "opencode", "pi"):
            with self.subTest(backend=backend), self.assertRaises(ct.CliError) as got:
                service.start("owner", "wrong", str(self.cwd), "scope", backend=backend,
                              codex_model="gpt-5.6-luna")
            self.assertEqual(got.exception.code, "codex_model_backend")
            args = ct.build_parser().parse_args(["start", "--cwd", str(self.cwd), "--prompt-file", "/tmp/task",
                                                 "--backend", backend, "--codex-model", "gpt-5.6-luna"])
            with self.subTest(cli=backend), self.assertRaises(ct.CliError) as got:
                delegate_transport.for_name(backend).start_config(None, args, "/tmp/task", [], [])
            self.assertEqual(got.exception.code, "codex_model_backend")

    def test_revision_keeps_the_first_round_model_and_effort(self):
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, _ = self.start_codex(ctx, "--codex-model", "gpt-5.6-luna")
        job = ctx.load_owned(started["job_id"])
        job["phase"] = ct.PHASE_AWAITING_REVIEW
        job["rounds"][0].update(status="done", finalized=True)
        ctx.save(job)
        prompt = self.root / "task.md"
        prompt.write_text("correction")
        revision = ct.build_parser().parse_args(["revise", started["job_id"], "--prompt-file", str(prompt),
                                                  "--expected-round", "0"])
        with patch.object(cx, "baseline", return_value=([], "ok")), \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            revised = ct.cmd_revise(ctx, revision)
        self.assertEqual((revised["codex_model"], revised["codex_effort"]), ("gpt-5.6-luna", "max"))
        saved = ctx.load_owned(started["job_id"])
        self.assertEqual((saved["model"], saved["effort"]), ("gpt-5.6-luna", "max"))
        # The resumed round is launched with the saved profile, not the module default.
        prepared = dict(codex_home=str(self.home), codex_version="codex-cli 0.156.0",
                        codex_compatibility={}, codex_system_proxy=False)
        saved.update(session_id=THREAD, codex_bin="/bin/echo", codex_tools=["read"], cwd=str(self.cwd))
        with patch.object(cx, "prepare", return_value=prepared) as probe:
            argv, _, _ = cx.setup(saved, self.record, True, str(prompt), self.round_dir)
        self.assertEqual(probe.call_args.kwargs["model"], "gpt-5.6-luna")
        self.assertEqual(argv[argv.index("-m") + 1], "gpt-5.6-luna")
        self.assertIn('model_reasoning_effort="max"', argv)
        # A saved record whose effort does not match its model's profile is refused.
        for model, effort in (("gpt-5.6-luna", "xhigh"), ("gpt-6.2-sol", "max"), ("gpt-6.1-sol", "max"),
                              (["gpt-6-luna"], "max")):
            with self.subTest(model=model, effort=effort), self.assertRaises(ct.CliError) as got:
                CodexTransport().revision_config(None, dict(saved, model=model, effort=effort), [], [])
            self.assertEqual(got.exception.code, "codex_profile")

    def test_native_verification_accepts_a_saved_astra_profile(self):
        self.job.update(model="gpt-6.3-astra", effort="xhigh")
        self.native[3]["payload"].update(model="gpt-6.3-astra", effort="xhigh")
        self.save()
        result = self.verify()
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual((result["assistant_models"], result["efforts"]), (["gpt-6.3-astra"], ["xhigh"]))

    def test_native_verification_uses_the_saved_profile(self):
        self.job.update(model="gpt-5.6-luna", effort="max")
        self.native[3]["payload"].update(model="gpt-5.6-luna", effort="max")
        self.save()
        result = self.verify()
        self.assertTrue(result["ok"], result["reasons"])
        self.assertTrue(result["model_verified"] and result["effort_verified"])
        self.assertEqual((result["assistant_models"], result["efforts"]), (["gpt-5.6-luna"], ["max"]))
        native = json.loads((self.round_dir / "codex-native.json").read_text())
        self.assertEqual((native["model"], native["effort"]), ("gpt-5.6-luna", "max"))
        cases = (
            # (saved model, saved effort, native model, native effort, expected reasons)
            ("gpt-5.6-luna", "max", cx.MODEL, cx.EFFORT, {"model_unverified", "effort_unverified"}),
            ("gpt-5.6-luna", "max", "gpt-6-luna", "max", {"model_unverified"}),
            (cx.MODEL, cx.EFFORT, "gpt-5.6-luna", "max", {"model_unverified", "effort_unverified"}),
            ("gpt-5.6-luna", "xhigh", "gpt-5.6-luna", "xhigh", {"model_unverified", "effort_unverified"}),
            ("gpt-6.3-astra", "xhigh", "gpt-6.3-astra", "persistent", {"effort_unverified"}),
            ("gpt-6.3-astra", "xhigh", "gpt-6.2-astra", "xhigh", {"model_unverified"}),
            (None, None, None, None, {"model_unverified", "effort_unverified"}),
        )
        for saved_model, saved_effort, native_model, native_effort, expected in cases:
            with self.subTest(saved=(saved_model, saved_effort), native=(native_model, native_effort)):
                self.job.update(model=saved_model, effort=saved_effort)
                self.native[3]["payload"].update(model=native_model, effort=native_effort)
                self.save()
                result = self.verify()
                self.assertFalse(result["ok"])
                self.assertTrue(expected <= set(result["reasons"]), result["reasons"])
                self.assertEqual(result["model_verified"], "model_unverified" not in expected)
                self.assertEqual(result["effort_verified"], "effort_unverified" not in expected)

    def test_luna_preflight_checks_its_own_catalog_entry(self):
        exec_help = "\n".join("--" + flag for flag in cx.EXEC_FLAGS)
        resume_help = "\n".join("--" + flag for flag in cx.RESUME_FLAGS)
        luna = self.catalog(slug="gpt-5.6-luna", efforts=("low", "xhigh", "max"))
        for model, catalog, expected in (
                ("gpt-5.6-luna", luna, None),
                ("gpt-5.6-luna", self.catalog(slug="gpt-5.6-luna", efforts=("low", "xhigh")), "codex_model_missing"),
                ("gpt-5.6-luna", self.catalog(slug="gpt-6-luna", efforts=("max",)), "codex_model_missing"),
                ("gpt-6-luna", self.catalog(slug="gpt-6-luna", efforts=("max",)), None),
                (None, luna, "codex_model_missing")):
            with self.subTest(model=model, catalog=catalog), patch.object(cx.sys, "platform", "darwin"), \
                    patch.dict(os.environ, {"CODEX_HOME": str(self.home)}), \
                    patch.object(cx.subprocess, "check_output",
                                 side_effect=["codex-cli 0.156.0", exec_help, resume_help, catalog]):
                if expected:
                    with self.assertRaises(ct.CliError) as got:
                        cx.prepare("/bin/echo", None, [], model=model)
                    self.assertEqual(got.exception.code, expected)
                    self.assertIn(cx.PROFILES[model or cx.MODEL], got.exception.message)
                else:
                    self.assertEqual(cx.prepare("/bin/echo", None, [], model=model)["codex_tools"], ["read"])

    def test_status_and_compact_receipt_show_the_saved_model_and_effort(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        job = dict(job_id="0a0a0a0a-bbbb-7ccc-8ddd-eeeeeeeeeeee", owner="owner", backend="codex",
                   model="gpt-5.6-luna", effort="max", phase="awaiting_review", current_round=0,
                   rounds=[dict(status="done", evidence=dict(stdout="rounds/r000/stdout.ndjson"))])
        status = ct.status_payload(ctx, job)
        self.assertEqual((status["codex_model"], status["codex_effort"]), ("gpt-5.6-luna", "max"))
        self.assertEqual(status["requested"], {"model": "gpt-5.6-luna", "effort": "max"})
        compact = service.compact(ctx, job)
        self.assertEqual((compact["codex_model"], compact["codex_effort"]), ("gpt-5.6-luna", "max"))
        job.update(backend="kimi", model="kimi-code/k3-256k")
        status = ct.status_payload(ctx, job)
        self.assertIsNone(status["codex_model"])
        self.assertIsNone(status["codex_effort"])
        self.assertNotIn("codex_model", service.compact(ctx, job))

if __name__ == "__main__":
    unittest.main()
