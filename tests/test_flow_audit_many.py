"""flow/flows/audit-many: one agent a thing, a command that confirms, a second look where something turned up, and the skeptic. The harness is that of test_flow.py."""
import json
import unittest
from pathlib import Path

import test_flow

ARGS = {"items": ["one", "two"], "what": "WHAT-TO-LOOK-FOR", "place": "things/{id}", "found": "found/{id}.json", "confirm": "python3 confirm.py {id}", "protect": ["things", "confirm.py"]}
CONFIRM = "import json, sys\nfrom pathlib import Path\ns = sys.argv[1]\nfs = json.loads(Path(f'found/{s}.json').read_text())\nsys.exit(any(f['word'] not in Path(f'things/{s}').read_text() for f in fs))\n"
AGENTS = """
    who = "skeptic" if "try to refute" in P else "again" if "was audited once" in P else "look"
    id = "one" if "`one`" in P else "two"
    f = Path(f"found/{id}.json"); f.parent.mkdir(exist_ok=True)
    had = json.loads(f.read_text()) if f.exists() else []
    def found(*words): f.write_text(json.dumps(had + [{"word": w} for w in words]))
    def judged(*bad): f.write_text(json.dumps([h | {"real": h["word"] not in bad, "because": "read it"} for h in had]))
"""


class AuditMany(test_flow.FlowCase):
    def setUp(self):
        super().setUp()
        (self.repo / "things").mkdir()
        for name, text in {"things/one": "rust mould\n", "things/two": "fine\n", "confirm.py": CONFIRM}.items():
            (self.repo / name).write_text(text)
        self.git("add", "-A")
        self.git("commit", "-qm", "things")

    def start(self, act, **args):
        self.claude(test_flow.textwrap.dedent(AGENTS) + test_flow.textwrap.dedent(act))
        self.flow("run", "audit-many", "--dir", self.repo, "--args", json.dumps(ARGS | args))
        return self.out["value"]

    def test_A1_a_second_look_only_where_something_turned_up_and_the_skeptic_reads_the_rest(self):
        value = self.start("""
            if who == 'look': found(*(['rust'] if id == 'one' else []))
            if who == 'again': found('mould')
            if who == 'skeptic': judged('rust')
        """)
        self.assertEqual((value["ok"], value["findings"], value["refused"]), (True, {"one": 1, "two": 0}, {"one": 1}), self.out)
        self.is_(("done", 4), "status", "agents")                                   # two looks, one again, one skeptic
        self.assertEqual([x["word"] for x in json.loads(self.tree("found/one.json"))], ["mould"])
        self.assertEqual(json.loads(self.tree("found/two.json")), [])

    def test_A2_a_finding_that_no_command_confirms_does_not_count(self):
        value = self.start("if who == 'look': found(*(['dust'] if id == 'one' else []))")
        self.assertEqual((value["ok"], value["findings"], value["not_done"]), (False, {"one": 0, "two": 0}, ["one"]), self.out)

    def test_A3_a_second_look_that_finds_nothing_leaves_the_first_findings(self):
        value = self.start("if who == 'look': found(*(['rust'] if id == 'one' else []))\nif who == 'skeptic': judged()")
        self.assertEqual((value["ok"], value["findings"], value["refused"]), (True, {"one": 1, "two": 0}, {}), self.out)

    def test_A5_a_patch_that_is_refused_is_told_and_what_was_found_before_it_stays(self):
        for stage, item, findings in (("look", "look 1 two", {"one": 2, "two": 0}), ("again", "look 2 two", {"one": 2, "two": 1}), ("skeptic", "skeptic two", {"one": 2, "two": 2})):
            with self.subTest(stage):
                value = self.start(f"""
                    if who == 'look': found('rust' if id == 'one' else 'fi')
                    if who == 'again': found('mould' if id == 'one' else 'ne')
                    if who == 'skeptic': judged()
                    if who == '{stage}': write('notes', id)                         # both agents leave a file of this name
                """)
                self.assertEqual((value["ok"], value["findings"], len(value["not_done"])), (False, findings, 1), self.out)
                self.assertRegex(value["not_done"][0], f"^{item} .*refused.*notes: already exists")
                patch = value["not_done"][0].split("its patch ")[1].split(": error")[0]
                self.assertIn("found/two.json", Path(patch).read_text())             # what the agent wrote can still be read there

    def test_A4_a_name_with_a_space_and_a_quote_is_one_word(self):
        (self.repo / "things/it's 3").write_text("rust\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "three")
        value = self.start("""
            f = Path("found/it's 3.json"); had = json.loads(f.read_text()) if f.exists() else []
            if who == 'look': found('rust')
            if who == 'skeptic': judged()
        """, items=["it's 3"])
        self.assertEqual((value["ok"], value["findings"]), (True, {"it's 3": 1}), self.out)


if __name__ == "__main__":
    unittest.main()
