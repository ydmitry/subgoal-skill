"""The Claude Code provider: its command line and its parsing. No model calls.

fixtures/claude_ok.jsonl and fixtures/claude_error.jsonl are real outputs of one tiny
`claude -p --output-format stream-json --verbose` call each (claude-haiku-5-5, Claude Code 2.1.310).
The ok one was asked to read two files, then use a tiny project skill to write hello.txt.
The error one is real too: a call made with an impossibly small --max-budget-usd.
Cleaned for the repo: the session ids removed, the uuids replaced by zeros, the thinking
signatures emptied, the temp folder replaced by /tmp, the init event cut to a few fields, and
the hook, rate-limit and thinking-token events left out.
"""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fake import allowed, gone
from subgoal import claude_code
from subgoal.claude_code import JUDGE_TOOLS, TRACE_CAP, ClaudeCode, parse, tool_trace
from subgoal.provider import ProviderError

FIXTURES = Path(__file__).parent / "fixtures"
OK = (FIXTURES / "claude_ok.jsonl").read_text()
RESULT = [json.loads(line) for line in OK.splitlines() if '"type": "result"' in line][-1]


def tool_calls(*calls):
    """A stream of assistant events, one per (name, input) tool call, each followed by its result."""
    events = []
    for i, (name, args) in enumerate(calls):
        events += [{"type": "assistant", "message": {"content": [
                       {"type": "tool_use", "id": f"t{i}", "name": name, "input": args}]}},
                   {"type": "user", "message": {"content": [
                       {"type": "tool_result", "tool_use_id": f"t{i}", "content": "SECRET RESULT"}]}}]
    return events


class ClaudeCodeTest(unittest.TestCase):
    def test_C1_argv(self):
        seen = []

        def fake_run_process(cmd, cwd, timeout_s, stdin=None):
            seen.append((cmd, stdin))
            return 0, OK, "", False
        provider = ClaudeCode(model="claude-haiku-5-5", allow=["Bash(make test)", "Edit"])
        with mock.patch.object(claude_code, "run_process", fake_run_process):
            provider.run("THE PROMPT", Path("."), 60)
        argv, stdin = seen[0]
        self.assertEqual(argv, ["claude", "-p", "--output-format", "stream-json", "--verbose",
                                "--permission-mode", "acceptEdits", "--permission-prompts", "none",
                                "--model", "claude-haiku-5-5",
                                "--settings", '{"permissions": {"allow": ["Bash(make test)", "Edit"]}}'])
        self.assertEqual(stdin, "THE PROMPT")
        self.assertNotIn("--model", ClaudeCode().argv)
        for unsafe in ("dangerously-skip-permissions", "bypassPermissions"):     # safety regression
            self.assertNotIn(unsafe, " ".join(argv) + provider.describe())

    def test_C1f_a_rule_arrives_whole(self):
        """`--allowedTools` would cut the first one after `f(2)`: the worker was denied its own check."""
        rules = ['Bash(python3 -c "import app; assert app.f(2) == 4")', "Bash(test $(cat n) = 3\n grep -q 'é' a)", "Bash(pytest:*)"]
        argv = ClaudeCode(allow=rules).argv
        self.assertEqual(allowed(argv), rules)
        self.assertNotIn("--allowedTools", argv)
        self.assertIn("é", ClaudeCode(allow=rules).describe())                 # a dry run shows the letter, not its code
        # claude reads \( in a rule as (, so a rule with a backslash goes in twice: as claude reads it, and as the command it was typed for
        self.assertEqual(allowed(ClaudeCode(allow=["Read", r"Bash(grep 'f\(' a)"]).argv), ["Read", r"Bash(grep 'f\(' a)", r"Bash(grep 'f\\(' a)"])

    def test_C1e_an_event_is_one_line_whatever_characters_it_holds(self):
        for char in "\u2028\u2029\x85":                                     # Python's splitlines() cuts at these, JSON leaves them as they are
            reply = f"one{char}two"
            call, back = tool_calls(("Bash", {"command": f"echo {reply}"}))
            stream = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in (call, back, RESULT | {"result": reply}))
            got = parse(0, stream, "")
            self.assertEqual((got.text, got.cost_usd), (reply, RESULT["total_cost_usd"]), ascii(char))
            self.assertEqual(got.trace, "Bash echo one two", ascii(char))

    def test_C1d_a_session_is_continued_only_when_asked(self):
        seen = []

        def fake_run_process(cmd, cwd, timeout_s, stdin=None):
            seen.append(cmd)
            return 0, OK, "", False
        provider = ClaudeCode(allow=["Bash(make test)"])
        with mock.patch.object(claude_code, "run_process", fake_run_process):
            provider.run("first", Path("."), 60)
            provider.run("the findings", Path("."), 60, resume="abc-123")
        self.assertNotIn("--resume", seen[0])
        self.assertEqual(seen[1], [*seen[0], "--resume", "abc-123"])        # the same rights as every other call
        self.assertEqual(ClaudeCode.CONTINUE.format("abc-123"), "claude --resume abc-123")

    def test_C1g_a_continued_chat_is_paid_once(self):
        """claude reports what the whole chat has cost so far, every earlier call included; the loop adds up what each call cost."""
        def costs(*calls):
            provider, got = ClaudeCode(), []
            for resume, session, total in calls:
                result = RESULT | {claude_code.RESUME_ID_KEY: session, "total_cost_usd": total}
                with mock.patch.object(claude_code, "run_process", lambda *a, **k: (0, json.dumps(result), "", False)):
                    got.append(provider.run("p", Path("."), 60, resume=resume).cost_usd)
            return [cost if cost is None else round(cost, 6) for cost in got]
        self.assertEqual(costs((None, "a", 0.5), ("a", "a", 0.8), ("a", "a", 0.9)), [0.5, 0.3, 0.1])
        self.assertEqual(costs((None, "a", 0.5), (None, "b", 0.6), ("a", "a", 0.8), ("b", "b", 0.7)), [0.5, 0.6, 0.3, 0.1])   # each chat its own
        self.assertEqual(costs((None, "a", 0.5), ("a", "c", 0.8), ("c", "c", 0.9)), [0.5, 0.3, 0.1])    # a chat may go on under a new id
        self.assertEqual(costs((None, None, 0.5), (None, None, 0.6)), [0.5, 0.6])                       # no id is no chat
        self.assertEqual(costs((None, "a", 0.5), ("a", "a", 0.2), ("a", "a", 0.1)), [0.5, 0.2, 0.1])    # less than before: counted from zero
        self.assertEqual(costs((None, "a", 0.5), ("a", "a", None), ("a", "a", 0.8)), [0.5, None, 0.3])  # not reported: unknown

    def test_C1c_no_background_tasks(self):
        """A command past its 120 s Bash timeout must fail, not be moved to the background: a background task holds the
        session open, and its notification starts one more turn whose reply replaces the worker's own (cycle c4, docs)."""
        seen = []

        def fake_run_process(cmd, cwd, timeout_s, stdin=None):
            seen.append(os.environ.get("CLAUDE_CODE_DISABLE_BACKGROUND_TASKS"))
            return 0, OK, "", False
        with mock.patch.dict(os.environ), mock.patch.object(claude_code, "run_process", fake_run_process):
            os.environ.pop("CLAUDE_CODE_DISABLE_BACKGROUND_TASKS", None)
            for provider in (ClaudeCode(), ClaudeCode(edit=False)):          # the worker, and the judge or planner
                provider.run("p", Path("."), 60)
        self.assertEqual(seen, ["1", "1"])

    def test_C1b_judge_argv(self):
        seen = []

        def fake_run_process(cmd, cwd, timeout_s, stdin=None):
            seen.append(cmd)
            return 0, OK, "", False
        provider = ClaudeCode(model="claude-haiku-5-5", allow=["Edit", "Bash(rm -rf *)"], edit=False)
        with mock.patch.object(claude_code, "run_process", fake_run_process):
            provider.run("THE PROMPT", Path("."), 60)
        argv = seen[0]
        self.assertEqual(argv, ["claude", "-p", "--output-format", "stream-json", "--verbose",
                                "--permission-mode", "dontAsk", "--permission-prompts", "none",
                                "--tools", "Read,Grep,Glob,Bash", "--strict-mcp-config",
                                "--model", "claude-haiku-5-5", "--settings", argv[-1]])
        tools = set(argv[argv.index("--tools") + 1].split(","))
        self.assertEqual(tools, {"Read", "Grep", "Glob", "Bash"})                # no edit tool exists
        for edit_ish in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
            self.assertNotIn(edit_ish, tools)
        self.assertEqual(allowed(argv), list(JUDGE_TOOLS))                     # any command in the folder
        for edit_ish in ("acceptEdits", "Edit", "Write", "NotebookEdit", "Bash(rm -rf *)"):
            self.assertNotIn(edit_ish, " ".join(argv))                         # the caller's rules never widen it
        self.assertIn("--strict-mcp-config", argv)                             # no MCP tools
        for unsafe in ("dangerously-skip-permissions", "bypassPermissions"):
            self.assertNotIn(unsafe, " ".join(argv) + provider.describe())
        self.assertIn("no edit tools: it may run commands", provider.describe())
        self.assertNotIn("no edit tools", ClaudeCode().describe())

    def test_C2_parse_ok(self):
        reply = parse(0, OK, "")
        self.assertEqual((reply.text, reply.session), ("done", None))  # the fixture has no session id: unknown
        self.assertEqual(reply.tokens, 10 + 819 + 21757 + 142464)    # input, output, cache writes, reads
        self.assertAlmostEqual(reply.cost_usd, 0.00618654)
        self.assertEqual(reply.trace, "Read: a.txt, b.txt\nSkill tiny\nBash ls\nWrite /tmp/hello.txt\nBash cat hello.txt")
        for leaked in ("alpha", "beta", "Before writing any file", "File created", "hi\n"):
            self.assertNotIn(leaked, reply.trace)                      # results and contents stay out
        with_id = OK.replace('"type": "result"', f'"{claude_code.RESUME_ID_KEY}": "abc-123", "type": "result"')
        self.assertEqual(parse(0, with_id, "").session, "abc-123")

    def test_C2b_the_old_single_json_object_still_parses(self):
        for old in (json.dumps(RESULT), json.dumps(RESULT, indent=2)):   # --output-format json, as before
            reply = parse(0, old, "")
            self.assertEqual((reply.text, reply.tokens, reply.trace), ("done", 10 + 819 + 21757 + 142464, None))

    def test_C2c_trace_lines(self):
        events = tool_calls(("Skill", {"skill": "tiny", "args": "x"}), ("Glob", {"pattern": "*"}),
                            ("Grep", {"pattern": "p"}), ("Read", {"file_path": "/a"}),
                            ("Task", {"description": "look around", "prompt": "SECRET PROMPT"}),
                            ("Agent", {"description": "review it"}), ("Read", {"file_path": "/b"}),
                            ("Edit", {"file_path": "/a", "old_string": "SECRET", "new_string": "SECRET"}),
                            ("Write", {"file_path": "/b", "content": "SECRET"}),
                            ("Bash", {"command": "echo   one\n" + "x" * 200, "description": "SECRET"}),
                            ("WebFetch", {"url": "https://example.com"}), ("Read", {}), ("Grep", {}))
        events.insert(1, {"type": "system", "subtype": "init"})          # other events count for nothing
        self.assertEqual(tool_trace(events).splitlines(), [
            "Skill tiny", "Read: a", "Task look around", "Agent review it", "Read: b", "Edit /a", "Write /b",
            "Bash echo one " + "x" * 151, "WebFetch", "Read:"])           # a run of reads names its files; Grep and Glob add none
        deep = "/" + "d/" * 80 + "PLAN.md"                              # a path cut from the front would lose its file name
        trace = tool_trace(tool_calls(("Write", {"file_path": deep}), ("Bash", {"command": "ls " + "z" * 300}))).splitlines()
        self.assertEqual((trace[0], len(trace[1])), ("Write " + deep[-100:], 165))      # a Bash line keeps 160
        self.assertTrue(trace[0].endswith("/PLAN.md"))
        reads = tool_calls(("Read", {"file_path": "/s/references/planning.md"}), ("Grep", {"pattern": "p"}),
                           ("Read", {"file_path": "/s/references/delivery-gates.md"}), ("Bash", {"command": "ls"}),
                           ("Read", {"file_path": "/w/app.py"}))
        self.assertEqual(tool_trace(reads).splitlines(), ["Read: planning.md, delivery-gates.md", "Bash ls", "Read: app.py"])
        self.assertLessEqual(len(tool_trace(tool_calls(*[("Read", {"file_path": f"/p/file{i}.md"}) for i in range(99)]))), 200)
        self.assertEqual(tool_trace([]), "")
        self.assertEqual(parse(0, OK.replace('"tool_use"', '"no_tool"'), "").trace, "")   # no calls: empty, not None

    def test_C2e_paths_in_the_folder(self):
        """A file path inside the folder the call ran in reads relative to it, so a deep folder cannot cut a line mid-name.
        A path anywhere else, the folder itself, and a command stay as they were."""
        root = "/w/" + "deep/" * 30 + "proj"
        calls = (("Write", {"file_path": f"{root}/tests/test_a.py"}), ("Edit", {"file_path": f"{root}2/b.py"}),
                 ("Edit", {"file_path": "/elsewhere/c.py"}), ("Bash", {"command": f"cat {root}/a.py"}),
                 ("Bash", {"command": f"{root}/check.sh --fast"}),
                 ("Read", {"file_path": f"{root}/notes.md"}), ("Edit", {"file_path": root}), ("Edit", {"file_path": f"{root}/src/b.py"}),
                 ("Edit", {"file_path": root + "/"}))
        expected = ["Write tests/test_a.py", "Edit " + f"{root}2/b.py"[-100:], "Edit /elsewhere/c.py",
                    "Bash " + f"cat {root}/a.py"[:160],
                    "Bash " + f"{root}/check.sh --fast"[:160], "Read: notes.md", "Edit " + root[-100:], "Edit src/b.py",
                    "Edit " + (root + "/")[-100:]]                                  # the folder itself keeps its path
        stream = "".join(json.dumps(e) + "\n" for e in tool_calls(*calls)) + json.dumps(RESULT) + "\n"
        with mock.patch.object(claude_code, "run_process", lambda cmd, cwd, timeout_s, stdin=None: (0, stream, "", False)):
            self.assertEqual(ClaudeCode().run("p", Path(root), 60).trace.splitlines(), expected)    # run() passes its folder
        marked = tool_calls(("Write", {"file_path": f"{root}/x.py"}), ("Read", {"file_path": f"{root}/r.md"}))
        denied = tool_trace(marked, [{"tool_use_id": "t0"}, {"tool_use_id": "t1"}], Path(root))
        self.assertEqual(denied.splitlines(), ["denied: Write x.py", "denied: Read r.md"])
        spaced = tool_calls(("Write", {"file_path": "/w/my  proj/a.py"}))                  # args have their whitespace collapsed
        self.assertEqual(tool_trace(spaced, (), Path("/w/my  proj")), "Write a.py")
        self.assertEqual(tool_trace(tool_calls(*calls[:1])), "Write " + f"{root}/tests/test_a.py"[-100:])    # no folder given

    def test_C2d_trace_cap(self):
        lines = [f"Bash echo {i:04d} " + "x" * 30 for i in range(300)]
        trace = tool_trace(tool_calls(*[("Bash", {"command": line[5:]}) for line in lines]))
        self.assertLess(len(trace), TRACE_CAP + 100)
        head, gap, tail = trace.partition("\n... ")
        left_out = int(gap and tail.split(" ", 1)[0])
        tail = tail.split(" lines left out ...\n", 1)[1]
        self.assertEqual(head.splitlines(), lines[:len(head.splitlines())])          # the first half, whole lines
        self.assertEqual(tail.splitlines(), lines[-len(tail.splitlines()):])          # the last half
        self.assertEqual(len(head.splitlines()) + left_out + len(tail.splitlines()), 300)
        self.assertGreater(len(head), TRACE_CAP // 2 - 50)
        self.assertGreater(len(tail), TRACE_CAP // 2 - 50)
        for long in ([("Write", {"file_path": "/" + "p" * 9000})], [("Task", {"description": "d" * 3000})] * 2,
                     [("T" * 9000, {})]):                         # one long argument or name cannot fill it
            trace = tool_trace(tool_calls(*long)).splitlines()
            self.assertEqual(len(trace), len(long))                 # whole, nothing left out
            self.assertTrue(all(len(line) <= 201 for line in trace))
        many = tool_trace(tool_calls(*[("Write", {"file_path": f"/{i:04d}" + "p" * 9000}) for i in range(100)]))
        self.assertRegex(many, r"\n\.\.\. [1-9]\d* lines left out \.\.\.\n")

    def test_C3_parse_error_result(self):
        with self.assertRaisesRegex(ProviderError, r"exit 1\): Reached maximum budget \(\$0.0001\)"):
            parse(1, (FIXTURES / "claude_error.jsonl").read_text(), "")
        is_error = OK.replace('"is_error": false', '"is_error": true')
        with self.assertRaisesRegex(ProviderError, r"exit 0\): done"):         # is_error, even with exit 0
            parse(0, is_error, "")
        with self.assertRaisesRegex(ProviderError, r"exit 2\): done"):         # a non-zero exit, even with a result
            parse(2, OK, "")

    def test_C4_not_json_or_non_zero_exit(self):
        with self.assertRaisesRegex(ProviderError, "boom"):
            parse(0, "this is not JSON", "boom")
        with self.assertRaisesRegex(ProviderError, "please log in"):
            parse(1, "", "please log in")
        with self.assertRaisesRegex(ProviderError, r"exit 0\): no output"):
            parse(0, "", "")
        no_result = "\n".join(line for line in OK.splitlines() if '"type": "result"' not in line)
        for code, stream, said in ((0, no_result, r"no result event in \d+ stream events"),
                                   (1, OK.replace('"result": "done"', '"result": ""'), "its result event gave no detail")):
            with self.assertRaisesRegex(ProviderError, rf"exit {code}\): {said}$") as raised:
                parse(code, stream, "")                                    # a stream cut before its result
            for leaked in ("alpha", "beta", "tool_result"):
                self.assertNotIn(leaked, str(raised.exception))            # never what the tools returned
        with self.assertRaisesRegex(ProviderError, "exit 1\): cut off"):  # stderr still comes first
            parse(1, no_result, "cut off")
        reply = parse(0, "not JSON\n[1, 2]\n" + OK + "garbage {\n", "")          # stray lines are skipped
        self.assertEqual((reply.text, reply.trace.splitlines()[0]), ("done", "Read: a.txt, b.txt"))

    def test_C5_executable_not_found(self):
        with self.assertRaisesRegex(ProviderError, "not found"):
            ClaudeCode(executable="no-such-binary").run("hi", Path(tempfile.gettempdir()), 5)

    def test_C6_timeout_stops_the_child(self):
        folder = Path(tempfile.mkdtemp())
        sleeper = folder / "claude"
        sleeper.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(30)\n")
        sleeper.chmod(0o755)
        start = time.monotonic()
        with self.assertRaisesRegex(ProviderError, "no reply within"):
            ClaudeCode(executable=str(sleeper)).run("hi", folder, 0.5)
        self.assertLess(time.monotonic() - start, 10)    # the child sleeps 30 s: stopped, with room for a busy machine
        self.assertTrue(gone(str(sleeper)))

    def test_C6b_a_reply_counts_though_claude_left_a_process_behind(self):
        folder = Path(tempfile.mkdtemp())
        claude = folder / "claude"
        claude.write_text(f"#!{sys.executable}\nimport json, subprocess, sys\nsubprocess.Popen(['sleep', '20'])\n"
                          "print(json.dumps({'type': 'result', 'result': sys.stdin.read()[-5:]}))")
        claude.chmod(0o755)
        self.assertEqual(ClaudeCode(executable=str(claude)).run("p" * 200_000 + "hi é", folder, 8).text, "phi é")

if __name__ == "__main__":
    unittest.main()
