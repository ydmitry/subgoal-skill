export const meta = { name: 'stronger-tests', description: 'Agents think up small bugs, a command keeps those that your tests miss, and other agents write a test that catches each' }
// args: files (source files), test (where the new tests go, with {name} for the source file's name), run (the test command; a path is
// put after it); optional: most (bugs per file, default 4), allow (what a writer may run; default: any command, as for the other agents)
const { files, test, run, most = 4, allow = ['Bash', 'Read'] } = args ?? {}
if (!files?.length || !test?.includes('{name}') || !run) throw new Error('--args needs files (a list), test (a path with {name} in it) and run')
const nameOf = f => f.split('/').at(-1).replace(/\.[^.]*$/, ''), at = f => test.replace(/^(\.\/)+/, '').replace('{name}', nameOf(f))
if (new Set(files.map(at)).size < files.length) throw new Error('two of the files have the same name: run them one after the other')
const PLANTS = { type: 'object', required: ['bugs'], properties: { suspects: { type: 'array', items: { type: 'string' } }, bugs: { type: 'array', items: { type: 'object', required: ['old', 'new', 'why', 'today'],
  properties: { old: { type: 'string' }, new: { type: 'string' }, why: { type: 'string' }, today: { type: 'string' } } } } } }
const plant = (verb, ...argv) => check(`node "$FLOW_DIR/plant.mjs" ${verb} ${argv.map((_, i) => `"$${i + 1}"`).join(' ')}`, { argv, minutes: 120 })

const missedBy = async id => { const r = await plant('missed', id); if (r.code > 1) throw new Error(`planting ${id} failed:\n${r.tail}`); return r.ok }

const before = await check(run, { minutes: 120 })
if (!before.ok) throw new Error(`the suite must pass before the work:\n${before.tail}`)
const mess = await check('bash "$FLOW_DIR/leaves.sh"')
if (!mess.ok) throw new Error(`the tests leave files that git does not ignore; put them in .gitignore first:\n${mess.tail}`)

const copied = await plant('time', run)
if (!copied.ok) throw new Error(`the suite passes, but not in a copy of the files, where the bugs are planted (it has no .git):\n${copied.tail}`)

phase('Think up small bugs')
const thought = await parallel(files.map(f => () => agent(md('plant.md', { file: f, most, run }), { label: `plant ${f}`, schema: PLANTS, isolation: 'worktree' })))

phase('Which do the tests miss?')
const missed = [], caught = [], unusable = []
for (const [i, file] of files.entries()) for (const [n, b] of (thought[i]?.bugs ?? []).slice(0, most).entries()) {
  const bug = { id: `${nameOf(file).replace(/[^\w.-]/g, '_')}-${n + 1}`, file, ...b }
  if (!(await plant('save', bug.id, file, b.old, b.new, run, at(file))).ok) { unusable.push(bug.id); continue }
  ;(await missedBy(bug.id) ? missed : caught).push(bug)
}
log(`${missed.length} missed, ${caught.length} caught, ${unusable.length} not usable`)

phase('A test for each one missed')
const said = {}, suspects = files.flatMap((file, i) => (thought[i]?.suspects ?? []).map(what => ({ file, what })))      // results of today that look wrong
const suspected = async b => { const r = await plant('suspected', b.id); return r.ok && { file: b.file, what: r.tail.trim(), old: b.old, new: b.new } }
await parallel(files.map(file => async () => {          // the files side by side; the bugs of one file in turn, as they share a test file
  for (const b of missed.filter(b => b.file === file)) {
    const r = await subgoal(md('catch.md', { ...b, test: at(file), run }), { label: b.id, isolation: 'worktree', check: `node "$FLOW_DIR/plant.mjs" caught ${b.id}`, protect: [file], steps: 2, allow })
    if (r.met && !r.patch && await suspected(b)) continue
    const only = r.met && await check('test "$(git -c core.quotepath=off apply --numstat "$1" | cut -f3)" = "$2"', { argv: [r.patch, at(file)] })
    if (only?.ok) {
      if ((await apply(r.patch)).ok || await suspected(b)) continue
      const mine = await check('cat "$1"', { argv: [r.patch] })          // written for an older test file: feedback, after another test went in
      const more = await subgoal(`${md('catch.md', { ...b, test: at(file), run })}\n\nThis test for it is written already, for an older \`${at(file)}\`. Put it into the file as it is now:\n\n${mine.tail}`, { label: b.id, isolation: 'worktree', check: `node "$FLOW_DIR/plant.mjs" caught ${b.id}`, protect: [file], steps: 2, allow })
      if (!(more.met && (await apply(more.patch)).ok)) said[b.id] = 'its test does not go on top of the others'
    } else said[b.id] = r.met ? 'its patch changed other files than the test, so it was left out' : r.text.slice(-600)
  }
}))

phase('Count again')                                    // all of them: a test that caught one before has to catch it still
const all = [...caught, ...missed], still = []
let caughtNow = 0
for (const b of all) {
  const now = !(await missedBy(b.id)), suspect = await suspected(b)
  if (suspect) suspects.push(now ? { ...suspect, tested: true } : suspect)
  else if (now) caughtNow++
  else still.push({ id: b.id, file: b.file, old: b.old, new: b.new, said: said[b.id] })
}
const after = await check(run, { minutes: 120 })
return { ok: after.ok, planted: all.length, caught_before: caught.length, caught_now: caughtNow, still_missed: still, suspects, unusable, suite: after.tail.slice(-1000) }
