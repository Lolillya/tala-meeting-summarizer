// Fails if a normal build carries the placeholder fakes or `?scenario=` (they belong only to the VITE_TALA_SCENARIOS=1 e2e build).
// Run after `npm run build`: it reads every file under out/.
import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

const OUT = join(process.cwd(), 'out')
const FORBIDDEN = ['scenario', 'first-run-welcome', 'Weekly product sync', 'createFake']

function* files(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name)
    if (entry.isDirectory()) yield* files(path)
    else if (/\.(js|mjs|cjs|html|css)$/.test(entry.name)) yield path
  }
}

// The build keeps comments, and they may name a scenario. Only code counts, so whole-line comments are dropped first.
const stripComments = (text) => text.replace(/^[ \t]*\/\*[\s\S]*?\*\//gm, '').replace(/^[ \t]*\/\/.*$/gm, '')

const hits = []
try {
  for (const file of files(OUT)) {
    const text = stripComments(readFileSync(file, 'utf8'))
    for (const word of FORBIDDEN) if (text.toLowerCase().includes(word.toLowerCase())) hits.push(`${file}: "${word}"`)
  }
} catch (error) {
  console.error(`build:check could not read out/. Run "npm run build" first. (${error.message})`)
  process.exit(2)
}

// A string-free check: the scenario code is a dynamic import, so a build that has it ships a second .js chunk.
try {
  const chunks = readdirSync(join(OUT, 'renderer', 'assets')).filter((name) => name.endsWith('.js'))
  if (chunks.length > 1) hits.push(`out/renderer/assets has ${chunks.length} .js files (${chunks.join(', ')}); a normal build has one`)
} catch (error) {
  console.error(`build:check could not read out/renderer/assets. Run "npm run build" first. (${error.message})`)
  process.exit(2)
}

if (hits.length > 0) {
  console.error('build:check failed: this build contains scenario or fake-only code:')
  for (const hit of hits) console.error(`  ${hit}`)
  process.exit(1)
}
console.log('build:check passed: no scenario or fake-only strings in out/.')
