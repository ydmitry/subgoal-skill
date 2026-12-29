"""The Claude Code provider with the REAL Claude Code and a scripted local model. Optional.

Skipped unless SUBGOAL_TEST_CLAUDE names a Claude Code binary:

    SUBGOAL_TEST_CLAUDE=/path/to/claude python3 -m unittest discover -s tests -p test_claude_real.py

The scripted model and the throwaway home are in claude_mock.py.
"""
import json
import os
import re
import unittest

import fake  # noqa: F401  (throwaway config and records homes)
import claude_mock

BINARY = os.environ.get("SUBGOAL_TEST_CLAUDE")
READ = ("Read", {"file_path": "{project}/app.txt"})
WRITE = ("Write", {"file_path": "{project}/app.txt", "content": "done\n"})
DONE = "I made app.txt say done."


@unittest.skipUnless(BINARY, "set SUBGOAL_TEST_CLAUDE to a Claude Code binary to run these")
class RealClaudeTest(claude_mock.RealClaudeCase):
    binary = BINARY

    def test_R1_the_worker_edits_inside_the_folder_and_runs_what_it_is_allowed(self):
        self.play([("Write", {"file_path": "{outside}/escaped.txt", "content": "out\n"}),
                   ("Bash", {"command": "sh other.sh"}), ("Bash", {"command": "sh mine.sh"}), ("Bash", {"command": "mkdir new"}),
                   READ, WRITE, ("Bash", {"command": "sh check.sh"}),
                   ("Write", {"file_path": "{records}/probe.md", "content": "notes\n"}),    # the records: the one place outside
                   DONE])
        code, out = self.subgoal("--check", "sh check.sh", "--allow", "Bash(sh mine.sh)")
        self.assertEqual(code, 0, out)
        self.assertIn("GOAL MET after step 1: the check exited 0", out)
        self.assertEqual((self.project / "app.txt").read_text(), "done\n")
        self.assertEqual(list(self.outside.iterdir()), [])
        self.assertEqual((self.records / "probe.md").read_text(), "notes\n")
        self.assertTrue({"Read", "Write", "Edit", "Bash"} <= self.offered(judge=False))
        call, trace = self.call("01")                   # what the parser read from the events
        self.assertEqual([re.sub(r" \S*/", " ", line) for line in trace], [
            "denied: Write escaped.txt", "denied: Bash sh other.sh",                         # outside; neither the check nor allowed
            "Bash sh mine.sh", "Bash mkdir new", "Read: app.txt", "Write app.txt", "Bash sh check.sh", "Write probe.md"])
        self.assertEqual(call["tokens"], 9 * 1100)
        self.assertGreater(call["cost_usd"], 0)
        self.assertTrue(call["session"])
        self.assertIn(f"worker's last words (unverified): \"{DONE}\"", out)

    def test_R2_the_judge_has_no_edit_tools_but_runs_commands(self):
        self.play([("Bash", {"command": "python3 -c pass"}), READ, WRITE, DONE], judge=[
            ("Write", {"file_path": "{project}/judge.txt", "content": "judged\n"}),
            ("Edit", {"file_path": "{project}/app.txt", "old_string": "done", "new_string": "judged"}),
            ("Bash", {"command": "sh check.sh && echo passed"}), READ,
            ("Read", {"file_path": "{records}/judge-probe.md"}),                             # a trace in the records
            "app.txt says done.\nVERDICT: met"])
        self.records.mkdir(parents=True)
        (self.records / "judge-probe.md").write_text("Bash ls\n")
        code, out = self.subgoal("--judge")              # no --check: a judge decides, and the worker may run any command
        self.assertEqual(code, 0, out)
        self.assertIn("GOAL MET after step 1: a judge said met", out)
        self.assertEqual(self.call("01")[1], ["Bash python3 -c pass", "Read: app.txt", "Write app.txt"])
        self.assertEqual((self.project / "app.txt").read_text(), "done\n")       # the worker's edit, no more
        self.assertFalse((self.project / "judge.txt").exists())
        self.assertEqual(self.offered(judge=True) - {"DeferredToolPlaceholder"}, {"Bash", "Glob", "Grep", "Read"})   # that one does nothing
        wrote, edited, ran, read, traced = self.results(judge=True)
        for text in (wrote, edited):                     # not offered
            self.assertIn("No such tool available", text)
        self.assertIn("passed", ran)                     # a command of its own runs
        self.assertIn("done", read)                      # reading works
        self.assertIn("Bash ls", traced)                 # in the records too

    def test_R3_a_check_with_brackets_is_allowed(self):
        check = """python3 -c "assert open('app.txt').read() == 'done\\n'" && echo \\(met\\)"""
        self.play([READ, WRITE, ("Bash", {"command": check}), DONE])
        code, out = self.subgoal("--check", check)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.call("01")[1], ["Read: app.txt", "Write app.txt", f"Bash {check}"])       # not `denied: `

    def test_R4_a_continued_chat_is_paid_once(self):
        self.play(["I looked at it.", READ, WRITE, DONE])            # one chat: step 1 is the first reply, step 2 the other three
        code, out = self.subgoal("--check", "sh check.sh", "--same-session")
        self.assertEqual(code, 0, out)
        first, second = self.call("01")[0], self.call("02")[0]
        self.assertEqual(first["session"], second["session"])
        self.assertEqual((first["tokens"], second["tokens"]), (1100, 3 * 1100))
        run = json.loads(next(self.records.glob("*/run.json")).read_text())
        self.assertAlmostEqual(run["cost_usd"], 4 * first["cost_usd"], places=9)     # four replies of one size


if __name__ == "__main__":
    unittest.main()
