// What a run remembers, so that a resume pays for nothing twice. Every call of a script (subgoal, check, apply, ...) is a step
// with a place: which parallel branch or pipeline item it is in, and its number there. A step that ended is one journal line.
import { AsyncLocalStorage } from 'node:async_hooks'
import { createHash } from 'node:crypto'
import fs from 'node:fs'

export const sha = x => createHash('sha256').update(x).digest('hex')
export class Stop extends Error {   // ends the whole run, from inside any branch: status, reason, exit code
  constructor(status, reason, code = 4) { super(reason); Object.assign(this, { status, reason, code }) }
}
const scope = new AsyncLocalStorage()   // { path, n: calls so far, since: the journal line reached }
const nextTo = { path: '', n: 0, since: -1 }

// The one rule. In a branch the lines of a finished run come one after another. So a remembered answer counts only when its line
// is newer than the one before it in the branch: an answer replaced by feedback is a newer line, and what followed the old one
// is then out of date and runs again. A step that runs now puts `since` at Infinity: nothing remembered can follow it.
// A step that failed runs again on every resume, for its reason may be gone. When it fails again, its old line stands, and what
// followed keeps its answers; when it succeeds, that is a newer answer. A Stop is no failure: it ends the run, and leaves no answer.
// reached: the places the script came to, here and in the start before: feedback may be on an item it no longer comes to.
export function journal(file, spent, unseen, reached) {
  const lines = read(file), known = new Map(lines.map((l, i) => [l.at, { ...l, i }])), before = new Set(reached)
  const paid = lines.findLastIndex(l => ['subgoal', 'agent', 'apply'].includes(l.kind) && !(l.fed && !before.has(l.at)))
  reached.clear()
  // `same`: for a command, whose answer may have changed while the run was paused. It runs again, and the old answer stands only
  // if it says the same; but when paid work came after it, the old answer is kept and noted in `unseen`, for a look at the end.
  // Work in the run's own files counts from its beginning, which is a line too, `begun`, with no place and so no answer: when a
  // limit or a kill cuts it, half of it is there, and the command would look at that half, not at what it was asked about.
  return async (kind, input, run, { same, label } = {}) => {
    const s = scope.getStore(), since = s.since, at = `${s.path}#${s.n++}`, key = sha(JSON.stringify([kind, input])), hit = known.get(at)
    reached.add(at)
    await null                          // calls started side by side in one branch do not wait for each other's lines
    let value, ran = false
    const stands = hit?.key === key && hit.i > since, failed = stands && hit.error !== undefined
    if (stands && !failed) {
      if (same && hit.i > paid) { value = await run(); ran = true }
      if (!ran || same(value, hit.value)) {
        if (same) ran ? unseen.delete(key) : unseen.set(key, { at, input, value: hit.value, run })
        spent.tokens += hit.tokens ?? 0; s.since = Math.max(s.since, hit.i)
        return hit.value
      }
    }
    if (!failed) s.since = Infinity
    const call = { id: sha(at + key).slice(0, 12) }
    try { if (!ran) value = await run(call) } catch (e) {
      if (e instanceof Stop) throw e
      if (!failed) { append(file, { at, kind, key, error: e.message, label }); throw e }
      s.since = Math.max(s.since, hit.i)
      throw Object.assign(new Error(hit.error), { now: e })     // the script gets the old reason, so that it goes the same way; `now` is for people
    }
    s.since = Infinity
    unseen.delete(key); spent.tokens += call.tokens ?? 0
    append(file, { at, kind, key, value, label, tokens: call.tokens, call: call.name, opts: call.opts })
    call.kept?.()
    return value
  }
}
export const read = file => fs.existsSync(file) ? fs.readFileSync(file, 'utf8').split('\n').flatMap(l => { try { return [JSON.parse(l)] } catch { return [] } }) : []     // a line cut by a crash is no line
export const append = (file, line) => fs.appendFileSync(file, JSON.stringify(line) + '\n')

export const root = fn => scope.run({ ...nextTo }, fn).catch(e => { throw e.now ?? e })
async function branches(jobs, say) {    // side by side; one that fails is null, a Stop ends the run
  const up = scope.getStore(), at = `${up.path}#${up.n++}`
  const all = await Promise.all(jobs.map((job, i) => {
    const s = { path: `${at}/${i}`, n: 0, since: up.since }
    return scope.run(s, async () => job()).catch(e => { if (e instanceof Stop) throw e; say(`branch ${i}: ${(e.now ?? e).message}`); return null })
      .then(value => ({ value, since: s.since }))
  }))
  up.since = Math.max(up.since, ...all.map(b => b.since))
  return all.map(b => b.value)
}
export const parallel = say => fns => branches(fns, say)
export const pipeline = say => (items, ...stages) =>
  branches(items.map((item, i) => async () => { let v = item; for (const stage of stages) v = await stage(v, item, i); return v }), say)
