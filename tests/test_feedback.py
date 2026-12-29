"""--feedback: a follow-up of a recorded run, through the real command line. The agent is a FakeProvider, the checks are tiny
commands. What a follow-up ends as, and what it says about the feedback itself:

    the run has                                          ends as      feedback_tested   tests
    no check, no judge                                   unchecked    no                F9
    a check that passes now (it only guards)             unchecked    no                F10, F11
    a check that was failing already                     goal_met     no                F12
    a check that fails only now, or a new one            goal_met     check             F13
    a judge                                              goal_met     judge             F15
"""
import hashlib
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from fake import FakeProvider, allowed, edit, fail, judges, say
from subgoal.claude_code import ClaudeCode
from subgoal.cli import main
from subgoal.loop import records_home
from subgoal.provider import ProviderError

PY = shlex.quote(sys.executable)
DONE = f"{PY} -c \"exit('done' not in open('app.py').read())\""
ALIAS = f"{PY} -c \"exit('alias' not in open('app.py').read())\""


class FeedbackTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.dir)
        self.records = records_home(self.dir)
        (self.dir / "app.py").write_text("todo\n")
        (self.dir / "tests").mkdir()
        (self.dir / "tests" / "t.sh").write_text("grep -q done app.py\n")

    def go(self, *argv, steps=(), judge=()):
        """main() with these flags; the worker plays `steps`, the judge plays `judge`. -> exit code, what it printed"""
        self.worker, self.judge, self.built = FakeProvider(steps), FakeProvider(judge), []

        def run(provider, *args, **kwargs):
            self.built.append(provider)
            return (self.worker if provider.edit else self.judge).run(*args, **kwargs)
        out = io.StringIO()
        with mock.patch.object(ClaudeCode, "run", run), redirect_stdout(out), redirect_stderr(out):
            try:
                return main(["--dir", str(self.dir), *argv]), out.getvalue()
            except SystemExit as stop:
                return stop.code, out.getvalue()

    def runs(self):
        return sorted(p for p in self.records.iterdir() if p.is_dir()) if self.records.exists() else []

    def record(self, n=-1):
        return json.loads((self.runs()[n] / "run.json").read_text())

    def change(self, **values):
        path = self.runs()[-1] / "run.json"
        path.write_text(json.dumps(json.loads(path.read_text()) | values))

    def test_F1_the_record_holds_the_options(self):
        self.go("--goal", "g", "--check", DONE, "--protect", "tests", "--model", "haiku", steps=[edit("app.py", "done\n")])
        options = self.record()["options"]
        self.assertEqual((options["check"], options["protect"], options["model"]), (DONE, ["tests"], "haiku"))
        self.assertFalse({"goal", "goal_file", "dir", "plan", "dry_run", "feedback", "run"} & set(options))

    def test_F2_the_record_holds_the_hashes_and_the_pid(self):
        self.go("--goal", "g", "--protect", "tests", steps=[say()])
        self.assertEqual(self.record()["pid"], os.getpid())
        self.assertEqual(list(self.record()["guarded"]), ["tests"])

    def test_F3_saved_flags_come_back_and_typed_ones_win(self):
        self.go("--goal", "g", "--check", DONE, "--protect", "tests", "--allow", "Bash(ls)", "--model", "haiku", "--max-minutes", "7",
                steps=[edit("app.py", "done\n")])
        for model in ("sonnet", "opus"):
            code, out = self.go("--feedback", "more", "--model", model, "--protect", "tests", steps=[say()])
            self.assertEqual(code, 0, out)
            options = self.record()["options"]
            self.assertEqual((options["model"], options["max_minutes"], options["check"]), (model, 7, DONE))
            self.assertEqual((options["protect"], options["allow"]), (["tests"], ["Bash(ls)"]))      # no repeats, round after round
        self.assertEqual(allowed(self.built[0].argv), [f"Bash({DONE})", "Bash(ls)"])
        self.assertIn(f"check {DONE}", out)                     # what came from the record is said before anything runs
        self.assertLess(out.index("Bash(ls)"), out.index("subgoal: DONE"))

    def test_F3b_a_follow_up_is_as_limited_as_its_run(self):
        self.go("--goal", "g", "--allow", "Bash(ls)", "--only-allow", steps=[say()])
        self.assertEqual(self.go("--feedback", "more", steps=[say()])[0], 0)
        self.assertEqual(allowed(self.built[0].argv), ["Bash(ls)"])

    def test_F4_the_newest_run_with_a_step_is_taken_and_run_names_another(self):
        self.go("--goal", "FIRST", steps=[say()])
        self.go("--goal", "SECOND", steps=[say()])
        first = self.runs()[0].name
        self.go("--feedback", "x", steps=[say()])
        self.assertIn("SECOND", self.worker.prompts[0])
        self.go("--feedback", "x", "--run", first, steps=[say()])
        self.assertIn("FIRST", self.worker.prompts[0])
        self.assertEqual(self.record()["follows"], str(self.records / first))
        self.assertEqual(self.go("--goal", "g", "--run", first)[0], 2)
        self.assertEqual(self.go("--feedback", "x", "--run", "nope")[0], 2)

    def test_F5_refused_with_exit_2(self):
        def refused(why, *argv):
            code, out = self.go("--feedback", *argv)
            self.assertEqual(code, 2)
            self.assertIn(why, out)
        refused("no earlier run", "x")
        self.go("--goal", "g", steps=[say()])
        refused("--feedback is empty", "  ")
        refused("not allowed with", "x", "--goal", "g")
        self.change(status="running")                           # this very process is alive
        refused("still running", "x")
        record = self.record()
        del record["options"]
        (self.runs()[-1] / "run.json").write_text(json.dumps(record | {"status": "ended"}))
        refused("start a normal run", "x")
        self.assertEqual(len(self.runs()), 1)

    def test_F6_a_killed_run_can_be_followed(self):
        def killed(workdir):                                    # as after kill -9: the record is what was saved before the call
            self.saved = json.loads((self.runs()[-1] / "run.json").read_text())
            return say()(workdir)
        self.go("--goal", "KILLED", steps=[killed])
        self.assertEqual((self.saved["status"], self.saved["steps"]), ("running", 1))
        gone = subprocess.Popen(["true"])
        gone.wait()
        self.change(**self.saved | {"pid": gone.pid})
        code, out = self.go("--feedback", "go on", steps=[say()])
        self.assertEqual(code, 0, out)
        self.assertIn("KILLED", self.worker.prompts[0])

    def test_F7_a_changed_protected_file_is_refused_until_named_again(self):
        self.go("--goal", "g", "--check", DONE, "--protect", "tests", steps=[edit("tests/t.sh", "true\n")])
        self.assertEqual(self.record()["stop_reason"], "protected_file_changed")
        code, out = self.go("--feedback", "x")
        self.assertEqual(code, 2)
        self.assertIn("tests", out)
        self.assertEqual(self.go("--feedback", "x", "--protect", "app.py")[0], 2)
        self.assertEqual(self.go("--feedback", "x", "--protect", "tests/", steps=[edit("app.py", "done\n")])[0], 0)
        (self.dir / "tests" / "new.sh").write_text("grep -q alias app.py\n")        # a test the user adds
        self.assertEqual(self.go("--feedback", "x")[0], 2)

    def test_F7b_what_the_check_did_in_a_protected_folder_does_not_stop_a_follow_up(self):
        for check in ("echo ok > tests/log; ", "grep -q done app.py && rm -f tests/received || touch tests/received; "):     # it leaves a file; only while it fails
            (self.dir / "app.py").write_text("todo\n")
            self.assertEqual(self.go("--goal", "g", "--check", check + DONE, "--protect", "tests", steps=[edit("app.py", "done\n")])[0], 0, check)
            code, out = self.go("--feedback", "x", steps=[say()])
            self.assertEqual((code, self.record()["stop_reason"]), (0, "unchecked"), out)

    def test_F8_a_second_feedback_keeps_the_first(self):
        self.go("--goal", "THE-GOAL", steps=[say()])
        self.go("--feedback", "FEEDBACK-ONE", steps=[say()])
        self.go("--feedback", "FEEDBACK-TWO", steps=[say()])
        prompt = self.worker.prompts[0]
        places = [prompt.index(x) for x in ("THE-GOAL", "FEEDBACK-ONE", "FEEDBACK-TWO")]
        self.assertEqual(places, sorted(places))
        self.assertEqual(prompt.count("FEEDBACK FROM THE USER"), 2)

    def test_F9_no_check_runs_one_step_with_the_earlier_words(self):
        self.go("--goal", "g", steps=[say("WORDS-ONE")])
        self.assertNotIn("NOTES", self.worker.prompts[0])                   # a normal run's prompt is as it was
        self.go("--feedback", "x", steps=[say("WORDS-TWO")])
        self.assertIn("WORDS-ONE", self.worker.prompts[0])
        code, out = self.go("--feedback", "y", steps=[say()])
        self.assertIn("WORDS-ONE", self.worker.prompts[0])
        self.assertIn("WORDS-TWO", self.worker.prompts[0])
        self.assertEqual((code, self.record()["stop_reason"], self.record()["feedback_tested"]), (0, "unchecked", "no"))
        self.assertIn("feedback  not tested", out)

    def test_F10_a_passing_check_lets_the_step_run_and_ends_unchecked(self):
        self.go("--goal", "g", "--check", DONE, steps=[edit("app.py", "done\n")])
        self.assertIsNone(self.record()["feedback_tested"])                 # not a follow-up
        code, out = self.go("--feedback", "add an alias", steps=[edit("app.py", "done alias\n")])
        self.assertEqual((code, self.record()["stop_reason"], self.record()["feedback_tested"]), (0, "unchecked", "no"))
        self.assertNotIn("GOAL MET", out)
        self.assertIn("says nothing about the feedback", out)
        self.assertIn("passed before this follow-up", self.worker.prompts[0])
        self.assertNotIn("The goal counts as met only when", self.worker.prompts[0])

    def test_F10b_a_follow_up_cut_off_by_the_time_limit_is_not_done(self):
        def cut_off(workdir):
            time.sleep(0.3)
            raise ProviderError("no reply within 0s")
        self.go("--goal", "g", "--check", DONE, steps=[edit("app.py", "done\n")])
        code, out = self.go("--feedback", "add an alias", "--max-minutes", "0.005", steps=[cut_off])
        self.assertEqual((code, self.record()["stop_reason"]), (1, "out_of_time"))      # the check still passes, as it did before the feedback
        self.assertIn("no reply within 0s", out)

    def test_F11_feedback_that_breaks_the_check_gets_another_step(self):
        self.go("--goal", "g", "--check", DONE, steps=[edit("app.py", "done\n")])
        self.go("--feedback", "x", steps=[edit("app.py", "alias\n"), edit("app.py", "done alias\n")])
        self.assertEqual((self.record()["stop_reason"], self.record()["steps"]), ("unchecked", 2))
        self.assertIn("LAST CHECK (after step 1, exit code 1", self.worker.prompts[1])
        code, _ = self.go("--feedback", "x", "--max-iterations", "2", steps=[edit("app.py", "alias\n"), say()])
        self.assertEqual((code, self.record()["stop_reason"], self.record()["feedback_tested"]), (1, "out_of_iterations", "no"))

    def test_F12_a_check_that_was_failing_already_does_not_test_the_feedback(self):
        self.go("--goal", "g", "--check", DONE, "--max-iterations", "1", steps=[say()])
        code, out = self.go("--feedback", "use the other API", steps=[edit("app.py", "done\n")])
        self.assertEqual((code, self.record()["stop_reason"], self.record()["feedback_tested"]), (0, "goal_met", "no"))
        self.assertIn("feedback  not tested", out)

    def test_F13_a_check_that_fails_only_now_tests_the_feedback(self):
        self.go("--goal", "g", "--check", "for t in tests/*; do sh $t || exit 1; done", "--protect", "tests", steps=[edit("app.py", "done\n")])
        (self.dir / "tests" / "u.sh").write_text("grep -q alias app.py\n")
        code, out = self.go("--feedback", "add an alias", "--protect", "tests", steps=[edit("app.py", "done alias\n")])
        self.assertEqual((code, self.record()["stop_reason"], self.record()["feedback_tested"]), (0, "goal_met", "check"))
        self.assertIn("feedback  tested by the check", out)
        self.assertIn("The goal counts as met only when", self.worker.prompts[0])
        self.go("--feedback", "and an end", "--check", "grep -q end app.py", steps=[edit("app.py", "done alias end\n")])
        self.assertEqual(self.record()["feedback_tested"], "check")

    def test_F14_a_new_check_that_already_passes_is_refused(self):
        self.go("--goal", "g", "--check", DONE, steps=[edit("app.py", "done\n")])
        self.assertEqual(self.go("--feedback", "BAD", "--check", "true")[0], 2)
        self.go("--feedback", "GOOD", steps=[say()])                        # follows the run before the refused one
        self.assertNotIn("BAD", self.worker.prompts[0])
        self.assertEqual(self.record()["check"], DONE)

    def test_F15_the_judge_reads_the_feedback(self):
        self.go("--goal", "g", "--judge", "--max-iterations", "1", steps=[say()], judge=[judges(False, "THE-REASONS")])
        code, out = self.go("--feedback", "ADD-AN-ALIAS", steps=[say()], judge=[judges(True)])
        self.assertEqual((code, self.record()["stop_reason"], self.record()["feedback_tested"]), (0, "goal_met", "judge"))
        self.assertIn("ADD-AN-ALIAS", self.judge.prompts[0])
        self.assertIn("THE-REASONS", self.worker.prompts[0])
        self.assertNotIn("this is the first step", self.worker.prompts[0])
        self.go("--feedback", "x", "--check", "true", steps=[say()], judge=[judges(True)])
        self.assertEqual(self.record()["feedback_tested"], "judge")         # the check passed before: only the judge spoke on it

    def test_F16_the_earlier_record_is_unchanged(self):
        def hashes():
            return {f: hashlib.sha256(f.read_bytes()).hexdigest() for f in self.runs()[0].rglob("*") if f.is_file()}
        self.go("--goal", "g", "--check", DONE, steps=[edit("app.py", "done\n")])
        before = hashes()
        self.go("--feedback", "x", steps=[say()])
        self.assertEqual(hashes(), before)

    def test_F17_the_dry_run_tells_the_truth(self):
        self.go("--goal", "g", "--check", DONE, steps=[edit("app.py", "done\n", text="WORDS-ONE")])
        code, out = self.go("--feedback", "ADD-AN-ALIAS", "--dry-run")
        self.assertEqual((code, len(self.runs())), (0, 1))
        for said in ("WORDS-ONE", "ADD-AN-ALIAS", "passed before this follow-up", f"follows {self.runs()[0]}"):
            self.assertIn(said, out)
        self.assertNotIn("check_already_passes", out)
        self.assertIn("check_already_passes", self.go("--feedback", "x", "--check", "true", "--dry-run")[1])

    def test_F18_after_a_provider_failure_the_flags_and_the_goal_are_kept(self):
        self.go("--goal", "THE-GOAL", "--model", "haiku", steps=[fail(ProviderError("usage limit"))])
        self.assertEqual(self.go("--feedback", "go on", steps=[say()])[0], 0)
        self.assertIn("THE-GOAL", self.worker.prompts[0])
        self.assertIn("haiku", self.built[0].argv)

    def test_F20_a_check_broken_by_a_cut_worker_does_not_test_the_next_feedback(self):
        for cut in (KeyboardInterrupt(), ProviderError("usage limit")):
            def half(workdir):
                (workdir / "app.py").write_text("half\n")
                raise cut
            (self.dir / "app.py").write_text("todo\n")
            self.go("--goal", "g", "--check", DONE, steps=[edit("app.py", "done\n")])
            self.go("--feedback", "rename it", steps=[half])
            self.go("--feedback", "add an option", steps=[edit("app.py", "done\n")])
            self.assertEqual((self.record()["stop_reason"], self.record()["feedback_tested"]), ("goal_met", "no"))

    def test_F21_only_runs_of_this_very_folder_are_followed(self):
        base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, base)
        (base / "my" / "app").mkdir(parents=True)
        (base / "my-app").mkdir()
        self.assertEqual(records_home(base / "my" / "app"), records_home(base / "my-app"))
        self.dir = base / "my-app"
        self.go("--goal", "OTHER", steps=[say()])
        self.dir = base / "my" / "app"
        self.assertEqual(self.go("--feedback", "x")[0], 2)
        (base / "me").mkdir()                                               # setUp's folder is removed by its own clean-up
        self.dir = base / "me"

    def test_F22_the_notes_survive_long_words(self):
        def noted(workdir):
            (self.runs()[-1] / "notes.md").write_text("CURATED")
            return say("w" * 9000)(workdir)
        self.go("--goal", "g", "--judge", "--max-iterations", "1", steps=[noted], judge=[judges(False, "r" * 9000 + " THE-LAST-REASON")])
        self.go("--feedback", "x", steps=[say()], judge=[judges(True)])
        self.assertIn("CURATED", self.worker.prompts[0])
        self.assertIn("THE-LAST-REASON", self.worker.prompts[0])

    def test_F23_any_live_run_in_the_folder_is_waited_for(self):
        self.go("--goal", "OLD", steps=[say()])
        self.change(status="running")
        self.go("--goal", "NEW", steps=[say()])
        self.assertEqual(self.go("--feedback", "x")[0], 2)

    def test_F24_a_pid_that_is_another_users_now_is_not_our_run(self):
        self.go("--goal", "g", steps=[say()])
        self.change(status="running", pid=1)
        self.assertEqual(self.go("--feedback", "x", steps=[say()])[0], 0)

    def test_F19_the_records_can_be_kept_elsewhere(self):
        with mock.patch.dict(os.environ, SUBGOAL_HOME="/else"):
            self.assertEqual(records_home(Path("/w")), Path("/else/-w"))


if __name__ == "__main__":
    unittest.main()
