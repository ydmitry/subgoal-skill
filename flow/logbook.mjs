// A logbook: one SQLite table that agents write to and the script checks. Its design is NAME.logbook.md in the flow's folder, with
// the table as one ```sql block. For each stage of the work the table has four columns:
//   <stage>_status    what an agent SAID: NULL pending, 'done', 'skip'      <stage>_note      its evidence or reason
//   <stage>_attempts  counted when a row is handed out                      <stage>_verified  what the COMMAND said: 'pass', 'fail'
// Only the command decides, and it runs again each time: a stored 'pass' was true of the files of another run.
import fs from 'node:fs'
import path from 'node:path'
import { Stop } from './journal.mjs'

async function open(file) {
  const warn = process.emitWarning; process.emitWarning = () => {}      // node:sqlite announces itself as experimental
  const { DatabaseSync } = await import('node:sqlite'); process.emitWarning = warn
  const db = new DatabaseSync(file); db.exec('PRAGMA busy_timeout=10000')
  return db
}
const column = name => { if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) throw new Error(`not a column name: ${name}`); return name }
const tableOf = db => db.prepare("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY rowid").get()?.name
const insert = (db, row) => {           // a row that is there already stays as it is
  const names = Object.keys(row).map(column)
  return db.prepare(`INSERT OR IGNORE INTO ${tableOf(db)} (${names}) VALUES (${names.map(() => '?')})`).run(...Object.values(row)).changes
}

// The agent's side: `note STAGE ID done|skip TEXT` and `add ID [column=value]...`. It never writes what was verified.
export async function record(file, verb, args) {
  const db = await open(file), table = tableOf(db)
  if (verb === 'add') {
    const own = args.slice(1).map(x => x.split(/=(.*)/s)).filter(([k, v]) => v !== undefined && !/_(status|note|attempts|verified)$/.test(k))
    if (insert(db, { id: args[0], ...Object.fromEntries(own) })) return `added ${args[0]}`
    db.prepare(`UPDATE ${table} SET rowid = (SELECT max(rowid) FROM ${table}) + 1 WHERE id=?`).run(args[0])       // to the end, where the rows of this run are: see `only`
    return `${args[0]} is there already`
  }
  const [stage, id, said, ...text] = args
  if (!['done', 'skip'].includes(said) || !text.join(' ').trim()) throw new Error('usage: note NAME STAGE ID done|skip "the evidence, or the reason"')
  const { changes } = db.prepare(`UPDATE ${table} SET ${column(stage + '_status')}=?, ${column(stage + '_note')}=? WHERE id=?`).run(said, text.join(' '), id)
  if (!changes) throw new Error(`no row ${id}`)
  return `recorded ${id}: ${said}`
}

// The script's side. step: the journal; command: runs one in the run's files; work: subgoal(); tool: what agents call.
// only: the ids this run is about. It then sees those rows and the ones that agents add from now on, and no row of an earlier run.
export async function logbook(name, design, { books, step, command, work, tool, say }, { only } = {}) {
  const sql = design.match(/```sql\s*\n(CREATE TABLE[\s\S]*?)```/)?.[1]
  if (!sql) throw new Error(`${name}.logbook.md has no \`\`\`sql block with its CREATE TABLE`)
  fs.mkdirSync(books, { recursive: true })
  const file = path.join(books, `${name}.sqlite`), db = await open(file)
  if (!tableOf(db)) db.exec(sql)
  const table = tableOf(db), has = new Set(db.prepare(`PRAGMA table_info(${table})`).all().map(c => c.name)), seen = new Set()
  const stage = s => { for (const c of ['status', 'note', 'attempts', 'verified']) if (!has.has(`${column(s)}_${c}`)) throw new Error(`${name}: the table has no ${s}_${c}`); return s }
  const from = only ? await step('book.from', [name, only], async () => db.prepare(`SELECT max(rowid) n FROM ${table}`).get().n ?? 0) : 0
  const rows = () => {
    const all = db.prepare(`SELECT * FROM ${table} WHERE rowid > ? OR id IN (SELECT value FROM json_each(?)) ORDER BY rowid`).all(from, JSON.stringify(only ?? [])).map(r => ({ ...r })), ids = new Set(all.map(r => r.id))
    for (const id of seen) if (!ids.has(id)) throw new Stop('stopped', `row ${id} was deleted from the logbook ${name}`)
    ids.forEach(id => seen.add(id))
    return all
  }
  const put = (id, c, v) => db.prepare(`UPDATE ${table} SET ${column(c)}=? WHERE id=?`).run(v, id)
  const on = (op, input, fn, more) => step(`book.${op}`, [name, ...input], async () => fn(), more)
  const tally = s => {
    const all = rows(), ids = f => all.filter(f).map(r => r.id), skip = r => r[`${s}_status`] === 'skip', pass = r => r[`${s}_verified`] === 'pass'
    return { passed: ids(r => pass(r) && !skip(r)), failing: ids(r => !pass(r) && !skip(r)), skipped: ids(skip) }
  }
  return {
    file,
    add: list => on('add', [list], () => list.reduce((n, r) => n + insert(db, r), 0)),
    rows: () => on('rows', [], rows),
    open: (s, max = 3) => on('open', [stage(s), max], () =>
      rows().filter(r => r[`${s}_verified`] !== 'pass' && r[`${s}_status`] !== 'skip' && r[`${s}_attempts`] < max)),
    // The command, once for every row that is not skipped. A `done` that fails goes back to pending, with what the command printed.
    verify: (s, cmd, args = r => [r.id]) => on('verify', [stage(s), cmd, String(args)], async () => {
      const refused = []
      for (const r of rows().filter(r => r[`${s}_status`] !== 'skip')) {
        const c = await command(cmd, args(r).map(String))
        put(r.id, `${s}_verified`, c.ok ? 'pass' : 'fail')
        if (!c.ok && r[`${s}_verified`] === 'pass') put(r.id, `${s}_attempts`, 0)       // it broke since: new work, new attempts
        if (!c.ok && r[`${s}_status`] === 'done') {
          refused.push(r.id); put(r.id, `${s}_status`, null)
          put(r.id, `${s}_note`, `Recorded done, but the command fails (exit ${c.code}):\n${c.tail.slice(-1500)}`)
        }
      }
      if (refused.length) say(`${name}: recorded done, the command says no: ${refused.join(', ')}`)
      return { refused, ...tally(s) }
    }, { same: (a, b) => ['passed', 'failing', 'skipped'].every(k => String(a[k]) === String(b[k])) }),
    work: async (s, row, prompt, { add = true, ...o } = {}) => {        // add: may the agent put in rows it finds?
      await on('take', [stage(s), row.id], () => { put(row.id, `${s}_attempts`, db.prepare(`SELECT ${s}_attempts n FROM ${table} WHERE id=?`).get(row.id).n + 1) })
      const id = `'${String(row.id).replaceAll("'", `'\\''`)}'`
      return work(`${prompt}\n\nTHE LOGBOOK\nWhen you are finished, record it with one command, and give your evidence:\n` +
        `  ${tool} note ${name} ${s} ${id} done "<what you ran and what it printed>"\n` +
        'If this item needs no work or cannot be done, write skip in place of done, and the reason.' +
        (add ? ` If you find another item of the same kind, add it and leave it alone:\n  ${tool} add ${name} "<id>"` : ' Add no other items.') + '\nA command checks each item afterwards; what you record does not count without it.',
        { label: `${s} ${row.id}`, ...o, allow: [...(o.allow ?? []), `Bash(${tool}:*)`] })
    },
  }
}
