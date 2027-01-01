"""flow/: workflows whose agents are subgoal runs. The real flow.mjs calls the real subgoal, which calls a fake `claude`: a small
program that runs the test's own act(prompt) in the folder and prints what claude would. No model. Skipped without node 22.13."""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

FLOW = Path(__file__).resolve().parent.parent / "flow" / "flow.mjs"
CLAUDE = """#!{python}
import json, os, re, subprocess, sys, time
from pathlib import Path
P = sys.stdin.read()
here = Path({here!r})
with open(here / "calls", "a") as f:
    f.write(json.dumps({{"argv": sys.argv[1:], "prompt": P, "cwd": os.getcwd()}}) + "\\n")
def sh(command): return subprocess.run(command, shell=True, capture_output=True, text=True).stdout
def write(name, text): Path(name).write_text(text)
def down(error): print(json.dumps({{"type": "result", "is_error": True, "result": error}})); sys.exit(1)
# in a logbook flow: the row's id, and the two commands the prompt gives
row = (re.findall(r"note \\w+ \\w+ '(.*?)' done", P) or [""])[-1]
def book(line): return subprocess.run(line, shell=True, check=True, capture_output=True, text=True)
def note(said, why): book(re.search(r"  (\\S+ note \\w+ \\w+ '.*?') done", P)[1] + f" {{said}} '{{why}}'")
def add(name): book(re.search(r"  (\\S+ add \\w+) ", P)[1] + " " + name)
text = "ok"
{act}
print(json.dumps({{"type": "result", "result": text, "usage": {{"input_tokens": 100}}, "total_cost_usd": 0.01}}))
"""
FILES = {"files": ["a", "b"], "test": 'grep -q OK "$1"'}


def node():
    try:
        version = subprocess.run(["node", "--version"], capture_output=True, text=True, check=True).stdout
        return tuple(map(int, version.strip("v\n").split(".")[:2])) >= (22, 13)
    except (OSError, subprocess.CalledProcessError):
        return False


@unittest.skipUnless(node(), "needs node 22.13 or later")
class FlowCase(unittest.TestCase):
    def setUp(self):
        self.top, self.said = Path(tempfile.mkdtemp()).resolve(), ""
        self.addCleanup(self.clean)
        self.repo = self.top / "repo"
        self.repo.mkdir()
        for name, text in (("a", "a\n"), ("b", "b\n"), ("n", "0\n")):
            (self.repo / name).write_text(text)
        self.git("init", "-q")
        self.git("add", "-A")
        self.git("commit", "-qm", "s")

    def clean(self):
        subprocess.run(["pkill", "-KILL", "-f", f"{self.top}/"], check=False)
        shutil.rmtree(self.top, ignore_errors=True)

    def git(self, *args):
        return subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "-c", "core.hooksPath=/dev/null", *args],
                              check=True, capture_output=True, text=True).stdout

    def claude(self, act):
        """What the agent does from now on: Python, with the prompt in P; `text` is its reply."""
        path = self.top / "bin" / "claude"
        path.parent.mkdir(exist_ok=True)
        new = path.with_name("new")
        new.write_text(CLAUDE.format(python=sys.executable, here=str(self.top), act=textwrap.dedent(act)))
        new.chmod(0o755)
        new.rename(path)

    def env(self):
        keep = {k: os.environ[k] for k in ("HOME", "TMPDIR", "LANG") if k in os.environ}
        return keep | {"PATH": f"{self.top / 'bin'}:{os.environ['PATH']}", "XDG_DATA_HOME": str(self.top / "data"), "XDG_CONFIG_HOME": str(self.top / "config")}

    def flow(self, *argv):
        """-> the run's last line as a dict, with the exit code in `exit`"""
        done = subprocess.run(["node", FLOW, *map(str, argv)], env=self.env(), cwd=self.repo, capture_output=True, text=True, timeout=120)
        self.said = done.stderr
        last = (done.stdout.strip().splitlines() or [""])[-1]
        self.out = json.loads(last) if last.startswith("{") else {"text": done.stdout}
        self.out["exit"] = done.returncode
        return self.out

    def script(self, body, name="t"):
        path = self.top / f"{name}.js"
        path.write_text(f"export const meta = {{ name: '{name}', description: '{name}' }}\n{textwrap.dedent(body)}")
        return path

    def run_script(self, body, args=None, *more):
        return self.flow("run", self.script(body), "--dir", self.repo, *(["--args", json.dumps(args)] if args else []), *more)

    def calls(self):
        """What the fake claude was called with; the permission rules stand as words of their own at the end of `argv`."""
        log = self.top / "calls"
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        for argv in (c["argv"] for c in calls if "--settings" in c["argv"]):
            argv += json.loads(argv[argv.index("--settings") + 1])["permissions"]["allow"]
        return calls

    def tree(self, name):
        return (self.top / "data/subgoal/flow/runs" / self.out["run"] / "wt" / name).read_text()

    def is_(self, expected, *keys):
        self.assertEqual(tuple(self.out.get(k) for k in keys), expected, f"{self.out}\n{self.said}")


class Calls(FlowCase):
    def test_W1_subgoal_with_a_check(self):
        self.claude("write('n', '3'); text = 'I did it'")
        self.run_script("return await subgoal('n is 3', { check: 'test $(cat n) = 3', protect: ['a'], minutes: 5, label: 'three' })")
        self.is_(("done", 0, 1, 100, 0.01, 0), "status", "exit", "agents", "tokens", "cost_usd", "uncounted")
        value = self.out["value"]
        self.assertEqual((value["met"], value["reason"], value["text"], value["steps"]), (True, "goal_met", "I did it", 1))
        self.assertIn("+3", Path(self.out["patch"]).read_text())
        self.assertEqual((self.repo / "n").read_text(), "0\n")                      # the checkout is untouched
        self.assertIn("Bash(test $(cat n) = 3)", self.calls()[0]["argv"])

    def test_W2_an_unmet_goal_is_an_answer_not_an_error(self):
        self.claude("")
        self.run_script("const r = await subgoal('n is 3', { check: 'false', steps: 2 }); return [r.met, r.reason]")
        self.is_(("done", [False, "out_of_iterations"]), "status", "value")
        self.assertEqual(len(self.calls()), 2)

    def test_W2b_a_command_ends_when_it_ends_not_with_a_process_it_leaves(self):
        left = f"'{sys.executable}', '-c', 'import time; time.sleep(20)', '{self.top}/left'"
        for session in (False, True):                                               # in the command's group, and a daemon with a session of its own
            leave = f'{sys.executable} -c "import subprocess; subprocess.Popen([{left}], start_new_session={session})"'
            self.run_script("const r = await check(args, { minutes: 0.15 }); return [r.code, r.tail]", f"echo up; {leave}; exit 3")
            self.is_(("done", [3, "up\n"]), "status", "value")
        self.run_script("return (await check(args)).tail", "echo é; echo late > >(sleep 0.3; cat); printf 'x%.0s' {1..5000}; echo é")
        self.is_(("x" * 3993 + "é\nlate\n",), "value")

    def test_W8_a_long_result_arrives_whole_at_a_reader_that_is_slow(self):
        flow = subprocess.Popen(["node", FLOW, "run", self.script("return 'x'.repeat(400000)"), "--dir", self.repo], env=self.env(), cwd=self.repo,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        time.sleep(2)                                                               # the pipe is full by now, and nobody has read from it
        out, _ = flow.communicate(timeout=60)
        self.assertEqual((flow.returncode, len(json.loads(out)["value"])), (0, 400000))

    def test_W8b_a_reader_that_has_gone_does_not_hide_how_the_run_ended(self):
        flow = subprocess.Popen(["node", FLOW, "run", self.script("await ask('?'.repeat(400000))"), "--dir", self.repo], env=self.env(), cwd=self.repo,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        flow.stdout.close()
        said = flow.stderr.read()
        flow.stderr.close()
        self.assertEqual(flow.wait(timeout=60), 3, said)
        self.assertNotIn("EPIPE", said)

    def test_W3_agent_returns_text_or_what_the_schema_asks(self):
        self.claude("text = 'plain' if 'JSON Schema' not in P else 'no json' if 'refused' not in P else '```json\\n{\"n\": 5}\\n```'")
        self.run_script("""
            const s = { type: 'object', required: ['n'], properties: { n: { type: 'integer' } } }
            return [await agent('say'), await agent('count', { schema: s })]""")
        self.is_(("done", ["plain", {"n": 5}]), "status", "value")
        self.assertEqual(len(self.calls()), 3)                                      # the refused reply was followed up once

    def test_W3b_a_changed_protected_file_fails_an_agent_with_a_schema_too(self):
        script = """
            const o = { protect: ['a'], schema: { type: 'object', required: ['n'] } }
            try { return await agent('count', o) } catch (e) { return e.message }"""
        for act, calls in (("write('a', 'x'); text = '{\"n\": 5}'", 1), ("write('a', 'x'); text = 'no json'", 1),           # not asked for its reply again
                           ("if 'refused' in P: write('a', 'x')\ntext = '{\"n\": 5}' if 'refused' in P else 'no json'", 2)):  # changed while it replied again
            with self.subTest(act):
                before = len(self.calls())
                self.claude(act)
                self.run_script(script)
                self.assertIn("the worker changed protected paths: a", self.out["value"])
                self.assertEqual(len(self.calls()) - before, calls)

    def test_W4_two_worktrees_side_by_side_and_a_conflict_is_refused_whole(self):
        self.claude("write('a' if 'Make A' in P else 'b', 'new') if 'same' not in P else write('a', P[:9])")
        body = """
            const rs = await parallel(args.map(p => () => agent(p, { isolation: 'worktree' })))
            const put = []; for (const r of rs) put.push((await apply(r.patch)).ok); return put"""
        self.run_script(body, ["Make A", "Make B"])
        self.is_(([True, True],), "value")
        self.assertEqual((self.tree("a"), self.tree("b")), ("new", "new"))
        self.run_script(body, ["1 same", "2 same"])
        self.is_(([True, False],), "value")
        self.assertNotIn("<<<<", self.tree("a"))

    def test_W4b_the_user_s_git_settings_leave_the_patches_alone(self):
        """Each of these alone makes a patch that git refuses, or one that says something else. All at once: the first one that gets through fails this."""
        plain, tool = self.env(), self.top / "tool"
        tool.write_text('#!/bin/sh\necho "$1 --- 1/1 --- Text"\n')                  # such as difftastic: nothing that git could apply
        tool.chmod(0o755)
        (self.repo / ".git/info/attributes").write_text("a diff=mine\n")
        for key, value in {"diff.noprefix": "true", "diff.srcPrefix": "x/y/", "diff.context": "0", "color.ui": "always", "color.diff": "always", "diff.external": tool,
                           "diff.mine.command": tool, "diff.mine.textconv": "tr a-z A-Z <", "apply.whitespace": "fix"}.items():
            self.git("config", key, value)
        self.env = lambda: plain | {"GIT_EXTERNAL_DIFF": str(tool), "GIT_DIFF_OPTS": "--unified=0"}
        (self.repo / "a").write_text("1\n2\n3\n")
        self.git("commit", "-qam", "lines")
        self.claude("write('a', '1\\ntwo  \\n3\\n')")
        self.run_script("const r = await agent('x', { isolation: 'worktree' }); return await apply(r.patch)")
        self.is_(("done", {"ok": True, "tail": ""}), "status", "value")
        self.assertEqual(self.tree("a"), "1\ntwo  \n3\n")                            # the spaces too
        self.git("apply", "--whitespace=nowarn", self.out["patch"])                 # the run's own patch is of use to the user
        self.assertEqual((self.repo / "a").read_text(), "1\ntwo  \n3\n")

    def test_W7d_an_option_that_does_not_exist_stops_the_run_before_the_agent(self):
        """A plain error would be no more than a null of parallel()."""
        self.claude("")
        for call, bad in (("subgoal('x', { chek: 'false' })", "chek"), ("parallel([() => agent('x', { label: 'one', protected: ['a'] })])", "protected"),
                          ("agent('x', { effort: 'high' })", "effort")):
            with self.subTest(bad):
                self.run_script(f"return await {call}")
                self.is_(("stopped", 4, 0), "status", "exit", "agents")
                self.assertIn(bad, self.out["reason"])
                self.assertIn("protect, ", self.out["reason"])                      # it names the ones there are
        self.assertEqual(self.calls(), [])
        self.flow("resume", self.out["run"], "--script", self.script("return (await agent('x', { label: 'one', phase: 'Look', model: undefined })).length"))
        self.is_(("done", 2), "status", "value")

    def test_W5_a_second_pass_starts_from_the_first(self):
        self.claude("write('n', str(int(Path('n').read_text()) + 1))")
        self.run_script("for (let i = 0; i < 3; i++) { const r = await agent('up', { isolation: 'worktree' }); await apply(r.patch) } return 1")
        self.assertEqual(self.tree("n"), "3")

    def test_W5b_a_patch_keeps_every_byte(self):
        """Latin-1 text, Windows line ends, a binary file and a name beyond ASCII: in the run, in its patch, and in the patch of a follow-up."""
        files = {"latin": b"caf\xe9\n", "crlf": b"a\r\nb\r\n", "bin": bytes(range(256)), "\u00e9t\u00e9": b"\xe8\n"}
        for name, data in files.items():
            (self.repo / name).write_bytes(data)
        self.git("add", "-A")
        self.git("commit", "-qm", "bytes")
        self.claude(f"for name in {list(files)}: Path(name).write_bytes(Path(name).read_bytes() * 2)")
        self.run_script("const r = await agent('x', { isolation: 'worktree' }); return (await apply(r.patch)).ok")
        self.is_(("done", True), "status", "value")
        run = self.top / "data/subgoal/flow/runs" / self.out["run"] / "wt"
        for times, patch in ((2, "patch"), (4, "new_patch")):
            if times == 4:
                self.flow("feedback", self.out["run"], "x", "once more")
            self.git("apply", self.out[patch])
            for name, data in files.items():
                self.assertEqual((name, (run / name).read_bytes(), (self.repo / name).read_bytes()), (name, data * times, data * times))

    def test_W6_linked_folders_are_there_and_stay_out_of_the_patch(self):
        (self.repo / "deps").mkdir()
        (self.repo / "deps" / "lib").write_text("LIB")
        self.git("config", "core.excludesFile", "/dev/null")
        (self.repo / ".git/info/exclude").write_text("deps/\n")
        self.claude("write('a', Path('deps/lib').read_text())")
        self.run_script("const r = await agent('x', { isolation: 'worktree' }); return await apply(r.patch)", None, "--link", "deps")
        self.assertEqual(self.tree("a"), "LIB")
        self.assertNotIn("deps", Path(self.out["patch"]).read_text())

    def test_W7e_a_flow_js_named_by_its_path_has_its_folder_with_it(self):
        home = self.top / "greet"
        home.mkdir()
        (home / "flow.js").write_text("export const meta = { name: 'greet', description: 'd' }\nconst b = await logbook('rows'); return [md('x.md'), b.file]")
        (home / "x.md").write_text("hello")
        (home / "rows.logbook.md").write_text("```sql\nCREATE TABLE rows (id TEXT PRIMARY KEY)\n```")
        by_folder = self.flow("run", home, "--dir", self.repo)
        by_path = self.flow("run", home / "flow.js", "--dir", self.repo)
        self.assertEqual(by_path["status"], "done", self.out)
        self.assertEqual(by_path["value"], by_folder["value"])                      # the same texts, and the same logbook
        self.assertIn("/books/greet/", by_path["value"][1])
        (home / "x.md").write_text("good day")
        self.flow("resume", by_path["run"], "--script", home / "flow.js")
        self.assertEqual(self.out["value"][0], "good day")

    def test_W7f_a_flow_js_at_the_top_of_the_repository_does_not_bring_the_repository(self):
        (self.repo / "flow.js").write_text("export const meta = { name: 't', description: 'd' }\nreturn 1")
        self.flow("run", self.repo / "flow.js", "--dir", self.repo)
        self.is_(("done", 1), "status", "value")
        self.assertFalse((self.top / "data/subgoal/flow/runs" / self.out["run"] / "flow").exists())

    def test_W6b_a_linked_folder_that_git_ignores_by_its_plain_name(self):
        (self.repo / "node_modules").mkdir()
        (self.repo / "node_modules" / "lib").write_text("LIB")
        (self.repo / ".gitignore").write_text("node_modules\n")                      # no slash: it matches the link too, and git refuses to name it
        self.git("add", "-A")
        self.git("commit", "-qm", "ignore")
        self.claude("write('a', Path('node_modules/lib').read_text())")
        self.run_script("const r = await agent('x', { isolation: 'worktree' }); await apply(r.patch); return (await agent('y', { isolation: 'worktree' })).patch !== null",
                        None, "--link", "node_modules")
        self.is_(("done", True), "status", "value")
        self.assertEqual(self.tree("a"), "LIB")
        self.assertEqual(self.git("apply", "--numstat", self.out["patch"]).split()[2:], ["a"])

    def linked(self, files, links):
        """A folder `deps` that git ignores, with these files, and links by name -> what each leads to"""
        shutil.rmtree(self.repo / "deps", ignore_errors=True)
        (self.repo / ".git/info/exclude").write_text("deps\nmore\n")
        for name in ("src/pkg", "packages/ui", "more/lib"):
            (self.repo / name).mkdir(parents=True, exist_ok=True)
            (self.repo / name / "code").write_text("")
        self.git("add", "-A")
        self.git("commit", "-qm", "code", "--allow-empty")
        for name, text in files.items():
            (self.repo / "deps" / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / "deps" / name).write_text(text)
        for name, to in links.items():
            (self.repo / "deps" / name).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / "deps" / name).symlink_to(to)

    def test_W6c_a_linked_folder_that_leads_back_into_the_checkout_stops_it_before_any_agent(self):
        """The commands in the worktrees would load the checkout's files. The .pth files are as setuptools, hatchling and pip's `-e` leave them."""
        site = "lib/python3.13/site-packages"
        finder = {f"{site}/__editable__.pkg-0.1.pth": "import __editable___pkg_0_1_finder; __editable___pkg_0_1_finder.install()",
                  f"{site}/__editable___pkg_0_1_finder.py": f"import sys\nMAPPING: dict[str, str] = {{'pkg': '{self.repo}/src/pkg'}}\nNAMESPACES: dict[str, list[str]] = {{}}\n"}
        exact = {f"{site}/_editable_impl_pkg.pth": "import _editable_impl_pkg",
                 f"{site}/_editable_impl_pkg.py": f"from editables.redirector import RedirectingFinder as F\nF.install()\nF.map_module('pkg', '{self.repo}/src/pkg')"}
        self.claude("")
        for files, links, found in (
                ({f"{site}/__editable__.pkg-0.1.pth": f"{self.repo}/src\n"}, {}, f"deps/{site}/__editable__.pkg-0.1.pth -> src"),
                ({f"{site}/dev.pth": "# mine\n\n../../../../src\n"}, {}, f"deps/{site}/dev.pth -> src"),
                ({f"{site}/all.pth": f"{self.repo}\n"}, {}, f"deps/{site}/all.pth -> ."),
                (finder, {}, f"deps/{site}/__editable__.pkg-0.1.pth -> src/pkg"),
                (exact, {}, f"deps/{site}/_editable_impl_pkg.pth -> src/pkg"),
                ({}, {"@acme/ui": "../../packages/ui"}, "deps/@acme/ui -> packages/ui"),
                ({}, {".pnpm/node_modules/@acme/ui": "../../../../packages/ui"}, "deps/.pnpm/node_modules/@acme/ui -> packages/ui")):
            with self.subTest(found):
                self.linked(files, links)
                self.assertEqual(self.run_script("return (await agent('x')).length", None, "--link", "deps")["exit"], 2, self.out)
                self.assertIn(f"  {found}\n", self.said)
                self.assertFalse((self.top / "data").exists())                      # no run was made, and nobody paid
        self.assertEqual(self.run_script("return 1", None, "--link", "deps", "--leads-back", "src")["exit"], 2)          # this one was not named
        self.assertEqual(self.run_script("return 1", None, "--link", "deps,packages", "--leads-back", "src")["exit"], 2)  # git has it: it is never linked
        self.run_script("return 1", None, "--link", "deps", "--leads-back", "src,packages")
        self.is_(("done", 1), "status", "value")

    def test_W6d_links_that_stay_in_the_linked_folders_or_leave_the_repository_are_fine(self):
        site = "lib/python3.13/site-packages"
        self.linked({"x/cli.js": "", f"{site}/out.pth": f"{self.top}\n/nowhere/at/all\n", f"{site}/distutils-precedence.pth": "import os; enabled = os.environ.get('X', '/') == '/'",
                     "models/src.pth": f"{self.repo}/src\n"},                       # a model's weights end in .pth too
                    {".bin/x": "../x/cli.js", "bin/python": sys.executable, "lib/more": self.repo / "more/lib", "gone": "../packages/none"})
        self.run_script("return 1", None, "--link", "deps,more")
        self.is_(("done", 1), "status", "value")

    def test_W7c_a_folder_that_no_run_can_start_from_is_named_without_a_stack_trace(self):
        bare, new = self.top / "bare", self.top / "new"
        bare.mkdir()
        new.mkdir()
        subprocess.run(["git", "init", "-q", new], check=True)
        for folder, why in ((bare, "not in a git repository"), (self.top / "none", "not in a git repository"), (new, "no commit yet")):
            with self.subTest(why):
                self.assertEqual(self.flow("run", self.script("return 1"), "--dir", folder)["exit"], 2, self.out)
                self.assertIn(why, self.said)
                self.assertIn(str(folder), self.said)
                self.assertEqual(len(self.said.strip().splitlines()), 1, self.said)
                self.assertFalse((self.top / "data").exists())

    def test_W7_limits_names_and_bad_input(self):
        self.claude("")
        self.run_script("for (;;) await agent('again')", None, "--max-agents", "2")
        self.is_(("stopped", 4), "status", "exit")
        self.assertEqual(len(self.calls()), 2)
        self.assertIn("Date.now()", self.run_script("return Date.now()")["reason"])
        self.assertEqual(self.flow("run", "nosuch", "--dir", self.repo)["exit"], 2)
        self.assertEqual(self.flow("run", self.script("return 1"), "--nope", "1")["exit"], 2)
        self.assertIn("fix-files", self.flow("list", "--dir", self.repo)["text"])
        self.assertIn("0 of 1", self.flow("parse", self.script("await ("))["text"])


    def test_W7b_a_limit_that_is_no_number_is_refused_before_anything_is_made(self):
        for flag, bad in (("--concurrency", ("0", "two", "1.5", "-1", "")), ("--max-agents", ("many", "-1", "2.5")), ("--minutes", ("1h", "0", "-5", "Infinity"))):
            for value in bad:
                with self.subTest(f"{flag} {value}"):
                    self.assertEqual(self.run_script("return 1", None, flag, value)["exit"], 2, self.out)
                    self.assertIn(f"{flag} {value}: ", self.said)
                    self.assertFalse((self.top / "data").exists())                  # no run, no worktree
        self.run_script("return 1", None, "--concurrency", "1", "--max-agents", "0", "--minutes", "0.5")
        self.is_(("done", 1), "status", "value")

class Resume(FlowCase):
    def test_R1_a_question_and_its_answer(self):
        self.claude("text = P.split()[0]")
        self.run_script("""
            const one = await parallel([1, 2, 3].map(i => () => agent(`x${i}`)))
            const two = await parallel([1, 2].map(i => () => agent(`y${i}`)))
            const w = await ask('which word?'); return [one.length + two.length, w, await agent(`z ${w}`)]""")
        self.is_(("needs_human", "which word?", 3), "status", "reason", "exit")
        self.assertEqual(len(self.calls()), 5)
        self.flow("resume", self.out["run"], "--answer", "blue")
        self.is_(("done", [5, "blue", "z"], 6, 600), "status", "value", "agents", "tokens")
        self.assertEqual(len(self.calls()), 6)                                      # a second parallel() does not mix with the first

    def test_R2_an_edited_script_reruns_that_branch_and_what_follows(self):
        self.claude("")
        body = "await parallel([1, 2, 3].map(i => () => agent(`x${i}`))); await agent('last'); return 1"
        self.run_script(body)
        self.flow("resume", self.out["run"], "--script", self.script(body.replace("`x${i}`", "i === 2 ? 'NEW' : `x${i}`")))
        self.assertEqual([c["prompt"].split()[0] for c in self.calls()][4:], ["NEW", "last"])

    def test_R3_calls_side_by_side_without_parallel_are_kept(self):
        self.claude("time.sleep(0.6 if P.startswith('slow') else 0)")
        self.run_script("await Promise.all([agent('slow'), agent('fast')]); await ask('?'); return 1")
        self.flow("resume", self.out["run"], "--answer", "y")
        self.is_(("done", 2), "status", "agents")

    # BAD fails for a reason of its own, and says it in other words each time, as an API error with a request id does
    FAILS = "text = P.split()[0]\nif text == 'BAD' and not (here / 'mended').exists(): down(f'Prompt is too long, {time.time_ns()}')"

    def asked(self, since):
        return [c["prompt"].split()[0] for c in self.calls()][since:]

    def test_R3b_a_branch_that_always_fails_costs_a_resume_only_itself(self):
        self.claude(self.FAILS)
        self.run_script("""
            const all = await parallel([() => agent('BAD'), () => agent('GOOD')]); const later = await agent('LATER')
            return [all, later, await ask('one?'), await ask('two?')]""")
        self.is_(("needs_human", "one?"), "status", "reason")
        self.flow("resume", self.out["run"], "--answer", "1")
        self.is_(("needs_human", "two?"), "status", "reason")
        self.assertEqual(self.asked(3), ["BAD"])                                    # tried again, for what stopped it may be over
        self.flow("resume", self.out["run"], "--answer", "2")
        self.is_(("done", [[None, "GOOD"], "LATER", "1", "2"]), "status", "value")  # and no answer was asked for twice
        self.assertEqual(self.asked(4), ["BAD"])

    def test_R3c_once_it_succeeds_what_came_after_it_runs_again(self):
        self.claude(self.FAILS)
        self.run_script("const [bad] = await parallel([() => agent('BAD'), () => agent('GOOD')]); const later = await agent('LATER'); return [bad, later, await ask('one?')]")
        (self.top / "mended").write_text("")
        self.flow("resume", self.out["run"], "--answer", "1")
        self.assertEqual(self.asked(3), ["BAD", "LATER"])
        self.is_((["BAD", "LATER", "1"], 5), "value", "agents")

    def test_R3d_a_failure_in_a_later_stage_and_one_that_the_script_catches(self):
        self.claude(self.FAILS)
        self.run_script("""
            const done = await pipeline(['x', 'y'], v => agent(`${v}1`), (v, item) => agent(item === 'x' ? 'BAD' : 'y2'), v => agent(`${v} 3`))
            let why; try { await agent('BAD alone') } catch (e) { why = e.message }
            return [done, await agent('LATER'), await ask(`it failed, go on? ${why}`)]""")
        self.is_(("needs_human",), "status")
        before = len(self.calls())
        self.flow("resume", self.out["run"], "--answer", "yes")                     # the script is told the first reason again, so it asks the same
        self.is_(("done", [[None, "y2"], "LATER", "yes"]), "status", "value")
        self.assertEqual(self.asked(before), ["BAD", "BAD"])

    def test_R3e_a_run_that_ends_in_a_failure_names_the_last_one(self):
        self.claude("down('Prompt is too long')")
        self.run_script("await agent('x'); return 1")
        for error, status in (("Invalid model name", "error"), ("Connection error", "stopped"), ("Connection error", "stopped")):    # an outage is no failure of the step
            self.claude(f"down('{error}')")
            self.flow("resume", self.out["run"])
            self.is_((status, f"claude -p failed (exit 1): {error}"), "status", "reason")
        self.claude("")
        self.flow("resume", self.out["run"])
        self.is_(("done", 1), "status", "value")

    def killed(self, body, act, whole=False):
        """Start the flow, kill -9 its runtime once the agent wrote `at`; with `whole`, its subgoal and its agent too."""
        self.claude(act)
        child = subprocess.Popen(["node", FLOW, "run", self.script(body), "--dir", self.repo], env=self.env(), cwd=self.repo,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(400):
            if (self.top / "at").exists():
                break
            time.sleep(0.05)
        child.kill()
        child.wait()
        if whole:
            subprocess.run(["pkill", "-KILL", "-f", f"subgoal --dir {self.top}/"], check=False)
        return next((self.top / "data/subgoal/flow/runs").iterdir()).name

    def test_R4_the_runtime_dies_and_its_agent_does_not(self):
        act = "if P.startswith('second'): write(here / 'at', ''); time.sleep(1.5)\nwrite(P.split()[0], 'x')"
        rid = self.killed("await agent('first'); await agent('second'); return 'end'", act)
        self.flow("resume", rid)
        self.is_(("done", "end", 2, 200, 0), "status", "value", "agents", "tokens", "uncounted")
        self.assertEqual((len(self.calls()), self.tree("second")), (2, "x"))        # its work is taken, nobody is paid twice

    def test_R5_an_agent_that_died_goes_on_from_its_work(self):
        act = """
            if not Path('part').exists(): write('part', '1'); write(here / 'at', ''); time.sleep(6); write('part', 'LATE')
            write('n', '3'); time.sleep(6 * ('cut off' in P))"""
        rid = self.killed("return (await subgoal('n is 3', { check: 'test $(cat n) = 3' })).met", act, whole=True)
        self.flow("resume", rid)
        self.is_(("done", True, 2, 1), "status", "value", "agents", "uncounted")    # the cut one is named as uncounted
        self.assertIn("cut off before it finished", self.calls()[1]["prompt"])
        self.assertEqual(self.tree("part"), "1")                                    # its orphaned agent was stopped, not left to write beside the new one

    def test_R6_an_outage_stops_the_run_and_fails_nobody(self):
        self.claude("down('API Error: Connection error.')")
        self.flow("run", "fix-files", "--dir", self.repo, "--args", json.dumps(FILES))
        self.is_(("stopped", 4), "status", "exit")
        self.assertIn("Connection error", self.out["reason"])
        self.claude("write(row, 'OK'); note('done', 'ok')")
        self.flow("resume", self.out["run"])
        self.is_(("done",), "status")
        self.assertEqual(self.out["value"]["passed"], ["a", "b"])

    def test_R6b_a_file_that_the_finder_left_among_the_records_does_not_stop_a_resume(self):
        self.claude("down('API Error: 529 overloaded_error')")
        self.run_script("return (await agent('a')).length")
        self.is_(("stopped",), "status")
        calls = self.top / "data/subgoal/flow/runs" / self.out["run"] / "calls"
        for folder in (calls, *calls.glob("*"), *calls.glob("*/records"), *calls.glob("*/records/*")):
            (folder / ".DS_Store").write_text("")                                   # as macOS does in a folder that somebody opened
        self.claude("")
        self.flow("resume", self.out["run"])
        self.is_(("done", 2), "status", "value")
        self.assertIn("removed", self.flow("clean", calls.parent.name)["text"])

    def test_R6c_nor_does_a_server_that_is_too_busy_as_codex_words_it(self):
        self.claude("down('We\u2019re currently experiencing high demand, which may cause temporary errors.')")
        self.run_script("return (await agent('a')).length")
        self.is_(("stopped",), "status")

    def test_R7_what_was_true_before_a_pause_is_looked_at_again(self):
        self.claude("write('a', 'fixed')")
        self.run_script("const c = await check('grep -q a a'); await ask('go on?'); if (!c.ok) await agent('repair'); return c.ok")
        (self.top / "data/subgoal/flow/runs" / self.out["run"] / "wt" / "a").write_text("broken")
        self.flow("resume", self.out["run"], "--answer", "y")
        self.is_(("done", False, 1), "status", "value", "agents")

    LOOK = "const c = await check('test ! -e part'); if (!c.ok) throw new Error('part is there before the work')\n"

    def test_R7b_a_limit_cuts_the_agent_and_the_look_before_it_is_not_repeated_on_its_half_work(self):
        self.claude("write('part', '1'); down('You have hit your usage limit')")
        self.run_script(self.LOOK + "return await agent('x')")
        self.is_(("stopped",), "status")
        self.claude("text = 'went on' if 'cut off' in P else 'afresh'")
        self.flow("resume", self.out["run"])
        self.is_(("done", "went on"), "status", "value")

    def test_R7c_nor_after_a_kill(self):
        rid = self.killed(self.LOOK + "return await agent('x')", """
            if not Path('part').exists(): write('part', '1'); write(here / 'at', ''); time.sleep(6)
            text = 'went on' if 'cut off' in P else 'afresh'""", whole=True)
        self.flow("resume", rid)
        self.is_(("done", "went on"), "status", "value")

    def test_R7d_nor_on_a_patch_that_went_in_as_the_runtime_died(self):
        body = "const r = await agent('n', { isolation: 'worktree' }); const c = await check('test $(cat n) = 0'); if (c.ok) await apply(r.patch); return c.ok"
        rid = self.crash_in_git("*/wt\\ apply\\ *", body, "write('n', '9')")
        self.flow("resume", rid)
        self.is_(("done", True, 1), "status", "value", "agents")
        self.assertEqual(self.tree("n"), "9")

    def test_R7e_it_is_repeated_when_nothing_went_to_work_in_the_run_s_own_files(self):
        self.claude("down('Connection error')")
        for options, *flags in (("{ isolation: 'worktree' }",), ("{}", "--max-agents", "0")):
            self.run_script(self.LOOK + f"return await agent('x', {options})", None, *flags)
            self.is_(("stopped",), "status")
            (self.top / "data/subgoal/flow/runs" / self.out["run"] / "wt" / "part").write_text("by hand")
            self.flow("resume", self.out["run"])
            self.is_(("error", "part is there before the work"), "status", "reason")

    def test_R8_ctrl_c_ends_the_agents_and_a_resume_goes_on(self):
        self.claude("if not Path('part').exists(): write('part', '1'); write(here / 'at', ''); time.sleep(30)")
        child = subprocess.Popen(["node", FLOW, "run", self.script("await agent('x'); return 1"), "--dir", self.repo], env=self.env(),
                                 cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        while not (self.top / "at").exists():
            time.sleep(0.05)
        child.send_signal(signal.SIGTERM)
        self.out = json.loads(child.communicate(timeout=20)[0])
        self.is_(("stopped", "interrupted"), "status", "reason")
        self.flow("resume", self.out["run"])
        self.is_(("done", 1), "status", "value")


    def crash_in_git(self, words, body, act):
        """The runtime is killed right after the first git command that holds `words`."""
        real = shutil.which("git")
        self.claude(act)
        git = self.top / "bin" / "git"
        git.write_text(f"#!/bin/bash\n{real} \"$@\"; rc=$?\nif [[ \"$*\" == {words} && ! -e {self.top}/crashed ]]; then touch {self.top}/crashed; kill -9 $PPID; fi\nexit $rc\n")
        git.chmod(0o755)
        self.run_script(body)
        self.assertTrue((self.top / "crashed").exists())
        return next((self.top / "data/subgoal/flow/runs").iterdir()).name

    def test_R9_killed_while_a_worktree_is_made(self):
        rid = self.crash_in_git("*worktree\\ add*calls*", "return await parallel([() => agent('x', { isolation: 'worktree' }).then(r => r.text)])", "")
        self.flow("resume", rid)
        self.is_(("done", ["ok"], 1), "status", "value", "agents")

    def test_R10_killed_while_a_patch_is_written_down(self):
        body = "const r = await agent('n', { isolation: 'worktree' }); return (await apply(r.patch)).ok"
        rid = self.crash_in_git("*calls*commit*", body, "write('extra' if 'FEEDBACK' in P else 'n', '9')")
        self.flow("resume", rid)
        self.is_(("done", True, 1), "status", "value", "agents")
        self.flow("feedback", rid, "n", "add extra")
        self.is_(("done", True), "status", "value")
        self.assertEqual((self.tree("n"), self.tree("extra")), ("9", "9"))

    def test_Ra_a_lock_that_a_killed_git_left_does_not_stop_a_resume(self):
        body = "const r = await agent('n', { isolation: 'worktree' }); return (await apply(r.patch)).ok"
        rid = self.crash_in_git("*calls*commit*", body, "write('n', '9')")
        run = self.top / "data/subgoal/flow/runs" / rid
        gits = [Path(subprocess.run(["git", "-C", wt, "rev-parse", "--absolute-git-dir"], capture_output=True, text=True, check=True).stdout.strip())
                for wt in (run / "wt", next((run / "calls").glob("*/wt")))]
        locks = [g / "index.lock" for g in gits]                # a git that is killed between its steps leaves this empty file
        own = self.repo / ".git" / "index.lock"                 # the user's own git may be at work in the repository
        for lock in (*locks, own):
            lock.write_text("")
        self.flow("resume", rid)
        self.is_(("done", True, 1), "status", "value", "agents")
        self.assertEqual(([lock.exists() for lock in locks], own.exists()), ([False, False], True))
        self.assertEqual(self.tree("n"), "9")

    def test_R11_a_stop_during_a_command_ends_all_of_it(self):
        self.claude("")
        child = subprocess.Popen(["node", FLOW, "run", self.script(f"await check('echo > {self.top}/at; sleep 41; echo {self.top}/x'); await agent('never')"),
                                  "--dir", self.repo], env=self.env(), cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        while not (self.top / "at").exists():
            time.sleep(0.05)
        child.send_signal(signal.SIGTERM)
        self.out = json.loads(child.communicate(timeout=8)[0])
        self.is_(("stopped", "interrupted", 0), "status", "reason", "agents")
        self.assertNotIn(str(self.top / "x"), subprocess.run(["ps", "-A", "-ww", "-o", "command="], capture_output=True, text=True).stdout)

    def asks_beside(self, work):
        """A run that stops with a question while this other branch, which writes `at`, is at work -> its id"""
        self.run_script(f"""
            const asks = async () => {{ await check('until [ -e {self.top}/at ]; do sleep 0.1; done'); return ask('which?') }}
            return await parallel([() => {work}, asks])""")
        self.is_(("needs_human", "which?"), "status", "reason")
        return self.out["run"]

    def left(self, words):
        """The processes of this test whose command line holds `words`."""
        ps = subprocess.run(["ps", "-A", "-ww", "-o", "command="], capture_output=True, text=True).stdout
        return [line for line in ps.splitlines() if str(self.top) in line and words in line]

    def test_R11b_a_question_names_the_agents_still_at_work_and_a_resume_takes_what_they_did(self):
        self.claude("write(here / 'at', ''); time.sleep(3); text = 'long done'")
        rid = self.asks_beside("agent('work for long', { label: 'long' })")
        self.is_((["long"],), "at_work")
        self.flow("resume", rid, "--answer", "blue")
        self.is_(("done", ["long done", "blue"], 1, None), "status", "value", "agents", "at_work")

    def test_R11c_clean_stops_the_agents_still_at_work_before_their_folder_goes(self):
        self.claude("""
            import signal
            signal.signal(signal.SIGTERM, lambda *_: (write(here / 'asked', ''), sys.exit()))
            write(here / 'at', ''); time.sleep(30)""")
        rid = self.asks_beside("agent('work for long')")
        self.assertIn("stopped 1 agent still at work", self.flow("clean", rid)["text"])
        self.assertEqual((self.out["exit"], self.left("claude"), self.left("-m subgoal")), (0, [], []))
        self.assertTrue((self.top / "asked").exists())                              # its subgoal asked it to end, as on Ctrl+C
        self.assertEqual(list((self.top / "data/subgoal/flow/runs").iterdir()), [])

    def test_R11d_clean_stops_an_agent_whose_subgoal_was_killed(self):
        rid = self.killed("await agent('x')", "write(here / 'at', ''); time.sleep(30)", whole=True)
        self.assertEqual(len(self.left("claude")), 1)
        self.assertIn("stopped 1 agent", self.flow("clean", rid)["text"])
        self.assertEqual((self.out["exit"], self.left("claude")), (0, []))

    def test_R11e_clean_never_touches_a_process_that_is_not_the_run_s_own(self):
        self.claude("")
        self.run_script("return await agent('x')")
        run = self.top / "data/subgoal/flow/runs" / self.out["run"]
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "-m", "subgoal", "--dir", str(self.repo)], start_new_session=True)
        self.addCleanup(other.kill)
        next(run.glob("calls/*/pid")).write_text(str(other.pid))                    # the system gave the number to somebody else since
        reader = subprocess.Popen(["tail", "-f", next(run.glob("calls/*/records/*/*/report.md"))], start_new_session=True, stdout=subprocess.DEVNULL)
        self.addCleanup(reader.kill)
        self.assertEqual(self.flow("clean", run.name)["text"], f"removed {run}\n")
        self.assertEqual((other.poll(), reader.poll()), (None, None))

    def test_R11f_a_command_of_another_branch_ends_with_the_run(self):
        self.claude("")
        self.asks_beside(f"check('echo > {self.top}/at; sleep 41; echo {self.top}/x')")       # nobody would read its answer: a resume runs it again
        self.assertEqual(self.left("sleep 41"), [])

    def test_R12_a_row_lost_at_the_end_is_repaired_by_the_resume(self):
        folder = self.repo / ".flows" / "docs"
        shutil.copytree(FLOW.parent / "flows" / "fix-files", folder)
        script = (folder / "flow.js").read_text().replace("\nreturn ", "\nawait agent('docs')\nreturn ")
        (folder / "flow.js").write_text(script)
        self.claude("""
            if row: write(row, 'OK'); note('done', 'ok')
            elif 'FEEDBACK' in P and not (here / 'broke').exists(): write('a', 'broken'); write(here / 'broke', '')""")
        self.flow("run", "docs", "--dir", self.repo, "--args", json.dumps(FILES))
        self.is_(("done",), "status")
        self.flow("feedback", self.out["run"], "docs", "more")
        self.is_(("stopped", "files: no longer passes: a"), "status", "reason")
        self.flow("resume", self.out["run"])
        self.is_(("done",), "status")
        self.assertEqual(self.tree("a"), "OK")

    def test_R13_the_flow_s_folder_is_known_inside_its_scripts(self):
        folder = self.repo / ".flows" / "own"
        folder.mkdir(parents=True)
        (folder / "check.sh").write_text('sh "$FLOW_DIR/real.sh"\n')
        (folder / "real.sh").write_text("test $(cat n) = 3\n")
        (folder / "flow.js").write_text("export const meta = { name: 'own', description: 'own' }\nconst c = 'sh \"$FLOW_DIR/check.sh\"'\n"
                                        "const before = await check(c); const r = await subgoal('three', { check: c }); return [before.code, r.met]")
        self.claude("write('n', '3')")
        self.flow("run", "own", "--dir", self.repo)
        self.is_(([1, True],), "value")
        self.assertNotIn("uncommitted", self.said)                                  # the flow itself is read from the checkout


class Books(FlowCase):
    def files(self, act, args=None):
        self.claude(act)
        self.flow("run", "fix-files", "--dir", self.repo, "--args", json.dumps(args or FILES))
        return self.out.get("value")

    def rows(self):
        import sqlite3
        db = sqlite3.connect(next((self.top / "data/subgoal/flow/books").rglob("*.sqlite")))
        db.row_factory = sqlite3.Row
        return {r["id"]: dict(r) for r in db.execute("select * from files")}

    def test_B1_the_agent_says_and_the_command_decides(self):
        value = self.files("write(row, 'OK'); note('done', 'grep printed OK')")
        self.assertEqual((value["passed"], value["failing"], len(self.calls())), (["a", "b"], [], 2))
        row = self.rows()["a"]
        self.assertEqual((row["fix_status"], row["fix_verified"], row["fix_attempts"], row["fix_note"]), ("done", "pass", 1, "grep printed OK"))

    def test_B1b_without_its_command_it_says_so_and_starts_no_agent(self):
        self.claude("")
        for args in ([], ["--args", "{}"], ["--args", '{"files": ["a"]}']):
            with self.subTest(args):
                self.flow("run", "fix-files", "--dir", self.repo, *args)
                self.is_(("error", 1, 0), "status", "exit", "agents")
                self.assertIn("--args needs test", self.out["reason"])

    def test_B2_a_false_done_comes_back_with_what_the_command_said(self):
        value = self.files("note('done', 'all good'); row == 'b' and write('b', 'OK')")
        self.assertEqual((value["passed"], value["failing"], len(self.calls())), (["b"], ["a"], 4))      # a: three attempts
        self.assertEqual(sum("Recorded done, but the command fails" in c["prompt"] for c in self.calls()), 2)

    def test_B3_added_rows_skips_and_odd_ids(self):
        value = self.files("""
            if row == 'a': add('c'); add('"x; touch pwned"')
            if row in 'ac': write(row, 'OK'); note('done', 'ok')
            else: note('skip', 'generated')""")
        self.assertEqual((value["passed"], value["skipped"]), (["a", "c"], ["b", "x; touch pwned"]))
        self.assertEqual(list(self.top.rglob("pwned")), [])
        self.assertEqual(self.rows()["b"]["fix_note"], "generated")

    MARK = "write(row, Path(row).read_text() + ('OK' if 'grep -q OK' in P else 'NEW')); note('done', 'x')"
    NEXT = {"files": ["n"], "test": 'grep -q NEW "$1"'}

    def commit(self):
        self.git("apply", self.out["patch"])
        self.git("add", "-A")
        self.git("commit", "-qm", "took it")

    def test_B6_a_second_job_leaves_the_files_of_the_first_alone(self):
        self.files(self.MARK)
        self.commit()
        before = self.rows()
        value = self.files(self.MARK, self.NEXT)
        self.assertEqual((value["passed"], value["failing"], len(self.calls())), (["n"], [], 3))
        self.assertEqual(self.git("apply", "--numstat", self.out["patch"]).split()[2::3], ["n"])
        self.assertEqual(self.rows() | {"n": None}, before | {"n": None})           # what the first job's command said still stands

    def test_B7_a_file_that_an_agent_adds_is_this_job_s_even_when_an_earlier_job_had_it(self):
        self.files(self.MARK)
        self.commit()
        value = self.files("if row == 'n': write('c', ''); add('a'); add('c')\n" + self.MARK, self.NEXT)
        self.assertEqual((sorted(value["passed"]), value["failing"]), (["a", "c", "n"], []))
        self.assertEqual(self.tree("b"), "b\nOK")

    def test_B8_a_job_that_was_cut_goes_on_and_a_new_run_says_what_it_was_not_given(self):
        cut = {"files": ["a"], "test": FILES["test"]}
        act = "if row == 'a': write('c', ''); add('c')\nif row == 'c' and (here / 'net').exists(): down('Connection error')\n" + self.MARK
        (self.repo / "c").write_text("c\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "c")
        (self.top / "net").write_text("")
        self.files(act, cut)
        self.is_(("stopped",), "status")
        rid = self.out["run"]
        value = self.files(self.MARK, cut)                                          # a new run, which knows nothing of `c`
        self.assertEqual((value["passed"], value["failing"], value["not_asked"]), (["a"], [], ["c"]))
        value = self.files(self.MARK, {"test": FILES["test"]})                      # no list: every file in the logbook
        self.assertEqual((value["passed"], value["not_asked"]), (["a", "c"], []))
        (self.top / "net").unlink()
        self.flow("resume", rid)
        self.assertEqual((self.out["value"]["passed"], self.out["value"]["not_asked"]), (["a", "c"], []))

    def test_B4_a_deleted_row_stops_the_run(self):
        self.files("import sqlite3; db = sqlite3.connect(next((here / 'data/subgoal/flow/books').rglob('*.sqlite'))); db.execute(\"delete from files where id='b'\"); db.commit()")
        self.is_(("stopped", "row b was deleted from the logbook files"), "status", "reason")

    def test_B5_a_worker_with_a_check_may_write_in_the_logbook(self):
        self.files("write(row, 'OK'); note('done', 'ok')")
        allowed = self.calls()[0]["argv"][-3:]
        self.assertTrue(any(rule.endswith("/book:*)") for rule in allowed), allowed)

    def flags(self, text):
        """The user's defaults file, and an `opencode` that does what the fake `claude` is told to do"""
        path = self.top / "config/subgoal/flags"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        self.claude("")
        fake = self.top / "bin" / "opencode"
        fake.write_text("""#!/bin/sh
            claude "$@" > /dev/null || exit 1
            echo '{"type":"step_start"}'; echo '{"type":"text","part":{"text":"ok"}}'; echo '{"type":"step_finish","part":{"tokens":{"total":100}}}'
            """)
        fake.chmod(0o755)

    def test_B6_the_defaults_file_names_another_tool(self):
        self.flags("--provider claude-code   # until May\n'--provider=opencode' --judge-provider claude-code\n")
        value = self.files("write(row, 'OK'); note('done', 'ok')")
        self.assertEqual((value["passed"], [c["argv"][0] for c in self.calls()]), (["a", "b"], ["run", "run"]), self.said)
        self.assertEqual(self.rows()["a"]["fix_attempts"], 1)

    def test_B7_claude_code_rules_go_to_claude_code_and_to_no_other_tool_unsaid(self):
        go = "return await agent('x', { allow: ['Bash(make)'], onlyAllow: true, %s })"
        self.flags("--max-minutes 5")
        self.run_script(go % "")
        self.assertIn("Bash(make)", self.calls()[0]["argv"])
        self.flags("--provider opencode")
        self.run_script(go % "provider: 'claude-code'")                             # typed for the agent, or for the run: it wins
        self.run_script(go % "", None, "--provider", "claude-code")
        for call in self.calls():
            self.assertIn("Bash(make)", call["argv"])
        self.run_script(go % "")
        self.is_(("done", "ok"), "status", "value")
        self.assertIn("limits nothing", self.said)
        self.flags("--provider opencode --allow 'Bash(make)'")                      # your own mistake there is still refused by name
        self.run_script(go % "")
        self.assertIn("take Claude Code rules", self.out["reason"])
        self.assertEqual(len(self.calls()), 4)


class Feedback(FlowCase):
    BODY = """
        const rs = await parallel(['a', 'b'].map(f => () => subgoal(`Make ${f}`, { label: `make ${f}`, isolation: 'worktree', check: `test -s ${f}.new` })))
        for (const r of rs) await apply(r.patch)
        const c = await check('cat a.new b.new'); return [c.tail, rs.map(r => r.met)]"""
    ACT = """
        f = 'a' if 'Make a' in P else 'b'
        old = Path(f + '.new').read_text() if Path(f + '.new').exists() else ''
        write(f + '.new', old + (f + '-more\\n' if 'FEEDBACK FROM THE USER' in P else f + '\\n'))"""

    def test_K1_one_item_is_followed_up_and_the_others_keep_their_results(self):
        self.claude(self.ACT)
        self.run_script(self.BODY)
        self.is_((["a\nb\n", [True, True]], 2), "value", "agents")
        rid = self.out["run"]
        self.flow("feedback", rid, "a", "say more")
        self.is_((["a\na-more\nb\n", [True, True]], 3), "value", "agents")          # one more agent, and the script went on from there
        self.assertIn("say more", self.calls()[2]["prompt"])
        self.flow("feedback", rid, "make b", "say more")
        self.is_((["a\na-more\nb\nb-more\n", [True, True]], 4), "value", "agents")
        self.flow("resume", rid)                                                    # nothing left to do
        self.is_(("done", 4), "status", "agents")
        self.assertIn("make a\tunchecked, feedback tested: no", self.flow("items", rid)["text"])

    def test_K2_a_check_typed_with_the_feedback_tests_it(self):
        self.claude(self.ACT)
        self.run_script(self.BODY)
        self.flow("feedback", self.out["run"], "a", "say more", "--check", "grep -q more a.new")
        self.assertIn("make a\tgoal_met, feedback tested: check", self.flow("items", self.out["run"])["text"])

    def test_K3_refusals(self):
        self.claude(self.ACT)
        self.run_script(self.BODY)
        rid = self.out["run"]
        self.assertEqual(self.flow("feedback", rid, "nope", "x")["exit"], 2)
        self.assertRegex(self.said, "Finished: make . \\| make .")
        self.flow("feedback", rid, "a", "x", "--nonsense")
        self.is_(("error", 1), "status", "exit")
        self.flow("resume", rid)                                                    # the bad one does not stay in line
        self.is_(("done", 2), "status", "agents")

    def test_K4_feedback_while_the_run_goes_on_waits_in_line(self):
        self.claude("write(P.split()[0], 'x' * (1 + ('FEEDBACK' in P)))\nif P.startswith('slow'): write(here / 'at', ''); time.sleep(2)")
        child = subprocess.Popen(["node", FLOW, "run", self.script("await agent('quick'); await agent('slow'); return (await check('cat quick')).tail"), "--dir", self.repo],
                                 env=self.env(), cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        while not (self.top / "at").exists():
            time.sleep(0.05)
        rid = next((self.top / "data/subgoal/flow/runs").iterdir()).name
        self.assertEqual(self.flow("feedback", rid, "slow", "x")["exit"], 2)        # not finished yet
        self.assertIn("waits in line", self.flow("feedback", rid, "quick", "more")["text"])
        self.out = json.loads(child.communicate(timeout=60)[0])
        self.is_(("done", "xx"), "status", "value")

    def test_K5_a_row_of_a_logbook(self):
        self.claude("write(row, 'OK' + '+' * P.count('FEEDBACK FROM')); note('done', 'ok')")
        self.flow("run", "fix-files", "--dir", self.repo, "--args", json.dumps(FILES))
        self.flow("feedback", self.out["run"], "b", "add a plus")
        self.is_(("done", 3), "status", "agents")
        self.assertEqual((self.tree("a"), self.tree("b"), self.out["value"]["passed"]), ("OK", "OK+", ["a", "b"]))

    def test_K6_in_the_run_s_own_folder_and_with_a_schema(self):
        self.claude("write('n', '7' if 'seven' in P else '1'); text = '{\"n\": ' + Path('n').read_text() + '}'")
        self.run_script("return (await agent('set n', { schema: { type: 'object', required: ['n'] } })).n")
        self.flow("feedback", self.out["run"], "set n", "make it seven")
        self.is_(("done", 7), "status", "value")

    def test_K8_two_feedbacks_in_line_on_one_item_both_arrive(self):
        self.claude("""
            if P.startswith('slow'): write(here / 'at', ''); time.sleep(2)
            write('two' if 'SECOND' in P else 'one' if 'FIRST' in P else 'zero', 'x')""")
        child = subprocess.Popen(["node", FLOW, "run", self.script("""
            const r = await agent('a', { isolation: 'worktree' }); const ok = (await apply(r.patch)).ok; await agent('slow'); return ok"""),
            "--dir", self.repo], env=self.env(), cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        while not (self.top / "at").exists():
            time.sleep(0.05)
        rid = next((self.top / "data/subgoal/flow/runs").iterdir()).name
        self.flow("feedback", rid, "a", "FIRST")
        self.flow("feedback", rid, "a", "SECOND")
        self.out = json.loads(child.communicate(timeout=60)[0])
        self.is_(("done", True), "status", "value")
        self.assertEqual([self.tree(n) for n in ("one", "two")], ["x", "x"])
        self.assertEqual([f["item"] for f in self.out["followed"]], ["a"])

    def test_K9_feedback_on_an_item_whose_patch_was_refused_brings_all_of_it(self):
        self.claude("write('extra', 'x') if 'FEEDBACK' in P else (write('a', P[:2]), write('only' + P[1], 'x'))")
        self.run_script("""
            const rs = await parallel(['1A', '2B'].map(p => () => agent(p, { isolation: 'worktree' })))
            const put = []; for (const r of rs) put.push((await apply(r.patch)).ok); return put""")
        self.is_(([True, False],), "value")
        self.flow("feedback", self.out["run"], "2B", "also add extra")
        self.is_(([True, False],), "value")                                         # it still conflicts, and says so

    def test_K10_a_patch_never_goes_in_twice(self):
        (self.repo / "conf").write_text("[x]\nk: 1\n\n\n\n\n" * 5)
        self.git("add", "-A")
        self.git("commit", "-qm", "conf")
        self.claude("""
            if P.startswith('conf'): write('conf', Path('conf').read_text().replace('k: 1', 'K: 1', 1).replace('k: 1', 'k: 1\\nTIMEOUT', 1).replace('K', 'k'))
            else: write('o', 'x' * len(P))""")
        self.run_script("""
            const rs = await parallel(['conf', 'other'].map(p => () => agent(p, { isolation: 'worktree' })))
            const put = []; for (const r of rs) put.push((await apply(r.patch)).ok); return put""")
        self.flow("feedback", self.out["run"], "other", "say more")
        self.is_(([True, True],), "value")
        self.assertEqual(self.tree("conf").count("TIMEOUT"), 1)

    def test_K11_an_item_the_script_no_longer_reaches_still_gets_its_change(self):
        self.claude("""
            ok = row == 'a' or 'Recorded done, but' in P
            write(row, ('OK' if ok else 'no') + '+' * P.count('FEEDBACK FROM')); note('done', 'ok')""")
        self.flow("run", "fix-files", "--dir", self.repo, "--args", json.dumps(FILES))
        self.is_(("done", 3), "status", "agents")
        self.flow("feedback", self.out["run"], "a", "add a plus")                   # from now on the second pass is skipped
        self.flow("feedback", self.out["run"], "b", "add a plus")
        self.is_(("done", 5), "status", "agents")
        self.assertEqual((self.tree("a"), self.tree("b")), ("OK+", "OK+"))

    def test_K12_the_new_patch_holds_only_what_came_since(self):
        self.claude(self.ACT)
        self.run_script(self.BODY)
        self.assertNotIn("new_patch", self.out)
        self.git("apply", self.out["patch"])                                        # as a user does, then a remark comes
        self.git("add", "-A")
        self.git("commit", "-qm", "took it")
        self.flow("feedback", self.out["run"], "a", "say more")
        self.git("apply", self.out["new_patch"])
        self.assertEqual((self.repo / "a.new").read_text(), "a\na-more\n")
        self.assertEqual(self.out["followed"], [{"item": "make a", "reason": "unchecked", "tested": "no", "applied": True}])

    def queued(self, target, args, *notes):
        """Start a flow whose agent `tail` writes `at` and works for two seconds; send these feedbacks meanwhile -> its result"""
        child = subprocess.Popen(["node", FLOW, "run", target, "--dir", self.repo, *(["--args", json.dumps(args)] if args else [])], env=self.env(),
                                 cwd=self.repo, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        while not (self.top / "at").exists():
            time.sleep(0.05)
        rid = next((self.top / "data/subgoal/flow/runs").iterdir()).name
        for note in notes:
            self.assertIn("waits in line", self.flow("feedback", rid, *note).get("text", ""))
        self.out = json.loads(child.communicate(timeout=60)[0])
        return rid

    def test_K13_an_answer_goes_only_to_the_question_it_was_given_for(self):
        self.claude("if P.startswith('tail') and not (here / 'at').exists(): write(here / 'at', ''); time.sleep(2)")
        self.run_script("await agent('a'); const one = await ask('delete?'); return [one, await ask('colour?')]")
        rid = self.out["run"]
        self.flow("resume", rid, "--answer", "no")
        self.is_(("needs_human", "colour?"), "status", "reason")
        self.flow("feedback", rid, "a", "more")                                     # what followed `a` is out of date now
        self.is_(("needs_human", "delete?"), "status", "reason")
        self.flow("resume", rid, "--answer", "no")
        self.flow("resume", rid, "--answer", "red")
        self.is_((["no", "red"],), "value")
        self.assertEqual(self.flow("resume", rid, "--answer", "x")["exit"], 2)      # no question waits
        self.run_script("await agent('b'); const one = await ask('delete?'); await agent('tail'); return [one, await ask('colour?')]")
        shutil.rmtree(self.top / "data/subgoal/flow/runs" / rid)
        rid = self.out["run"]
        child = subprocess.Popen(["node", FLOW, "resume", rid, "--answer", "no"], env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
        while not (self.top / "at").exists():
            time.sleep(0.05)
        self.flow("feedback", rid, "b", "more")
        self.assertEqual(json.loads(child.communicate(timeout=60)[0])["reason"], "colour?")
        self.flow("resume", rid, "--answer", "red")
        self.is_(("needs_human", "delete?"), "status", "reason")                    # `red` was no answer to that
        self.assertIn("was not used", self.said)

    def test_K14_two_items_in_line_and_the_first_makes_the_script_skip_the_second(self):
        folder = self.repo / ".flows" / "tail"
        shutil.copytree(FLOW.parent / "flows" / "fix-files", folder)
        (folder / "flow.js").write_text((folder / "flow.js").read_text().replace("\nreturn ", "\nawait agent('tail')\nreturn "))
        self.claude("""
            if P.startswith('tail'):
                if not (here / 'at').exists(): write(here / 'at', ''); time.sleep(2)
            else: write(row, ('OK' if row == 'a' or 'Recorded done, but' in P else 'no') + '+' * P.count('FEEDBACK FROM')); note('done', 'ok')""")
        self.queued("tail", FILES, ("a", "add a plus"), ("b", "add a plus"))
        self.is_(("done",), "status")
        self.assertEqual((self.tree("a"), self.tree("b"), self.out["value"]["passed"]), ("OK+", "OK+", ["a", "b"]))

    def test_K15_new_patch_and_followed_cover_everything_since_the_last_done(self):
        self.claude("""
            if P.startswith('item'): write('a', 'v2' if 'FEEDBACK' in P else 'v1')
            elif (here / 'net').exists(): down('Connection error')
            else: write('o', P[-9:])""")
        self.run_script("const r = await agent('item', { isolation: 'worktree' }); await apply(r.patch); await agent('other'); return 1")
        rid = self.out["run"]
        self.git("apply", self.out["patch"])
        self.git("add", "-A")
        self.git("commit", "-qm", "took it")
        (self.top / "net").write_text("")
        self.flow("feedback", rid, "item", "make v2")
        self.is_(("stopped",), "status")
        (self.top / "net").unlink()
        self.flow("resume", rid)
        self.git("apply", self.out["new_patch"])
        self.assertEqual((self.repo / "a").read_text(), "v2")
        self.assertEqual([f["item"] for f in self.out["followed"]], ["item"])
        self.flow("resume", rid)
        self.is_((None,), "followed")                                               # told once the run was done

    def test_K16_a_follow_up_whose_patch_was_refused_says_so(self):
        self.claude("write(row, 'OK'); write('b', 'OKmore') if 'FEEDBACK' in P else 0; note('done', 'ok')")
        self.flow("run", "fix-files", "--dir", self.repo, "--args", json.dumps(FILES))
        self.flow("feedback", self.out["run"], "a", "also mark b", "--check", "grep -q more b")
        one = self.out["followed"][0]
        self.assertEqual((one["item"], one["tested"], one["applied"]), ("fix a", "check", False))
        self.assertTrue(Path(one["patch"]).read_text())
        self.assertEqual(self.out["value"]["not_applied"], ["a"])

    def test_K17_a_reply_asked_for_again_does_not_hide_what_the_check_said(self):
        self.claude("""
            write('n', '4' if 'four' in P else '3')
            text = '{"n": 1}' if 'refused' in P.split('FEEDBACK FROM')[-1] else 'no json'""")
        self.run_script("const r = await subgoal('n', { check: 'test $(cat n) -ge 3', schema: { type: 'object' } }); return [r.met, r.reason, r.value.n, r.tested ?? null]")
        self.is_(([True, "goal_met", 1, None],), "value")
        self.flow("feedback", self.out["run"], "n", "four", "--check", "test $(cat n) = 4")
        self.is_(([{"item": "n", "reason": "goal_met", "tested": "check"}],), "followed")

    def test_K7_clean_removes_the_run_and_leaves_the_repository(self):
        self.claude(self.ACT)
        self.run_script(self.BODY)
        self.assertEqual(self.flow("clean", self.out["run"])["exit"], 0)
        self.assertEqual(list((self.top / "data/subgoal/flow/runs").iterdir()), [])
        self.assertEqual(len(self.git("worktree", "list").splitlines()), 1)
        self.assertEqual(self.git("status", "--porcelain"), "")


if __name__ == "__main__":
    unittest.main()
