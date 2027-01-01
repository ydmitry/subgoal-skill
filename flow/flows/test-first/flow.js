export const meta = { name: 'test-first', description: 'A test that fails because of the bug, your yes to it, then the fix that makes it pass' }
// args: bug (in words), test (the new test's path), run (the test command; the path is put after it); optional: protect, allow (what the agents may run; default: any command)
for (const k of ['bug', 'test', 'run']) if (!args?.[k]) throw new Error(`--args needs ${k}`)
const { bug, test, run, protect = [], allow = ['Bash', 'Read'] } = args
const word = s => /^[\w./-]+$/.test(s) ? s : `'${s.replaceAll("'", `'\\''`)}'`      // one word of a shell command

const before = await check(run)
if (!before.ok) throw new Error(`the suite must pass before the work:\n${before.tail}`)

phase('A test that fails now')
const red = `bash "$FLOW_DIR/red.sh" ${word(test)} ${word(run)}`
const t = await subgoal(md('test.md', { bug, test }), { label: 'test', check: red, allow })
if (!t.met) return { ok: false, stage: 'test', reason: t.reason, said: t.text }

const text = await check('cat "$1"', { argv: [test] })
const now = await check(`${run} "$1"`, { argv: [test] })
const others = await check('{ git ls-files -o --exclude-standard | while IFS= read -r f; do [ -L "$f" ] || printf "%s\\n" "$f"; done; git diff --name-only --diff-filter=A HEAD; } | grep -vxF -- "$1" | grep -vE "__pycache__/|\\.pyc$"', { argv: [test] })
const broken = /ImportError|ModuleNotFoundError|SyntaxError|NameError|ReferenceError|Cannot find module/.test(now.tail)
const said = await ask([
  'Is this the right test for the bug? Answer yes, or send feedback on the item "test" with what to change.',
  broken && 'LOOK CLOSELY: the test itself looks broken (an import, a name or its syntax), so it may not show the bug.',
  others.ok && `The agent also made these files:\n${others.tail}`,
  text.tail,
  `${now.ok ? 'It passes, with the fix that is in place' : 'It fails now with'}:\n${now.tail.slice(-1500)}`].filter(Boolean).join('\n\n'))
// A yes with more words after it asks for something: it is no yes
if (!/^\s*(y|yes|ok|okay)[\s,.!]*(please|thanks|thank you|go ahead)?[\s.!]*$/i.test(said))
  return { ok: false, stage: 'approval', said, reason: 'only a plain yes goes on; to have something changed first, send it as feedback on the item "test", which asks again' }

phase('The fix')
const f = now.ok && (await check(run)).ok ? { met: true, reason: 'passes already' }      // feedback on the test after the fix: nothing left to do
  : await subgoal(md('fix.md', { bug, test, run }), { label: 'fix', check: `bash "$FLOW_DIR/green.sh" ${word(test)} ${word(run)}`, protect: [test, ...protect], allow })
if (f.met || (await check(`${run} "$1"`, { argv: [test] })).ok) await check('touch "$FLOW_DIR/fixed"')
const after = await check(run)
return { ok: f.met && after.ok, stage: 'fix', reason: f.reason, suite: after.tail.slice(-1500) }
