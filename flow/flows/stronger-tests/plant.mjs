// Plants one small bug in a COPY of the files and runs the tests there, so that nothing it is killed in the middle of can leave the
// bug in the work. The copy has no .git, and shares the linked folders (--link).
//   time RUN                        runs the suite in a copy with no bug in it, and remembers how long it takes
//   save ID FILE OLD NEW RUN TEST   remembers a bug, beside the run; exit 2 unless OLD stands exactly once in FILE
//   missed ID                       exit 0 when the whole suite passes with the bug in: the tests miss it; 1 when they catch it
//   caught ID                       exit 0 when TEST passes on the code as it is, fails with the bug in, and lost none of its lines,
//                                   or when the bug is set down as a suspect and TEST is as it was: then there is no test to write
//   suspect ID WHY                  the code as it is looks wrong at that place, so no test may ask for it: remembers why
//   right ID                        it is right after all, so a test may ask for it
//   suspected ID                    prints that reason; exit 1 when there is none
import { execFileSync, spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'

const [verb, id, ...rest] = process.argv.slice(2), here = import.meta.dirname, home = path.join(here, '..', 'planted'), kept = path.join(home, `${id}.json`)
process.on('uncaughtException', e => { console.log(e.stack); process.exit(2) })      // not 1: that would read as "caught"
const quit = (code, text = '') => { if (text) console.log(text); process.exit(code) }
const below = pid => {                  // everything a test run has started
  const all = execFileSync('ps', ['-A', '-o', 'pid=,ppid='], { encoding: 'utf8' }).trim().split('\n').map(l => l.trim().split(/\s+/).map(Number))
  const of = p => all.filter(([, up]) => up === p).flatMap(([c]) => [c, ...of(c)])
  return [pid, ...of(pid)]
}
const tests = (cwd, run, of, limit) => new Promise(done => {
  const t0 = Date.now(), child = spawn('bash', ['-c', `${run} "$@"`, 'run', ...of], { cwd, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, PYTHONDONTWRITEBYTECODE: '1' } })
  let text = ''; for (const s of [child.stdout, child.stderr]) s.on('data', d => { text = (text + d).slice(-1500) })
  const timer = limit && setTimeout(() => { for (const p of below(child.pid)) try { process.kill(p, 'SIGKILL') } catch {} }, limit)      // a bug that never ends is caught
  child.on('close', code => { clearTimeout(timer); done({ ok: code === 0, text, ms: Date.now() - t0 }) })
})
fs.mkdirSync(home, { recursive: true })
const timed = path.join(home, 'limit')
const inCopy = async (change, ...of) => {
  const copy = fs.mkdtempSync(path.join(here, '..', 'copy-'))
  try { fs.cpSync('.', copy, { recursive: true, verbatimSymlinks: true, filter: p => p !== '.git' }); change(copy); return await tests(copy, ...of) }
  finally { fs.rmSync(copy, { recursive: true, force: true }) }
}
if (verb === 'time') {
  const r = await inCopy(() => {}, id, [])
  fs.writeFileSync(timed, String(r.ms * 5 + 30_000)); quit(r.ok ? 0 : 1, r.text)
}
if (verb === 'save') {
  let [file, old, now, run, test] = rest
  const text = fs.existsSync(file) ? fs.readFileSync(file, 'utf8') : ''
  if (text.includes('\r\n')) [old, now] = [old, now].map(s => s.replace(/\r?\n/g, '\r\n'))
  if (!old || old === now || text.split(old).length !== 2) quit(2, `"old" has to stand exactly once in ${file}, and "new" has to differ`)
  fs.writeFileSync(kept, JSON.stringify({ file, old, now, run, test })); quit(0)
}
if (!['missed', 'caught', 'suspect', 'suspected', 'right'].includes(verb)) quit(2, 'usage: plant.mjs time|save|missed|caught|suspect|right|suspected ...')
const planted = JSON.parse(fs.readFileSync(kept, 'utf8')), { file, old, now, run, test, suspect } = planted
const keep = suspect => fs.writeFileSync(kept, JSON.stringify({ ...planted, suspect }))
if (verb === 'suspect') { const why = rest.join(' ').trim(); if (!why) quit(2, 'say why'); keep(why); quit(0, 'set down: write no test for it') }
if (verb === 'right') { keep(undefined); quit(0, 'no suspect any more: write the test') }
if (verb === 'suspected') quit(suspect ? 0 : 1, suspect)
const limit = +fs.readFileSync(timed, 'utf8')
const withBug = async (...of) => {
  const good = fs.readFileSync(file, 'utf8')
  if (good.split(old).length !== 2) quit(2, `the code of ${id} is not in ${file} any more`)
  return inCopy(copy => {
    const bad = path.join(copy, file), later = Date.now() / 1000 + 5
    fs.rmSync(bad); fs.writeFileSync(bad, good.replace(old, () => now)); fs.utimesSync(bad, later, later)      // later, or a cached build of the good code passes for it
  }, run, of, limit)
}
if (verb === 'missed') { const r = await withBug(); quit(r.ok ? 0 : 1, r.text) }
const git = (...a) => execFileSync('git', a, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] })
const from = fs.existsSync('../base') ? fs.readFileSync('../base', 'utf8').trim() : 'HEAD'      // the commit that this agent's files came from
let was = ''; try { was = git('show', `${from}:./${test}`) } catch {}
if (suspect) {
  let same = !was && !fs.existsSync(test); if (was) try { git('diff', '--quiet', from, '--', test); same = true } catch {}
  if (same) quit(0, `a suspect, so no test: ${suspect}`)
  quit(1, `${id} is set down as a suspect, so ${test} has to be as it was before your work${was ? '' : ' (not there)'}. Take your test out; or, when today's result is right after all, run: node "$FLOW_DIR/plant.mjs" right ${id}`)
}
if (!fs.existsSync(test)) quit(1, `there is no file ${test} yet`)
const lines = new Set(fs.readFileSync(test, 'utf8').split('\n').map(l => l.trim())), lost = was.split('\n').map(l => l.trim()).filter(l => l && !lines.has(l) && !/\b(import|require|include|use|using)\b/.test(l))
if (lost.length) quit(1, `these lines were in ${test} before and have to stay:\n${lost.slice(0, 10).join('\n')}`)
const good = await tests('.', run, [test], limit)
if (!good.ok) quit(1, `${test} has to pass on the code as it is, and it fails:\n${good.text}`)
if ((await withBug(test)).ok) quit(1, `${test} still passes with the bug in: it does not catch it`)
quit(0, 'caught')
