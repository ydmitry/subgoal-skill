export const meta = { name: 'fix-files', description: 'One worker per open row of a logbook, until a command passes on every row' }
// args: test (a command with the file as $1), files (a list; without it, every file in the logbook)
if (!args?.test) throw new Error('--args needs test (a command with the file as $1)')
const files = await logbook('files', { only: args.files })
await files.add((args.files ?? []).map(id => ({ id })))

let now = await files.verify('fix', args.test)
const not_applied = []
for (let pass = 1; pass <= 3; pass++) {
  const open = await files.open('fix')
  if (!open.length) break
  phase(`Pass ${pass}: ${open.length} open`)
  const done = await parallel(open.map(row => () =>
    files.work('fix', row, md('fix.md', { ...row, test: args.test }), { isolation: 'worktree' })))
  for (const [i, r] of done.entries()) if (r && !(await apply(r.patch)).ok) not_applied.push(open[i].id)
  now = await files.verify('fix', args.test)
}
const mine = [...now.passed, ...now.failing, ...now.skipped], open = await (await logbook('files')).open('fix')
return { ...now, not_applied, not_asked: open.map(r => r.id).filter(id => !mine.includes(id)) }       // not_asked: left open by an earlier run, and not on the list of this one
