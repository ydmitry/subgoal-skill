"""flow/flows/migrate-part: cases, the old code's recorded answers, the user's yes, the new code, and cases it never saw. The harness is that of test_flow.py."""
import json
import shutil
import unittest
from pathlib import Path

import test_flow

# The old code greets, with a rule for an empty name; ask.py is the way to ask it, port.py the way to ask the new one
OLD = "def greet(name):\n    if not name: return 'Who?'\n    return 'Hi ' + name.strip().title()\n"
ASK = "import sys\nsys.path.insert(0, 'old')\nfrom greet import greet\nprint(greet(sys.stdin.read()))\n"
PORT = "import sys\nsys.path.insert(0, 'new')\nfrom hello import hello\nprint(hello(sys.stdin.read()))\n"
ARGS = {"part": "the greeting", "old": ["old/greet.py"], "ask_old": "python3 ask.py", "ask_new": "python3 port.py", "into": "new", "stack": "Python",
        "least": 9, "protect": ["ask.py", "port.py"]}
AGENTS = """
    first, seen = "write down what it does today" in P, "new/cases.json"
    def cases(*inputs): Path("new").mkdir(exist_ok=True); write(seen, json.dumps([{"name": f"case {i!r}", "why": "w", "input": i} for i in inputs]))
    NAMES = ["", "ann", "BOB", " eve ", "x y", "o'neil", "zoe", "7", "-", "last"]
    GOOD = "def hello(name):\\n    return 'Hi ' + name.strip().title() if name else 'Who?'\\n"
    BY_HEART = "import json\\nfrom pathlib import Path\\nKNOWN = " + (repr({c["input"]: c.get("answer", "")[:-1] for c in json.loads(Path(seen).read_text())}) if not first else "") + "\\ndef hello(name): return KNOWN.get(name, '?')\\n"
"""


class MigratePart(test_flow.FlowCase):
    def setUp(self):
        super().setUp()
        (self.repo / "old").mkdir()
        for name, text in (("old/greet.py", OLD), ("ask.py", ASK), ("port.py", PORT), (".gitignore", "__pycache__/\n")):
            (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "old")

    def env(self):
        return super().env() | {"PYTHONDONTWRITEBYTECODE": "1"}

    def start(self, act, *more, **args):
        self.claude(test_flow.textwrap.dedent(AGENTS) + test_flow.textwrap.dedent(act))
        return self.flow("run", "migrate-part", "--dir", self.repo, "--args", json.dumps(ARGS | args), *more)

    def yes(self):
        return self.flow("resume", self.out["run"], "--answer", "yes")

    def cases(self):
        return json.loads(self.tree("new/cases.json"))

    def test_G1_recorded_approved_rebuilt_and_tried_without_the_old_code(self):
        self.start("if first: cases(*NAMES)\nelse: write('new/hello.py', GOOD); write('saw', Path(seen).read_text())")
        self.is_(("needs_human", 3, 1), "status", "exit", "agents")
        self.assertIn("10 cases, 10 different answers", self.out["reason"])
        self.assertIn('"" -> "Who?\\n"', self.out["reason"])                        # the question shows what the old code says
        self.yes()
        self.is_(("done", 2), "status", "agents")
        self.assertTrue(self.out["value"]["ok"], self.out)
        saw = json.loads(self.tree("saw"))
        self.assertTrue(0 < len(saw) < 10)                                          # some were held back ...
        self.assertIn(f"{len(saw)} of {len(saw)} cases the builder saw, {10 - len(saw)} of {10 - len(saw)} held back", self.out["value"]["result"])
        self.assertEqual(sorted(c["answer"] for c in self.cases())[-1], "Who?\n")   # ... and in the end all stay, with their answers
        self.assertEqual(len(self.cases()), 10)

    def test_G1b_only_a_plain_yes_is_a_yes(self):
        self.start("if first: cases(*NAMES)\nelse: write('new/hello.py', GOOD)")
        self.flow("resume", self.out["run"], "--answer", "Yes, but add a name with a dash. Change that first.")
        self.is_(("done", 1), "status", "agents")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["stage"]), (False, "approval"), self.out)
        self.assertIn("feedback", self.out["value"]["reason"])

    def test_G2_new_code_that_knows_only_the_cases_it_saw_does_not_pass(self):
        self.start("if first: cases(*NAMES)\nelse: write('new/hello.py', BY_HEART)")
        self.yes()
        value = self.out["value"]
        self.assertEqual((value["ok"], value["stage"]), (False, "done"), self.out)
        self.assertRegex(value["result"], r"(\d+) of \1 cases the builder saw, 0 of \d+ held back")
        self.assertRegex(value["result"], r'new   "\?')                             # and it says what differs

    def test_G10_an_edit_of_the_script_leaves_the_cases_that_were_held(self):
        self.start("""
            if first: cases(*NAMES)
            elif 'FEEDBACK' in P: write('new/hello.py', GOOD)
            elif 'READ IT FIRST' in P: write('new/hello.py', BY_HEART)""")
        self.yes()
        self.assertEqual(self.out["value"]["stage"], "rebuild", self.out)           # nothing was built, so the user edits the instructions
        folder = self.repo / ".flows" / "migrate-part"
        shutil.copytree(test_flow.FLOW.parent / "flows" / "migrate-part", folder)
        (folder / "build.md").write_text((folder / "build.md").read_text() + "\nREAD IT FIRST\n")
        self.flow("resume", self.out["run"], "--script", "migrate-part")
        self.assertFalse(self.out["value"]["ok"], self.out)
        self.assertRegex(self.out["value"]["result"], r"(\d+) of \1 cases the builder saw, 0 of [1-9]\d* held back")
        self.flow("feedback", self.out["run"], "rebuild", "follow the old code")
        self.assertTrue(self.out["value"]["ok"], self.out)
        self.assertEqual(len(self.cases()), 10)                                     # every case that was approved is in the test that stays

    def test_G11_new_code_is_not_passed_when_the_held_cases_are_gone(self):
        self.start("if first: cases(*NAMES)\nelse: write('new/hello.py', BY_HEART); next((here / 'data').rglob('held.json')).unlink()")
        self.yes()
        self.is_(("error", 1), "status", "exit")
        self.assertRegex(self.out["reason"], "held back are gone")

    def test_G12_after_a_pass_every_case_is_the_builder_s_and_the_result_says_so(self):
        self.start("if first: cases(*NAMES)\nelse: write('new/hello.py', GOOD + '#' * ('FEEDBACK' in P))")
        self.yes()
        was = self.out["value"]
        self.flow("resume", self.out["run"])                                        # nothing left to do
        self.is_(("done", 2, was), "status", "agents", "value")
        self.flow("feedback", self.out["run"], "rebuild", "add a comment", "--protect", "new/cases.json")
        self.assertTrue(self.out["value"]["ok"], self.out)
        self.assertIn("10 of 10 cases the builder saw, none held back", self.out["value"]["result"])

    def test_G3_new_code_that_calls_the_old_does_not_pass(self):
        self.start("if first: cases(*NAMES)\nelse: write('new/hello.py', \"import sys\\nsys.path.insert(0, 'old')\\nfrom greet import greet as hello\\n\")")
        self.yes()
        self.assertFalse(self.out["value"]["ok"])
        self.assertRegex(self.out["value"]["result"], r"^without the old code: 0 of")
        self.assertIn("greet", self.tree("old/greet.py"))                           # only the copy lost it

    def test_G3b_old_code_in_a_linked_folder_is_left_out_of_the_copy_and_stays_in_the_checkout(self):
        mine = {"legacy/deep/greet.py": OLD, "legacy/deep/words.py": "HI = 'Hi '\n"}
        (self.repo / "legacy/deep").mkdir(parents=True)
        for name, text in (mine | {"ask.py": ASK.replace("'old'", "'legacy/deep'"), ".gitignore": "__pycache__/\nlegacy/\n"}).items():
            (self.repo / name).write_text(text)
        self.git("commit", "-qam", "legacy")
        for new, ok, said in (("from words import HI\\ndef hello(name): return HI + name.strip().title() if name else 'Who?'", True, r"^without the old code: (\d+) of \1 .*, (\d+) of \2 held"),
                              ("from greet import greet as hello", False, r"^without the old code: 0 of (?s:.*)No module named 'greet'")):
            with self.subTest(new):
                self.start(f"if first: cases(*NAMES)\nelse: write('new/hello.py', \"import sys\\nsys.path.insert(0, 'legacy/deep')\\n{new}\\n\")",
                           "--link", "legacy", old=["legacy/deep/greet.py"])
                self.yes()
                self.assertEqual(self.out["value"]["ok"], ok, self.out)
                self.assertRegex(self.out["value"]["result"], said)                 # what lies beside the old code is still there for the new
                self.assertEqual({name: (self.repo / name).read_text() for name in mine if (self.repo / name).exists()}, mine)

    def test_G3c_old_code_outside_the_repository_stops_it_before_any_agent(self):
        for path in (str(self.repo / "old/greet.py"), "../old/greet.py"):
            with self.subTest(path):
                self.start("cases(*NAMES)", old=[path])
                self.is_(("error", 0), "status", "agents")
                self.assertIn(path, self.out["reason"])

    def test_G4_cases_that_prove_nothing_are_refused(self):
        for act, why in (("cases(*NAMES[:3])", "3 cases, at least 9"), ("cases(*['ann', ' ann'] + ['ANN' + ' ' * i for i in range(9)])", "every case gets the same answer"),
                         ("cases(*NAMES); write(seen, Path(seen).read_text().replace('case', 'c', 1).replace(\"\\\"why\\\": \\\"w\\\"\", '\"why\": \"\"', 1))", "needs name, why and input")):
            with self.subTest(why):
                before = len(self.calls())
                self.start(act)
                self.assertEqual((self.out["value"]["ok"], self.out["value"]["stage"]), (False, "cases"), self.out)
                self.assertIn(why, self.calls()[before + 1]["prompt"])              # the next step is told

    def test_G5_an_old_program_that_fails_or_wavers_gives_no_answer(self):
        for old, why in (("import sys; sys.exit('no database')", "exit 1: no database"), ("import time; print(time.time_ns())", "another answer the second time")):
            with self.subTest(why):
                before = len(self.calls())
                (self.repo / "ask.py").write_text(old)
                self.git("commit", "-qam", why)
                self.start("cases(*NAMES)")
                self.assertEqual(self.out["value"]["stage"], "cases")
                self.assertIn(why, self.calls()[before + 1]["prompt"])

    def test_G6_feedback_on_the_cases_asks_again_and_brings_back_the_ones_held(self):
        self.start("""
            if not first: write('new/hello.py', GOOD)
            elif 'also Max' not in P: cases(*NAMES)
            else:
                old = json.loads(Path(seen).read_text()); write(seen, json.dumps(old + [{'name': 'max', 'why': 'w', 'input': 'max'}]))""")
        self.flow("feedback", self.out["run"], "cases", "also Max")
        self.is_(("needs_human",), "status")
        self.assertIn("11 cases", self.out["reason"])
        self.yes()
        self.assertTrue(self.out["value"]["ok"], self.out)
        self.assertEqual(len(self.cases()), 11)

    def test_G9_feedback_after_the_yes_brings_back_the_cases_that_were_held(self):
        self.start("""
            if not first: write('new/hello.py', BY_HEART)
            elif 'also Max' not in P: cases(*NAMES)
            else:
                old = json.loads(Path(seen).read_text()); write(seen, json.dumps(old + [{'name': 'max', 'why': 'w', 'input': 'max'}]))""")
        self.yes()
        self.assertFalse(self.out["value"]["ok"])
        self.assertLess(len(self.cases()), 10)
        self.flow("feedback", self.out["run"], "cases", "also Max")
        self.is_(("needs_human",), "status")
        self.assertIn("11 cases", self.out["reason"])

    def test_G7_a_no_ends_it_before_the_new_code(self):
        self.start("cases(*NAMES)")
        self.flow("resume", self.out["run"], "--answer", "no")
        self.is_(("done", 1), "status", "agents")
        self.assertEqual(self.out["value"]["stage"], "approval")

    def test_G8_a_build_that_fails_is_told_to_the_builder(self):
        self.start("if first: cases(*NAMES)\nelse: write('new/hello.py', GOOD); write('new/ok', '') if 'no such 2' in P else None", build="test -f new/ok || { echo no such $((1 + 1)); exit 1; }")
        self.yes()
        self.assertTrue(self.out["value"]["ok"], self.out)
        self.assertIn("the build fails:\nno such 2", self.calls()[1]["prompt"])


if __name__ == "__main__":
    unittest.main()
