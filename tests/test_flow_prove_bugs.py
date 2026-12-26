"""flow/flows/prove-bugs: agents claim bugs, a failing test proves each, the user chooses, others fix. The harness is that of test_flow.py."""
import json
import sqlite3
import unittest

import test_flow

CALC = "def add(a, b):\n    return a - b\n\n\ndef mul(a, b):\n    return a * b\n\n\ndef neg(a):\n    return a\n"
HEAD = "import unittest\nimport calc\n\n\nclass T(unittest.TestCase):\n"
ARGS = {"look": ["calc.py"], "test": "test_{id}.py", "run": "python3 -m unittest -q"}
AGENTS = f"""
    HEAD, BUGS = {HEAD!r}, {{"add_subtracts": "    def test(self): self.assertEqual(calc.add(2, 2), 4)\\n",
        "neg_keeps_sign": "    def test(self): self.assertEqual(calc.neg(2), -2)\\n", "mul_is_wrong": "    def test(self): self.assertEqual(calc.mul(2, 3), 6)\\n"}}
    look, prove, fix = "Look for bugs here" in P, "Somebody claims a bug" in P, P.count("Fix this bug in") > 0
    def found(*names): return "```json\\n" + json.dumps({{"bugs": [{{"name": n, "file": "calc.py", "claim": n + "!", "fails_when": "2"}} for n in names]}}) + "\\n```"
    def usual():
        global text
        if look: text = found("Add subtracts", "neg keeps sign", "mul is wrong") if "(none yet)" in P else found()
        elif prove and row == "mul_is_wrong": note("skip", "2 * 3 is 6")
        elif prove: write(f"test_{{row}}.py", HEAD + BUGS[row]); note("done", "it fails")
        elif row == "add_subtracts": write("calc.py", Path("calc.py").read_text().replace("a - b", "a + b"))
        elif row == "neg_keeps_sign": write("calc.py", Path("calc.py").read_text().replace("return a\\n", "return -a\\n"))
"""


class ProveBugs(test_flow.FlowCase):
    def setUp(self):
        super().setUp()
        (self.repo / "calc.py").write_text(CALC)
        (self.repo / "test_ok.py").write_text(HEAD + "    def test_mul(self): self.assertEqual(calc.mul(1, 3), 3)\n")
        (self.repo / ".gitignore").write_text("__pycache__/\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "calc")

    def env(self):                          # a fake agent is fast: a change of the same size in the same second would run old bytecode
        return super().env() | {"PYTHONDONTWRITEBYTECODE": "1"}

    def start(self, act="usual()", **args):
        self.claude(test_flow.textwrap.dedent(AGENTS) + test_flow.textwrap.dedent(act))
        return self.flow("run", "prove-bugs", "--dir", self.repo, "--args", json.dumps(ARGS | args))

    def answer(self, words):
        return self.flow("resume", self.out["run"], "--answer", words)

    def take_patch(self):
        self.git("apply", self.out["patch"])
        self.git("add", "-A")
        self.git("commit", "-qm", "taken")

    def book(self, sql):
        path = next((self.top / "data").rglob("bugs.sqlite"))
        db = sqlite3.connect(path)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()

    def test_P1_only_proved_bugs_are_asked_about_and_the_chosen_are_fixed(self):
        self.start()
        self.is_(("needs_human", 5), "status", "agents")                            # one looks, three try to prove, one looks again
        self.assertIn("2 proved", self.out["reason"])
        self.assertIn("0 != 4", self.out["reason"])
        self.assertFalse([c for c in self.calls() if " add bugs " in c["prompt"]])  # a row with no claim cannot be judged
        self.assertNotIn("mul_is_wrong", self.out["reason"])
        self.answer("all")
        self.is_(("done", 7), "status", "agents")
        value = self.out["value"]
        self.assertEqual((value["ok"], value["fixed"], value["set_aside"]), (True, ["add_subtracts", "neg_keeps_sign"], []))
        self.assertEqual([(r["id"], r["why"]) for r in value["not_proved"]], [("mul_is_wrong", "2 * 3 is 6")])
        self.assertIn("return a + b", self.tree("calc.py"))
        self.assertIn("return -a", self.tree("calc.py"))

    def test_P2_what_the_user_sets_aside_leaves_no_test_and_is_not_asked_again(self):
        self.start()
        self.answer("add_subtracts")
        self.is_(("done",), "status")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"], self.out["value"]["set_aside"]), (True, ["add_subtracts"], ["neg_keeps_sign"]))
        self.assertNotIn("test_neg_keeps_sign", self.git("apply", "--numstat", self.out["patch"]))
        self.take_patch()
        self.start()
        self.is_(("done", 1), "status", "agents")                                   # one looks; the three are known
        self.assertIn("neg_keeps_sign", self.calls()[-1]["prompt"])

    def test_P3_an_answer_that_names_nothing_known_is_asked_again(self):
        self.start()
        self.answer("all but neg_keeps_sign")
        self.is_(("needs_human", 5), "status", "agents")
        self.assertIn("Not understood", self.out["reason"])
        self.answer("none")
        self.is_(("done", 5), "status", "agents")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, []))

    def test_P4_a_proof_that_changes_the_code_or_passes_is_no_proof(self):
        self.start("""
            if look: text = found("neg keeps sign", "mul is wrong")
            elif row == "neg_keeps_sign": write("calc.py", "broken"); write(f"test_{row}.py", HEAD + BUGS[row]); note("done", "it fails")
            else: write(f"test_{row}.py", HEAD + BUGS[row]); note("done", "it fails, I am sure")""")
        self.is_(("done", 6), "status", "agents")                                   # two looks, two tries each, and nothing to ask
        self.assertEqual([r["id"] for r in self.out["value"]["not_proved"]], ["neg_keeps_sign", "mul_is_wrong"])
        self.assertEqual(self.tree("calc.py"), CALC)
        self.assertEqual(sum("ended with exit 0" in c["prompt"] for c in self.calls()), 1)              # the second try is told why; the two run side by side

    def test_P5_a_fix_whose_patch_nobody_took_is_open_again(self):
        self.start()
        self.answer("all")
        self.start("text = found() if look else ''\nif not look: usual()")
        self.is_(("needs_human",), "status")
        self.assertIn("2 proved", self.out["reason"])

    def test_P6_a_bug_that_nobody_can_fix_leaves_no_failing_test(self):
        self.start("""
            if fix and row == "neg_keeps_sign": pass
            else: usual()""")
        self.answer("all")
        self.is_(("done",), "status")
        value = self.out["value"]
        self.assertEqual((value["ok"], value["fixed"], [r["id"] for r in value["not_fixed"]]), (False, ["add_subtracts"], ["neg_keeps_sign"]))
        self.assertNotIn("test_neg", self.git("apply", "--numstat", self.out["patch"]))
        self.assertIn("OK", value["suite"])

    def test_P7_feedback_on_a_test_asks_again_with_the_new_one(self):
        self.start()
        self.claude(test_flow.textwrap.dedent(AGENTS) + "if 'use three' in P: write('test_add_subtracts.py', HEAD + BUGS['add_subtracts'].replace('2, 2), 4', '3, 3), 6'))\nelse: usual()\n")
        self.flow("feedback", self.out["run"], "prove add_subtracts", "use three")
        self.is_(("needs_human", 7), "status", "agents")                            # the second look comes after the proof, so it is made again
        self.assertIn("calc.add(3, 3), 6", self.out["reason"])
        self.assertIn("neg_keeps_sign", self.out["reason"])

    def test_P9_an_empty_answer_sets_nothing_aside(self):
        self.start()
        for empty in ("", " , "):
            self.answer(empty)
            self.is_(("needs_human",), "status")
        self.assertEqual(self.book("SELECT count(*) FROM bugs WHERE fix_status = 'skip'"), [(0,)])

    def test_Pa_one_name_in_two_files_is_two_bugs_and_in_one_file_is_one(self):
        self.start("""
            if look and "(none yet)" not in P: text = found()
            elif look: text = "```json\\n" + json.dumps({"bugs": [{"name": n, "file": f, "claim": c, "fails_when": "2"} for n, f, c in
                (("off by one", "calc.py", "first"), ("Off by one!", "a", "second"), ("off-by-one", "calc.py", "first again"), ("\u043e\u0448\u0438\u0431\u043a\u0430", "a", "third"), ("\u0431\u0430\u0433", "a", "fourth"))]}) + "\\n```"
            else: note("skip", "no")""", most=5)
        self.assertEqual(self.book("SELECT id, claim FROM bugs ORDER BY rowid"),
                         [("off_by_one", "first"), ("off_by_one_2", "second"), ("bug_1", "third"), ("bug_2", "fourth")], self.out)
        self.assertIn("first again", self.said)                                     # left out, and said so

    def test_Pb_feedback_that_it_is_no_bug_takes_it_off_the_list(self):
        self.start()
        self.claude(test_flow.textwrap.dedent(AGENTS) + "if 'not a bug' in P: Path('test_neg_keeps_sign.py').unlink(); note('skip', 'agreed')\nelse: usual()\n")
        self.flow("feedback", self.out["run"], "prove neg_keeps_sign", "that is not a bug")
        self.assertIn("1 proved", self.out["reason"])
        self.answer("all")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["add_subtracts"]), self.out)
        self.assertNotIn("test_neg", self.git("apply", "--numstat", self.out["patch"]))

    def test_Pc_neighbouring_bugs_of_one_file_are_all_fixed_with_one_agent_each(self):
        (self.repo / "calc.py").write_text(CALC + "\n\n" + "".join(f"def c{i}(): return 0\n" for i in range(5)))
        self.git("commit", "-qam", "five")
        self.start("""
            if look: text = found("c0", "c1", "c2", "c3", "c4")
            elif prove: write(f"test_{row}.py", HEAD + f"    def test(self): self.assertEqual(calc.{row}(), 1)\\n"); note("done", "it fails")
            else: write("calc.py", Path("calc.py").read_text().replace(f"def {row}(): return 0", f"def {row}(): return 1"))""", most=5)
        self.answer("all")
        self.is_(("done", 11), "status", "agents")
        self.assertEqual((self.out["value"]["ok"], len(self.out["value"]["fixed"])), (True, 5))

    def test_Pd_a_test_that_proves_nothing_is_not_in_the_patch(self):
        self.start("""
            if look: text = found("mul is wrong", "neg keeps sign", "add subtracts")
            elif row == "neg_keeps_sign" and prove: write(f"test_{row}.py", "raise SystemExit(2)"); note("done", "it fails")
            elif prove: write(f"test_{row}.py", HEAD + BUGS[row]); note("done", "it fails")
            else: usual()""")
        self.answer("all")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["add_subtracts"]), self.out)
        self.assertEqual({l.split()[2] for l in self.git("apply", "--numstat", self.out["patch"]).splitlines()}, {"calc.py", "test_add_subtracts.py"})

    def test_Pe_feedback_on_a_test_after_the_fix(self):
        self.start()
        self.answer("all")
        more = "    def test_three(self): self.assertEqual(calc.add(3, 3), 6)\\n"
        self.claude(test_flow.textwrap.dedent(AGENTS) + f"if 'use three' in P: write('test_add_subtracts.py', HEAD + BUGS['add_subtracts'] + '{more}')\nelse: usual()\n")
        self.flow("feedback", self.out["run"], "prove add_subtracts", "use three")
        self.is_(("done", 9), "status", "agents")                                   # the second look again; the fix passes it: nothing to ask, nothing to fix
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["add_subtracts", "neg_keeps_sign"]), self.out)
        text = "    def test_text(self): self.assertEqual(calc.add(\"a\", 1), \"a1\")\\n"
        self.claude(test_flow.textwrap.dedent(AGENTS) + f"if 'also text' in P: write('test_add_subtracts.py', HEAD + BUGS['add_subtracts'] + '{text}')\n"
                    "elif fix: write('calc.py', Path('calc.py').read_text().replace('return a + b', 'return a + b if type(a) is type(b) else f\"{a}{b}\"'))\nelse: usual()\n")
        self.flow("feedback", self.out["run"], "prove add_subtracts", "also text")
        self.is_(("needs_human", 11), "status", "agents")                            # the fix does not pass it: the bug is open again
        self.assertIn("1 proved", self.out["reason"])
        self.answer("all")
        self.is_(("done", 12), "status", "agents")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["add_subtracts", "neg_keeps_sign"]), self.out)

    def test_Pf_a_path_with_a_space_and_one_with_a_dot(self):
        self.start(test="./new tests/test_{id}.py", run="python3 run.py")
        self.assertIn("must pass", self.out["reason"])
        (self.repo / "run.py").write_text("import runpy, sys, unittest\nif len(sys.argv) > 1: sys.argv = sys.argv[1:]; g = runpy.run_path(sys.argv[0]); unittest.main(module=type('M', (), g), argv=['t'])\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "run")
        self.start("usual()".replace("usual", "usual") + "\nif prove and row != 'mul_is_wrong': Path('new tests').mkdir(exist_ok=True); Path(f'test_{row}.py').rename(f'new tests/test_{row}.py')",
                   test="./new tests/test_{id}.py", run="python3 run.py")
        self.answer("all")
        self.assertEqual((self.out["value"]["ok"], len(self.out["value"]["fixed"])), (True, 2), self.out)

    def test_Pg_tests_that_leave_files_behind_stop_it_before_any_agent(self):
        self.start(run="date > report.xml; python3 -m unittest -q")
        self.is_(("error", 0), "status", "agents")
        self.assertIn("report.xml", self.out["reason"])

    def test_Ph_a_test_of_the_repository_with_the_name_of_a_bug_stays(self):
        mine = HEAD + "    def test(self): self.assertEqual(calc.neg(0), 0)\n"
        (self.repo / "test_neg_keeps_sign.py").write_text(mine)
        self.git("add", "-A")
        self.git("commit", "-qm", "mine")
        self.start("if look: text = found('neg keeps sign')\nelse: note('skip', 'no')")
        self.assertEqual([r["id"] for r in self.out["value"]["not_proved"]], ["neg_keeps_sign_2"])
        self.assertEqual(self.tree("test_neg_keeps_sign.py"), mine)

    def test_Pi_feedback_on_a_fix_and_on_a_proof_that_were_given_up(self):
        self.start("""
            if look: text = found("neg keeps sign", "add subtracts")
            elif prove and row == "add_subtracts": write("test_add_subtracts.py", HEAD + BUGS["mul_is_wrong"]); note("done", "it fails")
            elif prove: usual()""")
        self.answer("all")
        self.assertEqual([r["id"] for r in self.out["value"]["not_fixed"]], ["neg_keeps_sign"])
        self.claude(test_flow.textwrap.dedent(AGENTS) + "if 'two and two' in P: write('test_add_subtracts.py', HEAD + BUGS['add_subtracts']); note('done', 'now it fails')\nelse: usual()\n")
        self.flow("feedback", self.out["run"], "fix neg_keeps_sign", "return -a")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["neg_keeps_sign"]), f"{self.out}{self.said}")
        self.assertIn("test_neg_keeps_sign.py", self.git("apply", "--numstat", self.out["patch"]))
        self.flow("feedback", self.out["run"], "prove add_subtracts", "it is one, use two and two")
        self.is_(("needs_human",), "status")
        self.assertIn("calc.add(2, 2), 4", self.out["reason"])
        self.answer("all")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["neg_keeps_sign", "add_subtracts"]), f"{self.out}{self.said}")

    def test_Pj_a_fix_that_breaks_a_test_of_the_repository_stays_out(self):
        self.start("""
            if look: text = found("neg keeps sign", "add subtracts")
            elif fix and row == "neg_keeps_sign": write("calc.py", Path("calc.py").read_text().replace("return a\\n", "return -a\\n").replace("a * b", "a * -b"))
            else: usual()""")
        self.answer("all")
        self.is_(("done",), "status")
        value = self.out["value"]
        self.assertEqual((value["ok"], value["fixed"], [r["id"] for r in value["not_fixed"]]), (False, ["add_subtracts"], ["neg_keeps_sign"]))
        self.assertEqual(self.tree("calc.py"), CALC.replace("a - b", "a + b"))
        self.assertIn("OK", value["suite"])
        told = [c["prompt"] for c in self.calls() if "Fix this bug in" in c["prompt"] and "neg_keeps_sign" in c["prompt"]]
        self.assertIn("test_mul", told[1])                                          # the second step sees which test it broke

    def test_Pk_a_fixer_may_not_change_the_tests_that_are_there(self):
        (self.repo / "tests").mkdir()
        self.git("mv", "test_ok.py", "tests/test_ok.py")
        (self.repo / "run.sh").write_text('if [ -n "$1" ]; then python3 "$1"; else for t in tests/test_*.py; do python3 $t || exit 1; done; fi\n')
        self.git("add", "-A")
        self.git("commit", "-qm", "tests")
        self.start("""
            HEAD = "import sys; sys.path.insert(0, '.')\\n" + HEAD
            if look: text = found("add subtracts")
            elif prove: write("tests/test_add_subtracts.py", HEAD + BUGS[row] + "\\nunittest.main()\\n"); note("done", "it fails")
            else: usual(); write("tests/test_ok.py", "")""", test="tests/test_{id}.py", run="PYTHONPATH=. bash run.sh")
        self.assertIn("1 proved", self.out["reason"])
        self.answer("all")
        self.assertEqual((self.out["value"]["ok"], [r["id"] for r in self.out["value"]["not_fixed"]]), (False, ["add_subtracts"]), self.out)
        self.assertIn("test_mul", self.tree("tests/test_ok.py"))

    def test_Pl_a_fixer_may_run_any_command_and_hears_of_the_other_new_tests(self):
        self.start()
        self.answer("all")
        fixers = [c for c in self.calls() if "Fix this bug in" in c["prompt"]]
        self.assertEqual(len(fixers), 2)
        for c in fixers:
            self.assertIn("Bash", c["argv"])
        self.assertIn("test_neg_keeps_sign.py", fixers[0]["prompt"].split("THE LOGBOOK")[0])

    def test_Pm_whoever_looks_is_told_how_to_run_the_tests(self):
        self.start("text = found()")
        self.assertIn(ARGS["run"], self.calls()[0]["prompt"])

    def test_Pn_a_skipped_bug_does_not_stand_in_the_way_of_the_next_fix(self):
        self.start("""
            if look: text = found("neg keeps sign", "add subtracts")
            elif fix and row == "neg_keeps_sign": note("skip", "an old test asks for the opposite")
            elif fix and sum("bugs fix 'add_subtracts' done" in line for line in open(here / "calls")) <= 2: text = "no idea yet"
            else: usual()""")
        self.answer("all")
        value = self.out["value"]
        self.assertEqual((value["fixed"], value["not_fixed"]), (["add_subtracts"], [{"id": "neg_keeps_sign", "why": "an old test asks for the opposite"}]), self.out)
        self.assertIn("no idea yet", [c["prompt"] for c in self.calls() if "Fix this bug in" in c["prompt"] and "add subtracts!" in c["prompt"]][2])

    def test_Po_a_suite_that_writes_ignored_files_beside_the_tests(self):
        (self.repo / "tests").mkdir()
        self.git("mv", "test_ok.py", "tests/test_ok.py")
        (self.repo / ".gitignore").write_text("__pycache__/\n*.log\n")
        (self.repo / "run.sh").write_text('echo $RANDOM >> tests/last.log; if [ -n "$1" ]; then python3 "$1"; else for t in tests/test_*.py; do python3 $t || exit 1; done; fi\n')
        self.git("add", "-A")
        self.git("commit", "-qm", "tests")
        self.start("""
            HEAD = "import sys; sys.path.insert(0, '.')\\n" + HEAD
            if look: text = found("add subtracts")
            elif prove: write("tests/test_add_subtracts.py", HEAD + BUGS[row] + "\\nunittest.main()\\n"); note("done", "it fails")
            else: usual()""", test="tests/test_{id}.py", run="PYTHONPATH=. bash run.sh")
        self.answer("all")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["add_subtracts"]), self.out)

    def test_Pp_code_beside_its_tests_named_by_its_whole_path(self):
        (self.repo / "pkg").mkdir()
        self.git("mv", "calc.py", "test_ok.py", "pkg/")
        (self.repo / "run.sh").write_text('cd pkg; if [ -n "$1" ]; then python3 -m unittest -q $(basename $1); else python3 -m unittest -q; fi\n')
        self.git("add", "-A")
        self.git("commit", "-qm", "pkg")
        self.start("""
            if look: text = found("add subtracts").replace('"calc.py"', json.dumps(os.getcwd() + "/pkg/calc.py"))
            elif prove: write("pkg/test_add_subtracts.py", HEAD + BUGS[row]); note("done", "it fails")
            else: write("pkg/calc.py", Path("pkg/calc.py").read_text().replace("a - b", "a + b"))""", test="pkg/test_{id}.py", run="bash run.sh")
        self.answer("all")
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["add_subtracts"]), self.out)
        self.assertEqual(self.book("SELECT file FROM bugs"), [("pkg/calc.py",)])

    def looks(self):
        return [c["prompt"] for c in self.calls() if "Look for bugs here" in c["prompt"]]

    def test_Pq_a_place_is_looked_at_again_until_nothing_new_comes_up(self):
        self.start("""
            if look: text = found("add subtracts") if "(none yet)" in P else found("neg keeps sign") if "neg_keeps_sign" not in P else found()
            else: usual()""")
        first, second, third = self.looks()
        self.assertIn("2 proved", self.out["reason"])
        self.assertNotIn("looked here before", first)
        self.assertIn("looked here before", second)
        self.assertIn("- add_subtracts, in calc.py: add subtracts!", second)
        self.assertIn("- neg_keeps_sign, in calc.py", third)
        self.answer("all")
        self.is_(("done", 7), "status", "agents")                                   # three look, two prove, two fix
        self.assertEqual((self.out["value"]["ok"], self.out["value"]["fixed"]), (True, ["add_subtracts", "neg_keeps_sign"]), self.out)

    def test_Pr_it_stops_looking_when_enough_are_proved_and_a_claim_that_falls_does_not_count(self):
        act = """
            if look: text = found("add subtracts", "mul is wrong") if "(none yet)" in P else found("neg keeps sign", "one too many")
            else: usual()"""
        self.start(act, most=2)
        self.assertEqual(len(self.looks()), 2)                                      # one of the two fell, so one more is wanted
        self.assertIn("Report at most 1,", self.looks()[1])
        self.assertEqual(self.book("SELECT id FROM bugs ORDER BY rowid"), [("add_subtracts",), ("mul_is_wrong",), ("neg_keeps_sign",)])
        self.assertIn("2 proved", self.out["reason"])

    def test_Ps_three_looks_at_most_or_as_many_as_asked_for(self):
        act = """
            if look: text = found(f"claim {P.count('- claim')}")
            else: note("skip", "no")"""
        self.start(act)
        self.assertEqual(len(self.looks()), 3)
        self.start(act, looks=1)
        self.assertEqual(len(self.looks()), 4)

    def test_Pt_only_the_place_that_had_something_is_looked_at_again(self):
        self.start("""
            if look: text = found("add subtracts") if "here: add" in P and "(none yet)" in P else found()
            else: usual()""", look=["add in calc.py", "mul in calc.py"])
        self.assertEqual(sorted(p.split("\n")[0] for p in self.looks()), ["Look for bugs here: add in calc.py"] * 2 + ["Look for bugs here: mul in calc.py"])

    def test_P8_missing_values_start_no_agent(self):
        self.assertIn("{id}", self.start(test="test.py")["reason"])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
