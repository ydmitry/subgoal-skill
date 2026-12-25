export const meta = { name: 'stronger-tests', description: 'Agents think up small bugs, a command keeps those that your tests miss, and other agents write a test that catches each' }
// args: files (source files), test (where the new tests go, with {name} for the source file's name), run (the test command; a path is
// put after it); optional: most (bugs per file, default 4), allow
const { files, test, run, most = 4, allow = [] } = args ?? {}
if (!files?.length || !test?.includes('{name}') || !run) throw new Error('--args needs files (a list), test (a path with {name} in it) and run')
const nameOf = f => f.split('/').at(-1).replace(/\.[^.]*$/, ''), at = f => test.replace(/^(\.\/)+/, '').replace('{name}', nameOf(f))
if (new Set(files.map(at)).size < files.length) throw new Error('two of the files have the same name: run them one after the other')
const PLANTS = { type: 'object', required: ['bugs'], properties: { bugs: { type: 'array', items: { type: 'object', required: ['old', 'new', 'why'],
  properties: { old: { type: 'string' }, new: { type: 'string' }, why: { type: 'string' } } } } } }
const plant = (verb, ...argv) => check(`node "$FLOW_DIR/plant.mjs" ${verb} ${argv.map((_, i) => `"$${i + 1}"`).join(' ')}`, { argv, minutes: 120 })

const missedBy = async id => { const r = await plant('missed', id); if (r.code > 1) throw new Error(`planting ${id} failed:\n${r.tail}`); return r.ok }

const before = await check(run, { minutes: 120 })
if (!before.ok) throw new Error(`the suite must pass before the work:\n${before.tail}`)
const mess = await check('bash "$FLOW_DIR/leaves.sh"')
if (!mess.ok) throw new Error(`the tests leave files that git does not ignore; put them in .gitignore first:\n${mess.tail}`)

const copied = await plant('time', run)
if (!copied.ok) throw new Error(`the suite passes, but not in a copy of the files, where the bugs are planted (it has no .git):\n${copied.tail}`)

phase('Think up small bugs')
const thought = await parallel(files.map(f => () => agent(md('plant.md', { file: f, most }), { label: `plant ${f}`, schema: PLANTS, isolation: 'worktree' })))

phase('Which do the tests miss?')
const missed = [], caught = [], unusable = []
for (const [i, file] of files.entries()) for (const [n, b] of (thought[i]?.bugs ?? []).slice(0, most).entries()) {
  const bug = { id: `${nameOf(file).replace(/[^\w.-]/g, '_')}-${n + 1}`, file, ...b }
  if (!(await plant('save', bug.id, file, b.old, b.new, run, at(file))).ok) { unusable.push(bug.id); continue }
  ;(await missedBy(bug.id) ? missed : caught).push(bug)
}
log(`${missed.length} missed, ${caught.length} caught, ${unusable.length} not usable`)

phase('A test for each one missed')
const said = {}
await parallel(files.map(file => async () => {          // the files side by side; the bugs of one file in turn, as they share a test file
  for (const b of missed.filter(b => b.file === file)) {
    const r = await subgoal(md('catch.md', { ...b, test: at(file), run }), { label: b.id, isolation: 'worktree', check: `node "$FLOW_DIR/plant.mjs" caught ${b.id}`, protect: [file], steps: 2, allow })
    const only = r.met && await check('test "$(git -c core.quotepath=off apply --numstat "$1" | cut -f3)" = "$2"', { argv: [r.patch, at(file)] })
    if (only?.ok) await apply(r.patch)
    else said[b.id] = r.met ? 'its patch changed other files than the test, so it was left out' : r.text.slice(-600)
  }
}))

phase('Count again')                                    // all of them: a test that caught one before has to catch it still
const all = [...caught, ...missed], still = []
for (const b of all) if (await missedBy(b.id)) still.push({ id: b.id, file: b.file, old: b.old, new: b.new, said: said[b.id] })
const after = await check(run, { minutes: 120 })
return { ok: after.ok, planted: all.length, caught_before: caught.length, caught_now: all.length - still.length, still_missed: still, unusable, suite: after.tail.slice(-1000) }
