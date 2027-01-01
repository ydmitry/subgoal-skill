// Runs a script: gives it its functions, and writes down how it ended. The script is in the format of Claude Code's workflow
// scripts; every agent in it is a subgoal run.
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'
import { Call, addTree, applyOnce, diff, isIn, processes, settle, unlock, usual } from './calls.mjs'
import { Stop, append, journal, parallel, pipeline, read, root } from './journal.mjs'
import { logbook } from './logbook.mjs'

const NAMES = ['subgoal', 'agent', 'check', 'apply', 'parallel', 'pipeline', 'phase', 'log', 'ask', 'md', 'logbook', 'args', 'budget', 'Date', 'Math']
const AsyncFunction = (async () => {}).constructor
export const compile = src =>           // `export const meta` first, then a body with await and return; the block lets it reuse our names
  new AsyncFunction(...NAMES, `{${src.replace(/^\s*export\s+const\s+meta\s*=/m, 'const meta =')}\n}`)
// The options of subgoal() and agent(), and the flags of `python3 -m subgoal` they are
const FLAGS = { check: '--check', steps: '--max-iterations', minutes: '--max-minutes', tokens: '--max-tokens', model: '--model', provider: '--provider',
  judgeModel: '--judge-model', judgeProvider: '--judge-provider', judge: '--judge', plan: '--plan', protect: '--protect', allow: '--allow', onlyAllow: '--only-allow' }
// The workflow's own. `phase` is one of Claude Code's that only names a group; those that would change the work, such as `effort`, are refused
const OPTIONS = [...Object.keys(FLAGS), 'label', 'isolation', 'schema', 'phase']

function fits(schema, v, at = 'reply') {        // the part of JSON Schema that scripts use; returns the first problem
  const type = Array.isArray(v) ? 'array' : v === null ? 'null' : typeof v
  if (schema.enum && !schema.enum.includes(v)) return `${at} must be one of ${schema.enum.join(', ')}`
  if (schema.type && schema.type !== type && !(schema.type === 'integer' && Number.isInteger(v))) return `${at} must be ${schema.type}, got ${type}`
  if (type === 'object') for (const k of schema.required ?? []) if (!(k in v)) return `${at}.${k} is missing`
  if (type === 'object') for (const [k, s] of Object.entries(schema.properties ?? {})) { const bad = k in v && fits(s, v[k], `${at}.${k}`); if (bad) return bad }
  if (type === 'array' && schema.items) for (const [i, x] of v.entries()) { const bad = fits(schema.items, x, `${at}[${i}]`); if (bad) return bad }
}
const AGAIN = 'Your last reply was refused: '    // a follow-up that asks for the reply once more, and for no work
const work = call => call.records().filter(r => !r.goal.split('FEEDBACK FROM THE USER').at(-1).includes(AGAIN)).at(-1)       // the run that did the work
const lastJson = text => { const m = [...text.matchAll(/```json\s*\n([\s\S]*?)```/g)].at(-1); return JSON.parse(m ? m[1] : text.slice(text.indexOf('{'), text.lastIndexOf('}') + 1)) }
const pool = free => { const wait = []; return async fn => { free > 0 ? free-- : await new Promise(r => wait.push(r)); try { return await fn() } finally { wait.length ? wait.shift()() : free++ } } }

export const live = new Set()                   // the subgoals and commands at work now
export const stopping = { now: false }          // Ctrl+C or SIGTERM came: start nothing more
const interrupted = () => { if (stopping.now) throw new Stop('stopped', 'interrupted') }
export const inbox = dir => { const d = path.join(dir, 'inbox'); return fs.existsSync(d) ? fs.readdirSync(d).filter(f => f.endsWith('.json')).sort().map(f => path.join(d, f)) : [] }
export const finished = dir => {                // the agent calls that are done, by item: the newest line of each place
  const at = new Map(read(path.join(dir, 'journal.jsonl')).filter(l => l.call).map(l => [l.at, l]))
  return new Map([...at.values()].map(l => [l.label, l]))
}

// last: the commit of the last end that was `done`. answer: { text, to: the question it was given for }
export async function execute(dir, conf, src, answer, last) {
  const rid = path.basename(dir), file = path.join(dir, 'journal.jsonl'), calls = path.join(dir, 'calls'), t0 = Date.now()
  const say = m => console.error(`[flow ${rid}] ${m}`), spent = { tokens: 0 }, unseen = new Map(), slot = pool(conf.concurrency)
  const tool = path.join(dir, 'book'), books = conf.books, env = { FLOW_DIR: path.join(dir, 'flow'), FLOW_BOOKS: books }     // a sandbox must let agents write there
  const places = path.join(dir, 'reached.json'), reached = new Set(fs.existsSync(places) ? JSON.parse(fs.readFileSync(places, 'utf8')) : [])
  // The items that got feedback since the run was last `done`: what came of it, and the patch to look for in the run
  const told = path.join(dir, 'followed.json'), followed = new Map(fs.existsSync(told) ? JSON.parse(fs.readFileSync(told, 'utf8')) : [])
  const named = new Map()                       // the calls of this start, and the names of their items
  let started = 0
  const charge = () => {
    interrupted()
    if (++started > conf.maxAgents) throw new Stop('stopped', `max-agents (${conf.maxAgents}): resume to go on with as many again`)
    if ((Date.now() - t0) / 60_000 > conf.minutes) throw new Stop('stopped', `minutes (${conf.minutes}): resume to go on for as long again`)
  }
  const hooks = { say, live, charge, env }

  // What a dead runtime left in the run's own worktree: agents without their subgoal, commands, and the lock of a killed git
  async function tidy() {
    const shared = (fs.existsSync(calls) ? fs.readdirSync(calls) : []).filter(d => !fs.existsSync(path.join(calls, d, 'wt'))).map(d => new Call(path.join(calls, d), conf.tree))
    const all = processes(); for (const call of shared) if (!call.working(all)) call.reap(all)
    await unlock(conf.tree, shared, fs.readdirSync(dir).filter(f => f.startsWith('command-')).map(f => +f.slice(8)), say)
  }

  // ---- an agent call: a new folder, or the one that a dead runtime left without writing the result down (no `used` in it)
  function place(id, isolated) {
    const mine = (fs.existsSync(calls) ? fs.readdirSync(calls) : []).filter(d => d.startsWith(`${id}-`)).length
    const dir = path.join(calls, `${id}-${mine - 1}`)
    if (mine && !fs.existsSync(path.join(dir, 'used'))) return new Call(dir, isolated ? path.join(dir, 'wt') : conf.tree)
    const call = new Call(path.join(calls, `${id}-${mine}`), isolated ? path.join(calls, `${id}-${mine}`, 'wt') : conf.tree)
    fs.mkdirSync(call.dir, { recursive: true })
    return call
  }
  const outcome = (call, o, fed, r = work(call)) => ({ met: r.stop_reason === 'goal_met' || (r.stop_reason === 'unchecked' && r.check !== null), reason: r.stop_reason,
    error: r.error ?? undefined, text: (r.last_words ?? '').trim(), steps: r.steps, tested: fed ? r.feedback_tested : undefined, patch: o.isolation === 'worktree' ? call.patch(r, conf.link) : '' })
  async function shape(kind, call, record, o, fed) {                // what the script gets
    // agent() has no `met` to look at, so a run that ended badly, as with a changed protected file, is an error, whatever it replied
    const sound = r => { if (kind === 'agent' && !['unchecked', 'goal_met'].includes(r.stop_reason)) throw new Error(r.error ?? r.stop_reason); return r }
    sound(record)
    for (let tries = 0; o.schema; tries++) {
      let bad, value; try { value = lastJson(record.last_words ?? ''); bad = fits(o.schema, value) } catch (e) { bad = e.message }
      if (!bad) return kind === 'agent' ? value : { ...outcome(call, o, fed), value }
      if (tries === 2) throw new Error(`no reply fitted the schema: ${bad}`)
      const again = `${AGAIN}${bad}. Change no file. Reply again, ending with one \`\`\`json block that fits the schema.`
      record = sound(await call.drive(['--feedback', again], call.records().length, hooks))
    }
    const r = outcome(call, o, fed)
    if (kind === 'subgoal') return r
    return o.isolation === 'worktree' ? { text: r.text, patch: r.patch } : r.text
  }
  const start = kind => (goal, o = {}) => step(kind, [goal, o], slip => slot(async () => {
    const odd = Object.keys(o).filter(k => !OPTIONS.includes(k))          // a misspelled `check` would start an agent that nothing checks. A Stop: parallel() makes a null of an error
    if (odd.length) throw new Stop('stopped', `${label(goal, o)}: no such option: ${odd.join(', ')}. There are ${OPTIONS.join(', ')}. Mend the script, then resume with --script`)
    const isolated = o.isolation === 'worktree', call = place(slip.id, isolated)
    if (isolated && !fs.existsSync(call.file('base'))) {
      const base = settle(conf.tree, conf.link); addTree(conf.repo, call.tree, base, conf.link); fs.writeFileSync(call.file('base'), base)
    }
    const ask = goal + (o.schema ? `\n\nEnd your reply with one \`\`\`json block that fits this JSON Schema:\n${JSON.stringify(o.schema)}` : '')
    fs.writeFileSync(call.file('goal.md'), ask); named.set(call, label(goal, o))
    const all = { ...conf.defaults, ...o }, argv = ['--goal-file', call.file('goal.md')]
    const tool = all.allow || all.onlyAllow ? all.provider ?? usual() : 'claude-code'
    if (tool !== 'claude-code') {                       // the other tools may run any command already
      if (![all.allow].flat().includes('Bash')) say(`${label(goal, o)}: ${tool} takes no Claude Code rules, so \`allow\` limits nothing there`)
      delete all.allow; delete all.onlyAllow
    }
    for (const [k, flag] of Object.entries(FLAGS)) for (const v of [all[k]].flat()) if (v !== undefined && v !== null && v !== false)
      argv.push(v === true ? flag : `${flag}=${k === 'check' ? here(v) : v}`)
    say(`${label(goal, o)}: started`)
    const kept = () => fs.writeFileSync(call.file('used'), ''), inside = isolated ? hooks : { ...hooks, charge() { charge(); begun(kind, label(goal, o)) } }
    try {
      const value = await shape(kind, call, await call.drive(argv, 0, inside), o)
      say(`${label(goal, o)}: ${value?.reason ?? 'done'}`)
      Object.assign(slip, { tokens: call.tokens(), name: path.basename(call.dir), opts: o, kept })
      return value
    } catch (e) { if (!(e instanceof Stop)) kept(); throw e }                   // it failed for a reason of its own: a resume starts it afresh
  }), { label: label(goal, o) })
  const label = (goal, o) => o.label ?? goal.trim().split('\n')[0].slice(0, 60)
  const begun = (kind, what) => append(file, { kind, begun: what })             // it goes to work in the run's own files now: journal.mjs says why that is a line

  // ---- feedback on a finished item: its own subgoal is followed up, and the new result is a newer line for the same step
  async function takeFeedback() {
    for (const note of inbox(dir)) {
      const { item, argv, seen } = JSON.parse(fs.readFileSync(note, 'utf8')), line = finished(dir).get(item), o = line.opts
      const at = path.join(calls, line.call), call = new Call(at, o.isolation === 'worktree' ? path.join(at, 'wt') : conf.tree)
      const before = seen ?? call.records().length
      if (seen === undefined) fs.writeFileSync(note, JSON.stringify({ item, argv, seen: before }))
      say(`${item}: following up`); let value
      try { value = await shape(line.kind, call, await call.drive(argv, before, hooks), o, true) } catch (e) {
        if (e instanceof Stop) throw e                                          // it stays in line for the resume
        fs.unlinkSync(note); throw new Error(`the feedback on ${item} failed: ${e.message}`)
      }
      const r = outcome(call, o, true); followed.set(item, { item, reason: r.reason, tested: r.tested, patch: r.patch || undefined, at: line.at })
      fs.writeFileSync(told, JSON.stringify([...followed]))
      append(file, { ...line, value, tokens: call.tokens(), fed: true }); fs.unlinkSync(note)
      say(`${item}: ${r.reason}`)
    }
  }
  // An item of a pass that the script no longer comes to: nobody else puts its change in. -> the script has to run once more
  const putRest = () => [...followed.values()].filter(f => f.patch && !isIn(f.patch) && !reached.has(f.at) && ['goal_met', 'unchecked'].includes(f.reason) && applyOnce(conf.tree, f.patch).ok).length > 0
  const report = () => [...followed.values()].map(({ item, reason, tested, patch }) => {
    const applied = patch ? isIn(patch) : undefined
    if (applied === false) say(`${item}: the change of its feedback is NOT in the run: ${patch}`)
    return { item, reason, tested, applied, patch: applied === false ? patch : undefined }
  })

  // ---- commands, patches, texts, questions
  const here = cmd => cmd.replaceAll('$FLOW_DIR', path.join(dir, 'flow'))       // the run's copy of the flow, outside the worktree agents edit
  const command = async (cmd, argv, minutes) => { interrupted(); const r = await shell(cmd, argv, minutes); interrupted(); return r }
  const shell = (cmd, argv = [], minutes = 10) => new Promise(done => {         // argv arrives as "$1", "$2": a value an agent wrote is never shell text
    const child = spawn('bash', ['-c', here(cmd), 'check', ...argv], { cwd: conf.tree, detached: true, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env, ...env } })
    child.group = true; live.add(child)
    const mark = path.join(dir, `command-${child.pid}`); fs.writeFileSync(mark, '')         // it outlives a runtime that dies: tidy() looks for it
    let out = '', late = false; for (const s of [child.stdout, child.stderr]) s.on('data', d => { out = (out + d).slice(-4000) })
    const timer = setTimeout(() => { late = true; try { process.kill(-child.pid, 'SIGKILL') } catch {} }, minutes * 60_000)
    const whole = new Promise(r => child.on('close', r))                        // its output is, once every process it started has ended too
    child.on('exit', async code => { clearTimeout(timer); live.delete(child); fs.rmSync(mark, { force: true }); code = late ? 124 : code ?? 127
      await Promise.race([whole, new Promise(r => setTimeout(r, 1000))])        // a second does for a `> >(tee log)`; a server it leaves holds nobody up
      say(`exit ${code}: ${cmd.trim().split('\n')[0]} ${argv.join(' ')}`.trim()); done({ ok: code === 0, code, tail: out }) })
  })
  const check = (cmd, { argv = [], minutes } = {}) => step('check', [cmd, argv], () => command(cmd, argv.map(String), minutes), { same: (a, b) => a.code === b.code })
  const apply = patch => step('apply', [patch ? path.relative(calls, patch) : ''], async () => { if (patch) begun('apply', patch); return patch ? applyOnce(conf.tree, patch) : { ok: true, tail: '' } })
  const beside = name => {
    const home = path.join(dir, 'flow'), p = path.resolve(home, name)
    if (!p.startsWith(home + path.sep) || !fs.existsSync(p)) throw new Stop('stopped', `${name} is not in the flow's folder`)
    return fs.readFileSync(p, 'utf8')
  }
  const md = (name, values = {}) => beside(name).replace(/\{\{\s*([\w.]+)\s*\}\}/g, (_, key) => {
    const v = key.split('.').reduce((x, k) => x?.[k], values)
    if (v === undefined) throw new Stop('stopped', `${name} needs {{${key}}}`)
    return v === null ? '' : String(v)
  })
  const ask = question => step('ask', [question], async () => {
    if (answer?.to !== question) throw new Stop('needs_human', question, 3)
    const { text } = answer; answer = undefined; return text
  })
  const no = name => () => { throw new Error(`${name} is not available in a flow (a resume must repeat the same calls): pass the value in args`) }
  const FlowDate = class extends Date { constructor(...a) { if (!a.length) no('new Date()')(); super(...a) } static now() { no('Date.now()')() } }
  const FlowMath = Object.create(Math, { random: { value: no('Math.random()') } })

  let end, step
  try {
    await tidy()
    await takeFeedback()
    step = journal(file, spent, unseen, reached)
    const book = (name, o) => logbook(name, beside(`${name}.logbook.md`), { books, step, command, work: start('subgoal'), tool, say }, o)
    const value = await root(() => compile(src)(start('subgoal'), start('agent'), check, apply, parallel(say), pipeline(say), t => say(`== ${t}`), say, ask, md, book,
      conf.args, { total: null, spent: () => spent.tokens, remaining: () => Infinity }, FlowDate, FlowMath))
    for (const { at, input: [name], value: was, run } of unseen.values()) if (was.passed) {     // paid work came after this look: is it still true?
      const now = await run(), lost = was.passed.filter(id => !now.passed.includes(id))
      if (lost.length) { append(file, { at, kind: 'outdated' }); throw new Stop('stopped', `${name}: no longer passes: ${lost.join(', ')}`) }      // the resume verifies again there, and hands the rows out
    }
    end = { status: 'done', value, code: 0, again: putRest() || undefined }
  } catch (e) { end = e instanceof Stop ? { status: e.status, reason: e.message, code: e.code } : { status: 'error', reason: e.message, code: 1 } }
  if (step) fs.writeFileSync(places, JSON.stringify([...reached]))
  if (answer) say(`the answer was not used: it was for "${answer.to}", and the run stopped before that`)
  const patch = path.join(dir, 'changes.patch')
  diff(conf.tree, conf.start, conf.link, patch)
  if (last) diff(conf.tree, last, conf.link, path.join(dir, 'new.patch'))     // for someone who took the patch then
  // The bill of every start of this run. uncounted: agents that were cut or gave no number; they cost tokens too
  const all = (fs.existsSync(calls) ? fs.readdirSync(calls) : []).flatMap(c => new Call(path.join(calls, c)).records()).filter(r => r.steps), sum = k => all.reduce((n, r) => n + (r[k] ?? 0), 0)
  const now = processes(), busy = stopping.now ? [] : [...named].filter(([call]) => call.working(now)).map(([, name]) => name)      // of other branches: they go on
  end = { run: rid, ...end, agents: all.length, tokens: sum('tokens'), cost_usd: Math.round(sum('cost_usd') * 1e4) / 1e4, uncounted: all.filter(r => r.tokens === null).length,
    seconds: Math.round((Date.now() - t0) / 1000), patch, new_patch: last ? path.join(dir, 'new.patch') : undefined,
    followed: followed.size ? report() : undefined, waiting: inbox(dir).length || undefined, at_work: busy.length ? busy : undefined }
  fs.writeFileSync(path.join(dir, 'result.json'), JSON.stringify(end, null, 1))
  return end
}
export const running = dir => { const f = path.join(dir, 'pid'), pid = fs.existsSync(f) && +fs.readFileSync(f, 'utf8'); return !!pid && pid !== process.pid && processes().some(p => p.pid === pid && p.command.includes('flow.mjs')) }
