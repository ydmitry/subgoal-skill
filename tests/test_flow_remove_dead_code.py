"""flow/flows/remove-dead-code: a list made by a command, again after each round, and a memory of what stays. The harness is that of test_flow.py."""
import json
import subprocess
import unittest

import test_flow

# lists each def of lib.py whose name stands nowhere else in the code; exit 3 when there are some, as vulture does
UNUSED = """import re, sys
from pathlib import Path
code = "\\n".join(p.read_text() for p in sorted(Path(".").glob("*.py")) if p.name != "unused.py")
lines = Path("lib.py").read_text().split("\\n")
names = [(i, m[1]) for i, l in enumerate(lines, 1) if (m := re.match(r"def (\\w+)", l))]
gone = [f"lib.py:{i}: unused function '{n}'" for i, n in names if len(re.findall(rf"\\b{n}\\b", code)) == 1]
print("\\n".join(gone)); sys.exit(3 if gone else 0)
"""
LIB = "def used():\n    return 1\n\n\ndef helper():\n    return 2\n\n\ndef old():\n    return helper()\n\n\ndef by_name():\n    return 3\n"
TEST = "import unittest\nimport lib\n\n\nclass T(unittest.TestCase):\n    def test_used(self): self.assertEqual(lib.used(), 1)\n"
ARGS = {"list": "python3 unused.py", "found": 3, "test": "python3 -m unittest -q"}
AGENTS = """
    name = (re.findall(r"unused function '(\\w+)'", P) or [""])[0]
    def drop(n): write("lib.py", re.sub(rf"(?s)(\\n\\n\\n)?def {n}\\(.*?(?=\\n\\n\\ndef |\\Z)", "", Path("lib.py").read_text()).rstrip("\\n") + "\\n")
    def said(how, why): book(re.search(r"  (\\S+ note \\w+ \\w+ '.*') done", P)[1] + f" {how} '{why}'")
"""


class RemoveDeadCode(test_flow.FlowCase):
    def setUp(self):
        super().setUp()
        for name, text in (("lib.py", LIB), ("unused.py", UNUSED), ("test_lib.py", TEST), (".gitignore", "__pycache__/\n")):
            (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "lib")

    def env(self):                          # a fake agent is fast: a change of the same size in the same second would run old bytecode
        return super().env() | {"PYTHONDONTWRITEBYTECODE": "1"}

    def start(self, act, **args):
        self.claude(test_flow.textwrap.dedent(AGENTS) + test_flow.textwrap.dedent(act))
        return self.flow("run", "remove-dead-code", "--dir", self.repo, "--args", json.dumps(ARGS | args))

    USUAL = "if name == 'by_name': said('skip', 'called by name in the config')\nelse: drop(name); said('done', 'removed')"

    def test_D1_one_removal_leaves_the_next_and_what_stays_is_remembered(self):
        self.start(self.USUAL)
        self.is_(("done", 3), "status", "agents")                                   # old and by_name, then helper, which only old used
        value = self.out["value"]
        self.assertTrue(value["ok"], self.out)
        self.assertEqual(value["removed"], ["lib.py: unused function 'old'", "lib.py: unused function 'helper'"])
        self.assertEqual([(r["id"], r["why"]) for r in value["kept"]], [("lib.py: unused function 'by_name'", "called by name in the config")])
        self.assertEqual(self.tree("lib.py"), "def used():\n    return 1\n\n\ndef by_name():\n    return 3\n")
        self.git("apply", self.out["patch"])
        self.git("add", "-A")
        self.git("commit", "-qm", "taken")
        self.start(self.USUAL)
        self.is_(("done", 0), "status", "agents")                                   # nothing new, and no question asked twice

    def test_D2_a_removal_that_breaks_the_tests_is_taken_out_and_not_tried_again(self):
        self.start("drop(name); said('done', 'removed')\nif name == 'old': drop('used')")
        self.is_(("done",), "status")
        value = self.out["value"]
        self.assertEqual(value["tests_refused"], ["lib.py: unused function 'old'"])
        self.assertIn("without it the tests fail", [r["why"] for r in value["kept"]][0])
        self.assertIn("def old", self.tree("lib.py"))
        self.assertNotIn("by_name", self.tree("lib.py"))
        self.assertTrue(value["ok"])

    def test_D3_a_list_that_breaks_stops_before_any_agent(self):
        self.start("", list="python3 nothing_here.py")
        self.is_(("error", 0), "status", "agents")
        self.assertIn("could not be made", self.out["reason"])
        self.start("", found=0)
        self.assertIn("exit 3", self.out["reason"])
        self.assertEqual(self.calls(), [])

    def test_D6_what_the_tool_prints_as_an_error_is_not_an_item(self):
        self.start(self.USUAL, list="echo 'Installed 1 package' >&2; python3 unused.py")
        self.is_(("done", 3), "status", "agents")
        self.assertFalse([c for c in self.calls() if "Installed" in c["prompt"] or " add unused " in c["prompt"]])

    def test_D4_an_agent_that_only_says_so_is_refused(self):
        self.start("said('done', 'removed, promise')")
        self.is_(("done", 4), "status", "agents")                                   # two tries each
        value = self.out["value"]
        self.assertEqual((value["removed"], len(value["not_removed"]), value["listed_after"], value["run_again"]), ([], 2, 2, False))
        self.assertIn("Recorded done, but the command fails", self.calls()[-1]["prompt"])

    def flat(self, *names):
        (self.repo / "lib.py").write_text("def used(): return 1\n" + "".join(f"def {n}(): return 0\n" for n in names))
        self.git("commit", "-qam", "flat")

    FLAT = "write('lib.py', Path('lib.py').read_text().replace(f'def {name}(): return 0\\n', '')); said('done', 'removed')"

    def test_D7_neighbours_in_one_file_are_all_removed_with_one_agent_each(self):
        self.flat("a1", "a2", "a3", "a4", "a5")
        self.start(self.FLAT)
        self.is_(("done", 5), "status", "agents")
        self.assertEqual((len(self.out["value"]["removed"]), self.out["value"]["listed_after"]), (5, 0))

    def test_D7b_a_strict_whitespace_setting_refuses_no_removal(self):
        self.flat("a1")
        plain = self.env()
        (self.top / ".gitconfig").write_text("[apply]\n\twhitespace = error\n")     # the user's own: the copy has no .git with settings in it
        self.env = lambda: plain | {"HOME": str(self.top)}
        self.start("write('lib.py', 'def used(): return 1  \\n'); said('done', 'removed')")
        self.is_(("done", 1), "status", "agents")
        self.assertEqual((len(self.out["value"]["removed"]), self.tree("lib.py")), (1, "def used(): return 1  \n"))

    def test_D8_items_that_cannot_be_removed_do_not_crowd_out_the_rest(self):
        self.flat("a1", "a2", "z1", "z2")
        self.start("if name[0] == 'a': said('done', 'removed, promise')\nelse: " + self.FLAT, most=1)
        self.start("if name[0] == 'a': said('done', 'removed, promise')\nelse: " + self.FLAT, most=1)
        self.assertEqual(self.tree("lib.py"), "def used(): return 1\ndef a1(): return 0\ndef a2(): return 0\n")

    def test_Db_files_whose_removals_collide_are_all_removed(self):
        for n in range(4):
            (self.repo / f"m{n}.txt").write_text("unused\n")
        (self.repo / "index").write_text("".join(f"m{n}\n" for n in range(4)))
        self.git("add", "-A")
        self.git("commit", "-qm", "modules")
        self.start("""
            file = re.findall(r"(m\\d)\\.txt", P)[0]
            Path(file + ".txt").unlink(); write("index", Path("index").read_text().replace(file + "\\n", "")); note("done", "removed")""", list="ls m?.txt 2>/dev/null; true", found=0)
        self.assertEqual((len(self.out["value"]["removed"]), self.out["value"]["listed_after"]), (4, 0), f"{self.out}{self.said}")
        self.assertLessEqual(self.out["agents"], 7)                                 # four, and once more for each that collided

    def test_Dc_what_went_with_an_earlier_removal_costs_no_agent(self):
        self.start("""
            t = Path("lib.py").read_text(); write("lib.py", t[:t.index("\\n\\n\\ndef helper")] + "\\n"); said("done", "removed")""")
        self.is_(("done", 1), "status", "agents")
        self.assertEqual((len(self.out["value"]["removed"]), self.out["value"]["kept"]), (2, []), self.out)

    def test_Dd_tests_that_need_git_stop_it_before_any_agent(self):
        self.start("", test="git rev-parse HEAD && python3 -m unittest -q")
        self.is_(("error", 0), "status", "agents")
        self.assertIn("in a copy", self.out["reason"])

    def test_D9_tests_that_leave_files_behind_stop_it_before_any_agent(self):
        self.start("", test="date > report.xml; python3 -m unittest -q")
        self.is_(("error", 0), "status", "agents")
        self.assertIn("report.xml", self.out["reason"])

    def test_Da_a_try_that_is_killed_leaves_the_work_as_it_was(self):
        here = self.top / "run" / "flow"
        here.mkdir(parents=True)
        (here / "fits.sh").write_text((test_flow.FLOW.parent / "flows/remove-dead-code/fits.sh").read_text())
        (self.repo / "lib.py").write_text("def used(): return 1\n")
        (self.top / "p").write_text(self.git("diff"))
        self.git("checkout", "-q", "lib.py")
        fits = lambda test, **k: subprocess.run(["bash", here / "fits.sh", self.top / "p", test], cwd=self.repo, env=self.env(), capture_output=True, text=True, **k).returncode
        with self.assertRaises(subprocess.TimeoutExpired):
            fits("sleep 20", timeout=1)
        self.assertEqual((self.repo / "lib.py").read_text(), LIB)
        self.assertEqual((fits("grep -q used lib.py && ! grep -q helper lib.py"), fits("false")), (0, 1))
        (self.top / "p").write_text("no patch")
        self.assertEqual(fits("true"), 3)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_D5_what_stays_does_not_crowd_out_the_rest(self):
        self.start(self.USUAL, most=1)
        self.assertEqual(len(self.out["value"]["removed"]), 2, self.out)


if __name__ == "__main__":
    unittest.main()
