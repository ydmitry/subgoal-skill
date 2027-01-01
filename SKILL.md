---
name: subgoal
description: Use for a task in a folder that needs more than a few tool calls and should end at a finish line the agent cannot talk past. It runs a coding agent (Claude Code, Codex or opencode) headless under a hard budget and keeps a record of every step. With a check command (ideally a test suite) done means the command exits 0, and a fresh session follows only while it still fails. With no check it runs one step that nothing verifies (--plan adds a read-only plan first), unless --judge asks a model for its opinion after each step. With both, the judge is asked once the check passes. --feedback follows up a finished run with the user's remarks. For the same work over a list of items, or stages to run again, it has workflows, saved scripts whose agents are such runs.
---

# subgoal: a bounded loop toward a checkable goal

`python3 -m subgoal`, in this skill's folder, calls `claude -p` (or, with `--provider`, Codex or opencode) in fresh sessions until a check command exits 0 or a budget ends.

## 1. Pick the finish line, then write the goal

| The work | Use | What happens |
|---|---|---|
| A command can tell it is done (tests, a build, a script) | `--check CMD` | Up to 4 fresh worker sessions until CMD exits 0: the only finish line a model cannot talk past. The worker runs CMD itself, and in the maintainer's evaluations (a Haiku worker) the first session nearly always ended with it passing: the later sessions are insurance, not where the passes come from. |
| A bug, or a feature a test can pin | The failing test first: write it, or have a run write it (`--protect` the code, goal: "add a test for X that fails now"). Run it, see it fail for the right reason, show the user the test and get a yes. Then `--check` it and `--protect` it. The workflow `test-first` in `flow/GUIDE.md` does these steps | The same loop, aimed at a bar the user approved, not one the worker set. A test written from a short request has its gaps, and the loop stops once it passes: in the maintainer's evaluations, about a third of the runs whose written test passed still failed the real fix's tests. If the user approves no test, use the next row. |
| Nothing can check it, or no test the user approved (a refactor, an exact change, a bug fix) | No flag; `--plan` adds a read-only plan first | One step; ends `unchecked`. Read the diff yourself. In the maintainer's evaluations, on bug fixes with no test, one step did as well as any loop, and the plan added no pass (37 of 52 runs with it and without it) at a quarter more cost. |
| A page or a document, a goal that names a skill or a way of working, or parts no command can tell | `--judge`, plus `--check` for the parts a command can tell (for a page, a check script its skill gives, if any); for a page or a document, `--judge-model claude-opus-5-5` (measured on pages) | Loops on a model's opinion, drawn from the files and the tool calls (`NN/trace.md`); with a check, asked only once it exits 0, so met needs both. Not for bugs: it accepted wrong fixes. On pages a Sonnet judge did no better than the check alone in the maintainer's evaluations. |
| Research on the web: find every study, the facts behind a report | `--judge --allow WebSearch --allow WebFetch --max-minutes 60`, with no check; in the goal, name the files to write and ask for a source for each fact | The judge looks facts up and lists what is missing or wrong, and the next fresh session works on that list. In the maintainer's evaluations (three questions, Haiku as worker and judge) five runs scored 95 to 100% at about $0.88, one plain call 49 to 85% at $0.55. The judge never said met, not even at 100%, so expect `out_of_iterations`: read the files and its last list before you call it a failure. |
| Stages of different kinds (find out, then build, then explain) | To run them again, or for the same work over a list of items or side by side: a workflow, a saved script whose agents are such runs; read `flow/GUIDE.md` in this skill's folder. Once only: one run per stage, each with its own finish line from the rows above, one after another | A stage that finds things out writes them to a file. Read each report and diff before the next run, and name the files the last stage made in the next goal. Runs at the same time need a folder each (a git worktree). |

- **Goal:** a few short lines of observable done criteria, plus any constraint ("without editing the tests").
- **Check:** a command or script (`--check ./check.sh`; `&&` or `|` go in a script) that fails now and exits 0 only when the goal holds. One that already passes ends the run before any step (`check_already_passes`), unless `--judge` follows (then it guards); the dry run says so. The worker may run only that exact command: `--allow 'Bash(pytest:*)'` (your test runner) lets it look for regressions.
- **Protect:** `--protect` the tests, the check script, any file the work must not change. If unclear, ask the user. The dry run names a path that does not exist (a typo, a pattern): correct it.

## 2. Launch: dry run first, then the real run in the background

```bash
(cd "${CLAUDE_SKILL_DIR}" && python3 -m subgoal --dir "/absolute/path/to/project" \
  --goal "Make the tests in tests/ pass without editing them." \
  --check "python3 -m unittest discover -s tests" --protect tests --dry-run)
```

Pass the project folder as an absolute `--dir`, never `$HOME` or `/`. Show the user the dry run's provider command(s) and
first prompt, and get a yes. Then run it without `--dry-run`, as a background command. Options: `--max-iterations N` (4),
`--max-minutes M` (30), `--max-tokens T`, `--model NAME`, `--provider P` (`codex`, `opencode` or `opencode2`: that tool and its models do the work), `--judge-model NAME` and `--judge-provider P` (judge and planner; default: the worker's), `--plan`, `--same-session` (on demand: later steps continue the worker's own chat with what the check or the judge said; in the maintainer's page evaluations a fresh session did as well and cost less, so it is off by default). An observation, not a rule: on small bug fixes there, one run of a stronger `--model` sometimes beat a loop or a workflow on a small one, and sometimes did no better than the small one alone; which is better for a task shows only when both are tried.

## 3. Read the result

You are told when the background command exits. Read its report (its `records` line names the run's folder, kept outside `<dir>` under `~/.local/share/subgoal/`:
`report.md`, `run.json`, `notes.md`, one `NN/` per step; its `continue` lines give the command that reopens each chat, the worker's, the judge's or the planner's: use one afterwards to ask that chat a follow-up question, such as why it chose something or what a finding meant), then act on its exit code:

| Exit | Stop reason | Next |
|---|---|---|
| 0 | goal_met, unchecked | Show the diff and the worker's `notes.md` (what it guessed, chose or could not run; an unchecked run writes none: read `01/reply.md`). A check proves what it tests; a judge's "met" is an opinion; unchecked means nothing verified it, so run the tests yourself. **The user has remarks on the result:** no new goal; the same command with only `--dir` and `--feedback "their words"` takes over the goal, the flags and the notes of the newest run there (`--run ID`: of another). Its report has a `feedback` line: `not tested` (the check passed before the feedback too) means you read the diff. To have it tested, first add a test that fails now to what the check runs, and name the changed tests again: `--feedback "..." --protect tests`. |
| 1 | out_of_iterations, out_of_time, out_of_tokens | Read `notes.md` and the last `check.txt` or `judge.md`. If the check line says the same failure since the pre-check, no step changed what the check tests: fix the check or the environment, not the goal (`notes.md` says what the worker verified instead). Otherwise refine the goal or a limit. Ask before another run. |
| 2 | bad arguments, check_already_passes | Fix the command. A check that passes before any step cannot tell done from not done: make it fail first. |
| 3 | provider_failed, protected_file_changed | Quote the error. For a protected change, show the diff. |
| 130 | interrupted | Stop. |

## Safety

The loop runs a coding agent unattended, as the user, unsandboxed, in `--dir`: it edits files and
runs the check, or, with no check, any command. The planner and the judge have no edit tool, but a command can still change files, and the loop checks only `--protect` paths. `codex` instead runs in its own sandbox: no network (a test that starts a server fails inside it; the loop's `--check` runs outside), no commits, and a judge that cannot write in `<dir>`. Hooks and MCP servers
there run too. Use a clean git tree or a branch, and read the diff.

## Do not

- Poll the run, or tail its files while it works. Wait for the exit.
- Add any flag that skips permission checks, here or to `claude`.
- Report the goal as met from the worker's words, or from `unchecked`. Only `goal_met` counts.
