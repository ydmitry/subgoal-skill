export const meta = { name: 'migrate-part', description: 'Rebuild one part in another language or stack. What the old code answers, recorded by a script, is the finish line' }
// args: part (in words), old (its files, a list), ask_old and ask_new (commands: a case's input comes on stdin, the answer goes to stdout), into (the folder of the new code), stack (in words);
// optional: build (a command to run before ask_new), least (cases to write, 40), cases (their file, default <into>/cases.json), protect (such as the scripts behind ask_old and ask_new), allow
for (const k of ['part', 'old', 'ask_old', 'ask_new', 'into', 'stack']) if (!args?.[k]?.length) throw new Error(`--args needs ${k}`)
const { part, old, ask_old, ask_new, into, stack, build = 'true', least = 40, cases = `${into}/cases.json`, protect = [], allow = ['Bash', 'Read'] } = args
if (!Array.isArray(old)) throw new Error('old is a list of paths')
const out = old.find(f => /^(\/|\.\.(\/|$))/.test(f))                       // it could not be taken away at the end
if (out) throw new Error(`old: ${out} is not a path inside the repository`)
const word = s => /^[\w./-]+$/.test(s) ? s : `'${String(s).replaceAll("'", `'\\''`)}'`      // one word of a shell command
const same = (...argv) => `node "$FLOW_DIR/same.mjs" ${argv.map(word).join(' ')}`
const files = old.map(f => `- \`${f}\``).join('\n')

phase('What the old code does')
const c = await subgoal(md('cases.md', { part, files, cases, least, ask_old }), { label: 'cases', check: same('try', cases, String(least), ask_old), protect: [...old, ...protect], allow, minutes: 40 })
if (!c.met) return { ok: false, stage: 'cases', reason: c.reason, said: c.text }
const recorded = await check(same('record', cases, ask_old))
if (!recorded.ok) throw new Error(recorded.tail)
const said = await ask(`${recorded.tail.trim()}\n\nIs this what the new code has to do too? Answer yes, or send feedback on the item "cases" with what to add, change or leave out.`)
// A yes with more words after it asks for something: it is no yes
if (!/^\s*(y|yes|ok|okay)[\s,.!]*(please|thanks|thank you|go ahead)?[\s.!]*$/i.test(said))
  return { ok: false, stage: 'approval', said, reason: 'only a plain yes goes on; to have something changed first, send it as feedback on the item "cases", which asks again' }
const split = await check(same('hold', cases))
if (!split.ok) throw new Error(split.tail)
log(split.tail.trim())

phase('Rebuild it')
const b = await subgoal(md('build.md', { part, files, cases, into, stack, ask_old, ask_new }), { label: 'rebuild', check: same('compare', cases, build, ask_new), protect: [...old, cases, ...protect], allow, minutes: 90 })
if (!b.met) return { ok: false, stage: 'rebuild', reason: b.reason, said: b.text }

phase('Without the old code, and with the cases that were held back')
const last = await check(same('alone', cases, build, ask_new, ...old))
if (last.code > 1) throw new Error(last.tail)
if (last.ok) await check(same('keep', cases))
return { ok: last.ok, stage: 'done', cases, result: last.tail.trim(), said: b.text }
