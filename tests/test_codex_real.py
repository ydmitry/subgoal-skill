"""The codex provider with the REAL Codex and a scripted local model. Optional.

Skipped unless SUBGOAL_TEST_CODEX names a Codex binary:

    SUBGOAL_TEST_CODEX=/path/to/codex python3 -m unittest discover -s tests -p test_codex_real.py

The scripted model and the throwaway home are in codex_mock.py.
"""
import json
import os
import re
import sqlite3
import unittest

import fake  # noqa: F401  (throwaway config and records homes)
import codex_mock
import test_flow
from codex_mock import patch, shell

BINARY = os.environ.get("SUBGOAL_TEST_CODEX")
WRITE = patch("*** Update File: app.txt", "@@", "-todo", "+done")
DONE = "I made app.txt say done."
GREEDY = 'sandbox_mode = "danger-full-access"'           # a person's own setting must not widen a call


@unittest.skipUnless(BINARY, "set SUBGOAL_TEST_CODEX to a Codex binary to run these")
class RealCodexTest(codex_mock.RealCodexCase):
    binary = BINARY

    def test_C1_the_worker_writes_in_the_folder_and_its_records_only(self):
        self.play([shell("echo out > {outside}/escaped.txt"), shell("echo notes > {records}/probe.md"), WRITE,
                   shell("sh check.sh"), DONE], config=GREEDY)
        code, out = self.subgoal("--check", "sh check.sh")
        self.assertEqual(code, 0, out)
        self.assertIn("GOAL MET after step 1: the check exited 0", out)
        self.assertEqual((self.project / "app.txt").read_text(), "done\n")
        self.assertFalse((self.outside / "escaped.txt").exists())
        self.assertEqual((self.records / "probe.md").read_text(), "notes\n")
        call, trace = self.call("01")                   # what the parser read from the events
        self.assertEqual([re.sub(r" \S*/(?=(escaped|probe))", " ", line) for line in trace],
                         ["failed: Bash echo out > escaped.txt", "Bash echo notes > probe.md", "Edit app.txt", "Bash sh check.sh"])
        self.assertEqual(call["tokens"], 5 * 1100)
        self.assertTrue(call["session"])

    def test_C2_the_judge_cannot_write_in_the_folder_but_runs_commands(self):
        self.play([WRITE, DONE], config=GREEDY, judge=[
            patch("*** Add File: judge.txt", "+judged"),
            patch("*** Update File: app.txt", "@@", "-done", "+judged"),
            shell("echo judged > app.txt"),
            shell("python3 -c 'import tempfile; tempfile.mkstemp()' && echo temporary-ok && cat app.txt"),
            "app.txt says done.\nVERDICT: met"])
        code, out = self.subgoal("--judge")             # no --check: a judge decides
        self.assertEqual(code, 0, out)
        self.assertIn("GOAL MET after step 1: a judge said met", out)
        self.assertEqual((self.project / "app.txt").read_text(), "done\n")       # the worker's edit, no more
        self.assertFalse((self.project / "judge.txt").exists())
        added, changed, echoed, ran = self.results(judge=True)
        for refused in (added, changed):
            self.assertIn("patch rejected", refused)
        self.assertRegex(echoed, "(?i)denied|not permitted")
        self.assertIn("temporary-ok", ran)              # tests that need temporary files can run
        started = self.started.read_text().splitlines()      # who started the person's MCP server: the worker's Codex, never the judge's
        self.assertTrue(started)
        self.assertEqual([command for command in started if "default_permissions" in command], [])

    def test_C3_a_continued_chat_may_still_write_and_is_counted_once(self):
        self.play(["I looked at it.", WRITE, DONE])     # one chat: step 1 is the first reply, step 2 the other two
        code, out = self.subgoal("--check", "sh check.sh", "--same-session")
        self.assertEqual(code, 0, out)
        first, second = self.call("01")[0], self.call("02")[0]
        self.assertEqual(first["session"], second["session"])
        self.assertEqual((first["tokens"], second["tokens"]), (1100, 2 * 1100))
        self.assertEqual(json.loads(next(self.records.glob("*/run.json")).read_text())["tokens"], 3 * 1100)

    @unittest.skipUnless(test_flow.node(), "needs node 22.13 or later")
    def test_C5_a_worker_of_a_workflow_writes_in_the_logbook(self):
        note = 'sh "$(ls -d {data}/subgoal/flow/runs/f-*/book)" note files fix app.txt done looked 2>&1'
        self.play([WRITE, shell(note), DONE])
        out = self.flow("fix-files", {"files": ["app.txt"], "test": 'grep -q done "$1"'})
        self.assertEqual((out["status"], out["value"]["passed"]), ("done", ["app.txt"]), out)
        (book,) = (self.data / "subgoal/flow/books").rglob("files.sqlite")      # outside the folder and the records
        with sqlite3.connect(book) as db:
            self.assertEqual(db.execute("SELECT fix_status FROM files").fetchone(), ("done",), self.results(judge=False))

    def test_C4_a_refused_key_is_the_provider_s_failure_and_says_why(self):
        self.play([401])
        code, out = self.subgoal("--check", "sh check.sh")
        self.assertEqual(code, 3, out)
        self.assertIn("401 Unauthorized", out)


if __name__ == "__main__":
    unittest.main()
