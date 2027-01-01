#!/usr/bin/env node
// Workflows whose agents are subgoal runs. Read GUIDE.md to write one; read journal.mjs, calls.mjs and run.mjs to see how it works.
import { randomBytes } from 'node:crypto'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { addTree, endAll, git, settle } from './calls.mjs'
import { sha } from './journal.mjs'
import { leadsBack } from './links.mjs'
import { record } from './logbook.mjs'
import { compile, execute, finished, inbox, live, running, stopping } from './run.mjs'

const USAGE = `usage: flow.mjs run FLOW [--dir REPO] [--args JSON] [--model M] [--provider P] [--link node_modules,.venv]
                         [--leads-back src] [--max-agents 20] [--minutes 120] [--concurrency 4]
       flow.mjs resume RUN [--answer TEXT] [--script FLOW]     go on after a question, a stop, a crash or an edit of the script
       flow.mjs feedback RUN ITEM "your words" [subgoal flags] follow up one finished item; the items beside it keep their results
       flow.mjs items RUN | list [--dir REPO] | parse SCRIPT... | clean RUN
FLOW is a script, a folder with flow.js, or the name of a saved one (.flows/ in REPO, ~/.config/subgoal/flows, the ones beside this file).
exit codes: 0 done | 1 error | 2 bad arguments | 3 a question waits for you | 4 stopped, resume goes on`
const HOME = path.join(process.env.SUBGOAL_FLOW_HOME ?? path.join(process.env.XDG_DATA_HOME || path.join(os.homedir(), '.local/share'), 'subgoal', 'flow'))
const SELF = fileURLToPath(import.meta.url)
const quit = (message, code = 2) => { console.error(message); process.exit(code) }
const places = repo => [repo && path.join(repo, '.flows'), path.join(process.env.XDG_CONFIG_HOME || path.join(os.homedir(), '.config'), 'subgoal/flows'), path.join(path.dirname(SELF), 'flows')].filter(Boolean)

function find(target, repo) {
  for (const p of [target, ...places(repo).map(d => path.join(d, target))]) {
    if (fs.existsSync(path.join(p, 'flow.js'))) return { script: path.join(p, 'flow.js'), folder: path.resolve(p) }
    if (p.endsWith('.js') && fs.existsSync(p)) {                    // a flow.js brings the texts beside it, unless the whole repository is beside it
      const folder = path.dirname(fs.realpathSync(p))
      return path.basename(p) === 'flow.js' && folder !== repo ? { script: p, folder } : { script: p }
    }
  }
  return quit(`no flow ${target}: looked for a script, a folder with flow.js, and that name in ${places(repo).join(', ')}`)
}
function take({ script, folder }, dir) {        // the run keeps its own copy, so a resume reads the same words
  if (folder) { fs.rmSync(path.join(dir, 'flow'), { recursive: true, force: true }); fs.cpSync(folder, path.join(dir, 'flow'), { recursive: true }) }
  const src = fs.readFileSync(script, 'utf8'); compile(src); fs.writeFileSync(path.join(dir, 'script.js'), src)
}
function origin(dir) {                           // the repository a run starts from, and its last commit
  const ask = (at, why, ...args) => { try { return git(at, 'rev-parse', ...args).trim() } catch (e) { return quit(`${path.resolve(dir)} ${why}${e.code === 'ENOENT' ? ' (git was not found)' : ''}`) } }
  const repo = ask(dir, 'is not in a git repository: a run starts from the last commit of one, name it with --dir', '--show-toplevel')
  return { repo, start: ask(repo, 'has no commit yet: a run starts from the last one, so make the first', '--verify', '-q', 'HEAD') }
}
function options(rest, allowed) {
  const o = {}
  for (let i = 0; i < rest.length; i += 2) { const k = rest[i].replace(/^--/, ''); if (!allowed.includes(k) || rest[i + 1] === undefined) quit(`${rest[i]}: not an option here, or it has no value\n${USAGE}`); o[k] = rest[i + 1] }
  return o
}
// A limit that is no number would be found out late, or never: nobody is ever let in with a concurrency of 0
function limit(o, k, usual, whole) {
  const n = o[k] === undefined ? usual : o[k].trim() && Number(o[k]), least = k === 'max-agents' ? 0 : 1          // no agent at all is a use: it stops before the first
  if (whole ? Number.isInteger(n) && n >= least : Number.isFinite(n) && n > 0) return n
  return quit(`--${k} ${o[k]}: has to be ${whole ? `a whole number, ${least} or more` : 'a number above 0'}`)
}
const runDir = rid => { const dir = path.join(HOME, 'runs', rid ?? ''); return rid && fs.existsSync(path.join(dir, 'conf.json')) ? dir : quit(`no run ${rid} in ${path.join(HOME, 'runs')}`) }
const idle = dir => { if (running(dir)) quit(`${path.basename(dir)} is still running`); return dir }

async function go(dir, text) {
  const conf = JSON.parse(fs.readFileSync(path.join(dir, 'conf.json'), 'utf8')), mark = path.join(dir, 'end'), asked = path.join(dir, 'question'); let end
  let answer = text === undefined ? undefined : fs.existsSync(asked) ? { text, to: fs.readFileSync(asked, 'utf8') } : quit('no question waits for an answer in this run')
  const last = fs.existsSync(mark) && fs.readFileSync(mark, 'utf8')
  fs.writeFileSync(path.join(dir, 'pid'), String(process.pid))
  for (const s of ['SIGINT', 'SIGTERM', 'SIGHUP']) process.on(s, () => {       // subgoal ends its agent and writes its report, as on Ctrl+C; a command is ended whole
    if (stopping.now) return
    stopping.now = true
    for (const p of live) try { process.kill(p.group ? -p.pid : p.pid, p.group ? 'SIGKILL' : 'SIGTERM') } catch {}
    setTimeout(() => process.exit(4), 12_000).unref()
  })
  do { end = await execute(dir, conf, fs.readFileSync(path.join(dir, 'script.js'), 'utf8'), answer, last); answer = undefined }
  while (end.status === 'done' && (end.again || inbox(dir).length))            // feedback that came while the script ran, or a change it did not put in
  fs.rmSync(asked, { force: true })
  if (end.status === 'needs_human') fs.writeFileSync(asked, end.reason)
  if (end.status === 'done') { fs.writeFileSync(mark, settle(conf.tree, conf.link)); fs.rmSync(path.join(dir, 'followed.json'), { force: true }) }
  for (const p of live) if (p.group) try { process.kill(-p.pid, 'SIGKILL') } catch {}        // a command of another branch: nobody is left to read its answer
  // A pipe takes 64 KB at a time: the run ends once its reader has all of it, or has gone. Agents of other branches go on; a resume takes what they did
  await new Promise(done => { process.stdout.on('error', done); process.stdout.write(JSON.stringify(end) + '\n', done) })
  process.exit(end.code)
}

const [verb, target, ...rest] = process.argv.slice(2)
if (verb === 'run' && target) {
  const o = options(rest, ['dir', 'args', 'model', 'provider', 'link', 'leads-back', 'max-agents', 'minutes', 'concurrency']); let args
  const limits = { minutes: limit(o, 'minutes', 120), maxAgents: limit(o, 'max-agents', 20, true), concurrency: limit(o, 'concurrency', 4, true) }
  try { args = o.args && JSON.parse(o.args) } catch (e) { quit(`--args: ${e.message}`) }
  const { repo, start } = origin(o.dir ?? '.')
  const folders = list => (list ?? '').split(',').filter(Boolean).map(f => f.replace(/\/+$/, '')), link = folders(o.link)
  const back = leadsBack(repo, link.filter(l => !git(repo, 'ls-tree', start, '--', l)), folders(o['leads-back'])); if (back) quit(back)      // what git has is in the worktree, not linked
  const flow = find(target, repo), name = path.basename(flow.folder && target.endsWith('.js') ? flow.folder : target, '.js'), stamp = new Date().toISOString().replace(/[-:]/g, '').replace('T', '-').slice(0, 13)
  const dir = path.join(HOME, 'runs', `f-${stamp}-${randomBytes(2).toString('hex')}`), tree = path.join(dir, 'wt')
  fs.mkdirSync(dir, { recursive: true }); take(flow, dir)
  const dirty = git(repo, 'status', '--porcelain', '--', '.', ':(exclude).flows').split('\n').filter(Boolean).length
  if (dirty) console.error(`[flow] ${dirty} uncommitted changes in ${repo} are not part of this run: it starts from the last commit`)
  addTree(repo, tree, start, link)
  const conf = { repo, tree, start, link, books: path.join(HOME, 'books', name, `${path.basename(repo)}-${sha(repo).slice(0, 6)}`), args, defaults: { model: o.model, provider: o.provider }, ...limits }
  fs.writeFileSync(path.join(dir, 'conf.json'), JSON.stringify(conf, null, 1))
  fs.writeFileSync(path.join(dir, 'book'), `#!/bin/sh\n# what an agent runs to write in a logbook\nverb="$1"; name="$2"; shift 2\nexec '${process.execPath}' '${SELF}' "book-$verb" '${conf.books}'/"$name.sqlite" "$@"\n`, { mode: 0o755 })
  await go(dir)
} else if (verb === 'resume' && target) {
  const dir = idle(runDir(target)), o = options(rest, ['answer', 'script'])
  if (o.script) take(find(o.script, JSON.parse(fs.readFileSync(path.join(dir, 'conf.json'), 'utf8')).repo), dir)
  await go(dir, o.answer)
} else if (verb === 'feedback' && rest.length >= 2) {
  const dir = runDir(target), [asked, words, ...flags] = rest, names = [...finished(dir).keys()]
  const hits = names.includes(asked) ? [asked] : names.filter(n => n.endsWith(` ${asked}`))        // `fix a.py` is also just a.py
  if (hits.length !== 1) quit(`${hits.length ? 'more than one' : 'no'} finished item ${asked}. Finished: ${names.join(' | ') || 'none'}`)
  if (!words.trim()) quit('the feedback is empty')
  fs.mkdirSync(path.join(dir, 'inbox'), { recursive: true })
  fs.writeFileSync(path.join(dir, 'inbox', `${Date.now()}.json`), JSON.stringify({ item: hits[0], argv: ['--feedback', words, ...flags] }))
  if (running(dir)) console.log(`${hits[0]}: waits in line, ${target} is still running and takes it up when its script ends`)
  else await go(dir)
} else if (verb === 'items' && target) {
  for (const [item, l] of finished(runDir(target))) console.log(`${item}\t${l.value?.reason ?? 'done'}${l.value?.tested ? `, feedback tested: ${l.value.tested}` : ''}\t${l.tokens ?? 0} tokens`)
} else if (verb === 'list') {
  const at = process.argv.indexOf('--dir')
  for (const d of places(at > 0 ? process.argv[at + 1] : '.')) if (fs.existsSync(d)) for (const f of fs.readdirSync(d).sort()) {
    const p = [path.join(d, f, 'flow.js'), path.join(d, f)].find(x => x.endsWith('.js') && fs.existsSync(x))
    if (p) console.log(`${f.replace(/\.js$/, '')}\t${fs.readFileSync(p, 'utf8').match(/description:\s*(['"`])(.*?)\1/)?.[2] ?? ''}\t${p}`)
  }
} else if (verb === 'parse' && target) {
  const bad = [target, ...rest].filter(f => { try { compile(fs.readFileSync(f, 'utf8')); return false } catch (e) { console.log(`${f}: ${e.message}`); return true } })
  console.log(`${rest.length + 1 - bad.length} of ${rest.length + 1} scripts compile`); process.exitCode = bad.length ? 1 : 0
} else if (verb === 'clean' && target) {        // its worktrees and records; the logbooks and the repository stay
  const dir = idle(runDir(target)), { repo } = JSON.parse(fs.readFileSync(path.join(dir, 'conf.json'), 'utf8')), ended = await endAll(dir)
  if (ended) console.log(`stopped ${ended} agent${ended > 1 ? 's' : ''} still at work`)
  for (const l of git(repo, 'worktree', 'list', '--porcelain').split('\n')) if (l.startsWith(`worktree ${fs.realpathSync(dir)}/`)) git(repo, 'worktree', 'remove', '--force', l.slice(9))
  fs.rmSync(dir, { recursive: true }); console.log(`removed ${dir}`)
} else if (verb === 'book-note' || verb === 'book-add') {
  try { console.log(await record(target, verb.slice(5), rest)) } catch (e) { quit(e.message) }
} else quit(USAGE)
