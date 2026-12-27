// more.mjs FOUND N: are there more than N findings?
import fs from 'node:fs'
let n = 0; try { n = JSON.parse(fs.readFileSync(process.argv[2], 'utf8')).length } catch (e) { console.log(e.message) }
if (n <= +process.argv[3]) { console.log(`${n} findings, as before`); process.exit(1) }
