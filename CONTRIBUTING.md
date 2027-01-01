# Contributing

This is a small teaching project, so the main thing to protect is that it stays small and
readable. Here is how to find your way around, run the tests, and add a provider.

## Reading the code

Read in this order:

| File | What is in it |
|---|---|
| [`subgoal/provider.py`](subgoal/provider.py) | The whole contract between the loop and an agent, about 30 lines. |
| [`subgoal/loop.py`](subgoal/loop.py) | The loop itself: `run_loop()`, the prompt template, the limits, the stop reasons, the plan, the same-chat follow-up, the report. |
| [`subgoal/feedback.py`](subgoal/feedback.py) | What `--feedback` takes from the earlier run's record, and what it refuses. |
| [`subgoal/judge.py`](subgoal/judge.py) | The judge's prompt and the strict parse of its verdict line. |
| [`subgoal/claude_code.py`](subgoal/claude_code.py) | The `claude -p` command line, its judge variant (no edit tools), and how its JSON events become a `Reply` with a trace of the tool calls. |
| [`subgoal/codex.py`](subgoal/codex.py) | The same for `codex exec`: permissions from its sandbox, its JSON events as a `Reply`. |
| [`subgoal/opencode.py`](subgoal/opencode.py) | The same for `opencode run` (opencode 1): permissions as one config, JSON events as a `Reply`. |
| [`subgoal/opencode2.py`](subgoal/opencode2.py) | opencode 2: another command line and rule format, the same events (it reuses `opencode.parse`). |
| [`subgoal/cli.py`](subgoal/cli.py) | The arguments, the `PROVIDERS` registry, `--dry-run`. |
| [`subgoal/process.py`](subgoal/process.py) | When curious: a time limit that also stops everything the child started. |

The workflows are separate, in JavaScript, and use subgoal only through its command line:

| File | What is in it |
|---|---|
| [`flow/journal.mjs`](flow/journal.mjs) | What a run remembers, and the one rule that says when a remembered answer still counts. |
| [`flow/calls.mjs`](flow/calls.mjs) | One agent call: its folder, its subgoal, its patch, and what happens to it after a crash. |
| [`flow/links.mjs`](flow/links.mjs) | What leads from a linked folder back into the checkout, looked at before a run starts. |
| [`flow/run.mjs`](flow/run.mjs) | The functions a script gets, the feedback on one item, the bill. |
| [`flow/logbook.mjs`](flow/logbook.mjs) | The table agents write to and the script checks. |
| [`flow/flow.mjs`](flow/flow.mjs) | The command line. |

## Running the tests

```bash
python3 -m unittest discover -s tests
```

They need no model and take about a minute, most of it the workflows (`tests/test_flow*.py`, skipped without Node 22.13): the real
`flow.mjs` calls the real subgoal, which calls a fake `claude`. The loop and the judge are driven by a
`FakeProvider` ([`tests/fake.py`](tests/fake.py)) that plays scripted steps; the docstrings of
[`tests/test_loop.py`](tests/test_loop.py) and [`tests/test_judge.py`](tests/test_judge.py) map
every stop reason to the tests that reach it. The provider tests parse recorded real outputs
from [`tests/fixtures`](tests/fixtures), and the opencode tests start a fake `opencode`
program: a small script that records how it was called and plays back those outputs. The Codex tests do the same.

Four optional test files, for Claude Code, Codex and each opencode major version, run the real program against a scripted local model, never a real
one, to show that the worker edits inside the folder only and that the judge cannot edit
yet can run a command:

```bash
SUBGOAL_TEST_CLAUDE=/path/to/claude python3 -m unittest discover -s tests -p test_claude_real.py
SUBGOAL_TEST_CODEX=/path/to/codex python3 -m unittest discover -s tests -p test_codex_real.py
SUBGOAL_TEST_OPENCODE=/path/to/opencode1 python3 -m unittest discover -s tests -p test_opencode_real.py
SUBGOAL_TEST_OPENCODE2=/path/to/opencode2 python3 -m unittest discover -s tests -p test_opencode2_real.py
```

Each gives the program a clean environment and a throwaway home whose only model provider is a
local server on 127.0.0.1 that plays a script, and is skipped when its variable is not set.

## The size rule

The loop core is capped at 670 non-blank lines, not counting the provider modules, and each
provider module at 100. `test_S1_size_budget` in [`tests/test_cli.py`](tests/test_cli.py)
enforces it. If a change needs more lines, something else should get simpler first.

## Adding a provider

A provider is a class that satisfies [`subgoal/provider.py`](subgoal/provider.py):

- Its constructor takes `model`, `allow` and `edit=True`. With `edit=False`, no session it
  starts can edit the files, whatever `allow` says, but it may run shell commands in the folder;
  the judge is built this way. It has no edit, write or patch tool, or, as with Codex, a sandbox
  refuses what that tool writes. Without such a sandbox nothing stops a command from writing a
  file: the judge's prompt asks it to leave the work as it is, and the loop checks the
  `--protect` paths after it.
- `describe()` returns one line: the tool, model and permissions every call will use.
- `run(prompt, workdir, timeout_s)` starts a **new** session in `workdir`, never resumes an
  old one, enforces the timeout, and returns a `Reply`. Anything unusable raises
  `ProviderError`. A number the tool does not report is `None`, never 0. The tokens and the
  cost are those of this call alone, also when `resume` continues a chat.
- `Reply.trace` is optional: one short line per tool call the agent made, in order (the tool and
  its key argument, never what the call returned), or `None` when you do not report them.
  The loop writes it to the step's `NN/trace.md`, where the judge reads it when the goal names
  a skill. Build it with `claude_code.trace(calls, workdir)`, which takes each call as Claude Code's
  tool name, its input under Claude Code's keys, and a mark (`denied: `, `failed: ` or none), and
  shows a file path inside `workdir` relative to it, so the judge reads one format;
  `opencode.call()` shows the mapping for opencode's names and keys.

Then register it in `PROVIDERS` in [`subgoal/cli.py`](subgoal/cli.py). The loop does not
change. [`subgoal/opencode.py`](subgoal/opencode.py) is a good model to copy: permissions
fixed once in the constructor, and a `parse()` function that maps the tool's output onto a
`Reply`. The CLI refuses `--allow` for every provider but `claude-code`, since those are Claude
Code rules; decide what yours should do with it.

Test it the way [`tests/test_opencode.py`](tests/test_opencode.py) does: put a fake executable
on `PATH`, a script that records its arguments, working folder, stdin and environment and plays
back a recorded output, so the tests show exactly what the real tool would be asked to do.
Record one real output once and keep it in `tests/fixtures`.

## An exercise

With `--same-session` a step after the first continues the worker's own chat (`_work()` in
`loop.py`), however little that chat moved the check. Change it so that a step whose check failed
the same way as the one before (`same_failure()`) starts a fresh session instead, and write the
test that tells the two cases apart.

## Proposing a change

Issues and pull requests are welcome. Keep the tests green and the size rule intact, and say
in one or two lines what the change makes clearer.
