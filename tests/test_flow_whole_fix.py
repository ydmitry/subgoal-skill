"""flow/flows/whole-fix: the fix, hunts that need a failing test, the referee, and the completed fix. The harness is that of test_flow.py."""
import json
import unittest

import test_flow

OLD = "def kind(n):\n    return 'small'\n"
TEST = "import sys\nfrom kind import kind\nassert kind(1) == 'small'\n"
ARGS = {"issue": "kind(10) says small. Numbers from 10 on are big, negative ones are small.", "run": "sh run.sh"}
AGENTS = """
    who = "hunt" if "You did not write it" in P else "referee" if "You decide whether" in P else "more" if "but not wholly" in P else "fix"
    HALF = "def kind(n):\\n    return 'big' if n == 10 else 'small'\\n"
    WHOLE = "def kind(n):\\n    return 'big' if n >= 10 else 'small'\\n"
    def verdict(**v): global text; text = json.dumps(v)
"""


class WholeFix(test_flow.FlowCase):
    def setUp(self):
        super().setUp()
        for name, text in {"kind.py": OLD, "test_a.py": TEST, "run.sh": "for t in test_*.py; do python3 $t || exit 1; done\n", ".gitignore": "__pycache__/\n"}.items():
            (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "old")

    def env(self):
        return super().env() | {"PYTHONDONTWRITEBYTECODE": "1"}

    def start(self, act, **more):
        self.claude(test_flow.textwrap.dedent(AGENTS) + test_flow.textwrap.dedent(act))
        self.flow("run", "whole-fix", "--dir", self.repo, "--args", json.dumps(ARGS | more))
        return self.out.get("value")

    def test_W1_a_gap_proved_by_a_test_is_closed_and_the_hunt_goes_on(self):
        value = self.start("""
            if who == 'fix': write('kind.py', HALF)
            if who == 'hunt' and 'n == 10' in Path('kind.py').read_text(): write('test_b.py', "from kind import kind\\nassert kind(11) == 'big'\\n"); text = 'GAP eleven'
            if who == 'referee': verdict(only_tests=True, demanded='GAP eleven' in P, by='numbers from 10 on are big')
            if who == 'more': write('kind.py', WHOLE)
        """)
        self.assertEqual((value["ok"], value["found"], value["refused"]), (True, ["numbers from 10 on are big"], []), self.out)
        self.assertIn(">= 10", self.tree("kind.py"))
        self.is_(("done", 6), "status", "agents")                                   # fix, hunt, referee, more, two quiet hunts

    def test_W2_what_the_referee_refuses_leaves_nothing_and_is_told_to_the_next(self):
        value = self.start("""
            if who == 'fix': write('kind.py', WHOLE)
            if who == 'hunt' and 'REFUSED' not in P: write('test_b.py', "from kind import kind\\nassert kind('x') == 'none'\\n")
            if who == 'referee': verdict(only_tests=True, demanded=False, by='REFUSED: nobody promised words')
        """)
        self.assertEqual((value["ok"], value["found"], value["refused"]), (True, [], ["REFUSED: nobody promised words"]), self.out)
        self.assertFalse((self.top / "x").exists())
        self.assertNotIn("test_b", open(self.out["patch"]).read())
        self.is_(("done", 4), "status", "agents")

    def test_W2b_a_strict_whitespace_setting_does_not_keep_what_was_refused(self):
        (self.repo / "b").write_text("b  \n")
        self.git("commit", "-qam", "blanks at the end of a line")
        self.git("config", "apply.whitespace", "error")
        value = self.start("""
            if who == 'fix': write('kind.py', WHOLE)
            if who == 'hunt' and 'REFUSED' not in P: write('test_b.py', "from kind import kind\\nassert kind('x') == 'none'  \\n"); write('b', 'b\\n')
            if who == 'referee': verdict(only_tests=True, demanded=False, by='REFUSED: nobody promised words')
        """)
        self.assertIn("shows it):\n- `b`\n- `test_b.py`\n", self.calls()[2]["prompt"])   # the referee is told the files, and no warning of git's
        self.assertEqual((value["ok"], self.tree("b")), (True, "b  \n"))
        self.assertNotIn("test_b", open(self.out["patch"]).read())

    def test_W3_a_gap_nobody_can_close_takes_its_test_back(self):
        value = self.start("""
            if who == 'fix': write('kind.py', HALF)
            if who == 'hunt' and 'demanded, but' not in P: write('test_b.py', "from kind import kind\\nassert kind(11) == 'big'\\n")
            if who == 'referee': verdict(only_tests=True, demanded=True, by='from 10 on')
        """)
        self.assertEqual((value["ok"], value["found"]), (True, []), self.out)
        self.assertIn("no fix was found", value["refused"][0])
        self.assertNotIn("test_b", open(self.out["patch"]).read())

    def test_W4_a_fix_that_leaves_the_tests_broken_is_not_hunted(self):
        value = self.start("write('kind.py', 'def kind(n):\\n    return None\\n')")
        self.assertEqual((value["ok"], value["found"], value["refused"]), (False, [], []), self.out)
        self.is_(("done", 2), "status", "agents")                                   # fix, repair: no hunt
        self.assertIn("AssertionError", value["suite"])

    def test_W4b_a_usage_limit_cuts_the_fix_and_a_resume_goes_on(self):
        self.start("write('kind.py', 'def kind(n):\\n'); down('You have hit your usage limit')")
        self.is_(("stopped",), "status")
        self.claude(test_flow.textwrap.dedent(AGENTS) + "if who == 'fix': write('kind.py', WHOLE)")
        self.flow("resume", self.out["run"])
        self.is_(("done", 4), "status", "agents")                                   # the fix twice, two quiet hunts
        self.assertTrue(self.out["value"]["ok"], self.out)

    def test_W5_allow_holds_for_every_agent_and_each_may_run_the_tests(self):
        act = """
            if who == 'fix' and 'no longer all pass' not in P: write('kind.py', 'def kind(n):\\n    return None\\n')
            if who == 'fix' and 'no longer all pass' in P: write('kind.py', HALF)
            if who == 'hunt' and 'n == 10' in Path('kind.py').read_text(): write('test_b.py', "from kind import kind\\nassert kind(11) == 'big'\\n")
            if who == 'referee': verdict(only_tests=True, demanded=True, by='from 10 on') if 'reply fitted' in P or 'Reply again' in P else None
            if who == 'more': write('kind.py', WHOLE)
        """
        def rules():
            return [c["argv"][c["argv"].index("--settings") + 2:] for c in self.calls()]
        self.assertEqual(self.start(act, allow=["Bash(ls:*)"])["found"], ["from 10 on"], self.out)
        self.assertEqual(len(rules()), 8)                                           # fix, repair, hunt, referee and its second reply, more, two quiet hunts
        for allowed in rules():
            self.assertIn("Bash(ls:*)", allowed)
            self.assertTrue(any("sh run.sh" in rule for rule in allowed), allowed)
            self.assertNotIn("Bash", allowed)                                       # that rule alone is any command
        (self.top / "calls").unlink()
        self.start(act)
        self.assertTrue(all({"Bash", "Read"} <= set(allowed) for allowed in rules()), rules())


if __name__ == "__main__":
    unittest.main()
