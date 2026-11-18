import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import claude_task as ct
import delegate_transport
import pi_backend as pi
from delegate_service import DelegateService
from delegate_transport import PiTransport
from review_evidence import EvidenceError, visible_responses

GROK = "xai/grok-4.7"


class PiBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.sessions = self.root / "sessions"
        self.sessions.mkdir()
        self.sid = "0a0a0a0a-bbbb-4ccc-8ddd-eeeeeeeeeeee"
        self.session = self.sessions / ("2026-01-01T00-00-00-000Z_" + self.sid + ".jsonl")
        self.stdout = self.root / "stdout.ndjson"
        self.job = dict(cwd=str(self.root), session_id=self.sid,
                        pi_session_dir=str(self.sessions), pi_version="0.85.1",
                        pi_bin="/bin/echo", pi_tools=["read"],
                        model=pi.MODEL, effort=pi.EFFORT)
        self.record = dict(run_token="round-zero", kind="initial", started_epoch=0,
                           prior_assistant_uuids=[], baseline_status="empty")
        self.native = [
            dict(type="session", version=3, id=self.sid, cwd=str(self.root)),
            dict(type="session_info", id="marker-0", parentId=None,
                 name="codex-delegate:round-zero"),
            dict(type="model_change", id="model-0", parentId="marker-0",
                 provider=pi.PROVIDER, modelId=pi.RAW_MODEL),
            dict(type="thinking_level_change", id="thinking-0", parentId="model-0",
                 thinkingLevel=pi.EFFORT),
            self.message("user-0", "thinking-0", "user", "[codex-delegate:round-zero]\nscope"),
            self.message("assistant-0", "user-0", "assistant", "answer"),
        ]
        self.stream = self.round_stream("round-zero", "answer")
        self.save()

    @staticmethod
    def message(ident, parent, role, text):
        message = dict(role=role, content=[dict(type="text", text=text)], timestamp=1)
        if role == "assistant":
            message.update(provider=pi.PROVIDER, model=pi.RAW_MODEL,
                           stopReason="stop", responseId=ident,
                           usage=dict(input=1, output=1, reasoning=0))
        return dict(type="message", id=ident, parentId=parent, message=message)

    def round_stream(self, token, answer):
        user = dict(role="user", content=[dict(type="text", text="[codex-delegate:" + token + "]\nscope")])
        assistant = dict(role="assistant", content=[dict(type="text", text=answer)],
                         provider=pi.PROVIDER, model=pi.RAW_MODEL, stopReason="stop",
                         responseId="response-" + token, usage=dict(input=1, output=1, reasoning=0))
        return [dict(type="session", version=3, id=self.sid, cwd=str(self.root)),
                dict(type="message_end", message=user),
                dict(type="message_end", message=assistant),
                dict(type="agent_end", messages=[user, assistant], willRetry=False),
                dict(type="agent_settled")]

    def save(self):
        self.session.write_text("".join(json.dumps(row) + "\n" for row in self.native))
        self.stdout.write_text("".join(json.dumps(row) + "\n" for row in self.stream))

    def verify(self):
        return pi.verify(self.job, self.record, str(self.stdout), 0)

    def test_good_round_verifies_exact_session_model_effort_and_report(self):
        result = self.verify()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["assistant_models"], [pi.MODEL])
        self.assertEqual(result["efforts"], ["off"])
        self.assertEqual(result["report"], "answer")

    def test_revision_uses_immutable_prefix_and_same_native_session(self):
        prior, status = pi.baseline(self.job)
        self.record = dict(run_token="round-one", kind="revision", started_epoch=0,
                           prior_assistant_uuids=prior, baseline_status=status)
        self.native += [
            dict(type="session_info", id="marker-1", parentId="assistant-0",
                 name="codex-delegate:round-one"),
            self.message("user-1", "marker-1", "user", "[codex-delegate:round-one]\nscope"),
            self.message("assistant-1", "user-1", "assistant", "revised"),
        ]
        self.stream = self.round_stream("round-one", "revised")
        self.save()
        result = self.verify()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["new_assistant_entries"], 1)
        self.session.write_text(self.session.read_text().replace("answer", "changed", 1))
        self.assertIn("native baseline changed", " ".join(self.verify()["reasons"]))

    def test_wrong_model_effort_cwd_report_and_incomplete_session_fail_closed(self):
        mutations = [
            lambda: self.native[-1]["message"].update(model="fallback"),
            lambda: self.native[3].update(thinkingLevel="high"),
            lambda: self.native[0].update(cwd="/"),
            lambda: self.stream[2]["message"]["content"][0].update(text="invented"),
        ]
        for mutate in mutations:
            with self.subTest(mutation=mutate):
                self.setUp()
                mutate()
                self.save()
                self.assertFalse(self.verify()["ok"])
        self.setUp()
        self.session.write_text(self.session.read_text().rstrip("\n"))
        self.assertFalse(self.verify()["ok"])

    def test_setup_isolated_session_stdin_prompt_and_no_extensions(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        with patch.object(pi, "prepare", return_value=dict(
                pi_runtime="/bin/echo", pi_version="0.86.0",
                pi_compatibility={"cli_options": "checked"})):
            argv, env, saved = pi.setup(self.job, self.record, False, str(prompt), self.root)
        self.assertEqual(argv[argv.index("--provider") + 1], pi.PROVIDER)
        self.assertEqual(argv[argv.index("--model") + 1], pi.RAW_MODEL)
        self.assertEqual(argv[argv.index("--thinking") + 1], "off")
        self.assertEqual(argv[argv.index("--session-id") + 1], self.sid)
        self.assertIn("--no-extensions", argv)
        self.assertIn("--no-skills", argv)
        self.assertIn("--no-prompt-templates", argv)
        self.assertIn("--no-themes", argv)
        self.assertIn("--no-context-files", argv)
        self.assertIn("--no-approve", argv)
        self.assertEqual(argv[argv.index("--tools") + 1], "read")
        self.assertNotIn("scope", " ".join(argv))
        self.assertIn("[codex-delegate:round-zero]", Path(saved).read_text())
        self.assertEqual(env["PWD"], str(self.root))
        with patch.object(pi, "prepare", return_value=dict(
                pi_runtime="/bin/echo", pi_version="0.86.0",
                pi_compatibility={"cli_options": "checked"})):
            resumed, _, _ = pi.setup(self.job, self.record, True, str(prompt), self.root)
        self.assertEqual(resumed[resumed.index("--session") + 1], self.sid)
        self.assertNotIn("--session-id", resumed)

    def test_setup_refuses_changed_saved_profile(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        self.job["model"] = "openrouter/another-model"
        with self.assertRaises(ct.CliError) as got:
            pi.setup(self.job, self.record, False, str(prompt), self.root)
        self.assertEqual(got.exception.code, "pi_profile")
        with self.assertRaises(ct.CliError) as got:
            PiTransport().revision_config(None, self.job, [], [])
        self.assertEqual(got.exception.code, "pi_profile")

    def test_preflight_checks_auth_exact_model_and_required_flags(self):
        help_text = "\n".join("--" + flag for flag in pi.REQUIRED_FLAGS)
        ready = json.dumps(dict(status="ready", provider="openrouter", authType="api_key"))
        model = "provider model context\nopenrouter stealth/union-alpha 262.1K"
        with patch.object(pi.sys, "platform", "darwin"), patch.object(
                pi.subprocess, "check_output", side_effect=["0.86.0", help_text, ready, model]):
            result = pi.prepare("/bin/echo", ["read"], [])
        self.assertEqual(result["pi_version"], "0.86.0")
        self.assertEqual(result["pi_tools"], ["read"])
        with patch.object(pi.sys, "platform", "darwin"), patch.object(
                pi.subprocess, "check_output",
                side_effect=["0.86.0", help_text, ready, "provider model"]):
            with self.assertRaises(ct.CliError) as got:
                pi.prepare("/bin/echo", ["read"], [])
        self.assertEqual(got.exception.code, "pi_model_missing")

    def test_preflight_normalizes_bad_auth_and_refuses_other_platforms(self):
        help_text = "\n".join("--" + flag for flag in pi.REQUIRED_FLAGS)
        for auth in ("", "null", "[]"):
            with self.subTest(auth=auth), patch.object(pi.sys, "platform", "darwin"), patch.object(
                    pi.subprocess, "check_output", side_effect=["0.86.0", help_text, auth]):
                with self.assertRaises(ct.CliError) as got:
                    pi.prepare("/bin/echo", ["read"], [])
                self.assertEqual(got.exception.code, "pi_auth")
        with patch.object(pi.sys, "platform", "linux"):
            with self.assertRaises(ct.CliError) as got:
                pi.prepare("/bin/echo", ["read"], [])
        self.assertEqual(got.exception.code, "pi_platform")

    def test_launcher_runtime_uses_shebang_interpreter(self):
        absolute = self.root / "absolute-runtime"
        absolute.write_text("runtime")
        absolute.chmod(0o755)
        launcher = self.root / "pi-absolute"
        launcher.write_text("#!" + str(absolute) + "\n")
        launcher.chmod(0o755)
        self.assertEqual(pi.launcher_runtime(str(launcher)), str(absolute))

        named = self.root / "nodejs"
        named.write_text("runtime")
        named.chmod(0o755)
        launcher.write_text("#!/usr/bin/env -S nodejs --flag\n")
        with patch.object(pi.shutil, "which", return_value=str(named)) as which:
            self.assertEqual(pi.launcher_runtime(str(launcher)), str(named))
        which.assert_called_once_with("nodejs")

        launcher.write_text("#!/usr/bin/env -i node\n")
        with self.assertRaises(ct.CliError) as got:
            pi.launcher_runtime(str(launcher))
        self.assertEqual(got.exception.code, "pi_incompatible")

    def test_marker_id_tool_profile_effort_and_retry_fail_closed(self):
        self.native[1].pop("id")
        self.save()
        result = self.verify()
        self.assertFalse(result["ok"])
        self.assertIn("round marker id", " ".join(result["reasons"]))

        self.setUp()
        self.stream.insert(2, dict(type="tool_execution_start", toolCallId="call-1", toolName="bash"))
        self.stream.insert(3, dict(type="tool_execution_end", toolCallId="call-1", toolName="bash", isError=False))
        self.save()
        result = self.verify()
        self.assertIn("tool_profile_mismatch", result["reasons"])
        self.assertEqual(result["observed_tools"], ["bash"])

        self.setUp()
        self.native.insert(-1, dict(type="thinking_level_change", id="late-thinking",
                                    parentId="user-0", thinkingLevel="high"))
        self.save()
        self.assertIn("effort_unverified", self.verify()["reasons"])

        self.setUp()
        self.stream.insert(-1, dict(type="agent_end", messages=[], willRetry=True))
        self.save()
        self.assertIn("native_retry_seen", self.verify()["reasons"])

    def test_completion_requires_settled_after_final_end(self):
        settled = self.stream.pop()
        self.stream.insert(-1, settled)
        self.save()
        self.assertIn("native_completion_missing", self.verify()["reasons"])

    def test_export_requires_exactly_one_pi_session_header(self):
        payload = [row for row in self.stream if row.get("type") != "session"]
        with self.assertRaises(EvidenceError):
            visible_responses(("".join(json.dumps(row) + "\n" for row in payload)).encode(), "pi", self.sid)
        payload = [self.stream[0], self.stream[0], *self.stream[1:]]
        with self.assertRaises(EvidenceError):
            visible_responses(("".join(json.dumps(row) + "\n" for row in payload)).encode(), "pi", self.sid)

    def test_export_includes_visible_text_only(self):
        private = dict(type="message_update", assistantMessageEvent=dict(
            type="thinking_delta", delta="private"))
        data = ("".join(json.dumps(row) + "\n" for row in self.stream + [private])).encode()
        self.assertEqual([item["text"] for item in visible_responses(data, "pi", self.sid)], ["answer"])
        wrong = list(self.stream)
        wrong[0] = dict(wrong[0], id="different")
        with self.assertRaises(EvidenceError):
            visible_responses(("".join(json.dumps(row) + "\n" for row in wrong)).encode(), "pi", self.sid)

    # --- Optional model profile (pi_model) ---

    def use_grok(self, thinking=""):
        """Turn the fixture into a grok-4.7 / xhigh round shaped like Pi 1.3.0 records it:
        a system message before the user turn and a signed thinking part before the text."""
        self.job.update(model=GROK, effort="xhigh")
        self.native[2].update(provider="xai", modelId="grok-4.7")
        self.native[3].update(thinkingLevel="xhigh")
        system = dict(role="system", content="")
        self.native.insert(4, dict(type="message", id="system-0", parentId="thinking-0", message=system))
        self.stream.insert(1, dict(type="message_end", message=system))
        for message in (self.native[-1]["message"], self.stream[3]["message"]):
            message.update(provider="xai", model="grok-4.7")
            message["content"].insert(0, dict(type="thinking", thinking=thinking, thinkingSignature="signed"))
        self.save()

    def start_pi(self, ctx, *extra):
        work = self.root / "work"
        work.mkdir(exist_ok=True)
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        args = ct.build_parser().parse_args(["start", "--cwd", str(work), "--prompt-file", str(prompt),
                                              "--backend", "pi", *extra])
        fields = dict(pi_bin="/bin/echo", pi_runtime="/bin/echo", pi_tools=["read"], pi_version="1.3.0",
                      pi_compatibility={"cli_options": "checked"})
        with patch.object(pi, "prepare", return_value=fields) as prepare, \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            started = ct.cmd_start(ctx, args)
        return started, prepare

    def test_profile_table_and_default_stay_union_alpha_off(self):
        self.assertEqual(pi.PROFILES, {
            "openrouter/stealth/union-alpha": ("openrouter", "stealth/union-alpha", "off"),
            "xai/grok-4.7": ("xai", "grok-4.7", "xhigh"),
        })
        self.assertEqual(pi.PROFILES[pi.MODEL], (pi.PROVIDER, pi.RAW_MODEL, pi.EFFORT))
        self.assertEqual(pi.resolve_profile(), (pi.MODEL, pi.PROVIDER, pi.RAW_MODEL, pi.EFFORT))
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_pi(ctx)
        self.assertEqual(prepare.call_args.kwargs["model"], pi.MODEL)
        self.assertEqual((started["pi_model"], started["pi_effort"]), (pi.MODEL, "off"))
        job = ctx.load_owned(started["job_id"])
        self.assertEqual((job["model"], job["effort"]), (pi.MODEL, "off"))
        self.assertIsNone(ct.build_parser().parse_args(
            ["start", "--cwd", "/tmp", "--prompt-file", "/tmp/task", "--backend", "pi"]).pi_model)

    def test_grok_is_saved_with_xhigh_and_reaches_the_command_line(self):
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_pi(ctx, "--pi-model", GROK)
        self.assertEqual(prepare.call_args.kwargs["model"], GROK)
        self.assertEqual((started["pi_model"], started["pi_effort"]), (GROK, "xhigh"))
        job = ctx.load_owned(started["job_id"])
        self.assertEqual((job["model"], job["effort"]), (GROK, "xhigh"))

        self.job.update(model=GROK, effort="xhigh")
        prompt = self.root / "task.md"
        with patch.object(pi, "prepare", return_value=dict(
                pi_runtime="/bin/echo", pi_version="1.3.0",
                pi_compatibility={"cli_options": "checked"})) as probe:
            argv, _, _ = pi.setup(self.job, self.record, False, str(prompt), self.root)
        self.assertEqual(probe.call_args.kwargs["model"], GROK)
        self.assertEqual(argv[argv.index("--provider") + 1], "xai")
        self.assertEqual(argv[argv.index("--model") + 1], "grok-4.7")
        self.assertEqual(argv[argv.index("--thinking") + 1], "xhigh")

    def test_unknown_pi_model_is_refused_before_any_probe_request_or_job(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        for model in ("grok-4.7", "xai/grok-4.6", "XAI/GROK-4.7", "openrouter/x-ai/grok-4.7", ""):
            with self.subTest(model=model):
                with patch.object(pi.subprocess, "check_output") as probe:
                    with self.assertRaises(ct.CliError) as got:
                        self.start_pi(ctx, "--pi-model", model)
                    self.assertEqual(got.exception.code, "pi_model_unknown")
                    with self.assertRaises(ct.CliError) as got:
                        pi.prepare("/bin/echo", ["read"], [], model=model)
                    self.assertEqual(got.exception.code, "pi_model_unknown")
                    probe.assert_not_called()
                with patch.object(service, "dispatch") as dispatch:
                    with self.assertRaises(ct.CliError) as got:
                        service.start("owner", "unknown", str(self.root), "scope", backend="pi",
                                      pi_model=model)
                    self.assertEqual(got.exception.code, "pi_model_unknown")
                    dispatch.assert_not_called()
        self.assertFalse(Path(ctx.jobs_dir).is_dir() and list(Path(ctx.jobs_dir).iterdir()))

    def test_pi_model_only_enters_explicit_request_digest_and_pi_backend(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        captured = []

        def collect(_owner, _request, _operation, spec, _callback):
            captured.append(spec)
            return spec
        with patch.object(service, "dispatch", side_effect=collect):
            service.start("owner", "old", str(self.root), "scope", backend="pi")
            service.start("owner", "none", str(self.root), "scope", backend="pi", pi_model=None)
            service.start("owner", "grok", str(self.root), "scope", backend="pi", pi_model=GROK)
        self.assertEqual(captured[0], captured[1])
        self.assertNotIn("pi_model", captured[0])
        self.assertEqual(captured[2]["pi_model"], GROK)
        for backend in ("claude", "kimi", "opencode", "codex"):
            with self.subTest(backend=backend), self.assertRaises(ct.CliError) as got:
                service.start("owner", "wrong", str(self.root), "scope", backend=backend, pi_model=GROK)
            self.assertEqual(got.exception.code, "pi_model_backend")
            args = ct.build_parser().parse_args(["start", "--cwd", str(self.root), "--prompt-file", "/tmp/task",
                                                 "--backend", backend, "--pi-model", GROK])
            with self.subTest(cli=backend), self.assertRaises(ct.CliError) as got:
                delegate_transport.for_name(backend).start_config(None, args, "/tmp/task", [], [])
            self.assertEqual(got.exception.code, "pi_model_backend")

    def test_revision_keeps_the_first_round_pi_model_and_effort(self):
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, _ = self.start_pi(ctx, "--pi-model", GROK)
        job = ctx.load_owned(started["job_id"])
        job["phase"] = ct.PHASE_AWAITING_REVIEW
        job["rounds"][0].update(status="done", finalized=True)
        ctx.save(job)
        prompt = self.root / "task.md"
        prompt.write_text("correction")
        revision = ct.build_parser().parse_args(["revise", started["job_id"], "--prompt-file", str(prompt),
                                                  "--expected-round", "0"])
        with patch.object(pi, "baseline", return_value=([], "ok")), \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            revised = ct.cmd_revise(ctx, revision)
        self.assertEqual((revised["pi_model"], revised["pi_effort"]), (GROK, "xhigh"))
        saved = ctx.load_owned(started["job_id"])
        self.assertEqual((saved["model"], saved["effort"]), (GROK, "xhigh"))
        # The resumed round is launched with the saved profile, not the module default.
        saved.update(session_id=self.sid, pi_session_dir=str(self.sessions))
        with patch.object(pi, "prepare", return_value=dict(
                pi_runtime="/bin/echo", pi_version="1.3.0",
                pi_compatibility={"cli_options": "checked"})) as probe:
            argv, _, _ = pi.setup(saved, self.record, True, str(prompt), self.root)
        self.assertEqual(probe.call_args.kwargs["model"], GROK)
        self.assertEqual(argv[argv.index("--model") + 1], "grok-4.7")
        self.assertEqual(argv[argv.index("--thinking") + 1], "xhigh")
        self.assertEqual(argv[argv.index("--session") + 1], self.sid)
        # A saved record whose level does not match its model's profile is refused.
        for model, effort in ((GROK, "off"), (GROK, "high"), (pi.MODEL, "xhigh"), ([GROK], "xhigh")):
            with self.subTest(model=model, effort=effort), self.assertRaises(ct.CliError) as got:
                PiTransport().revision_config(None, dict(saved, model=model, effort=effort), [], [])
            self.assertEqual(got.exception.code, "pi_profile")

    def test_grok_round_verifies_with_system_message_and_thinking_parts(self):
        for thinking in ("", "visible reasoning"):
            with self.subTest(thinking=thinking):
                self.setUp()
                self.use_grok(thinking)
                result = self.verify()
                self.assertTrue(result["ok"], result["reasons"])
                self.assertTrue(result["model_verified"] and result["effort_verified"])
                self.assertEqual((result["assistant_models"], result["efforts"]), ([GROK], ["xhigh"]))
                self.assertEqual(result["report"], "answer")

    def test_grok_verification_fails_closed_on_clamped_level_or_other_model(self):
        cases = (
            # Pi stores a requested max as xhigh and off as low: any recorded level
            # other than the saved one is out of profile.
            (lambda: self.native[3].update(thinkingLevel="low"), {"effort_unverified"}),
            (lambda: self.native[3].update(thinkingLevel="high"), {"effort_unverified"}),
            (lambda: self.native[-1]["message"].update(provider=pi.PROVIDER, model=pi.RAW_MODEL),
             {"model_unverified"}),
            (lambda: self.native[2].update(provider="openrouter", modelId="x-ai/grok-4.7"),
             {"model_unverified"}),
            (lambda: self.job.update(model=pi.MODEL, effort=pi.EFFORT),
             {"model_unverified", "effort_unverified"}),
            (lambda: self.job.update(effort="max"), {"model_unverified", "effort_unverified"}),
            (lambda: self.job.update(model=None, effort=None), {"model_unverified", "effort_unverified"}),
        )
        for mutate, expected in cases:
            with self.subTest(expected=expected):
                self.setUp()
                self.use_grok()
                mutate()
                self.save()
                result = self.verify()
                self.assertFalse(result["ok"])
                self.assertTrue(expected <= set(result["reasons"]), result["reasons"])
                self.assertEqual(result["model_verified"], "model_unverified" not in expected)
                self.assertEqual(result["effort_verified"], "effort_unverified" not in expected)

    def test_default_profile_still_refuses_thinking_content(self):
        self.native[-1]["message"]["content"].insert(0, dict(type="thinking", thinking="reasoning"))
        self.save()
        self.assertIn("effort_unverified", self.verify()["reasons"])

    def test_grok_preflight_checks_xai_auth_and_thinking_support(self):
        help_text = "\n".join("--" + flag for flag in pi.REQUIRED_FLAGS)
        ready = json.dumps(dict(status="ready", provider="xai", authType="oauth"))
        header = "provider    model          context  max-out  thinking  images"
        both = "\n".join([header, "openrouter  x-ai/grok-4.7  500K     450K     yes       yes",
                          "xai         grok-4.7       500K     500K     yes       yes"])
        with patch.object(pi.sys, "platform", "darwin"), patch.object(
                pi.subprocess, "check_output", side_effect=["1.3.0", help_text, ready, both]) as probe:
            result = pi.prepare("/bin/echo", ["read"], [], model=GROK)
        self.assertEqual(result["pi_compatibility"]["auth_provider"], "xai")
        self.assertEqual(result["pi_compatibility"]["exact_model"], GROK)
        auth_call, list_call = probe.call_args_list[2][0][0], probe.call_args_list[3][0][0]
        self.assertEqual(auth_call[auth_call.index("--provider") + 1], "xai")
        self.assertEqual(list_call[-1], "grok-4.7")
        for listing, auth, code in (
                ("\n".join([header, "xai  grok-4.7  500K  500K  no  yes"]), ready, "pi_model_missing"),
                ("\n".join([header, "openrouter  x-ai/grok-4.7  500K  450K  yes  yes"]), ready,
                 "pi_model_missing"),
                ("xai grok-4.7 500K", ready, "pi_model_missing"),
                (both, json.dumps(dict(status="ready", provider="openrouter")), "pi_auth")):
            with self.subTest(listing=listing, auth=auth), patch.object(pi.sys, "platform", "darwin"), \
                    patch.object(pi.subprocess, "check_output", side_effect=["1.3.0", help_text, auth, listing]):
                with self.assertRaises(ct.CliError) as got:
                    pi.prepare("/bin/echo", ["read"], [], model=GROK)
                self.assertEqual(got.exception.code, code)

    def test_status_and_compact_receipt_show_the_saved_pi_model_and_effort(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        job = dict(job_id="0a0a0a0a-bbbb-7ccc-8ddd-eeeeeeeeeeee", owner="owner", backend="pi",
                   model=GROK, effort="xhigh", phase="awaiting_review", current_round=0,
                   rounds=[dict(status="done", evidence=dict(stdout="rounds/r000/stdout.ndjson"))])
        status = ct.status_payload(ctx, job)
        self.assertEqual((status["pi_model"], status["pi_effort"]), (GROK, "xhigh"))
        self.assertEqual(status["requested"], {"model": GROK, "effort": "xhigh"})
        compact = service.compact(ctx, job)
        self.assertEqual((compact["pi_model"], compact["pi_effort"]), (GROK, "xhigh"))
        job.update(backend="kimi", model="kimi-code/k3-256k", effort="max")
        status = ct.status_payload(ctx, job)
        self.assertIsNone(status["pi_model"])
        self.assertIsNone(status["pi_effort"])
        self.assertNotIn("pi_model", service.compact(ctx, job))


if __name__ == "__main__":
    unittest.main()
