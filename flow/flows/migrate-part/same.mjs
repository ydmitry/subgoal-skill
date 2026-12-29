// Asks the old code and the new code the same things and compares the answers. No model has a say here.
//   try CASES LEAST OLD | record CASES OLD | hold CASES | compare CASES BUILD NEW | alone CASES BUILD NEW PATH... | keep CASES
// OLD and NEW are commands: the input of a case on stdin, its answer on stdout. Exit 0: it holds. 1: not yet. 2: something else is broken.
import { spawnSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

const [cmd, file, ...rest] = process.argv.slice(2), home = path.join(import.meta.dirname, '../answers')
const all = path.join(home, 'recorded.json'), kept = path.join(home, 'held.json')       // beside the flow's folder, which `resume --script` replaces, and outside the one the agents work in
const no = m => { console.log(m); process.exit(1) }, broken = m => { console.log(m); process.exit(2) }
const read = f => { try { return JSON.parse(fs.readFileSync(f, 'utf8')) } catch (e) { no(`${f}: ${e.message}`) } }
const write = (f, list) => { fs.mkdirSync(path.dirname(f), { recursive: true }); fs.writeFileSync(f, JSON.stringify(list, null, 1) + '\n') }
const short = (x, n = 90) => { const s = typeof x === 'string' ? x : JSON.stringify(x) ?? 'nothing'; return JSON.stringify(s.length > n ? `${s.slice(0, n)}…` : s) }
const bare = ({ answer, ...c }) => c

function answer(command, { input }) {
  const r = spawnSync('bash', ['-c', command], { input: typeof input === 'string' ? input : JSON.stringify(input), encoding: 'utf8', timeout: 30_000, killSignal: 'SIGKILL', maxBuffer: 1 << 26 })
  if (r.error?.code === 'ETIMEDOUT') return { error: 'no answer in 30 seconds' }
  return r.status === 0 ? { answer: r.stdout } : { error: `exit ${r.status}: ${(r.stderr || r.error?.message || r.stdout).trim().slice(-600)}` }
}
function shape(list) {
  if (!Array.isArray(list)) no(`${file} must hold a JSON array of cases`)
  const names = new Set()
  for (const c of list) {
    if (!c?.name || !c.why || c.input === undefined) no(`a case needs name, why and input: ${short(c)}`)
    if (names.has(c.name)) no(`two cases are called ${c.name}`)
    names.add(c.name)
  }
  return list
}
function ask(command, list) {                                            // twice, to see that the answers stand still
  const [a, b] = [0, 1].map(() => list.map(c => answer(command, c)))
  const bad = list.flatMap((c, i) => a[i].error ? [`${c.name}: ${a[i].error}`] : a[i].answer !== b[i].answer ? [`${c.name}: another answer the second time`] : [])
  if (bad.length) no(`${bad.length} of ${list.length} cases cannot be used:\n${bad.slice(0, 12).join('\n')}`)
  const recorded = list.map((c, i) => ({ ...bare(c), answer: a[i].answer })), different = new Set(a.map(x => x.answer)).size
  if (list.length > 1 && different === 1) no('every case gets the same answer: they show nothing')
  return { recorded, different }
}
function wrong(build, command, list, cwd = '.') {
  const made = spawnSync('bash', ['-c', build], { cwd, encoding: 'utf8', maxBuffer: 1 << 26 })
  if (made.status !== 0) no(`the build fails:\n${(made.stdout + made.stderr).slice(-3000)}`)
  process.chdir(cwd)
  return list.flatMap(c => {
    const got = answer(command, c); if (got.answer === c.answer) return []
    let i = 0; while (!got.error && i < c.answer.length && c.answer[i] === got.answer[i]) i++
    const from = Math.max(0, i - 40), part = s => short(s.slice(from, from + 160), 160)
    return [`${c.name}\n  input ${short(c.input, 200)}\n  old   ${part(c.answer)}\n  new   ${got.error ?? part(got.answer)}`]
  })
}
// Takes a path out of the copy, and out of nothing else. A folder given with --link is a link in the copy too, and behind it lie the user's
// own files: such a link on the way gives place to a copy of what it leads to.
function remove(f, copy) {
  const inside = p => `${p}/`.startsWith(`${copy}/`), p = path.resolve(copy, f)
  if (p === copy || !inside(p)) broken(`${f} is not a path inside the repository`)
  for (let i = copy.length; (i = p.indexOf('/', i + 1)) > 0;) {
    const at = p.slice(0, i); if (!fs.existsSync(at)) return
    const real = fs.realpathSync(at); if (inside(real)) continue
    fs.unlinkSync(at); if (spawnSync('cp', ['-RP', real, at]).status !== 0) broken(`${real} cannot be copied`)
  }
  fs.rmSync(p, { recursive: true, force: true })
}
// Held back: about a quarter, by the name alone, so that a case stays on its side when others are added
const rank = c => parseInt(createHash('sha256').update(c.name).digest('hex').slice(0, 8), 16) / 2 ** 32
const held = () => fs.existsSync(kept) ? read(kept) : []

if (cmd === 'try') {
  const list = shape(read(file)); if (list.length + held().length < +rest[0]) no(`${list.length} cases, at least ${rest[0]} are needed`)
  console.log(`${list.length} cases, ${ask(rest[1], list).different} different answers`)
} else if (cmd === 'record') {
  const seen = shape(read(file)), names = new Set(seen.map(c => c.name))
  const { recorded, different } = ask(rest[0], [...seen, ...held().filter(c => !names.has(c.name))].map(bare))       // after feedback, the ones held back come along
  write(all, recorded); write(file, recorded.map(bare)); fs.rmSync(kept, { force: true })
  console.log(`${recorded.length} cases, ${different} different answers, each the same twice. All of them, with the answers of the old code: ${all}\nThe first ones:\n${recorded.slice(0, 12).map(c => `- ${c.name}: ${short(c.input)} -> ${short(c.answer)}`).join('\n')}`)
} else if (cmd === 'hold') {
  if (!fs.existsSync(kept)) {
    const list = read(all).sort((a, b) => rank(a) - rank(b)), n = Math.min(list.length - 1, Math.max(1, list.filter(c => rank(c) < 0.25).length))
    write(kept, list.slice(0, n)); write(file, list.slice(n))
  }
  console.log(`${read(file).length} cases for the builder, ${held().length} held back`)
} else if (cmd === 'compare') {
  const list = read(file), bad = wrong(rest[0], rest[1], list)
  if (bad.length) no(`${list.length - bad.length} of ${list.length} answers are the same as the old code's. The first that are not:\n${bad.slice(0, 5).join('\n')}`)
  console.log(`all ${list.length} answers are the same as the old code's`)
} else if (cmd === 'alone') {
  const [build, command, ...old] = rest, seen = read(file), copy = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), 'alone-')))
  process.on('exit', () => fs.rmSync(copy, { recursive: true, force: true }))
  if (spawnSync('cp', ['-RP', './.', copy]).status !== 0) broken('the files cannot be copied')
  for (const f of old) remove(f, copy)
  const names = new Set(seen.map(c => c.name)), unseen = held().filter(c => !names.has(c.name)), bad = wrong(build, command, [...seen, ...unseen], copy)
  const missed = unseen.filter(c => bad.some(b => b.startsWith(`${c.name}\n`))).length
  if (!fs.existsSync(kept)) broken(`the cases that were held back are gone (${kept}), so nothing shows what the new code does with cases it never saw. Send feedback on the item "cases" and ask for more: some of them are held back again`)
  console.log(`without the old code: ${seen.length - (bad.length - missed)} of ${seen.length} cases the builder saw, ${unseen.length ? `${unseen.length - missed} of ${unseen.length}` : 'none'} held back`)
  if (bad.length) no(bad.slice(0, 8).join('\n'))
} else if (cmd === 'keep') {                                             // the whole list stays beside the new code: a test that knows neither language
  write(file, read(all)); write(kept, []); console.log(`${read(file).length} cases with their answers are in ${file}`)
} else broken(`no command ${cmd}`)
