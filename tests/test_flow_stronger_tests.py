"""flow/flows/stronger-tests: bugs planted by a command, tests written for those that no test catches. The harness is that of test_flow.py."""
import json
import signal
import subprocess
import time
import unittest
from pathlib import Path

import test_flow

SHOP = "def fee(cents):\n    return 0 if cents >= 5000 else 500\n\n\ndef off(cents, percent):\n    return cents - cents * percent // 100\n"
HEAD = "import unittest\nimport shop\n\n\nclass T(unittest.TestCase):\n"
ARGS = {"files": ["shop.py"], "test": "test_{name}_more.py", "run": "python3 -m unittest -q"}
AGENTS = f"""
    HEAD = {HEAD!r}
    plant = "Think up at most" in P
    def bugs(*pairs): return "```json\\n" + json.dumps({{"bugs": [{{"old": o, "new": n, "why": "5000", "today": "the name says so"}} for o, n in pairs]}}) + "\\n```"
    LIMIT, CAUGHT, NOWHERE = (">= 5000", "> 5000"), ("cents - cents", "cents + cents"), ("not there", "x")
    def more(line):
        old = Path("test_shop_more.py").read_text() if Path("test_shop_more.py").exists() else HEAD
        write("test_shop_more.py", old + line)
    EDGE = "    def test_free_from_5000(self): self.assertEqual(shop.fee(5000), 0)\\n"
"""


class StrongerTests(test_flow.FlowCase):
    def setUp(self):
        super().setUp()
        (self.repo / "shop.py").write_text(SHOP)
        (self.repo / "test_shop.py").write_text(HEAD + "    def test_off(self): self.assertEqual(shop.off(100, 10), 90)\n    def test_fee(self): self.assertEqual(shop.fee(1), 500)\n")
        (self.repo / ".gitignore").write_text("__pycache__/\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "shop")

    def env(self):                          # a fake agent is fast: a change of the same size in the same second would run old bytecode
        return super().env() | {"PYTHONDONTWRITEBYTECODE": "1"}

    def start(self, act, **args):
        self.claude(test_flow.textwrap.dedent(AGENTS) + test_flow.textwrap.dedent(act))
        return self.flow("run", "stronger-tests", "--dir", self.repo, "--args", json.dumps(ARGS | args))

    def test_M1_a_bug_the_tests_miss_gets_a_test_and_one_they_catch_does_not(self):
        self.start("if plant: text = bugs(LIMIT, CAUGHT, NOWHERE)\nelse: more(EDGE)")
        self.is_(("done", 2), "status", "agents")
        value = self.out["value"]
        self.assertEqual((value["ok"], value["planted"], value["caught_before"], value["caught_now"], value["unusable"]), (True, 2, 1, 2, ["shop-3"]))
        self.assertEqual(self.tree("shop.py"), SHOP)                                # every planted bug is out again
        self.assertEqual(self.git("apply", "--numstat", self.out["patch"]).split()[2], "test_shop_more.py")

    def test_M2_a_test_that_does_not_catch_it_or_fails_anyway_does_not_count(self):
        self.start("""
            if plant: text = bugs(LIMIT)
            elif "still passes with the bug in" in P: more("    def test_wrong(self): self.assertEqual(shop.fee(1), 1)\\n")
            else: more("    def test_far(self): self.assertEqual(shop.fee(9000), 0)\\n")""")
        self.is_(("done", 2), "status", "agents")
        self.assertEqual(len(self.calls()), 3)                                      # the second step was told what the command said
        value = self.out["value"]
        self.assertEqual((value["ok"], value["caught_now"], [b["id"] for b in value["still_missed"]]), (True, 0, ["shop-1"]))
        self.assertEqual(self.git("apply", "--numstat", self.out["patch"], "--allow-empty"), "")

    def test_M3_two_bugs_of_one_file_share_its_test_file(self):
        self.start("""
            if plant: text = bugs(LIMIT, ("cents * percent", "cents * min(percent, 50)"))
            elif "min(percent" in P: more("    def test_all_off(self): self.assertEqual(shop.off(100, 100), 0)\\n")
            else: more(EDGE)""")
        self.assertEqual((self.out["value"]["caught_before"], self.out["value"]["caught_now"], self.out["value"]["still_missed"]), (0, 2, []), self.out)
        self.assertIn("test_all_off", self.tree("test_shop_more.py"))
        self.assertIn("test_free_from_5000", self.tree("test_shop_more.py"))

    def test_M4_a_patch_that_changes_more_than_the_test_is_left_out(self):
        self.start("if plant: text = bugs(LIMIT)\nelse: more(EDGE); write('a', 'more')")
        value = self.out["value"]
        self.assertIn("other files", value["still_missed"][0]["said"])
        self.assertEqual(self.tree("a"), "a\n")

    def test_M5_a_run_stopped_with_a_bug_planted_leaves_none_and_counts_right_after_a_resume(self):
        self.claude(test_flow.textwrap.dedent(AGENTS) + "if plant: text = bugs(('>= 5000', '> 5000 or __import__(\"time\").sleep(2)'))\nelse: more(EDGE)\n")
        run = subprocess.Popen(["node", test_flow.FLOW, "run", "stronger-tests", "--dir", self.repo, "--args", json.dumps(ARGS)], env=self.env(),
                               cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        end = time.monotonic() + 30
        while time.monotonic() < end and not any("sleep(2)" in p.read_text() for p in (self.top / "data").rglob("copy-*/shop.py")):
            time.sleep(0.02)
        time.sleep(0.3)
        run.send_signal(signal.SIGINT)
        out, _ = run.communicate(timeout=30)
        self.out = json.loads(out.strip().splitlines()[-1])
        self.is_(("stopped",), "status")
        self.assertEqual(Path(self.out["patch"]).read_text(), "")
        self.flow("resume", self.out["run"])
        self.is_(("done",), "status")
        self.assertEqual((self.out["value"]["planted"], self.out["value"]["unusable"]), (1, []))
        self.assertEqual(self.tree("shop.py"), SHOP)

    def plant(self, *argv, limit=None):
        """plant.mjs by hand, in the repository"""
        here = self.top / "run" / "flow"
        here.mkdir(parents=True, exist_ok=True)
        (here / "plant.mjs").write_text((test_flow.FLOW.parent / "flows/stronger-tests/plant.mjs").read_text())
        if limit:
            (here.parent / "planted" / "limit").write_text(str(limit))
        return subprocess.run(["node", here / "plant.mjs", *argv], cwd=self.repo, capture_output=True, text=True, env=self.env(), timeout=60)

    def test_M7_a_bug_that_never_ends_is_caught_and_leaves_no_process(self):
        run = f"python3 -c \"import shop; shop.off(1, 1)\" {self.top}/mark; true"
        self.assertEqual(self.plant("time", run).returncode, 0)
        self.assertEqual(self.plant("save", "x", "shop.py", "return cents - cents", "while True: pass\n    return cents - cents", run, "t.py").returncode, 0)
        self.assertEqual(self.plant("missed", "x", limit=1000).returncode, 1)
        self.assertEqual(subprocess.run(["pgrep", "-f", f"{self.top}/mark"], capture_output=True, text=True).stdout, "")
        self.assertEqual((self.repo / "shop.py").read_text(), SHOP)

    def test_M8_a_script_that_breaks_does_not_read_as_caught(self):
        self.assertEqual(self.plant("missed", "nothing").returncode, 2)

    def test_M9_line_ends_of_windows(self):
        self.git("config", "core.autocrlf", "false")
        (self.repo / "shop.py").write_bytes(SHOP.replace("\n", "\r\n").encode())
        self.git("commit", "-qam", "crlf")
        self.start("if plant: text = bugs(('def fee(cents):\\n    return 0 if cents >= 5000', 'def fee(cents):\\n    return 0 if cents > 5000'))\nelse: more(EDGE)")
        self.assertEqual((self.out["value"]["planted"], self.out["value"]["caught_now"]), (1, 1), self.out)

    def test_Ma_a_test_that_is_there_already_has_to_stay(self):
        (self.repo / "test_shop_more.py").write_text(HEAD + "    def test_mine(self): self.assertEqual(shop.off(10, 50), 5)\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "mine")
        self.start("""
            if plant: text = bugs(LIMIT)
            elif "have to stay" in P: write("test_shop_more.py", HEAD + "    def test_mine(self): self.assertEqual(shop.off(10, 50), 5)\\n" + EDGE)
            else: write("test_shop_more.py", HEAD + EDGE)""", test="./test_{name}_more.py")
        self.assertEqual(len(self.calls()), 3)
        self.assertEqual(self.out["value"]["caught_now"], 1, self.out)
        self.assertIn("test_mine", self.tree("test_shop_more.py"))

    def test_Mb_a_resume_with_an_edited_script_counts_right(self):
        self.claude(test_flow.textwrap.dedent(AGENTS) + "if plant: text = bugs(LIMIT, ('cents * percent', 'cents * min(percent, 50)'))\nelif 'min(percent' not in P: more(EDGE)\n")
        self.flow("run", "stronger-tests", "--dir", self.repo, "--args", json.dumps(ARGS), "--max-agents", "2")
        self.is_(("stopped",), "status")
        self.flow("resume", self.out["run"], "--script", "stronger-tests")
        self.assertEqual((self.out["value"]["caught_now"], [b["id"] for b in self.out["value"]["still_missed"]]), (1, ["shop-2"]), self.out)

    def test_Mc_tests_that_need_git_stop_it_before_any_agent(self):
        self.start("", run="git rev-parse HEAD && python3 -m unittest -q")
        self.is_(("error", 0), "status", "agents")
        self.assertIn("in a copy", self.out["reason"])

    def test_Md_a_result_that_looks_wrong_today_gets_no_test_and_is_told(self):
        self.start("""
            if plant: text = bugs(LIMIT, ("cents * percent", "cents * min(percent, 50)")).replace('{"bugs"', '{"suspects": ["off(1, -5) gives a surcharge"], "bugs"')
            elif "min(percent" in P: more("    def test_all_off(self): self.assertEqual(shop.off(100, 100), 0)\\n")
            else: sh("node \\"$FLOW_DIR/plant.mjs\\" suspect shop-1 'the page says free over 5000, not from 5000'")""")
        self.is_(("done", 3), "status", "agents")
        self.assertEqual(len(self.calls()), 3)                                      # no second step that talks it into a test
        value = self.out["value"]
        self.assertEqual((value["ok"], value["planted"], value["caught_now"], value["still_missed"]), (True, 2, 1, []), self.out)
        self.assertEqual(value["suspects"], [{"file": "shop.py", "what": "off(1, -5) gives a surcharge"},
                                             {"file": "shop.py", "what": "the page says free over 5000, not from 5000", "old": ">= 5000", "new": "> 5000"}])
        self.assertNotIn("5000", self.tree("test_shop_more.py"))

    def test_Me_a_suspect_that_the_user_calls_right_gets_its_test_by_feedback(self):
        self.start("""if plant: text = bugs(LIMIT)
elif "it is right" in P: sh("node \\"$FLOW_DIR/plant.mjs\\" right shop-1"); more(EDGE)
else: sh("node \\"$FLOW_DIR/plant.mjs\\" suspect shop-1 'looks wrong'")""")
        self.assertEqual([s["what"] for s in self.out["value"]["suspects"]], ["looks wrong"], self.out)
        self.flow("feedback", self.out["run"], "shop-1", "it is right, write the test")
        self.assertEqual((self.out["value"]["caught_now"], self.out["value"]["suspects"]), (1, []), self.out)
        self.assertIn("test_free_from_5000", self.tree("test_shop_more.py"))

    def test_Mf_the_writer_reads_why_today_is_right_and_may_run_any_command(self):
        self.start("if plant: text = bugs(LIMIT)\nelse: more(EDGE)")
        writer = self.calls()[1]
        self.assertIn("the name says so", writer["prompt"])
        self.assertIn("Bash", writer["argv"])
        self.assertIn(ARGS["run"], self.calls()[0]["prompt"])

    SUSPECT = """
def suspect(i, why): sh(f"node \\"$FLOW_DIR/plant.mjs\\" suspect {i} '{why}'")
def right(i): sh(f"node \\"$FLOW_DIR/plant.mjs\\" right {i}")
TWO = bugs(LIMIT, ("cents * percent", "cents * min(percent, 50)"))
ALL_OFF = "    def test_all_off(self): self.assertEqual(shop.off(100, 100), 0)\\n"
"""

    def test_Mg_a_suspect_with_a_test_beside_it_loses_the_test(self):
        self.start(self.SUSPECT + "if plant: text = bugs(LIMIT)\nelif 'has to be as it was' in P: Path('test_shop_more.py').unlink()\nelse: more(EDGE); suspect('shop-1', 'over, not from')")
        value = self.out["value"]
        self.assertEqual((value["caught_now"], [s["what"] for s in value["suspects"]]), (0, ["over, not from"]), self.out)
        self.assertEqual(Path(self.out["patch"]).read_text(), "")

    def test_Mh_a_suspect_that_another_test_asks_for_is_told_all_the_same(self):
        self.start(self.SUSPECT + "if plant: text = bugs(LIMIT, ('cents >= 5000', 'cents >= 5001'))\nelif '5001' in P: more(EDGE)\nelse: suspect('shop-1', 'over, not from')")
        value = self.out["value"]
        self.assertEqual((value["planted"], value["caught_now"], [(s["what"], s["tested"]) for s in value["suspects"]]), (2, 1, [("over, not from", True)]), self.out)

    def test_Mi_feedback_that_today_is_wrong_takes_the_test_out(self):
        self.start(self.SUSPECT + "if plant: text = bugs(LIMIT)\nelif 'it is wrong' in P: Path('test_shop_more.py').unlink(); suspect('shop-1', 'over, not from')\nelse: more(EDGE)")
        self.assertEqual(self.out["value"]["caught_now"], 1)
        self.flow("feedback", self.out["run"], "shop-1", "it is wrong, drop the test")
        value = self.out["value"]
        self.assertEqual((value["caught_now"], [s["what"] for s in value["suspects"]], Path(self.out["patch"]).read_text()), (0, ["over, not from"], ""), self.out)

    def test_Mj_feedback_on_a_test_may_rename_it(self):
        self.start("if plant: text = bugs(LIMIT)\nelif 'better name' in P: write('test_shop_more.py', HEAD + EDGE.replace('test_free_from_5000', 'test_no_fee_at_the_limit'))\nelse: more(EDGE)")
        self.flow("feedback", self.out["run"], "shop-1", "give it a better name")
        self.assertIn("test_no_fee_at_the_limit", self.tree("test_shop_more.py"))
        self.assertNotIn("test_free_from_5000", self.tree("test_shop_more.py"))
        self.assertEqual(self.out["value"]["caught_now"], 1, self.out)

    def test_Mk_a_suspect_called_right_after_another_test_went_in(self):
        self.start(self.SUSPECT + "if plant: text = TWO\nelif 'min(percent' in P: more(ALL_OFF)\nelif 'it is right' in P: right('shop-1'); more(EDGE)\n"
                   "elif 'is written already' in P: more(EDGE)\nelse: suspect('shop-1', 'over, not from')")
        self.flow("feedback", self.out["run"], "shop-1", "it is right, write the test")
        value = self.out["value"]
        self.assertEqual((value["caught_now"], value["suspects"], value["still_missed"]), (2, [], []), self.out)
        for name in ("test_free_from_5000", "test_all_off"):
            self.assertIn(name, self.tree("test_shop_more.py"))

    def test_M6_two_files_of_one_name_and_missing_values_start_no_agent(self):
        self.assertIn("same name", self.start("", files=["a/x.py", "b/x.py"])["reason"])
        self.assertIn("{name}", self.start("", test="t.py")["reason"])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
