export const meta = { name: 'remove-dead-code', description: 'A tool lists what nothing uses, agents remove it one by one, and the list is made again until nothing new comes up' }
// args: list (a command that prints one unused thing per line, the file first), test (the build and the tests);
// optional: found (the exit code with which `list` says that it found some, when that is not 0), most (per round, default 5), allow
const { list, test, found = 0, most = 5, allow = [] } = args ?? {}
if (!list || !test) throw new Error('--args needs list and test')
const before = await check(test)
if (!before.ok) throw new Error(`the tests must pass before the work:\n${before.tail}`)
const mess = await check('bash "$FLOW_DIR/leaves.sh"')
if (!mess.ok) throw new Error(`the tests leave files that git does not ignore; put them in .gitignore first:\n${mess.tail}`)
const copied = await check('bash "$FLOW_DIR/fits.sh" "" "$1"', { argv: [test], minutes: 30 })
if (!copied.ok) throw new Error(`the tests pass, but not in a copy of the files, where each removal is tried (it has no .git):\n${copied.tail}`)
const unused = await logbook('unused')
const stays = r => r.remove_status === 'skip', note = (id, why) => check('"$FLOW_DIR/../book" note unused remove "$1" skip "$2"', { argv: [id, why] })
const look = async () => {                              // makes the list, adds what is new, and marks what is not on it any more
  const over = (await unused.rows()).filter(r => stays(r) || r.remove_attempts >= 2).map(r => r.id)
  const r = await check('bash "$FLOW_DIR/list.sh" "$@"', { argv: [list, found, most * 2, ...over] })
  if (!r.ok) throw new Error(`the list could not be made:\n${r.tail}`)
  const lines = r.tail.split('\n').filter(Boolean)
  await unused.add((r.tail.length < 4000 ? lines : lines.slice(1)).map(id => ({ id })))                     // a full tail starts in the middle of a line
  await unused.verify('remove', '! grep -qxF -- "$1" "$FLOW_DIR/../unused.txt"')
  return +(await check('grep -c . "$FLOW_DIR/../unused.txt"; true')).tail
}
let last = Promise.resolve()
const alone = fn => last = last.then(fn, fn)            // one patch at a time is tried and put in

const listed_before = await look(), tried = new Set(), refused = []
let listed_after = listed_before
async function remove(r, again) {                       // -> 'in', 'collides', or nothing. again: other removals went in since the list was made
  if (again) { await alone(look); if ((await unused.rows()).find(x => x.id === r.id).remove_verified === 'pass') return }       // it went with one of them
  const { patch } = await unused.work('remove', r, md('remove.md', { ...r, test }), { isolation: 'worktree', add: false, allow })
  return patch && alone(async () => {
    const fits = await check('bash "$FLOW_DIR/fits.sh" "$1" "$2"', { argv: [patch, test], minutes: 30 })
    if (fits.ok) return (await apply(patch)).ok ? 'in' : 'collides'
    if (fits.code === 3) return 'collides'
    if (fits.code === 2) throw new Error(`the copy could not be made: ${fits.tail}`)
    refused.push(r.id); await note(r.id, `without it the tests ${fits.code === 1 ? 'fail' : 'do not end'}: ${fits.tail.slice(-600)}`)
  })
}
for (let round = 1; round <= 5; round++) {              // removing one thing can leave another without a use
  const open = (await unused.open('remove', 2)).slice(0, most), fileOf = r => r.id.split(/[:\s]/)[0]
  if (!open.length) break
  phase(`Round ${round}: ${open.length} of ${listed_after}`)
  open.forEach(r => tried.add(r.id))
  const met = await parallel([...new Set(open.map(fileOf))].map(file => async () => {       // the files side by side, the things of one file in turn
    const collided = []; let cut = false
    for (const r of open.filter(r => fileOf(r) === file)) { const how = await remove(r, cut); if (how === 'in') cut = true; if (how === 'collides') collided.push(r) }
    return collided
  }))
  for (const r of met.flatMap(c => c ?? [])) { log(`the removal of ${r.id} collided with another one: once more, on its own`); await remove(r, true) }
  listed_after = await look()
}
const rows = (await unused.rows()).filter(r => tried.has(r.id)), after = await check(test)
return { ok: after.ok, listed_before, listed_after, removed: rows.filter(r => !stays(r) && r.remove_verified === 'pass').map(r => r.id),
  kept: rows.filter(stays).map(r => ({ id: r.id, why: r.remove_note })), tests_refused: refused,
  not_removed: rows.filter(r => !stays(r) && r.remove_verified !== 'pass').map(r => r.id), run_again: (await unused.open('remove', 2)).length > 0 }
