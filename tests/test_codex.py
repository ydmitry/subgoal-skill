"""The codex provider: its command line, sandbox, parsing, and the CLI. No model calls.

fixtures/codex_*.jsonl are real outputs of `codex exec --json` (codex 0.180.0) against a scripted local model
(see test_codex_real.py), with temp paths renamed:
ok      the worker: a read, a write outside (denied), a new file, a changed one, a command, then its text
resume  the same chat continued: its usage is the whole chat's
judge   the judge: a patch (refused, so no event), a command that needs a temporary file, then its verdict
error   the model answered HTTP 401
The `codex` these tests start is a fake: a Python script that records how it was called.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fake import fake_opencode as fake_program, gone
from subgoal.codex import Codex, parse
from subgoal.loop import records_home
from subgoal.provider import ProviderError

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures"
OK, RESUME, JUDGE, ERROR = ((FIXTURES / f"codex_{name}.jsonl").read_text() for name in ("ok", "resume", "judge", "error"))
CHAT = "01a2d2eb-c2be-7ad0-9b1c-543d30262b6d"            # the chat of ok and resume
FLAGS = ["exec", "--json", "--skip-git-repo-check", "-c", 'approval_policy="never"',
         "--disable", "apps", "--disable", "computer_use", "--disable", "browser_use"]
WRITES = ["--sandbox", "workspace-write"]
MCP = json.dumps([{"name": "poke", "enabled": True}, {"name": "web-two", "enabled": True}])


def events(*lines):
    return "".join(json.dumps(e) + "\n" for e in lines)


def said(text):
    return {"type": "item.completed", "item": {"id": "item_0", "type": "agent_message", "text": text}}


DONE = {"type": "turn.completed", "usage": {"input_tokens": 10, "output_tokens": 1}}


class CodexTest(unittest.TestCase):
    def setUp(self):
        self.bin, self.dir = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.bin)
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "app.txt").write_text("todo\n")

    def fake(self, *replies):
        return fake_program(self.bin, "codex", list(replies))

    def calls(self):
        return json.loads((self.bin / "calls.json").read_text())

    def subgoal(self, *argv):
        env = dict(os.environ, PATH=os.pathsep.join([str(self.bin), "/usr/bin", "/bin"]))
        done = subprocess.run([sys.executable, "-m", "subgoal", "--provider", "codex", "--dir", str(self.dir),
                               "--goal", "Make app.txt say done.", "--max-iterations", "1", *argv],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def test_X1_the_worker_writes_in_the_folder_and_its_records_only(self):
        provider = Codex(model="gpt-x", allow=["Bash(make test)"], executable=self.fake({"stdout": OK}), records=Path("/w/records"))
        provider.run("THE PROMPT", self.dir, 60)
        (call,) = self.calls()
        self.assertEqual(call["argv"], [*FLAGS, *WRITES, "--add-dir", "/w/records", "--model", "gpt-x", "-"])
        self.assertEqual((call["stdin"], Path(call["cwd"]).resolve()), ("THE PROMPT", self.dir))
        for unsafe in ("dangerously", "danger-full-access", "--trust", "--approve-for-me", "Bash(make test)", "resume"):
            self.assertNotIn(unsafe, " ".join(call["argv"]) + provider.describe())
        self.assertIn("(run in DIR, prompt on stdin)", provider.describe())
        self.assertNotIn("--model", Codex().argv)
        self.assertNotIn("--add-dir", Codex().argv)

    def test_X1b_a_workflow_s_logbook_is_writable_for_its_workers_only(self):
        with mock.patch.dict(os.environ, FLOW_BOOKS=str(self.dir)):           # flow/run.mjs sets it
            self.assertEqual(Codex(records=Path("/w/records")).argv[-4:], ["--add-dir", "/w/records", "--add-dir", str(self.dir)])
            self.assertNotIn(str(self.dir), Codex(edit=False).argv)
        with mock.patch.dict(os.environ, FLOW_BOOKS=str(self.dir / "no logbook")):
            self.assertNotIn("--add-dir", Codex().argv)

    def test_X2_the_judge_reads_everything_writes_only_temporary_files_and_has_no_mcp_server(self):
        provider = Codex(allow=["Edit"], executable=self.fake({"stdout": MCP}, {"stdout": JUDGE}, {"stdout": JUDGE}), edit=False, records=Path("/w/records"))
        provider.run("THE PROMPT", self.dir, 60)
        provider.run("AGAIN", self.dir, 60)
        asked, call, again = self.calls()
        self.assertEqual((asked["argv"], Path(asked["cwd"]).resolve()), (["mcp", "list", "--json"], self.dir))       # once
        self.assertEqual(again["argv"], call["argv"])
        argv = call["argv"]
        profile = next(a for a in argv if a.startswith("permissions.subgoal.filesystem="))
        self.assertEqual(argv, [*FLAGS, "-c", 'default_permissions="subgoal"', "-c", profile, "--disable", "plugins",
                                "-c", "mcp_servers.poke.enabled=false", "-c", "mcp_servers.web-two.enabled=false", "-"])
        # the folder itself is named as read-only, or one inside a temporary folder could be written
        self.assertEqual(profile.split("=", 1)[1], '{":root"="read",":tmpdir"="write",":slash_tmp"="write",":workspace_roots"="read"}')
        self.assertNotIn("workspace-write", " ".join(argv))
        self.assertIn("cannot write in DIR", provider.describe())

    def test_X2b_a_judge_that_cannot_list_the_mcp_servers_is_not_run(self):
        for reply in ({"exit": 1, "stderr": "broken config"}, {"stdout": "not json"}):
            with self.subTest(reply):
                shutil.rmtree(self.bin)
                self.bin.mkdir()
                provider = Codex(executable=self.fake(reply), edit=False)
                with self.assertRaisesRegex(ProviderError, "mcp list"):
                    provider.run("THE PROMPT", self.dir, 60)
                self.assertEqual(len(self.calls()), 1)                      # the prompt went nowhere

    def test_X3_the_worker_s_output_becomes_a_reply(self):
        reply = parse(0, OK, "", Path("/w/project"))
        self.assertEqual((reply.text, reply.session, reply.cost_usd), ("I made app.txt say done.", CHAT, None))
        self.assertEqual(reply.tokens, 6600)                # input and output: cached input and reasoning are parts of them
        self.assertEqual(reply.trace.splitlines(), [
            "Bash cat app.txt", "failed: Bash echo out > /w/outside/o", "Write new.txt", "Edit app.txt", "Bash grep -q done app.txt && echo ok"])

    def test_X3b_the_judge_s_output_becomes_a_reply(self):
        reply = parse(0, JUDGE, "")
        self.assertEqual((reply.text.splitlines()[-1], reply.tokens), ("VERDICT: not met", 3300))
        self.assertEqual(reply.trace.splitlines(), ["Bash python3 -c 'import tempfile; tempfile.mkstemp()' && cat app.txt"])

    def test_X3c_other_tool_calls_and_warnings(self):
        item = lambda **it: {"type": "item.completed", "item": it}
        out = events({"type": "error", "message": "Reconnecting... 1/5"}, item(type="error", message="no metadata for the model"),
                     item(type="mcp_tool_call", server="poke", tool="poke", status="failed"), item(type="web_search", query="x"),
                     item(type="file_change", status="completed", changes=[{"path": "/w/old.py", "kind": "delete"}]),
                     item(type="command_execution", command="rm x", status="declined"), said("fine"), DONE)
        reply = parse(0, out, "", Path("/w"))                 # neither kind of error event ends a turn
        self.assertEqual((reply.text, reply.tokens), ("fine", 11))
        self.assertEqual(reply.trace.splitlines(), ["failed: mcp__poke__poke", "WebSearch", "deleted: Edit old.py", "denied: Bash rm x"])

    def test_X4_anything_unusable_is_a_provider_error(self):
        cases = [((1, ERROR, ""), "401 Unauthorized"),
                 ((1, "", "Error: Unknown feature flag: apps\n"), "Unknown feature flag"),
                 ((0, events(said("half")), ""), "no turn.completed"),
                 ((0, events(DONE), ""), "no final text"),
                 ((0, "", ""), "no output")]
        for args, why in cases:
            with self.subTest(why), self.assertRaisesRegex(ProviderError, why):
                parse(*args)
        ran = {"type": "item.completed", "item": {"type": "command_execution", "command": "cat key", "aggregated_output": "SECRET"}}
        with self.assertRaises(ProviderError) as caught:
            parse(1, events(ran), "")
        self.assertNotIn("SECRET", str(caught.exception))           # never the stream: it holds what tools returned

    def test_X4b_a_missing_program_and_a_call_past_its_time(self):
        with self.assertRaisesRegex(ProviderError, "is Codex on PATH"):
            Codex(executable=str(self.bin / "nothing")).run("p", self.dir, 60)
        provider = Codex(executable=self.fake({"sleep": 30, "stdout": OK}))
        with self.assertRaisesRegex(ProviderError, "no reply within"):
            provider.run("p", self.dir, 0.5)
        self.assertTrue(gone(str(self.bin)))

    def test_X5_a_continued_chat_keeps_its_sandbox_and_is_counted_once(self):
        provider = Codex(executable=self.fake({"stdout": OK}, {"stdout": RESUME}), records=Path("/w/records"))
        first = provider.run("p", self.dir, 60)
        second = provider.run("again", self.dir, 60, resume=first.session)
        self.assertEqual(self.calls()[1]["argv"], [*FLAGS, *WRITES, "--add-dir", "/w/records", "resume", CHAT, "-"])    # flags first: resume takes none
        self.assertEqual((first.tokens, second.tokens), (6600, 2200))

    def test_X5b_the_total_of_an_unknown_chat_and_a_smaller_number_are_taken_as_they_are(self):
        provider = Codex(executable=self.fake({"stdout": RESUME}, {"stdout": events(said("x"), DONE)}))
        self.assertEqual(provider.run("p", self.dir, 60, resume=CHAT).tokens, 8800)
        self.assertEqual(provider.run("p", self.dir, 60, resume=CHAT).tokens, 11)

    def test_X6_the_loop_runs_codex(self):
        self.fake({"stdout": OK, "write": {"app.txt": "done\n"}})
        code, out = self.subgoal("--check", "grep -q done app.txt")
        self.assertEqual(code, 0, out)
        self.assertIn("GOAL MET after step 1", out)
        run = json.loads(next(records_home(self.dir).glob("*/run.json")).read_text())
        self.assertTrue(run["provider"].startswith("codex exec"), run["provider"])
        self.assertEqual(run["tokens"], 6600)
        self.assertEqual(run["chats"][0]["continue"], f"codex resume {CHAT}")
        self.assertIn(str(records_home(self.dir)), self.calls()[0]["argv"])

    def test_X6b_a_codex_judge(self):
        met = events({"type": "thread.started", "thread_id": "j"}, said("It says done.\nVERDICT: met"), DONE)
        self.fake({"stdout": OK, "write": {"app.txt": "done\n"}}, {"stdout": "[]"}, {"stdout": met})
        code, out = self.subgoal("--judge")
        self.assertEqual(code, 0, out)
        self.assertIn("a judge said met", out)
        self.assertNotIn("workspace-write", self.calls()[2]["argv"])

    def test_X6c_claude_code_rules_are_refused_and_the_dry_run_shows_the_commands(self):
        self.fake({"stdout": OK})
        code, out = self.subgoal("--allow", "Bash(x)", "--dry-run")
        self.assertEqual(code, 2, out)
        self.assertIn("the codex worker may already run any command", out)
        code, out = self.subgoal("--judge", "--dry-run")
        self.assertEqual(code, 0, out)
        self.assertIn("provider: codex exec --json", out)
        self.assertIn("judge: codex exec --json", out)
        self.assertFalse((self.bin / "calls.json").exists())


if __name__ == "__main__":
    unittest.main()
