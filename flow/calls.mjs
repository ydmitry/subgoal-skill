// One agent call = one subgoal run, in a folder of its own: calls/<step>-<n>/ holds its records (SUBGOAL_HOME), its worktree when
// it has one, what it printed and its patches. It writes to files, never into a pipe of ours, so it outlives a runtime that dies.
import { execFileSync, spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { Stop } from './journal.mjs'

const PACKAGE = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')    // where `python3 -m subgoal` is found
// A provider error that is not the agent's fault: the run stops, and a resume goes on. Any other one fails that call alone.
const DOWN = /limit|overloaded|connect|network|ECONN|ENOTFOUND|ETIMEDOUT|fetch failed|\b(429|5\d\d)\b|log ?in|auth|api key|not found: is/i
const CUT = 'The session before this one was cut off before it finished. Its unfinished work is in the folder: look at it, then finish the goal.'
const sleep = ms => new Promise(r => setTimeout(r, ms))
export const git = (dir, ...args) => execFileSync('git', ['-C', dir, ...args], { encoding: 'utf8', maxBuffer: 1 << 28, stdio: ['ignore', 'pipe', 'pipe'] })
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
export function diff(tree, from, link) { git(tree, 'add', '-AN', '--', '.', ...but(tree, link)); return git(tree, 'diff', from, '--binary', '--', '.', ...but(tree, link)) }
export function addTree(repo, tree, at, link) {         // link: ignored folders the work needs (node_modules), shared, not copied
  if (fs.existsSync(tree)) { fs.rmSync(tree, { recursive: true, force: true }); git(repo, 'worktree', 'prune') }        // half made: the runtime died here
  git(repo, 'worktree', 'add', '-q', '--detach', tree, at)
  for (const l of link) if (fs.existsSync(path.join(repo, l)) && !fs.existsSync(path.join(tree, l))) fs.symlinkSync(path.join(repo, l), path.join(tree, l))
}

export class Call {
  constructor(dir, tree) { this.dir = dir; this.tree = tree }       // tree: the folder its subgoal works in
  file(name) { return path.join(this.dir, name) }
  text(name) { return fs.existsSync(this.file(name)) ? fs.readFileSync(this.file(name), 'utf8') : '' }
  records() {                                                       // every subgoal run of this call, oldest first
    const home = this.file('records')
    return (fs.existsSync(home) ? fs.readdirSync(home) : []).flatMap(d => fs.readdirSync(path.join(home, d)).map(id => path.join(home, d, id, 'run.json')))
      .filter(f => fs.existsSync(f)).sort().map(f => ({ id: path.basename(path.dirname(f)), ...JSON.parse(fs.readFileSync(f, 'utf8')) }))
  }
  tokens() { return this.records().reduce((n, r) => n + (r.tokens ?? 0), 0) }
  working() { const pid = +this.text('pid'); return pid > 0 && processes().some(p => p.pid === pid && p.command.includes('-m subgoal')) }

  // The run asked for by `argv`, brought to its end. `seen`: how many records there were before it. After a crash its record may
  // be there already (take it), still be written (wait), or be cut (go on from its work, in the same folder).
  async drive(argv, seen, { say, live, charge, env }) {
    if (this.working()) { say(`${path.basename(this.dir)} is still at work: waiting for it`); while (this.working()) await sleep(300) }
    let last = this.records().slice(seen).at(-1)
    const begun = last?.steps > 0, over = last?.status === 'ended' && last.stop_reason !== 'interrupted' && !this.down(last)
    if (over) say(`${path.basename(this.dir)} had finished: its result is taken`)
    else {
      this.reap(); charge()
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
  reap() {                                                          // an agent whose subgoal was killed goes on alone: --add-dir names its records
    for (const p of processes()) if (p.command.includes(`${this.file('records')}/`) && p.pid !== process.pid) try { process.kill(-p.pid, 'SIGKILL') } catch {}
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
    fs.writeFileSync(file + '.end', end); fs.writeFileSync(file, git(this.tree, 'diff', '--binary', this.text('in-run') || this.text('base'), end))
    return fs.statSync(file).size ? file : ''
  }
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
