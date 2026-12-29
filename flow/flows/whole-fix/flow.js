export const meta = { name: 'whole-fix', description: 'Fix a bug, then let fresh readers prove with a failing test what the fix misses, until nobody finds more' }
// args: issue (the report, in full), run (the test command: exit 0 when all pass); optional: rounds (hunts at most, 3), allow (what the agents may run besides `run`; default: any command)
for (const k of ['issue', 'run']) if (!args?.[k]) throw new Error(`--args needs ${k}`)
const { issue, run, rounds = 3, allow = ['Bash', 'Read'] } = args
const limit = { allow: [`Bash(${run})`, ...allow], onlyAllow: true }      // for the two agents with no check, which could run anything otherwise
const LOOK = ['the same rule, elsewhere: ' + md('same.md'), 'what the change itself does wrong: ' + md('edge.md')]

const before = await check(run)
if (!before.ok) throw new Error(`the tests must pass before the work:\n${before.tail}`)
const base = (await check('git rev-parse HEAD')).tail.trim()

phase('The fix')
const first = await agent(md('fix.md', { issue, run }), { label: 'fix', ...limit })
if (!(await check(run)).ok) await subgoal(md('repair.md', { issue, run, base }), { label: 'repair', check: run, allow })

const found = [], refused = []
let quiet = 0
for (let n = 1; n <= rounds && quiet < LOOK.length; n++) {
  phase(`Hunt ${n}`)
  const told = refused.length ? `Already refused, because the report does not ask for it:\n${refused.map(r => `- ${r}`).join('\n')}` : ''
  const h = await subgoal(md('hunt.md', { issue, run, base, look: LOOK[(n - 1) % LOOK.length], told }), { label: `hunt ${n}`, isolation: 'worktree', steps: 1, allow, check: `if ${run}; then echo "every test passes: no gap is proved yet"; exit 1; fi` })
  if (!h.met || !(await apply(h.patch)).ok) { quiet++; continue }
  const files = (await check('git apply --whitespace=nowarn --numstat "$1" | cut -f3', { argv: [h.patch] })).tail.trim().split('\n').filter(Boolean)
  const undo = () => check('git apply --whitespace=nowarn --reverse "$1"', { argv: [h.patch] })
  const says = await agent(md('referee.md', { issue, base, files: files.map(f => `- \`${f}\``).join('\n'), claim: h.text }), { label: `referee ${n}`, isolation: 'worktree', ...limit, schema: { type: 'object', properties: { only_tests: { type: 'boolean' }, demanded: { type: 'boolean' }, by: { type: 'string' } }, required: ['only_tests', 'demanded', 'by'] } })
  if (!says?.demanded || !says.only_tests) { await undo(); refused.push((says?.by ?? 'no verdict').slice(0, 300)); quiet++; continue }
  const f = await subgoal(md('more.md', { issue, run, base, by: says.by, files: files.map(x => `- \`${x}\``).join('\n') }), { label: `more ${n}`, isolation: 'worktree', check: run, protect: files, allow })
  if (f.met && (await apply(f.patch)).ok) { found.push(says.by); quiet = 0 } else { await undo(); quiet++; log(`hunt ${n}: a gap was proved and not closed`); refused.push(`${says.by.slice(0, 200)} (demanded, but no fix was found)`) }
}
const last = await check(run)
return { ok: last.ok, found, refused, said: first, suite: last.ok ? '' : last.tail.slice(-1500) }
