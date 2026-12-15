import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import claude_task as ct
import delegate_transport
import qoder_backend as qd
from delegate_service import DelegateService
from delegate_transport import QoderTransport
from review_evidence import EvidenceError, visible_responses

SESSION = "1b2c3d4e-0000-4aaa-8bbb-cccccccccccc"
KEY = "qmodel_latest"  # Qoder's internal key for Qwen4-Max, as recorded live
OTHER = "1b2c3d4e-1111-4aaa-8bbb-dddddddddddd"


class QoderBackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        settle = patch.object(qd, "NATIVE_SETTLE_SECONDS", 0)
        settle.start()
        self.addCleanup(settle.stop)
        self.root = Path(self.temp.name).resolve()
        self.home = self.root / "qoder-home"
        self.cwd = self.root / "work"
        self.cwd.mkdir()
        project = self.home / "projects" / ct.encode_project_path(str(self.cwd))
        project.mkdir(parents=True)
        self.transcript = project / (SESSION + ".jsonl")
        self.round_dir = self.root / "r000"
        self.round_dir.mkdir()
        self.stdout = self.round_dir / "stdout.ndjson"
        self.job = dict(cwd=str(self.cwd), session_id=None, qoder_home=str(self.home),
                        qoder_bin="/bin/echo", qoder_runtime="/bin/echo", qoder_tools=["Glob", "Grep", "Read"],
                        qoder_version="1.1.73", model=qd.MODEL, effort=qd.EFFORT)
        self.record = dict(run_token="round-zero", kind="initial", started_epoch=0,
                           prior_assistant_uuids=[], baseline_status="empty")
        self.native = [dict(type="workspace-directories", sessionId=SESSION, directories=[str(self.cwd)])]
        self.native += self.native_turn("round-zero", "answer")
        self.stream = self.round_stream("answer")
        self.save()

    def config(self, model=KEY, effort=qd.EFFORT):
        return dict(type="runtime-config", sessionId=SESSION, model=model, reasoningEffort=effort,
                    contextWindow=200000, generation=dict(reasoning=dict(effort=effort)))

    def assistant(self, text, model=KEY, stop="end_turn", tools=()):
        content = [dict(type="tool_use", id="t%d" % i, name=name, input={}) for i, name in enumerate(tools)]
        content += [dict(type="text", text=text)] if text else []
        return dict(type="assistant", sessionId=SESSION, uuid="a-" + text, cwd=str(self.cwd), entrypoint="cli",
                    message=dict(id="m-" + text, role="assistant", type="message", model=model,
                                 stop_reason=stop, content=content))

    def native_turn(self, token, answer):
        return [
            self.config(),
            dict(type="user", sessionId=SESSION, uuid="meta", cwd=str(self.cwd), isMeta=True,
                 message=dict(role="user", content="<system-reminder>"), entrypoint="cli"),
            dict(type="user", sessionId=SESSION, uuid="u-" + token, cwd=str(self.cwd), entrypoint="cli",
                 message=dict(role="user", content="[codex-delegate:" + token + "]\nscope")),
            self.assistant(answer),
        ]

    def round_stream(self, answer, *assistants):
        session = self.job.get("session_id") or SESSION
        return [dict(type="system", subtype="init", session_id=session, cwd=str(self.cwd), model=qd.MODEL,
                     permissionMode="dont_ask", tools=["Read", "Glob", "Grep"], mcp_servers=[],
                     qodercli_version="1.1.73"),
                *assistants,
                dict(type="assistant", session_id=session,
                     message=dict(id="m-" + answer, role="assistant", model=qd.MODEL,
                                  content=[dict(type="text", text=answer)])),
                dict(type="result", subtype="success", is_error=False, session_id=session, result=answer,
                     num_turns=1, total_credits=3.2, total_cost_usd=0, permission_denials=[],
                     modelUsage={KEY: dict(inputTokens=0, outputTokens=0, credits=3.2)},
                     usage=dict(input_tokens=10, cache_read_input_tokens=8, output_tokens=2))]

    def save(self):
        self.transcript.write_text("".join(json.dumps(row) + "\n" for row in self.native))
        self.stdout.write_text("".join(json.dumps(row) + "\n" for row in self.stream))

    def verify(self, exit_code=0):
        return qd.verify(self.job, self.record, str(self.stdout), exit_code)

    # --- Native verification ---

    def test_good_round_verifies_session_model_effort_report_and_credits(self):
        result = self.verify()
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual(result["native_session_id"], SESSION)
        self.assertTrue(result["model_verified"] and result["effort_verified"])
        self.assertEqual((result["assistant_models"], result["efforts"]), ([qd.MODEL], [qd.EFFORT]))
        self.assertEqual(result["report"], "answer")
        self.assertEqual(result["qoder_credits"], 3.2)
        self.assertEqual(result["usage"], dict(input_tokens=10, cache_read_input_tokens=8, output_tokens=2))
        native = json.loads((self.round_dir / "qoder-native.json").read_text())
        self.assertEqual((native["model"], native["effort"], native["permission_mode"]),
                         (KEY, qd.EFFORT, "dont_ask"))
        self.assertEqual((native["native_models"], native["billed_models"]), ([KEY], [KEY]))
        self.assertEqual(native["transcript"], str(self.transcript))

    def test_cli_name_is_case_insensitive_but_native_key_is_exact(self):
        self.stream[0]["model"] = "qwen4-max"
        self.stream[1]["message"]["model"] = "QWEN4_MAX"
        self.save()
        self.assertTrue(self.verify()["ok"])
        # qodercli 1.1.103 streams the internal key on assistant events.
        self.stream[1]["message"]["model"] = KEY
        self.save()
        self.assertTrue(self.verify()["ok"])
        self.stream[1]["message"]["model"] = "gmodel_latest"
        self.save()
        self.assertIn("model_unverified", self.verify()["reasons"])
        self.stream[1]["message"]["model"] = qd.MODEL
        # Qoder's own records must carry the pinned key, not the CLI name.
        self.native[1]["model"] = "Qwen4-Max"
        self.save()
        self.assertIn("model_unverified", self.verify()["reasons"])
        self.assertEqual(qd.NATIVE_KEYS, {"Qwen4-Max": "qmodel_latest", "GLM-5.4": "gmodel_latest",
                                          "Step-5": "jmodel", "GLM-5.3-Flash": "gfmodel",
                                          "DeepSeek-Flash": "dfmodel"})
        self.assertEqual(set(qd.NATIVE_KEYS), set(qd.PROFILES))

    def test_profile_report_permissions_and_isolation_fail_closed(self):
        def assistant_row():
            return next(row for row in self.native if row.get("type") == "assistant")
        cases = [
            (lambda: self.native[1].update(model="gmodel_latest"), "model_unverified"),
            (lambda: self.native[1].update(model="qmodel"), "model_unverified"),
            (lambda: self.stream[0].update(model="Auto"), "model_unverified"),
            (lambda: self.stream[-1].update(modelUsage={"gmodel_latest": {}}), "model_unverified"),
            (lambda: self.stream[-1].update(modelUsage={KEY: {}, "lite": {}}), "model_unverified"),
            (lambda: self.stream[-1].pop("modelUsage"), "model_unverified"),
            (lambda: self.native[1].update(reasoningEffort="high"), "effort_unverified"),
            (lambda: self.native[1].update(generation=dict(reasoning=dict(effort="low"))), "effort_unverified"),
            (lambda: self.native.insert(4, self.config(effort="medium")), "effort_unverified"),
            (lambda: self.native.pop(1), "effort_unverified"),
            (lambda: assistant_row()["message"].update(model="jmodel"), "model_unverified"),
            (lambda: self.stream[1]["message"].update(model="Step-5"), "model_unverified"),
            (lambda: assistant_row()["message"].update(stop_reason="max_tokens"), "native_completion_missing"),
            (lambda: self.stream[-1].update(result="invented"), "final_report_mismatch"),
            (lambda: self.stream[-1].update(is_error=True), "result_not_success"),
            (lambda: self.stream[-1].pop("is_error"), "result_not_success"),
            (lambda: self.stream[-1].update(subtype="error_during_execution"), "result_not_success"),
            (lambda: self.stream.append(dict(self.stream[-1])), "result_events:2"),
            (lambda: self.stream[0].update(permissionMode="bypass_permissions"), "permission_mode_unverified"),
            (lambda: self.stream[0].update(mcp_servers=[dict(name="github")]), "mcp_not_isolated"),
            (lambda: self.stream[0].update(tools=["Glob", "Grep", "mcp_call", "Read"]), "tool_list_unverified"),
            (lambda: self.stream[0].pop("tools"), "tool_list_unverified"),
            (lambda: self.stream[0].update(cwd="/"), "stream cwd mismatch"),
            (lambda: self.native[3].update(cwd="/"), "native turn cwd mismatch"),
            (lambda: self.native.append(dict(type="user", sessionId=SESSION, cwd=str(self.cwd),
                                             message=dict(role="user", content="later"))),
             "later foreign prompt"),
            (lambda: self.native.append(dict(type="runtime-config", sessionId=OTHER, model=qd.MODEL)),
             "another session"),
            (lambda: self.stream.insert(1, dict(type="assistant", session_id=OTHER, message={})),
             "another session"),
            (lambda: self.native[3]["message"].update(content="no marker"), "marker missing"),
            (lambda: self.stream.pop(0), "exactly one init event"),
        ]
        for mutate, reason in cases:
            with self.subTest(reason=reason):
                self.setUp()
                mutate()
                self.save()
                result = self.verify()
                self.assertFalse(result["ok"])
                self.assertIn(reason, " ".join(result["reasons"]))

    def test_unsaved_or_damaged_profile_never_verifies(self):
        for model, effort in ((None, None), ("GLM-5.4", "xhigh"), (qd.MODEL, "high"), ("Qwen3.8-Max", "xhigh"),
                              ("DeepSeek-Flash", "high"), ("DeepSeek-V4-Pro", "max")):
            with self.subTest(model=model, effort=effort):
                self.job.update(model=model, effort=effort)
                result = self.verify()
                self.assertFalse(result["ok"])
                self.assertFalse(result["model_verified"] or result["effort_verified"])

    def test_saved_profile_other_than_default_is_what_gets_verified(self):
        self.job.update(model="GLM-5.4", effort="high")
        self.native[1] = dict(self.config(model="gmodel_latest", effort="high"))
        for row in self.native:
            if row.get("type") == "assistant":
                row["message"]["model"] = "gmodel_latest"
        self.stream[0]["model"] = "GLM-5.4"
        self.stream[1]["message"]["model"] = "GLM-5.4"
        self.stream[-1]["modelUsage"] = {"gmodel_latest": {}}
        self.save()
        result = self.verify()
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual((result["efforts"], result["assistant_models"]), (["high"], ["GLM-5.4"]))

    def deepseek_flash_round(self, key="dfmodel", effort="max"):
        """A DeepSeek-Flash round shaped like the live 1.1.103 run of 2026-12-15."""
        self.job.update(model="DeepSeek-Flash", effort="max")
        self.native[1] = dict(self.config(model=key, effort=effort))
        for row in self.native:
            if row.get("type") == "assistant":
                row["message"]["model"] = key
        self.stream[0]["model"] = "DeepSeek-Flash"
        self.stream[1]["message"]["model"] = key  # 1.1.103 streams the internal key
        self.stream[-1]["modelUsage"] = {key: {}}
        self.save()
        return self.verify()

    def test_deepseek_flash_verifies_at_max_with_its_pinned_key(self):
        result = self.deepseek_flash_round()
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual((result["efforts"], result["assistant_models"]), (["max"], ["dfmodel"]))
        # Another DeepSeek key (V4-Pro is dmodel) or a dropped/lower effort never passes.
        self.assertIn("model_unverified", self.deepseek_flash_round(key="dmodel")["reasons"])
        for effort in ("high", None):
            with self.subTest(effort=effort):
                result = self.deepseek_flash_round(effort=effort)
                self.assertFalse(result["ok"])
                self.assertFalse(result["effort_verified"])

    def test_tool_use_outside_the_selection_is_a_profile_mismatch(self):
        shell = dict(type="assistant", session_id=SESSION,
                     message=dict(id="m-tool", role="assistant", model=qd.MODEL,
                                  content=[dict(type="tool_use", id="t0", name="Bash", input={})]))
        self.stream = self.round_stream("answer", shell)
        self.native.insert(4, self.assistant("", stop="tool_use", tools=("Bash",)))
        self.save()
        result = self.verify()
        self.assertIn("tool_profile_mismatch", result["reasons"])
        self.assertEqual(result["observed_tools"], ["Bash"])
        self.job["qoder_tools"] = ["Bash", "Glob", "Grep", "Read"]
        self.assertTrue(self.verify()["ok"])

    def test_nonzero_exit_and_missing_stream_fail(self):
        result = self.verify(exit_code=1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["needs_attention"])
        self.assertEqual(result["reasons"][0], "exit_nonzero")
        self.stdout.unlink()
        result = self.verify()
        self.assertTrue(result["needs_attention"])
        self.assertIn("native_evidence_invalid", " ".join(result["reasons"]))

    def test_stream_parse_errors_are_reported(self):
        with self.stdout.open("a") as handle:
            handle.write("not json\n")
        self.assertIn("stream_parse_errors", self.verify()["reasons"])

    def test_missing_or_ambiguous_transcript_fails(self):
        self.transcript.unlink()
        self.assertIn("exactly one Qoder transcript", " ".join(self.verify()["reasons"]))
        self.save()
        twin = self.home / "projects" / "elsewhere"
        twin.mkdir()
        (twin / (SESSION + ".jsonl")).write_text(self.transcript.read_text())
        self.assertIn("exactly one Qoder transcript", " ".join(self.verify()["reasons"]))

    # --- Revisions ---

    def revision(self, token="round-one"):
        self.job["session_id"] = SESSION
        prior, status = qd.baseline(self.job)
        self.record = dict(run_token=token, kind="revision", started_epoch=0,
                           prior_assistant_uuids=prior, baseline_status=status)

    def test_revision_resumes_same_session_on_immutable_prefix(self):
        self.revision()
        self.native += self.native_turn("round-one", "revised")
        self.stream = self.round_stream("revised")
        self.save()
        result = self.verify()
        self.assertTrue(result["ok"], result["reasons"])
        self.assertEqual(result["report"], "revised")
        self.transcript.write_text(self.transcript.read_text().replace("answer", "changed", 1))
        self.assertIn("native baseline changed", " ".join(self.verify()["reasons"]))

    def test_revision_uses_the_last_config_before_the_marked_prompt(self):
        self.revision()
        turn = self.native_turn("round-one", "revised")
        self.native += turn[1:]  # resumed without writing a new runtime-config
        self.stream = self.round_stream("revised")
        self.save()
        self.assertTrue(self.verify()["ok"])

    def test_revision_rejects_old_marker_and_a_different_session(self):
        self.revision(token="round-zero")
        self.assertIn("marker missing or ambiguous", " ".join(self.verify()["reasons"]))
        self.job["session_id"] = OTHER
        self.assertIn("different session", " ".join(self.verify()["reasons"]))

    def test_baseline_requires_the_saved_session(self):
        with self.assertRaises(ct.CliError) as got:
            qd.baseline(self.job)
        self.assertEqual(got.exception.code, "qoder_session_missing")
        self.job["session_id"] = OTHER
        with self.assertRaises(ct.CliError) as got:
            qd.baseline(self.job)
        self.assertEqual(got.exception.code, "qoder_session_missing")

    # --- Launch arguments ---

    def prepared(self, **extra):
        values = dict(qoder_home=str(self.home), qoder_runtime="/usr/bin/node", qoder_version="1.1.74",
                      qoder_compatibility={"cli_options": "checked"})
        values.update(extra)
        return values

    def test_setup_print_and_resume_arguments(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        env = dict(os.environ, QODER_SESSION_ID="coordinator", QODER_MODEL="auto")
        with patch.object(qd, "prepare", return_value=self.prepared()) as probe, \
                patch.dict(os.environ, env, clear=True):
            argv, child_env, saved = qd.setup(self.job, self.record, False, str(prompt), self.round_dir)
        self.assertEqual(probe.call_args.kwargs["model"], qd.MODEL)
        self.assertEqual(argv, [
            "/bin/echo", "--print", "--output-format", "stream-json", "--model", "Qwen4-Max",
            "--reasoning-effort", "xhigh", "--permission-mode", "dont_ask",
            "--tools", "Glob,Grep,Read", "--allowed-tools", "Glob,Grep,Read",
            "--disallowed-tools", "mcp_call,mcp_get,mcp_list",
            "--setting-sources", "", "--strict-mcp-config",
            "--settings", '{"aiCodeStatistics":{"enabled":false},"general":{"enableAutoUpdate":false}}'])
        self.assertNotIn("scope", " ".join(argv))
        self.assertEqual(Path(saved).read_text(), "[codex-delegate:round-zero]\nscope")
        self.assertEqual(child_env["PWD"], str(self.cwd))
        self.assertNotIn("QODER_SESSION_ID", child_env)
        self.assertNotIn("QODER_MODEL", child_env)
        self.assertEqual((self.job["qoder_version"], self.job["qoder_runtime"]), ("1.1.74", "/usr/bin/node"))
        self.assertEqual(self.record["qoder_version"], "1.1.74")

        self.job.update(session_id=SESSION, model="Step-5", effort="high", qoder_tools=["Bash", "Edit", "Read"])
        with patch.object(qd, "prepare", return_value=self.prepared()):
            resumed, _, _ = qd.setup(self.job, self.record, True, str(prompt), self.round_dir)
        self.assertEqual(resumed[-2:], ["--resume", SESSION])
        self.assertEqual(resumed[resumed.index("--model") + 1], "Step-5")
        self.assertEqual(resumed[resumed.index("--reasoning-effort") + 1], "high")
        self.assertEqual(resumed[resumed.index("--tools") + 1], "Bash,Edit,Read")

    def test_setup_refuses_changed_profile_or_config_dir(self):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        with patch.object(qd, "prepare", return_value=self.prepared(qoder_home="/other")):
            with self.assertRaises(ct.CliError) as got:
                qd.setup(self.job, self.record, False, str(prompt), self.round_dir)
        self.assertEqual(got.exception.code, "qoder_home_changed")
        self.job["effort"] = "max"
        with self.assertRaises(ct.CliError) as got:
            qd.setup(self.job, self.record, False, str(prompt), self.round_dir)
        self.assertEqual(got.exception.code, "qoder_profile")
        with self.assertRaises(ct.CliError) as got:
            QoderTransport().revision_config(None, self.job, [], [])
        self.assertEqual(got.exception.code, "qoder_profile")

    # --- Preflight ---

    def help_text(self, flags=qd.REQUIRED_FLAGS):
        return "\n".join("  --" + flag + " <x>  text" for flag in flags)

    def listing(self, *names):
        return "MODEL\n" + "\n".join(names or ("Auto", "Qwen4-Max", "GLM-5.4", "Step-5", "GLM-5.3-Flash",
                                                "DeepSeek-V4-Pro", "DeepSeek-Flash"))

    def test_preflight_checks_options_and_the_account_model_list(self):
        node = self.root / "node"
        node.write_text("")
        node.chmod(0o755)
        cli = self.root / "qodercli.js"
        cli.write_text("#!" + str(node) + "\n")
        cli.chmod(0o755)
        with patch.object(qd.sys, "platform", "darwin"), patch.dict(os.environ, {"QODER_CONFIG_DIR": str(self.home)}), \
                patch.object(qd.subprocess, "check_output",
                             side_effect=["1.1.73", self.help_text(), self.listing()]) as probe:
            result = qd.prepare(str(cli), None, [])
        self.assertEqual([call.args[0][1:] for call in probe.call_args_list],
                         [["--version"], ["--help"], ["--list-models"]])
        self.assertEqual(result["qoder_tools"], ["Glob", "Grep", "Read"])
        self.assertEqual(result["qoder_home"], str(self.home))
        self.assertEqual(result["qoder_runtime"], str(node))
        self.assertEqual(result["qoder_version"], "1.1.73")
        for side_effect, code in (
                (["1.1.73", self.help_text(), self.listing("Auto", "Qwen3.8-Max")], "qoder_model_missing"),
                (["1.1.73", self.help_text(qd.REQUIRED_FLAGS[1:]), self.listing()], "qoder_incompatible"),
                ([""], "qoder_probe")):
            with self.subTest(code=code), patch.object(qd.sys, "platform", "darwin"), \
                    patch.object(qd.subprocess, "check_output", side_effect=side_effect):
                with self.assertRaises(ct.CliError) as got:
                    qd.prepare(str(cli), None, [])
                self.assertEqual(got.exception.code, code)

    def test_preflight_validates_tools_permissions_platform_and_binary(self):
        for tools, code in ((["Agent"], "unsupported_tools"), (["read"], "unsupported_tools"), ("Read", "bad_tools")):
            with self.subTest(tools=tools), patch.object(qd.sys, "platform", "darwin"):
                with self.assertRaises(ct.CliError) as got:
                    qd.prepare("/bin/echo", tools, [])
                self.assertEqual(got.exception.code, code)
        with patch.object(qd.sys, "platform", "darwin"):
            with self.assertRaises(ct.CliError) as got:
                qd.prepare("/bin/echo", None, ["Bash(ls)"])
        self.assertEqual(got.exception.code, "qoder_permissions")
        with patch.object(qd.sys, "platform", "linux"):
            with self.assertRaises(ct.CliError) as got:
                qd.prepare("/bin/echo", None, [])
        self.assertEqual(got.exception.code, "qoder_platform")
        with patch.object(qd.sys, "platform", "darwin"), patch.object(qd.shutil, "which", return_value=None):
            with self.assertRaises(ct.CliError) as got:
                qd.prepare(None, None, [])
        self.assertEqual(got.exception.code, "qoder_missing")
        cli = self.root / "qodercli.js"
        cli.write_text("#!/usr/bin/env no-such-node\n")
        cli.chmod(0o755)
        with patch.object(qd.sys, "platform", "darwin"), patch("pi_backend.shutil.which", return_value=None):
            with self.assertRaises(ct.CliError) as got:
                qd.prepare(str(cli), None, [])
        self.assertEqual(got.exception.code, "qoder_incompatible")

    def test_listed_models_reads_the_plain_listing(self):
        text = "\x1b[1mMODEL\x1b[0m\nAuto\nQwen4-Max\nGPT-5.1 (OpenRouter) (openrouter/gpt-5.1-pg)\n"
        self.assertEqual(qd.listed_models(text), ["Auto", "Qwen4-Max", "GPT-5.1 (OpenRouter) (openrouter/gpt-5.1-pg)"])

    # --- Profiles, start, revise, receipts ---

    def start_qoder(self, ctx, *extra):
        prompt = self.root / "task.md"
        prompt.write_text("scope")
        args = ct.build_parser().parse_args(["start", "--cwd", str(self.cwd), "--prompt-file", str(prompt),
                                              "--backend", "qoder", *extra])
        fields = dict(qoder_bin="/bin/echo", qoder_runtime="/bin/echo", qoder_home=str(self.home),
                      qoder_tools=["Glob", "Grep", "Read"], qoder_version="1.1.73", qoder_compatibility={})
        with patch.object(qd, "prepare", return_value=fields) as prepare, \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            started = ct.cmd_start(ctx, args)
        return started, prepare

    def test_profile_table_and_default(self):
        self.assertEqual(qd.PROFILES, {"Qwen4-Max": "xhigh", "GLM-5.4": "high", "Step-5": "high",
                                       "GLM-5.3-Flash": "high", "DeepSeek-Flash": "max"})
        self.assertEqual(qd.resolve_profile(), ("Qwen4-Max", "xhigh"))
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_qoder(ctx)
        self.assertEqual(prepare.call_args.kwargs["model"], "Qwen4-Max")
        self.assertEqual((started["qoder_model"], started["qoder_effort"]), ("Qwen4-Max", "xhigh"))
        self.assertIsNone(started["session_id"])
        job = ctx.load_owned(started["job_id"])
        self.assertEqual((job["model"], job["effort"], job["backend"]), ("Qwen4-Max", "xhigh", "qoder"))
        # A separate state dir, since the default job above still holds the checkout.
        ctx = DelegateService(str(self.root / "state-deepseek"), "/bin/echo").context("owner")
        started, prepare = self.start_qoder(ctx, "--qoder-model", "DeepSeek-Flash")
        self.assertEqual(prepare.call_args.kwargs["model"], "DeepSeek-Flash")
        self.assertEqual((started["qoder_model"], started["qoder_effort"]), ("DeepSeek-Flash", "max"))

    def test_selected_model_is_saved_and_revision_keeps_it(self):
        ctx = DelegateService(str(self.root / "state"), "/bin/echo").context("owner")
        started, prepare = self.start_qoder(ctx, "--qoder-model", "GLM-5.4", "--qoder-tool", "Edit")
        self.assertEqual(prepare.call_args.kwargs["model"], "GLM-5.4")
        self.assertEqual(prepare.call_args.args[1], ["Edit"])
        self.assertEqual((started["qoder_model"], started["qoder_effort"]), ("GLM-5.4", "high"))
        job = ctx.load_owned(started["job_id"])
        job.update(phase=ct.PHASE_AWAITING_REVIEW, session_id=SESSION)
        job["rounds"][0].update(status="done", finalized=True)
        ctx.save(job)
        prompt = self.root / "task.md"
        prompt.write_text("correction")
        revision = ct.build_parser().parse_args(["revise", started["job_id"], "--prompt-file", str(prompt),
                                                  "--expected-round", "0"])
        with patch.object(qd, "baseline", return_value=([], "ok")), \
                patch.object(ct, "launch_transaction", return_value=dict(identity_verified=True)):
            revised = ct.cmd_revise(ctx, revision)
        self.assertEqual((revised["qoder_model"], revised["qoder_effort"]), ("GLM-5.4", "high"))

    def test_unknown_model_is_refused_before_any_probe_request_or_job(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        for model in ("Qwen3.8-Max", "qwen4-max", "Sonus", "Ultimate", "Auto", "", "DeepSeek-V4-Pro",
                      "deepseek-flash", "DeepSeek-V4.1-Flash-1214"):
            with self.subTest(model=model):
                with patch.object(qd.subprocess, "check_output") as probe:
                    with self.assertRaises(ct.CliError) as got:
                        self.start_qoder(ctx, "--qoder-model", model)
                    self.assertEqual(got.exception.code, "qoder_model_unknown")
                    probe.assert_not_called()
                with patch.object(service, "dispatch") as dispatch:
                    with self.assertRaises(ct.CliError) as got:
                        service.start("owner", "unknown", str(self.cwd), "scope", backend="qoder", qoder_model=model)
                    self.assertEqual(got.exception.code, "qoder_model_unknown")
                    dispatch.assert_not_called()
        self.assertFalse(os.path.isdir(ctx.jobs_dir) and os.listdir(ctx.jobs_dir))

    def test_qoder_fields_only_enter_qoder_request_digests(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        captured = []

        def collect(_owner, _request, _operation, spec, _callback):
            captured.append(spec)
            return spec
        with patch.object(service, "dispatch", side_effect=collect):
            service.start("owner", "old", str(self.cwd), "scope", backend="kimi")
            service.start("owner", "qoder", str(self.cwd), "scope", backend="qoder")
            service.start("owner", "glm", str(self.cwd), "scope", backend="qoder", qoder_model="GLM-5.4",
                          qoder_tools=["Edit", "Read"])
        self.assertFalse({"qoder_tools", "qoder_model"} & set(captured[0]))
        self.assertEqual(captured[1]["qoder_tools"], [])
        self.assertNotIn("qoder_model", captured[1])
        self.assertEqual((captured[2]["qoder_model"], captured[2]["qoder_tools"]), ("GLM-5.4", ["Edit", "Read"]))
        with self.assertRaises(ct.CliError) as got:
            service.start("owner", "wrong", str(self.cwd), "scope", backend="claude", qoder_model="GLM-5.4")
        self.assertEqual(got.exception.code, "qoder_model_backend")

    def test_other_backends_reject_qoder_options_and_qoder_rejects_theirs(self):
        parser = ct.build_parser()
        for backend in ("claude", "kimi", "opencode", "pi", "codex"):
            for extra, code in ((["--qoder-tool", "Edit"], "wrong_backend"),
                                (["--qoder-model", "GLM-5.4"], "qoder_model_backend")):
                args = parser.parse_args(["start", "--cwd", "/tmp", "--prompt-file", "/tmp/task",
                                          "--backend", backend, *extra])
                with self.subTest(backend=backend, extra=extra), self.assertRaises(ct.CliError) as got:
                    delegate_transport.for_name(backend).start_config(None, args, "/tmp/task", [], [])
                self.assertEqual(got.exception.code, code)
        for extra, code in ((["--pi-tool", "read"], "wrong_backend"), (["--codex-fast"], "codex_fast_backend"),
                            (["--codex-model", "gpt-6.2-sol"], "codex_model_backend"),
                            (["--pi-model", "xai/grok-4.7"], "pi_model_backend")):
            args = parser.parse_args(["start", "--cwd", "/tmp", "--prompt-file", "/tmp/task",
                                      "--backend", "qoder", *extra])
            with self.subTest(extra=extra), self.assertRaises(ct.CliError) as got:
                QoderTransport().start_config(None, args, "/tmp/task", [], [])
            self.assertEqual(got.exception.code, code)

    def test_status_and_compact_receipt_show_profile_and_credits(self):
        service = DelegateService(str(self.root / "state"), "/bin/echo")
        ctx = service.context("owner")
        job = dict(job_id="1b2c3d4e-0000-4aaa-8bbb-eeeeeeeeeeee", owner="owner", backend="qoder",
                   model="Step-5", effort="high", qoder_tools=["Read"], phase="awaiting_review", current_round=0,
                   rounds=[dict(status="done", evidence=dict(stdout="rounds/r000/stdout.ndjson"),
                                verification=dict(ok=True, qoder_credits=4.5, reasons=[]))])
        status = ct.status_payload(ctx, job)
        self.assertEqual((status["qoder_model"], status["qoder_effort"], status["qoder_tools"]),
                         ("Step-5", "high", ["Read"]))
        compact = service.compact(ctx, job)
        self.assertEqual((compact["qoder_model"], compact["qoder_effort"], compact["qoder_credits"]),
                         ("Step-5", "high", 4.5))
        self.assertEqual(compact["tools"], ["Read"])
        job.update(backend="pi")
        self.assertIsNone(ct.status_payload(ctx, job)["qoder_model"])
        self.assertNotIn("qoder_model", service.compact(ctx, job))

    # --- Monitor and evidence export ---

    def test_monitor_adopts_session_tracks_tools_credits_and_result_errors(self):
        monitor = qd.QoderMonitor(self.round_dir, None, 0, ct.write_json, clock=lambda: 1.0)
        monitor.stream(self.stream[0])
        monitor.stream(dict(type="assistant", session_id=SESSION, message=dict(
            id="m1", content=[dict(type="tool_use", id="t1", name="Read")])))
        self.assertEqual(monitor.tools, {"t1": "Read"})
        monitor.stream(dict(type="user", session_id=SESSION, message=dict(
            content=[dict(type="tool_result", tool_use_id="t1", is_error=True)])))
        monitor.stream(dict(type="assistant", session_id=OTHER, message=dict(
            id="m2", content=[dict(type="tool_use", id="t2", name="Bash")])))
        self.assertNotIn("t2", monitor.tools)
        monitor.stream(self.stream[-1])
        snap = monitor.snapshot()
        self.assertEqual((snap["session_id"], snap["credits"]), (SESSION, 3.2))
        self.assertEqual([event["error"]["source"] for event in monitor.events if event["kind"] == "error"],
                         ["tool_result"])
        monitor.stream(dict(self.stream[-1], is_error=True))
        self.assertTrue(monitor.events[-1]["error"]["fatal"])

    def test_export_reads_assistant_and_result_text_from_exactly_one_session(self):
        data = "".join(json.dumps(row) + "\n" for row in self.stream).encode()
        texts = [(item["kind"], item["text"]) for item in visible_responses(data, "qoder", SESSION)]
        self.assertEqual(texts, [("assistant_text", "answer"), ("final_result", "answer")])
        with self.assertRaises(EvidenceError):
            visible_responses(data, "qoder", OTHER)
        doubled = "".join(json.dumps(row) + "\n" for row in [self.stream[0], *self.stream]).encode()
        with self.assertRaises(EvidenceError):
            visible_responses(doubled, "qoder", SESSION)


if __name__ == "__main__":
    unittest.main()
