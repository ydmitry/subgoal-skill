# Workflows: a script whose agents are subgoal runs

**Write one when** the same work repeats over a list, when parts can run side by side, or when stages follow each other and you will run them again. For one task, one subgoal is enough.

A workflow is a folder you write once and run many times:

    <name>/flow.js            the script: order, loops, what runs side by side, what counts as done
    <name>/*.md               instructions for the agents, with {{value}} filled in by md()
    <name>/<book>.logbook.md  optional: the design of a logbook

Save it in the repository as `.flows/<name>/`, or for every repository in `~/.config/subgoal/flows/<name>/`. It needs git and Node 22.13 or later.

## Run it

`FLOW` is `node "${CLAUDE_SKILL_DIR}/flow/flow.mjs"`, the file beside this guide.

| Command | What it does |
|---|---|
| `FLOW run NAME --dir REPO --args '{"files":["a.py"]}'` | runs it. Also `--model`, `--link node_modules,.venv` (ignored folders the work needs), `--leads-back src` (see What to watch), `--max-agents 20`, `--minutes 120`, `--concurrency 4` |
| `FLOW resume RUN` | goes on after a crash, an outage, a usage limit or a limit of its own. Finished agents are not paid for again. `--answer "..."` answers its question, `--script NAME` takes an edited script |
| `FLOW items RUN` | the finished items and how each ended |
| `FLOW feedback RUN ITEM "the user's words"` | follows up that one item and goes on with the script from there. Items that ran beside it keep their results. While the run is still going, the feedback waits until its script ends |
| `FLOW clean RUN` | stops the run's agents that are still at work, then removes its worktrees (they show in `git worktree list` until then) and its records. Offer it once the user has the change |

`feedback` keeps the run's model and limits. Flags typed after the words go to that one agent, such as `--check "..."` to have the feedback itself tested.

Before the first run of a new script, show the user the script, the number of agents it may start and the model, and get a yes. Run it as a background command.

**It leaves the checkout alone, except for the folders you `--link`:** it starts from the last commit, in a worktree of its own. A linked folder is shared, not copied, so what an agent or a command writes, installs or deletes in it happens to your own: `npm ci` in a worktree empties your `node_modules`. The workflow's own folder is read as it is, committed or not.

## Read the result

It prints one JSON line at the end.

| Field | What it says |
|---|---|
| `status` | `done` (exit 0), `error` (1), `needs_human` (3: put `reason` to the user, then `resume --answer`; an answer counts only for that question), `stopped` (4: `resume` goes on). **`done` means the script reached its end, not that the work is good: read `value`** |
| `value` | what the script returned |
| `patch` | everything the run changed. Show it to the user, then `git apply` it. Commit it before the next run, or that run does the work again |
| `new_patch` | after a `resume` or `feedback`: only what came since the run was last `done`. Apply this one when you applied `patch` then |
| `followed` | the items that got feedback. `tested` is `check`, `judge` (an opinion) or `no`: with `no`, read that change yourself. `applied: false` means its change is not in the run: the script or a conflict kept it out, and `patch` there names it |
| `at_work` | the items whose agents go on although the run has ended, because another branch asked or stopped it. `resume` waits for them and takes what they did; `clean` stops them |
| `agents`, `tokens`, `cost_usd`, `uncounted` | the bill over every start of this run; `uncounted` agents were cut and gave no number |

The defaults in `~/.config/subgoal/flags` apply to every agent of a workflow too. When they or `--provider` name codex or opencode, `allow` and `onlyAllow` limit nothing: they are Claude Code rules.

## The script

Plain JavaScript in the format of Claude Code's workflow scripts. First `export const meta = { name: '...', description: '...' }`, then a body with `await` and `return`. No imports, no files, no `Date.now()`, no `Math.random()`: **values from outside come in `args`.**

| Call | What it does |
|---|---|
| `await subgoal(goal, options)` | one subgoal run. Returns `{ met, reason, text, patch, steps, tested }`. A goal that is not met is an answer, not an error: look at `met` |
| `await agent(prompt, options)` | the same with no finish line. Returns the agent's text, the object when `schema` is given, or `{ text, patch }` in a worktree |
| `await check('command "$1"', { argv: [value] })` | runs a command; returns `{ ok, code, tail }`, `tail` being the last 4,000 characters. Values go into `argv`, never into the command text. What it leaves running, such as a server, goes on and is not waited for |
| `await apply(r.patch)` | puts a worktree's patch into the run, whole or not at all; returns `{ ok, tail }`. An empty patch is fine |
| `await parallel([() => ..., ...])`, `await pipeline(items, stage1, ...)` | side by side; one that fails gives null. A resume tries that one again, and runs what came after it again only if it succeeds now |
| `md('fix.md', values)` | a text from the folder; a missing value stops the run |
| `await ask('question')` | stops the run with a question for the user; `resume --answer` goes on |
| `await logbook('files')` | opens the logbook designed in `files.logbook.md` |
| `phase('title')`, `log('text')`, `args`, `budget.spent()` | progress lines, the values given, the tokens so far |

## Options of an agent

`check`, `judge: true`, `protect: ['tests']`, `allow: ['Bash(pytest:*)']`, `onlyAllow: true`, `steps`, `minutes`, `tokens`, `model`, `judgeModel`, `plan: true` are subgoal's flags. An option that does not exist stops the run. Two more belong to the workflow:

- **`label`** names the item for `feedback`: give each item a short one of its own.
- **`isolation: 'worktree'`** gives the agent a copy of the files. Agents that edit side by side need it; then `apply` each patch.

## What to watch

- **`check` is the finish line of one agent.** It must fail before the work: one that passes already ends the run at once, with `met: false` and `reason: 'check_already_passes'`. Skip such items first, with `check()` or a logbook.
- **An agent with a `check` may run only that command,** plus what `allow` names. One without may run any, whatever `allow` says; with `onlyAllow: true` it may run only what `allow` names. Give a fixer `allow: ['Bash', 'Read']`, which is any command too: one that cannot run the tests breaks them and does not see it.
- **`protect` names what no command writes into.** A test run that leaves a log or a cache in a protected folder reads as a change of it, ignored by git or not; only what the `check` leaves before the first step is let through.
- **After the patches are applied, check the whole again:** each one passed alone.
- **A script in the flow's folder** is `sh "$FLOW_DIR/check.sh" "$1"`, in `check()`, in `verify` and as an agent's `check`. That folder is a copy outside the agents' worktrees, and `resume --script` replaces it: what a script keeps for later goes beside it, as in `$FLOW_DIR/../kept`. Inside the script `$FLOW_DIR` is set too.
- **A check that crashes is not work to do.** Let it exit 1 for "not done" and something else when it breaks, and stop on that, before paying for agents: `if (!r.ok && r.code !== 1) throw new Error(r.tail)`.
- **A linked folder that leads back into the checkout stops the run before it starts.** With an editable install in `.venv` (`pip install -e`) or a workspace in `node_modules`, the commands would load the checkout's files, not the agents'. Put `PYTHONPATH=src` in front of the command, or leave `node_modules` out of `--link` and install it in the worktree. When the commands do that, or when no agent changes those files, go on with `--leads-back src`.
- **Keep items small.** An agent that dies goes on from its files in a new session. Put a step that must not happen twice (a push, a message) behind a `check` that sees whether it happened.

## Ready to run

They ship with the skill, run by name in any repository, and are folders to copy: `flows/<name>/`, beside this guide.

| Name | What it does | `--args` |
|---|---|---|
| `remove-dead-code` | a tool lists what nothing uses, agents remove it, and the list is made again until nothing new comes up. A logbook remembers what has to stay, and why. Each removal is tried with the tests in a copy first, which has no `.git` | `list`, a command that prints one unused thing per line, its file first, such as `uvx vulture src`; `test`, the build and the tests. Optional: `found` (the exit code of `list` when it found some), `most` (per round, 5), `allow` |
| `fix-files` | one worker for each file until a command passes on it, with a logbook | `files`; `test`, a command with the file as `$1`. Without `files` it takes every file in the logbook. `value.not_asked` names files that an earlier run left open and this one was not given |
| `test-first` | one agent writes a test that fails because of the bug, the user says yes to it, another fixes the code | `bug`, in words; `test`, the path of the new test; `run`, the test command, to which that path is added. Optional: `protect` (paths the fixer may not change), `allow` |
| `whole-fix` | for a small worker model: one agent fixes a bug, then fresh ones look for what the fix misses. A gap counts only with a test that fails and when a referee finds that the report or the documentation asks for it. Then another agent completes the fix. It ends when two hunts in a row add nothing | `issue`, the bug report in full; `run`, the test command, which passes now. Optional: `rounds` (hunts at most, 3), `allow` |
| `prove-bugs` | agents look for bugs, others prove each one with a failing test, the user chooses, others fix. A fix goes in only when the whole suite passes with it. A place where something turned up is looked at again, until nothing new does. A logbook keeps what was found, proved and set aside, so a later run looks further | `look`, a list of places in words; `test`, the path of a new test with `{id}` in it; `run`, as above. Optional: `most` (proved bugs per place, 3), `looks` (at one place at most, 3), `protect`, `allow` |
| `migrate-part` | rebuilds one part of a program in another language or stack. An agent lists what the old code does as cases, a script records its answers, the user says yes to them, and another agent builds until the new code answers the same. In the end it is tried without the old code, and with about a quarter of the cases that the builder never saw. All of them stay in the repository with their answers, as a test | `part`, in words; `old`, a list of its files; `ask_old` and `ask_new`, commands that read an input on stdin and print the answer; `into`, the folder of the new code; `stack`, in words. Optional: `build` (runs before `ask_new`), `least` (cases, 40), `cases` (their file), `protect`, `allow` |
| `audit-many` | looks for the same kind of problem in many separate things, one agent each. A command has to confirm every finding, a thing where something turned up is looked at a second time, and a skeptic tries to refute what is left | `items`, a list of names; `what`, in words: what to look for, what does not count, and how a finding is written down; `place`, `found` and `confirm`, each with `{id}` in it: the thing, the JSON list of its findings, and the command that exits 0 when each of them is confirmed. Optional: `looks` (at one thing at most, 2), `protect`, `allow` |

```bash
FLOW run test-first --dir . --args '{"bug":"slugify(\"a  b\") gives a--b, it should give a-b","test":"tests/test_slug_spaces.py","run":"python3 -m pytest -q","protect":["tests"]}'
```

`test-first` stops with the test and its failure in `reason`. **Show the user both:** the command only knows that the test fails, not that it fails for the right reason. Then `FLOW resume RUN --answer yes`, or `FLOW feedback RUN test "their words"`, which asks again. The fix is done when that test and the whole suite pass. The test runner has to exit 1 when a test fails.

```bash
FLOW run whole-fix --dir . --model claude-haiku-5-5 --args '{"issue":"round_to(\"week\") fails with a KeyError. The docs promise day, week, month and quarter.","run":"python3 -m pytest -q"}'
```

**`whole-fix` asks nothing on the way.** Its patch holds the fix and a test for each gap it closed; `value.found` names those gaps. `value.refused` holds the claims the referee threw out, and also **real gaps that nobody could close**: those end with "(demanded, but no fix was found)", and their test is not in the patch. `value.ok` says only that the tests pass. Read all of it with the diff: the referee is a model too. With `allow`, every agent may run the tests, simple file commands and what you name, no more; without it, any command. In the maintainer's evaluation on ten bugs it solved about 80% with Haiku, against 49% for one plain run, and took 16 minutes against 1.5. One plain run of Sonnet solved 93% for about the same money, so it is for work that has to stay on a small model. It was not tried with a stronger one.

**For `migrate-part`, write `ask_old` and `ask_new` first and commit them:** two small scripts, protected with `protect`, that turn the same input into a call of the old code and of the new. They decide what counts as the same. Print an error as an answer, sort what has no order, write numbers the same way in both, leave out times and new ids; for a program with a database, put the data back first and print the changed rows too. A script that exits with anything but 0 gives no answer.

```bash
FLOW run migrate-part --dir . --args '{"part":"the argument parser","old":["old/index.js"],"ask_old":"node ask_old.js","ask_new":"python3 ask_new.py","into":"port","stack":"Python 3, standard library only","protect":["ask_old.js","ask_new.py"]}'
```

It stops with the first cases and the path of the whole list. **Have the user look for what is missing:** nothing later finds a rule that no case shows. When cases that were held back fail, `value.result` names them; `FLOW feedback RUN rebuild "their words"` goes on from there.

**For `audit-many`, write `confirm` first and commit it.** Let each finding carry a command that exits 0 only while the problem is there, and let `confirm` run them. It must fail when the file is missing or no JSON list, and pass on an empty list:

```python
# confirm.py NAME
import json, subprocess, sys
findings = json.load(open(f"found/{sys.argv[1]}.json"))
sys.exit(any(subprocess.run(["bash", "-c", f["repro"]], timeout=60).returncode for f in findings))
```

```bash
FLOW run audit-many --dir . --max-agents 100 --args '{"items":["login","search"],"place":"docs/{id}.md","found":"found/{id}.json","confirm":"python3 confirm.py {id}","protect":["docs","confirm.py"],"what":"Commands and options in the page that the program does not have. Not style. A finding is {\"claim\": in words, \"repro\": a shell command that exits 0 only while the page is wrong}."}'
```

- **It runs commands that a model wrote.** Let `confirm` run them in a container when they could do harm, and give `allow` only what the agents need.
- **A command that passes everywhere proves nothing:** let `confirm` run it on an empty folder too, where it has to fail.
- Up to three agents a thing: raise `--max-agents` (20) for more than six.
- The findings are in the run's patch, with the skeptic's `because`. `value.refused` counts what it threw out. `value.not_done` names what is missing: an agent that did not get there, or one whose patch git refused, as when two leave a file of the same name. What that one wrote is only in the patch named there. Try ten things first to see the price.
- In the maintainer's evaluation, with Haiku, it found about twice what one plain run found. One plain run of a stronger model found more than that, for about three times the money. Which is better for your things shows only when you try both.

## An example

**The whole pattern:** skip what passes already, fix the rest side by side, apply the patches, check everything again.

```js
export const meta = { name: 'fix-modules', description: 'Make the tests of each named module pass' }
const todo = []
for (const m of args.modules) {
  const r = await check('python3 -m pytest -q "tests/test_$1.py"', { argv: [m] })
  if (r.code === 1) todo.push(m); else if (!r.ok) throw new Error(`the check itself fails on ${m}: ${r.tail}`)
}
const fixed = await parallel(todo.map(m => () => subgoal(md('fix.md', { module: m }), {
  label: m, isolation: 'worktree', check: `python3 -m pytest -q tests/test_${m}.py`, protect: ['tests'] })))
const refused = []
for (const [i, r] of fixed.entries()) if (r?.met && !(await apply(r.patch)).ok) refused.push(todo[i])
const all = await check('python3 -m pytest -q')
return { ok: all.ok, tail: all.tail, unmet: todo.filter((m, i) => !fixed[i]?.met), refused }
```

## A logbook

Use one when agents add items while they work, when the work goes on over several runs, or when a person reads or edits the rows in between. In every other case an array in the script is enough.

It is a SQLite table that agents write to and the script checks. **What an agent records never decides anything: `verify` does.**

Design it in `<book>.logbook.md`, with the table as one fenced `sql` block that starts with `CREATE TABLE`. `flows/fix-files`, beside this guide, is a whole one to copy. The table has `id TEXT PRIMARY KEY` and, for each stage an agent does, four columns:

| Column | Who writes it |
|---|---|
| `<stage>_status TEXT` | the agent: NULL is pending, `done`, `skip` |
| `<stage>_note TEXT` | the agent: its evidence or reason |
| `<stage>_attempts INTEGER NOT NULL DEFAULT 0` | the script, when it hands the row out |
| `<stage>_verified TEXT` | the script: `pass` or `fail`, from the command |

Every other column must accept NULL, because an agent may add a row with an id alone. The table is kept for this flow and this repository, and lives on between runs, so it also holds the rows of earlier ones. **A flow that is given a list opens it with `logbook('files', { only: args.files })`:** every call then sees those rows and the ones that agents add from then on, and leaves the others as they are.

## The calls of a logbook

| Call | What it does |
|---|---|
| `await book.add([{ id, ... }])` | new rows; one that exists stays as it is |
| `await book.open('fix', 3)` | rows still to do: not passed, not skipped, fewer than 3 attempts |
| `await book.work('fix', row, prompt, { isolation: 'worktree' })` | hands one row to an agent and tells it how to record; returns what `subgoal()` returns. With `add: false` the agent is not invited to add rows |
| `await book.verify('fix', 'command "$1"', row => [row.id])` | runs the command for every row that is not skipped, one at a time. A `done` that fails goes back to open, with the output in its note. Returns `{ passed, failing, skipped, refused }` |
| `await book.rows()` | all rows |

**Call `verify` before the first pass,** and after each pass once the patches are applied. A row's item name for `feedback` is its id.
