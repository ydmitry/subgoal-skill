"""flow/flows/test-first: a failing test, the user's yes to it, the fix. The harness and the fake `claude` are those of test_flow.py."""
import json
import unittest
from pathlib import Path

import test_flow

BUGGY = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n"
HEAD = "import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n"
ARGS = {"bug": "calc.add(2, 2) returns 0, it should return 4", "test": "test_bug.py", "run": "python3 -m unittest -q"}
AGENTS = f"""
    HEAD = {HEAD!r}
    ADDS = HEAD + "    def test_add_adds(self): self.assertEqual(calc.add(2, 2), 4)\\n"
    FIXED = {BUGGY!r}.replace("a - b", "a + b + 0")       # another size, or the same second would run old bytecode
    first, fix = "Write one test" in P, "Fix this bug" in P
"""


class TestFirst(test_flow.FlowCase):
    def setUp(self):
        super().setUp()
        self.commit("calc.py", BUGGY)
        self.commit("test_ok.py", HEAD + "    def test_mul(self): self.assertEqual(calc.mul(2, 3), 6)\n")

    def commit(self, name, text):
        (self.repo / name).parent.mkdir(exist_ok=True)
        (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", name)

    def start(self, act, **args):
        self.claude(test_flow.textwrap.dedent(AGENTS) + test_flow.textwrap.dedent(act))
        return self.flow("run", "test-first", "--dir", self.repo, "--args", json.dumps(ARGS | args))

    def test_E1_a_yes_leads_to_the_fix(self):
        self.start("write('test_bug.py', ADDS) if first else write('calc.py', FIXED)")
        self.is_(("needs_human", 3, 1), "status", "exit", "agents")
        self.assertIn("def test_add_adds", self.out["reason"])                      # the question shows the test ...
        self.assertIn("0 != 4", self.out["reason"])                                 # ... and how it fails
        self.assertNotIn("looks broken", self.out["reason"])
        self.assertEqual(self.tree("calc.py"), BUGGY)
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.is_(("done", 2), "status", "agents")
        self.assertTrue(self.out["value"]["ok"], self.out)
        patch = Path(self.out["patch"]).read_text()
        self.assertIn("+    return a + b", patch)
        self.assertIn("test_add_adds", patch)

    def test_E2_a_no_ends_it_before_the_fix(self):
        self.start("write('test_bug.py', ADDS) if first else write('calc.py', FIXED)")
        self.flow("resume", self.out["run"], "--answer", "no, not that")
        self.is_(("done", 1), "status", "agents")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["stage"]), (False, "approval"))

    def test_E2b_only_a_plain_yes_is_a_yes(self):
        for said, ok in (("yes?", False), ("Yes if the suite passes", False), ("y", True), (" YES! ", True), ("ok", True), ("yes, go ahead.", True),
                         ("Yes, but it should also test one and one. Change that first.", False)):
            with self.subTest(said):
                self.start("""
                    more = "    def test_ones(self): self.assertEqual(calc.add(1, 1), 2)\\n"
                    write('test_bug.py', ADDS + more * ('one and one' in P)) if not fix else write('calc.py', FIXED)""")
                self.flow("resume", self.out["run"], "--answer", said)
                self.is_(("done", 1 + ok), "status", "agents")                      # the agent of the fix
                self.assertEqual(self.out["value"]["ok"], ok, self.out)
        self.assertEqual(self.out["value"]["stage"], "approval")
        self.assertIn('feedback on the item "test"', self.out["value"]["reason"])   # it says how to go on, and that works
        self.flow("feedback", self.out["run"], "test", "also one and one")
        self.is_(("needs_human", 2), "status", "agents")
        self.assertIn("test_ones", self.out["reason"])

    def test_E3_feedback_changes_the_test_and_asks_again(self):
        self.start("""
            more = "    def test_ones(self): self.assertEqual(calc.add(1, 1), 2)\\n"
            write('test_bug.py', ADDS + more * ('one and one' in P)) if not fix else write('calc.py', FIXED)""")
        self.flow("feedback", self.out["run"], "test", "also one and one")
        self.is_(("needs_human", 2), "status", "agents")
        self.assertIn("test_ones", self.out["reason"])
        self.flow("resume", self.out["run"], "--answer", "Yes")
        self.assertTrue(self.out["value"]["ok"], self.out)

    def test_E4_a_test_that_fails_because_the_agent_broke_the_code_does_not_count(self):
        self.start("""
            write('test_bug.py', HEAD + "    def test_mul(self): self.assertEqual(calc.mul(2, 2), 4)\\n")
            write('calc.py', 'def mul(a, b): return 0\\n')""")
        self.is_(("done",), "status")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["stage"]), (False, "test"))
        self.assertIn("calc.py", self.calls()[1]["prompt"])                         # the next step is told what to put back

    def test_E4b_a_usage_limit_cuts_either_agent_and_a_resume_goes_on(self):
        act = "write('test_bug.py', ADDS) if first else write('calc.py', FIXED)\n"
        cut, over = act + "down('You have hit your usage limit')", test_flow.textwrap.dedent(AGENTS) + act
        self.start(cut)
        self.is_(("stopped",), "status")
        self.claude(over)
        self.flow("resume", self.out["run"])                                        # the suite fails by now, as it should
        self.is_(("needs_human", 2), "status", "agents")
        self.claude(test_flow.textwrap.dedent(AGENTS) + cut)
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.is_(("stopped",), "status")
        self.claude(over)
        self.flow("resume", self.out["run"])                                        # the new test passes by now: no reason to ask again
        self.is_(("done", 4), "status", "agents")
        self.assertTrue(self.out["value"]["ok"], self.out)

    def test_E5_the_question_says_when_the_test_itself_looks_broken(self):
        self.start("write('test_bug.py', 'import nothing_here\\n')")
        self.is_(("needs_human",), "status")
        self.assertIn("looks broken", self.out["reason"])

    def test_E6_the_question_names_other_new_files(self):
        self.start("write('test_bug.py', ADDS); write('helper.py', '')")
        self.assertIn("helper.py", self.out["reason"])
        self.assertNotIn("__pycache__", self.out["reason"])
        self.flow("feedback", self.out["run"], "test", "go on")                     # by now git knows the new files
        self.is_(("needs_human",), "status")
        self.assertIn("helper.py", self.out["reason"])

    def test_E7_a_suite_that_fails_already_or_a_missing_value_starts_no_agent(self):
        self.commit("test_ok.py", "import nothing_here\n")
        self.start("")
        self.is_(("error",), "status")
        self.assertIn("the suite must pass", self.out["reason"])
        self.assertIn("needs run", self.start("", run="")["reason"])
        self.assertEqual(self.calls(), [])

    def test_E8_the_runner_is_any_shell_command_and_the_path_may_hold_a_space(self):
        self.commit("run.py", "import os, runpy, sys, unittest\nassert os.environ['MODE'] == 'a b'\n"
                    "sys.argv = ['t', '-q'] if len(sys.argv) < 2 else sys.argv\n"
                    "unittest.main(module=None) if sys.argv[1] == '-q' else runpy.run_path(sys.argv[1], run_name='__main__')\n")
        self.start("write('new test.py', ADDS + 'unittest.main(argv=[\"t\"])\\n') if first else write('calc.py', FIXED)",
                   test="new test.py", run="cd . && MODE='a b' python3 run.py")
        self.is_(("needs_human",), "status")
        self.flow("resume", self.out["run"], "--answer", "y")
        self.assertTrue(self.out["value"]["ok"], self.out)


    def test_E9_feedback_on_the_test_after_the_fix_keeps_the_fix(self):
        self.start("""
            ones = "    def test_ones(self): self.assertEqual(calc.add(1, 1), 2)\\n"
            muls = "    def test_mul_adds(self): self.assertEqual(calc.mul(1, 1), 2)\\n"
            if fix: write('calc.py', FIXED.replace('a * b', 'a * b + 1') if 'mul' in Path('test_bug.py').read_text() else FIXED)
            else: write('test_bug.py', ADDS + ones * ('one and one' in P) + muls * ('mul too' in P))""")
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.assertTrue(self.out["value"]["ok"], self.out)
        self.flow("feedback", self.out["run"], "test", "also one and one")
        self.is_(("needs_human", 3), "status", "agents")                            # one step, not four
        self.assertIn("passes", self.out["reason"])
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.is_(("done", 3), "status", "agents")                                   # nothing left to fix: no agent for it
        self.assertTrue(self.out["value"]["ok"], self.out)
        self.assertIn("test_ones", Path(self.out["patch"]).read_text())
        self.flow("feedback", self.out["run"], "test", "mul too")                   # a new test the fixed code does not pass
        self.assertIn("fails", self.out["reason"])
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.is_(("done", 5), "status", "agents")                                   # so the fix has work again
        self.assertIn("a * b + 1", self.tree("calc.py"))

    def test_Eb_the_fix_is_done_only_when_the_whole_suite_passes(self):
        self.start("""
            if first: write('test_bug.py', ADDS)
            else: write('calc.py', FIXED if 'test_mul' in P else FIXED.replace('a * b', '0'))""")
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["reason"]), (True, "goal_met"), self.out)
        self.assertEqual(len(self.calls()), 3)                                      # the second step was told which test the first one broke
        for call in self.calls():
            self.assertIn("Bash", call["argv"])                                     # any command, such as the suite

    def test_Ec_another_provider_from_the_flags_file(self):
        fake = self.top / "bin" / "opencode"
        self.claude("")
        fake.write_text("#!/bin/sh\n[ \"$1\" = --version ] && echo 1.3.0 && exit\necho reached the other provider >&2; exit 1\n")
        fake.chmod(0o755)
        flags = self.top / "config/subgoal/flags"
        flags.parent.mkdir(parents=True)
        flags.write_text("--provider opencode\n")
        self.flow("run", "test-first", "--dir", self.repo, "--args", json.dumps(ARGS))
        self.assertNotIn("--allow", self.out["reason"])
        self.assertIn("reached the other provider", self.out["reason"])

    def test_Ed_feedback_on_the_test_after_a_fix_that_broke_the_suite(self):
        self.start("""
            ones = "    def test_ones(self): self.assertEqual(calc.add(1, 1), 2)\\n"
            if fix: write('calc.py', FIXED if 'one' in Path('test_bug.py').read_text() else FIXED.replace('a * b', '0'))
            else: write('test_bug.py', ADDS + ones * ('one and one' in P))""")
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.assertFalse(self.out["value"]["ok"], self.out)
        before = len(self.calls())
        self.flow("feedback", self.out["run"], "test", "also one and one")
        self.is_(("needs_human",), "status")
        self.assertEqual(len(self.calls()), before + 1)                             # the half fix makes the new test pass, and that is no fault of it
        self.flow("resume", self.out["run"], "--answer", "yes")
        self.assertTrue(self.out["value"]["ok"], self.out)                          # and the suite is still repaired

    def test_Ee_a_linked_folder_with_a_slash_is_no_file_of_the_agent(self):
        (self.repo / "node_modules").mkdir()
        (self.repo / "node_modules" / "lib").write_text("LIB")
        self.commit(".gitignore", "node_modules/\n__pycache__\n")
        self.claude(test_flow.textwrap.dedent(AGENTS) + "write('test_bug.py', ADDS)")
        self.flow("run", "test-first", "--dir", self.repo, "--link", "node_modules/", "--args", json.dumps(ARGS))
        self.is_(("needs_human",), "status")
        self.assertNotIn("node_modules", self.out["reason"])


if __name__ == "__main__":
    unittest.main()
