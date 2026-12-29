// A linked folder is the checkout's own, and something in it may lead on into the checkout: an editable install in a .venv, a workspace
// in node_modules. The commands in a worktree then load the user's files, and pass or fail whatever the agent wrote.
import fs from 'node:fs'
import path from 'node:path'

const DEEP = 4                  // as deep as a package in site-packages, or a workspace in pnpm's store; all of a big node_modules takes seconds
const or = (other, fn) => { try { return fn() } catch { return other } }
const real = p => or('', () => fs.realpathSync(p)), read = f => or('', () => fs.readFileSync(f, 'utf8'))          // '': nothing is there
const inside = (p, folder) => `${p}/`.startsWith(`${folder}/`)

// Python reads the .pth files of site-packages at every start: a line is a folder to look in, or an import that runs. The module it
// imports, written by setuptools or hatchling, holds its folders as quoted paths.
function named(pth) {
  const dir = path.dirname(pth), lines = read(pth).split(/\r?\n/).filter(l => l.trim()), runs = lines.filter(l => /^import\s/.test(l))
  const code = runs.flatMap(l => [l, ...[...l.matchAll(/\bimport (\w+)/g)].map(m => read(path.join(dir, `${m[1]}.py`)))]).join('\n')
  return [...lines.filter(l => !runs.includes(l)).map(l => path.resolve(dir, l.trim())), ...[...code.matchAll(/(['"])(\/.+?)\1/g)].map(m => m[2])]
}

// -> what to tell the user, or nothing. known: the folders of the repository that may be led to
export function leadsBack(repo, link, known) {
  const own = link.map(l => [l, real(path.join(repo, l))]).filter(([, top]) => top), fine = [...own.map(([, top]) => top), ...known.map(k => path.join(repo, k))], found = new Set()
  for (const [name, top] of own) {
    const look = (from, to) => { if (inside(to, repo) && !fine.some(f => inside(to, f))) found.add(`${path.join(name, path.relative(top, from))} -> ${path.relative(repo, to) || '.'}`) }
    const walk = (dir, left) => {
      for (const e of or([], () => fs.readdirSync(dir, { withFileTypes: true }))) {
        const p = path.join(dir, e.name)
        if (e.isSymbolicLink()) look(p, real(p))
        else if (e.isDirectory()) { if (left > 1) walk(p, left - 1) }
        else if (e.name.endsWith('.pth') && path.basename(dir) === 'site-packages') named(p).forEach(to => look(p, real(to)))
      }
    }
    walk(top, DEEP)
  }
  const list = [...found].map(f => `  ${f}\n`); if (list.length > 12) list.splice(12, Infinity, `  and ${list.length - 12} more\n`)
  return list.length && `a linked folder leads back into the checkout, so the commands in a worktree would load your files there, not the agents':\n${list.join('')}`
    + 'Nothing was started. For Python, PYTHONPATH=src in front of the command makes it look in the worktree first; node_modules can stay out of --link and be installed in the worktree.\n'
    + 'When the commands do that, or when no agent changes those files, go on with --leads-back and their folders, such as --leads-back src,packages'
}
