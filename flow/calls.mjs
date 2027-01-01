// One agent call = one subgoal run, in a folder of its own: calls/<step>-<n>/ holds its records (SUBGOAL_HOME), its worktree when
// it has one, what it printed and its patches. It writes to files, never into a pipe of ours, so it outlives a runtime that dies.
import { execFileSync, spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { Stop } from './journal.mjs'

const PACKAGE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')    // where `python3 -m subgoal` is found
// The tool of an agent when nobody typed one: the user's defaults file may name it. Subgoal's own parser is asked, so that both
// read that file the same way. When it refuses the file, the agent is refused as well, and says why.
const ASK = 'from subgoal.cli import parse_args; print(parse_args(["--dir", ".", "--goal", "-"]).provider)'
export const usual = () => { try { return execFileSync('python3', ['-c', ASK], { cwd: PACKAGE, encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim() } catch { return 'claude-code' } }
// A provider error that is not the agent's fault: the run stops, and a resume goes on. Any other one fails that call alone.
const DOWN = /limit|overloaded|high demand|connect|network|ECONN|ENOTFOUND|ETIMEDOUT|fetch failed|\b(429|5\d\d)\b|log ?in|auth|api key|not found: is/i
const CUT = 'The session before this one was cut off before it finished. Its unfinished work is in the folder: look at it, then finish the goal.'
const sleep = ms => new Promise(r => setTimeout(r, ms))
// A diff made here is read by `git apply`, not by a person, so the user's settings must not shape it: a prefix, a colour, a tool such as
// difftastic or no context make a patch that git refuses, and `apply.whitespace` refuses or changes what an agent wrote.
const PLAIN = { diff: ['--no-ext-diff', '--no-textconv', '--no-color', '--src-prefix=a/', '--dst-prefix=b/', '-U3'], apply: ['--whitespace=nowarn'] }
export const git = (dir, verb, ...args) => execFileSync('git', ['-C', dir, verb, ...PLAIN[verb] ?? [], ...args],
  { encoding: 'utf8', maxBuffer: 1 << 28, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, GIT_DIFF_OPTS: '' } })     // the one that beats -U3
export const processes = () => execFileSync('ps', ['-A', '-ww', '-o', 'pid=,command='], { encoding: 'utf8', maxBuffer: 1 << 26 })
  .split('\n').map(l => l.match(/^\s*(\d+)\s(.*)$/)).filter(Boolean).map(([, pid, command]) => ({ pid: +pid, command }))

// Commit what a worktree holds, so that a worktree or a patch made from it starts there. The commits never leave the run.
// Linked folders stay out. One that git ignores is out already, and `git add` ends with an error when it is named, even to exclude it.
const ignored = (tree, l) => { try { git(tree, 'check-ignore', '-q', '--', l); return true } catch { return false } }
const but = (tree, link) => link.filter(l => !ignored(tree, l)).map(l => `:(exclude)${l}`)
export function settle(tree, link) {
  git(tree, 'add', '-A', '--', '.', ...but(tree, link))
  if (git(tree, 'diff', '--cached', '--name-only').trim())
    git(tree, '-c', 'core.hooksPath=/dev/null', '-c', 'user.name=flow', '-c', 'user.email=flow@localhost', '-c', 'commit.gpgsign=false', 'commit', '-qm', 'flow: so far')
  return git(tree, 'rev-parse', 'HEAD').trim()
}
// git writes a patch to its file itself: read as text on the way, every byte that is not UTF-8 would come out as another one
export function diff(tree, from, link, file) { git(tree, 'add', '-AN', '--', '.', ...but(tree, link)); git(tree, 'diff', from, '--binary', `--output=${file}`, '--', '.', ...but(tree, link)) }
export function addTree(repo, tree, at, link) {         // link: ignored folders the work needs (node_modules), shared, not copied
  if (fs.existsSync(tree)) { fs.rmSync(tree, { recursive: true, force: true }); git(repo, 'worktree', 'prune') }        // half made: the runtime died here
  git(repo, 'worktree', 'add', '-q', '--detach', tree, at)
  for (const l of link) if (fs.existsSync(path.join(repo, l)) && !fs.existsSync(path.join(tree, l))) fs.symlinkSync(path.join(repo, l), path.join(tree, l))
}

// A git that was killed leaves its index.lock, and every later git in that worktree fails on it. It is removed once nothing of the
// run is at work there: `calls` are those that work in this tree, `groups` the commands. Only a worktree's own git folder names it
// in `gitdir`, so a lock of the user's repository, or of another worktree, is never taken for ours.
export async function unlock(tree, calls, groups, say) {
  const home = git(tree, 'rev-parse', '--absolute-git-dir').trim(), link = path.join(home, 'gitdir'), lock = path.join(home, 'index.lock')
  if (!fs.existsSync(link) || path.resolve(home, fs.readFileSync(link, 'utf8').trim()) !== path.join(fs.realpathSync(tree), '.git')) return
  const names = [` ${tree} `, ...calls.map(c => `${c.file('records')}/`)]       // a git or a subgoal names the tree, an agent its records
  const alive = group => { try { return process.kill(-group, 0) } catch { return false } }
  for (let told = false; fs.existsSync(lock); await sleep(300)) {
    if (!groups.some(alive) && !processes().some(p => names.some(n => p.command.includes(n)))) return fs.rmSync(lock, { force: true })
    if (!told) say(`${lock} is there, and something is still at work in that worktree: waiting for it`)
    told = true
  }
}

export class Call {
  constructor(dir, tree) { this.dir = dir; this.tree = tree }       // tree: the folder its subgoal works in
  file(name) { return path.join(this.dir, name) }
  text(name) { return fs.existsSync(this.file(name)) ? fs.readFileSync(this.file(name), 'utf8') : '' }
  records() {                                                       // every subgoal run of this call, oldest first
    const home = this.file('records')
    return (fs.existsSync(home) ? fs.readdirSync(home, { withFileTypes: true }) : []).filter(d => d.isDirectory()).map(d => d.name)    // macOS leaves a .DS_Store
      .flatMap(d => fs.readdirSync(path.join(home, d)).map(id => path.join(home, d, id, 'run.json')))
      .filter(f => fs.existsSync(f)).sort().map(f => ({ id: path.basename(path.dirname(f)), ...JSON.parse(fs.readFileSync(f, 'utf8')) }))
  }
  tokens() { return this.records().reduce((n, r) => n + (r.tokens ?? 0), 0) }
  working(all = processes()) {                                      // the number may be somebody else's by now: only a subgoal of this run names it
    const pid = +this.text('pid'), run = `/${path.basename(path.resolve(this.dir, '../..'))}/`
    return pid > 0 && all.some(p => p.pid === pid && p.command.includes('-m subgoal') && p.command.includes(run))
  }

  // The run asked for by `argv`, brought to its end. `seen`: how many records there were before it. After a crash its record may
  // be there already (take it), still be written (wait), or be cut (go on from its work, in the same folder).
  async drive(argv, seen, { say, live, charge, env }) {
    if (this.working()) { say(`${path.basename(this.dir)} is still at work: waiting for it`); while (this.working()) await sleep(300) }
    let last = this.records().slice(seen).at(-1)
    const begun = last?.steps > 0, over = last?.status === 'ended' && last.stop_reason !== 'interrupted' && !this.down(last)
    if (over) say(`${path.basename(this.dir)} had finished: its result is taken`)
    else this.reap()
    if (this.tree === this.file('wt')) await unlock(this.tree, [this], [], say)     // the run's own tree is shared: tidy() did that one
    if (!over) {
      charge()
      const before = this.records().length
      await this.start(begun ? ['--feedback', CUT] : argv, live, env)
      if (this.records().length === before) throw new Error(this.text('err').trim().split('\n').at(-1) || 'subgoal wrote no record')
      last = this.records().at(-1)
    }
    if (last.stop_reason === 'interrupted') throw new Stop('stopped', 'interrupted')
    if (this.down(last)) throw new Stop('stopped', last.error)
    if (last.stop_reason === 'provider_failed') throw new Error(last.error)
    return last
  }
  down(record) { return record.stop_reason === 'provider_failed' && DOWN.test(record.error) }
  reap(all = processes()) {                                         // an agent whose subgoal was killed goes on alone: --add-dir names its records. -> was there one?
    const alone = all.filter(p => p.command.includes(`--add-dir ${this.file('records')}/`))
    for (const p of alone) try { process.kill(-p.pid, 'SIGKILL') } catch {}
    return alone.length > 0
  }
  start(argv, live, env) {
    const io = ['ignore', fs.openSync(this.file('out'), 'a'), fs.openSync(this.file('err'), 'a')]
    const child = spawn('python3', ['-m', 'subgoal', '--dir', this.tree, ...argv], { cwd: PACKAGE, detached: true, stdio: io, env: { ...process.env, ...env, SUBGOAL_HOME: this.file('records') } })
    io.slice(1).forEach(f => fs.closeSync(f)); live.add(child)
    if (child.pid) fs.writeFileSync(this.file('pid'), String(child.pid))
    return new Promise((done, fail) => { child.on('error', fail); child.on('close', () => { live.delete(child); done() }) })
  }

  // What this call changed and the run does not have yet, as a patch file: from the last of its patches that went in, or from the
  // start. So a follow-up's patch goes on top of one that is in, and brings along one that never was. Two commits make a patch, so
  // it can be made again after a crash. `.end` is the commit it leads to, `in-run` the one the run has.
  patch(record, link) {
    const file = this.file(`${record.id}.patch`), end = settle(this.tree, link)
    fs.writeFileSync(file + '.end', end); git(this.tree, 'diff', '--binary', `--output=${file}`, this.text('in-run') || this.text('base'), end)
    return fs.statSync(file).size ? file : ''
  }
}

// Ends what still works for a run whose runtime has ended. A subgoal ends its agent and writes its report, as on Ctrl+C; what is
// left after 12 seconds is killed. -> how many calls were at work
export async function endAll(dir) {
  const home = path.join(dir, 'calls'), calls = (fs.existsSync(home) ? fs.readdirSync(home) : []).map(d => new Call(path.join(home, d)))
  const busy = () => { const all = processes(); return calls.filter(c => c.working(all)) }
  const send = (pid, signal) => { try { process.kill(pid, signal) } catch {} }          // it may have ended since
  const ended = new Set(busy())
  for (const c of ended) send(+c.text('pid'), 'SIGTERM')
  for (let i = 0; i < 40 && busy().length; i++) await sleep(300)
  for (const c of busy()) send(-c.text('pid'), 'SIGKILL')
  const all = processes(); for (const c of calls) if (c.reap(all)) ended.add(c)
  if (ended.size) await sleep(300)                                  // a killed one is gone by then, and writes nothing into a folder that is being removed
  return ended.size
}

// Put such a patch into the run, whole or not at all, and once: the run's files are never set back, so one that is in stays in.
export function applyOnce(tree, patch) {
  const call = path.dirname(patch), end = fs.readFileSync(patch + '.end', 'utf8'), seen = f => fs.existsSync(patch + f)
  const put = (...o) => { try { git(tree, 'apply', ...o, patch); return '' } catch (e) { return String(e.stderr).slice(-2000) || e.message } }
  if (seen('.in')) return { ok: true, tail: '' }
  const cut = seen('.trying') && !put('--reverse', '--check')           // it landed, and the runtime died before it said so
  fs.writeFileSync(patch + '.trying', '')
  const tail = cut ? '' : put()
  if (tail) fs.rmSync(patch + '.trying')
  else { fs.writeFileSync(path.join(call, 'in-run'), end); fs.writeFileSync(patch + '.in', '') }
  return { ok: !tail, tail }
}
export const isIn = patch => fs.existsSync(patch + '.in')
