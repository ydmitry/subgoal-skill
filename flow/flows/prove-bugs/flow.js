export const meta = { name: 'prove-bugs', description: 'Agents look for bugs, a failing test has to prove each one, you choose which to fix, and other agents fix those' }
// args: look (places, in words), test (the path of a new test, with {id} in it), run (the test command; a path is put after it);
// optional: most (proved bugs per place, default 3), looks (at one place, default 3), protect, allow (what a fixer may run; default: any command, as for the other agents)
const { look, test: where, run, most = 3, looks = 3, protect = [], allow = ['Bash', 'Read'] } = args ?? {}
if (!look?.length || !where?.includes('{id}') || !run) throw new Error('--args needs look (a list), test (a path with {id} in it) and run')
const BUGS = { type: 'object', required: ['bugs'], properties: { bugs: { type: 'array', items: { type: 'object', required: ['name', 'file', 'claim', 'fails_when'],
  properties: { name: { type: 'string' }, file: { type: 'string' }, claim: { type: 'string' }, fails_when: { type: 'string' } } } } } }
const word = s => /^[\w./-]+$/.test(s) ? s : `'${s.replaceAll("'", `'\\''`)}'`      // one word of a shell command
const at = r => where.replace(/^(\.\/)+/, '').replace('{id}', r.id)
const gone = r => r.fix_status === 'skip' || (r.fix_attempts >= 3 && r.fix_verified !== 'pass')            // set aside, or given up: it has no test any more
const PROVED = ['bash "$FLOW_DIR/proved.sh" "$1" "$2" "$3"', r => [at(r), run, gone(r) ? 'gone' : r.fix_verified === 'pass' ? 'fixed' : 'open']]
const others = (r, left) => left.filter(o => o.id !== r.id).map(at)
const tests = r => { const dir = where.replace(/^(\.\/)+/, '').split('{id}')[0].split('/').slice(0, -1).join('/'); return dir && !r.file.replace(/^(\.\/)+/, '').startsWith(`${dir}/`) ? dir : '' }      // the folder of the tests, unless the code is in it too
const FIXED = [`test -f "$1" && ${run} "$1"`, r => [at(r)]]
const proven = r => r.prove_verified === 'pass' && r.prove_status !== 'skip', waiting = r => proven(r) && r.fix_verified !== 'pass' && !gone(r)
// A test that leaves the work is kept beside the run, for feedback that builds on it
const drop = r => check('[ ! -f "$1" ] || { mkdir -p "$FLOW_DIR/../dropped" && mv -f -- "$1" "$FLOW_DIR/../dropped/$2"; }', { argv: [at(r), r.id] })
const back = r => check('[ -f "$1" ] || { mkdir -p -- "$(dirname "$1")" && cp -- "$FLOW_DIR/../dropped/$2" "$1"; }', { argv: [at(r), r.id] })

const before = await check(run)
if (!before.ok) throw new Error(`the suite must pass before the work:\n${before.tail}`)
const mess = await check('bash "$FLOW_DIR/leaves.sh"')
if (!mess.ok) throw new Error(`the tests leave files that git does not ignore; put them in .gitignore first:\n${mess.tail}`)
const bugs = await logbook('bugs')
await bugs.verify('fix', ...FIXED)              // first: a fix whose patch nobody applied is no fix, and its bug is open again
await bugs.verify('prove', ...PROVED)

const old = await bugs.rows(), names = new Map(old.map(r => [r.id, r.file])), tried = new Set()
const known = old.map(r => `- ${r.id}, in ${r.file}: ${r.claim}`)
const AGAIN = 'Somebody looked here before you and found the last ones of the list below. Look at what they do not touch: other functions, other kinds of input. A test named after one of them fails until that bug is fixed.\n\n'
let places = look.map(place => ({ place, left: most }))
for (let n = 1; n <= looks && places.length; n++) {             // a place is done when a look finds nothing new there, or enough are proved
  phase(n === 1 ? 'Look' : `Look again, ${n} of ${looks}: ${places.length} of ${look.length} places`)
  const found = await parallel(places.map(({ place, left }) => () =>
    agent(md('look.md', { place, most: left, again: n === 1 ? '' : AGAIN, known: known.join('\n') || '(none yet)', run }), { label: `look ${place}${n === 1 ? '' : `, ${n}`}`, schema: BUGS, isolation: 'worktree' })))
  const fresh = []
  for (const [i, f] of found.entries()) for (const { name, file: path, claim, fails_when } of (f?.bugs ?? []).slice(0, places[i].left)) {
    const file = path.replace(/^\/.*\/calls\/[^/]+\/wt\//, '')                  // a whole path is one of the agent's own worktree
    const slug = name.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 50)
    let id = slug || 'bug_1'
    const taken = async () => names.has(id) ? !slug || names.get(id) !== file : (await check('[ -e "$1" ]', { argv: [at({ id })] })).ok
    for (let k = 2; await taken(); k++) id = `${slug || 'bug'}_${k}`             // the same name in another file is another bug, and a test of yours stays yours
    if (names.has(id)) { log(`left out, ${file} has a ${id} already: ${claim}`); continue }
    names.set(id, file); known.push(`- ${id}, in ${file}: ${claim}`); fresh.push({ id, file, claim, fails_when, i })
  }
  await bugs.add(fresh.map(({ i, ...row }) => row))

  for (let pass = 1; pass <= 2; pass++) {
    const open = await bugs.open('prove', 2)
    if (!open.length) break
    phase(`Prove, pass ${pass}: ${open.length} open`)
    open.forEach(r => tried.add(r.id))
    const done = await parallel(open.map(r => () => bugs.work('prove', r, md('prove.md', { ...r, test: at(r), run }), { isolation: 'worktree', add: false, allow })))
    for (const [i, r] of done.entries())          // a patch that touches anything but its own test proves nothing
      if (r?.patch && (await check('test "$(git -c core.quotepath=off apply --numstat "$1" | cut -f3)" = "$2"', { argv: [r.patch, at(open[i])] })).ok)
        if (!(await apply(r.patch)).ok && (await back(open[i])).ok) await apply(r.patch)
    await bugs.verify('prove', ...PROVED)
    for (const r of await bugs.rows()) if (tried.has(r.id) && !proven(r)) await drop(r)                     // what proves nothing does not stay
  }
  const good = new Set((await bugs.rows()).filter(proven).map(r => r.id)), mine = i => fresh.filter(b => b.i === i)
  places = places.map((p, i) => ({ ...p, left: mine(i).length ? p.left - mine(i).filter(b => good.has(b.id)).length : 0 })).filter(p => p.left > 0)
}
await bugs.verify('fix', ...FIXED)              // after feedback a test may ask for more than the fix that is in

const proved = (await bugs.rows()).filter(waiting), ids = proved.map(r => r.id), shown = []
for (const r of proved) {
  const text = await check('cat "$1"', { argv: [at(r)] }), fails = await check(`${run} "$1"`, { argv: [at(r)] })
  shown.push(`## ${r.id}, in ${r.file}\n${r.claim}\nGoes wrong when: ${r.fails_when}\n\n${text.tail.trim()}\n\nIt fails with:\n${fails.tail.trim().split('\n').slice(-12).join('\n')}`)
}
let chosen = ids.length ? undefined : [], again = ''
while (!chosen) {
  const said = (await ask(`${again}${ids.length} proved. Which are real bugs, with a test that expects the right thing? Answer "all", "none", or their names. ` +
    `The others are set aside for good. To change a test first, send feedback on its item, such as "prove ${ids[0]}".\n\n${shown.join('\n\n')}`)).trim()
  if (/^(all|yes|y)\W*$/i.test(said)) chosen = ids
  else if (/^(none|no|n)\W*$/i.test(said)) chosen = []
  else { const picked = said.split(/[\s,]+/).filter(Boolean); if (picked.length && picked.every(n => ids.includes(n))) chosen = picked; else again = `(Not understood: "${said}".) ` }
}
const why = new Map()                          // of a fix that did not go in: the logbook only knows how the test ends without it
const aside = proved.filter(r => !chosen.includes(r.id))
for (const r of aside) { await check('"$FLOW_DIR/../book" note bugs fix "$1" skip "the user set it aside"', { argv: [r.id] }); await drop(r) }

for (let pass = 1; pass <= 3; pass++) {
  const now = await bugs.rows(), open = now.filter(waiting), left = now.filter(r => waiting(r) || (chosen.includes(r.id) && r.fix_verified !== 'pass')), files = [...new Set(open.map(r => r.file))]
  if (!open.length) break                       // left: also those given up in this run, whose failing tests are still there
  phase(`Fix, pass ${pass}: ${open.length} open`)
  await parallel(files.map(file => async () => {              // the files side by side; the bugs of one file in turn, or their patches collide
    for (const r of open.filter(r => r.file === file)) {
      const f = await bugs.work('fix', r, md('fix.md', { ...r, fix_note: why.get(r.id) ?? r.fix_note, test: at(r), run, others: others(r, left).join(', ') || '(none)' }),
        { isolation: 'worktree', check: ['bash "$FLOW_DIR/fixed.sh"', at(r), run, tests(r), ...others(r, left)].map((w, i) => i ? word(w) : w).join(' '), protect: [at(r), ...protect], steps: 2, add: false, allow })
      if (!f.met) why.set(r.id, `The try before this one is not in the code. It ended with ${f.reason}. Its last words:\n${f.text}`)
      if (f.met && !(await apply(f.patch)).ok) log(`the fix of ${r.id} collides with another one; it is tried again`)
    }
  }))
  for (const r of open) await back(r)           // feedback on a fix can come after its test was dropped
  await bugs.verify('fix', ...FIXED)
}
const rows = (await bugs.rows()).filter(r => tried.has(r.id)), fixed = r => proven(r) && r.fix_verified === 'pass'
const not_fixed = rows.filter(r => proven(r) && !fixed(r) && !aside.some(a => a.id === r.id) && r.fix_note !== 'the user set it aside')
for (const r of not_fixed) await drop(r)        // the patch leaves no failing test behind
const after = await check(run)
return { ok: after.ok && !not_fixed.length, fixed: rows.filter(fixed).map(r => r.id), set_aside: aside.map(r => r.id),
  not_fixed: not_fixed.map(r => ({ id: r.id, why: r.fix_status === 'skip' ? r.fix_note : why.get(r.id) ?? r.fix_note })), suite: after.tail.slice(-1000),
  not_proved: rows.filter(r => !proven(r)).map(r => ({ id: r.id, claim: r.claim, why: r.prove_note })) }
