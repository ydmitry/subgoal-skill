export const meta = { name: 'audit-many', description: 'Look for the same kind of problem in many separate things, one agent each. A command has to confirm every finding, a skeptic reads what is left, and a thing where something turned up is looked at again' }
// args: items (a list of ids), what (what to look for and how to write it down, in words), place, found and confirm (each with {id} in it: the thing itself, the file of its findings, and the command that exits 0 when all of them are confirmed);
// optional: looks (at one thing at most, 2), allow (what the agents may run besides confirm), protect
for (const k of ['items', 'what', 'place', 'found', 'confirm']) if (!args?.[k]?.length) throw new Error(`--args needs ${k}`)
const { items, what, looks = 2, allow = ['Bash', 'Read'], protect = [] } = args
if (new Set(items).size < items.length) throw new Error('an item stands in items twice')
const word = s => /^[\w./-]+$/.test(s) ? s : `'${s.replaceAll("'", `'\\''`)}'`      // one word of a shell command
const at = (s, id) => s.replaceAll('{id}', id), found = id => word(at(args.found, id)), confirm = id => at(args.confirm, word(id))
const count = async id => { const r = await check('node -e "try { console.log(JSON.parse(require(\'fs\').readFileSync(process.argv[1], \'utf8\')).length) } catch { console.log(0) }" "$1"', { argv: [at(args.found, id)] }); return +r.tail.trim() }

let open = items
const not_done = []
// Git refuses a patch whole, and two agents that leave a file of the same name are enough: what the second one wrote is then in its patch alone
const put = async (r, item) => { const { ok, tail } = await apply(r.patch); if (!ok) not_done.push(`${item} (git refused its patch ${r.patch}: ${tail.trim()})`) }
for (let n = 1; n <= looks && open.length; n++) {
  phase(`Look ${n}: ${open.length} of ${items.length}`)
  const had = {}
  for (const id of open) had[id] = await count(id)
  const seen = await parallel(open.map(id => () => subgoal(md(n === 1 ? 'look.md' : 'again.md', { id, what, place: at(args.place, id), found: at(args.found, id), least: had[id] + 1 }), {
    label: `look ${n} ${id}`, isolation: 'worktree', allow, protect, steps: n === 1 ? 3 : 1, check: n === 1 ? confirm(id) : `node "$FLOW_DIR/more.mjs" ${found(id)} ${had[id]} && ${confirm(id)}` })))
  for (const [i, r] of seen.entries()) if (r?.met) await put(r, `look ${n} ${open[i]}`); else if (n === 1) not_done.push(open[i])
  const more = []
  for (const id of open) if (await count(id) > had[id]) more.push(id)
  open = more
}

phase('The skeptics')
const left = []
for (const id of items) if (await count(id)) left.push(id)
const read = await parallel(left.map(id => () => subgoal(md('skeptic.md', { id, what, place: at(args.place, id), found: at(args.found, id) }), {
  label: `skeptic ${id}`, isolation: 'worktree', allow, protect, steps: 2, check: `node "$FLOW_DIR/judged.mjs" ${found(id)} && ${confirm(id)}` })))
for (const [i, r] of read.entries()) if (r?.met) await put(r, `skeptic ${left[i]}`); else not_done.push(`skeptic ${left[i]}`)
const refused = {}
for (const id of left) { const r = await check('node "$FLOW_DIR/judged.mjs" "$1" drop', { argv: [at(args.found, id)] }); if (+r.tail.trim()) refused[id] = +r.tail.trim() }
const findings = {}
for (const id of items) findings[id] = await count(id)
return { ok: !not_done.length, findings, refused, not_done }
