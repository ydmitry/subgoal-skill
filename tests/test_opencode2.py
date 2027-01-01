"""The opencode2 provider: its command line, environment, config, parsing, and the CLI. No model calls.

fixtures/opencode2_*.jsonl are real outputs of `opencode run --standalone --format json`
(opencode 2.1.4) against a scripted local model (see test_opencode2_real.py), with temp paths
renamed. opencode 2.1.4 stops reading events once the session is idle, so the last step's
step_finish (its tokens and cost) is usually missing:
ok         the worker: a write outside the folder (denied), a read, a write, then its text
judge      the judge: write, edit and patch (not offered), `cat /etc/hosts` (denied), then a
           command of its own, a read and `git status` (allowed), then its verdict
error      the model answered HTTP 400
The `opencode2` these tests start is a fake: a Python script that records how it was called.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from fake import fake_opencode, gone, opencode_match
from subgoal.cli import main
from subgoal.loop import records_home
from subgoal.opencode2 import AGENT, JUDGE_RULES, WORKER_RULES, OpenCode2
from subgoal.opencode import parse
from test_opencode import step, tool
from subgoal.provider import ProviderError

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = Path(__file__).parent / "fixtures"
OK, JUDGE, ERROR = ((FIXTURES / f"opencode2_{name}.jsonl").read_text() for name in ("ok", "judge", "error"))
FLAGS = ["run", "--standalone", "--format", "json", "--agent", AGENT]
BASE = {"action": "*", "resource": "*", "effect": "allow"}    # opencode 2's base policy (docs: Permissions)


def decide(action, resource, rules=JUDGE_RULES):
    """opencode 2's own rule (docs: Permissions): the last rule that matches both wins."""
    return [r["effect"] for r in rules
            if opencode_match(action, r["action"]) and opencode_match(resource, r["resource"])][-1]


class OpenCode2Test(unittest.TestCase):
    def setUp(self):
        self.bin, self.dir = Path(tempfile.mkdtemp()), Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.bin)
        self.addCleanup(shutil.rmtree, self.dir)
        (self.dir / "app.txt").write_text("todo\n")

    def fake(self, replies):
        return fake_opencode(self.bin, "opencode2", replies)

    def all_calls(self):
        return json.loads((self.bin / "calls.json").read_text())

    def calls(self):
        """The fake's calls that carry a prompt: each instance also asks for --version once."""
        return [call for call in self.all_calls() if call["argv"] != ["--version"]]

    def subgoal(self, *argv):
        """`python -m subgoal --provider opencode2` with only the fake on PATH, and a $PWD that is not DIR."""
        env = dict(os.environ, PATH=os.pathsep.join([str(self.bin), "/usr/bin", "/bin"]), PWD=str(ROOT))
        done = subprocess.run([sys.executable, "-m", "subgoal", "--provider", "opencode2", "--dir", str(self.dir),
                               "--goal", "Make app.txt say done.", "--max-iterations", "1", *argv],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        return done.returncode, done.stdout + done.stderr

    def test_P1_worker_argv_and_environment(self):
        provider = OpenCode2(model="mock/scripted", allow=["Bash(make test)"], executable=self.fake([{"stdout": OK}]))
        with mock.patch.dict(os.environ, PWD=str(ROOT)):        # the caller's folder, not DIR
            provider.run("THE PROMPT", self.dir, 60)
        (call,) = self.calls()
        self.assertEqual(call["argv"], [*FLAGS, "--model", "mock/scripted"])
        self.assertEqual((call["stdin"], Path(call["cwd"]).resolve()), ("THE PROMPT", self.dir.resolve()))
        self.assertNotIn("PWD", call["env"])                 # else opencode would work in the caller's folder
        self.assertNotIn("OPENCODE_DISABLE_PROJECT_CONFIG", call["env"])
        self.assertEqual(json.loads(call["env"]["OPENCODE_CONFIG_CONTENT"]),
                         {"agents": {AGENT: {"mode": "primary", "permissions": WORKER_RULES}}})
        self.assertEqual(decide("external_directory", "/tmp/elsewhere/*", WORKER_RULES), "deny")
        for command in ("ls", "grep -q done app.txt", "python3 -m unittest -q tests/test_app.py", "./check.sh",
                        "git diff HEAD~1..HEAD", "make test > build.log"):
            self.assertEqual(decide("shell", command, [BASE, *WORKER_RULES]), "allow", command)
        for command in ("cat /etc/hosts", "touch /tmp/x-outside", "echo x > /tmp/x", "echo x >/tmp/x",
                        "cp app.txt ../x", "cat ~/.ssh/config", "git diff --output=/tmp/x", 'cat "/etc/hosts"',
                        "cat '/etc/hosts'"):
            self.assertEqual(decide("shell", command, WORKER_RULES), "deny", command)
        self.assertNotIn("--model", OpenCode2().argv)
        for unsafe in ("--continue", "--session", "--fork", "--auto", "--server", "--yolo", "dangerously",
                       "Bash(make test)"):
            self.assertNotIn(unsafe, " ".join(provider.argv) + provider.describe())
        self.assertNotIn("no edit tools", provider.describe())
        self.assertIn("(run in DIR, prompt on stdin)", provider.describe())

    def test_P1b_judge_argv_and_rules(self):
        provider = OpenCode2(allow=["Edit"], executable=self.fake([{"stdout": JUDGE}]), edit=False)
        provider.run("THE PROMPT", self.dir, 60)
        (call,) = self.calls()
        self.assertEqual(call["argv"], FLAGS)
        self.assertEqual(call["env"]["OPENCODE_DISABLE_PROJECT_CONFIG"], "1")    # no plugins from DIR
        self.assertEqual(json.loads(call["env"]["OPENCODE_CONFIG_CONTENT"])["agents"][AGENT]["permissions"],
                         JUDGE_RULES)
        self.assertEqual(JUDGE_RULES[0], {"action": "*", "resource": "*", "effect": "deny"})
        for action in ("edit", "write", "patch", "apply_patch", "execute", "subagent", "skill", "webfetch",
                       "websearch", "question", "external_directory", "a_mcp_tool"):
            self.assertEqual(decide(action, "app.txt"), "deny", action)      # no edit tool, nothing else
        for action in ("read", "glob", "grep"):
            self.assertEqual(decide(action, "app.txt"), "allow", action)
        for command in ("git status", "git diff HEAD~1", "python3 -m unittest -q", "npm test", "./check.sh",
                        "node build.js", "grep -c done app.txt", "make test > build.log"):
            self.assertEqual(decide("shell", command), "allow", command)     # it may run commands
        for command in ("cat /etc/hosts", "echo x > /tmp/x", "cp app.txt ../x", "cat ~/.ssh/config"):
            self.assertEqual(decide("shell", command), "deny", command)      # under the worker's path rule
        self.assertIn("no edit tools: it may run commands", provider.describe())
        self.assertNotIn("Edit", " ".join(provider.argv))                   # the caller's rules never widen it

    def test_P2_parse_real_output(self):
        reply = parse(0, OK, "")
        self.assertEqual(reply.text, "I made app.txt say done.")
        self.assertEqual(reply.tokens, 3 * 110)              # four steps, the last one's tokens not reported
        self.assertIsNone(reply.cost_usd)                    # the mock model has no price: unknown, not $0
        self.assertTrue(reply.session.startswith("ses_"))
        judged = parse(0, JUDGE, "")
        self.assertEqual((judged.text, judged.tokens), ("app.txt says done.\nVERDICT: met", 7 * 110))
        self.assertEqual(reply.trace, "failed: Write /tmp/outside/escaped.txt\nRead: app.txt\nWrite app.txt")
        self.assertEqual(judged.trace.splitlines(), [                       # opencode 2's names: path, shell, patch
            "failed: Write app.txt", "failed: Edit app.txt", "failed: Edit judge.txt", "failed: Bash cat /etc/hosts",
            "Bash grep -q done app.txt && echo passed", "Read: app.txt", "Bash git status --short"])

    def test_P3_error_event(self):
        with self.assertRaisesRegex(ProviderError, r"exit 1\): scripted failure$"):
            parse(1, ERROR, "")

    def test_P4_failures(self):
        with self.assertRaisesRegex(ProviderError, "no-such-opencode not found"):
            OpenCode2(executable="no-such-opencode").run("hi", self.dir, 5)
        provider = OpenCode2(executable=self.fake([{"stderr": "Error: Agent not found", "exit": 1}]))
        with self.assertRaisesRegex(ProviderError, r"exit 1\): Error: Agent not found"):
            provider.run("hi", self.dir, 30)

    def test_P4a_paths_in_the_folder(self):
        """opencode 2's `path` inside the folder reads relative to it; run() passes its folder."""
        root = self.dir.resolve()
        calls = tool("write", {"path": f"{root}/app.txt"}) + tool("read", {"path": "/elsewhere/b.txt"}, "error")
        calls += tool("read", {"path": f"{root}/c.txt"}, "error")                        # a marked read keeps its path
        provider = OpenCode2(executable=self.fake([{"stdout": calls + step("Done.")}]))
        self.assertEqual(provider.run("p", root, 30).trace.splitlines(), ["Write app.txt", "failed: Read /elsewhere/b.txt",
                                                                         "failed: Read c.txt"])

    def test_P4b_which_opencode(self):
        path = os.pathsep.join([str(self.bin), "/usr/bin", "/bin"])
        fake_opencode(self.bin, "opencode", [{"stdout": OK}])
        with mock.patch.dict(os.environ, PATH=path):
            provider = OpenCode2()                           # opencode 2 under its plain name
            provider.run("hi", self.dir, 30)
            self.assertEqual([(c["name"], c["argv"][0]) for c in self.all_calls()],
                             [("opencode", "--version"), ("opencode", "run")])
            self.fake([{"stdout": OK}])
            self.assertEqual(OpenCode2().executable, "opencode2")              # the installer's name first
            self.assertEqual(OpenCode2(executable="opencode").executable, "opencode")
        self.assertIn(" opencode2 run ", OpenCode2(executable="opencode2").describe())

    def test_P4c_opencode_1_is_refused_before_a_prompt(self):
        provider = OpenCode2(executable=fake_opencode(self.bin, "opencode", [{"stdout": OK}], version="1.19.3\n"),
                             edit=False)
        with self.assertRaisesRegex(ProviderError, r"is opencode 1\.19\.3, not opencode 2: for opencode 1\.x "
                                                   r"use --provider opencode$"):
            provider.run("You are a reviewer.", self.dir, 30)
        (call,) = self.all_calls()                           # the --version call, and no prompt
        self.assertEqual((call["argv"], call["stdin"]), (["--version"], ""))
        self.assertEqual(Path(call["cwd"]).resolve(), self.dir.resolve())

    def test_P4d_no_version_no_call(self):
        for version in ("opencode, an agent\n", "", None, "opencode v2\n", "2.1.4 and more\n"):
            fake = fake_opencode(self.bin, "opencode2", [{"stdout": OK}], version=version)
            with self.subTest(version=version), self.assertRaisesRegex(ProviderError, "gave no opencode version"):
                OpenCode2(executable=fake).run("hi", self.dir, 30)
        self.assertEqual(self.calls(), [])

    def test_P4e_version_once_per_instance(self):
        provider = OpenCode2(executable=self.fake([{"stdout": OK}, {"stdout": OK}]))
        provider.run("one", self.dir, 30)
        provider.run("two", self.dir, 30)
        self.assertEqual([c["argv"][0] for c in self.all_calls()], ["--version", "run", "run"])
        self.assertEqual(provider.version, "opencode v2.1.4")

    def test_P5_timeout_stops_the_child(self):
        provider = OpenCode2(executable=self.fake([{"sleep": 30}]))
        start = time.monotonic()
        with self.assertRaisesRegex(ProviderError, "no reply within"):
            provider.run("hi", self.dir, 0.5)
        self.assertLess(time.monotonic() - start, 10)    # the child sleeps 30 s: stopped, with room for a busy machine
        self.assertTrue(gone(str(self.bin)))

    def test_P6_cli_with_a_check(self):
        self.fake([{"write": {"app.txt": "done\n"}, "stdout": OK}])
        code, out = self.subgoal("--check", "grep -q done app.txt")
        self.assertEqual(code, 0, out)
        self.assertIn("GOAL MET after step 1: the check exited 0", out)
        self.assertIn("tokens    330 (", out)
        (call,) = self.calls()
        self.assertIn("grep -q done app.txt", call["stdin"])
        self.assertEqual(Path(call["cwd"]).resolve(), self.dir.resolve())
        self.assertNotIn("PWD", call["env"])

    def test_P7_cli_with_a_judge(self):
        self.fake([{"write": {"app.txt": "done\n"}, "stdout": OK}, {"stdout": JUDGE}])
        code, out = self.subgoal("--judge", "--no-plan")
        self.assertEqual(code, 0, out)                       # the recorded judge said met
        self.assertIn("GOAL MET after step 1: a judge said met", out)
        self.assertIn("app.txt says done.", out)            # the judge's reasons, from its real reply
        worker, judge = self.calls()
        self.assertTrue(judge["stdin"].startswith("You are a reviewer"))
        self.assertEqual(judge["env"]["OPENCODE_DISABLE_PROJECT_CONFIG"], "1")
        self.assertNotIn("OPENCODE_DISABLE_PROJECT_CONFIG", worker["env"])
        for call, rules in ((worker, WORKER_RULES), (judge, JUDGE_RULES)):
            got = json.loads(call["env"]["OPENCODE_CONFIG_CONTENT"])["agents"][AGENT]["permissions"]
            self.assertEqual(got[:-1], rules)
            records = records_home(self.dir.resolve())                # file tools reach the folder's records, and nothing else outside
            self.assertEqual(decide("external_directory", f"{records}/20261113-090000/notes.md", got), "allow")
            self.assertEqual(decide("external_directory", "/tmp/elsewhere/x", got), "deny")
            self.assertEqual(decide("shell", f"cat {records}/x", got), "deny")

    def test_P8_cli_surface(self):
        def cli(*argv):
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(io.StringIO()):
                try:
                    return main(list(argv)), out.getvalue()
                except SystemExit as stop:
                    return stop.code, out.getvalue()
        here = ["--dir", str(self.dir), "--goal", "g", "--provider", "opencode2"]
        code, out = cli(*here, "--judge", "--dry-run", "--model", "mock/scripted")
        self.assertEqual(code, 0)
        self.assertIn(f"provider: {OpenCode2(model='mock/scripted', records=records_home(self.dir.resolve())).describe()}\n", out)
        self.assertIn(f"judge: {OpenCode2(model='mock/scripted', edit=False, records=records_home(self.dir.resolve())).describe()}\n", out)
        self.assertEqual(cli(*here, "--check", "true", "--allow", "Edit")[0], 2)    # Claude Code rules
        self.assertEqual(list(self.dir.iterdir()), [self.dir / "app.txt"])
        shown = subprocess.run([sys.executable, "-m", "subgoal", "--help"], cwd=ROOT, capture_output=True, text=True)
        self.assertIn("{claude-code,codex,opencode,opencode2}", shown.stdout)


if __name__ == "__main__":
    unittest.main()
