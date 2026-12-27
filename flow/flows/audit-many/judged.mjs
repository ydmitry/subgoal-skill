// judged.mjs FOUND: has every finding a verdict and a reason? With `drop`: takes out those the skeptic refused, and prints how many
import fs from 'node:fs'
const [file, drop] = process.argv.slice(2), list = JSON.parse(fs.readFileSync(file, 'utf8'))
if (drop) { const keep = list.filter(f => f.real !== false); fs.writeFileSync(file, JSON.stringify(keep, null, 1) + '\n'); console.log(list.length - keep.length); process.exit(0) }
const open = list.filter(f => typeof f.real !== 'boolean' || !f.because)
if (open.length) { console.log(`${open.length} of ${list.length} findings have no "real" (true or false) and "because" yet`); process.exit(1) }
