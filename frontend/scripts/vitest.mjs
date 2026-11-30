// Runs Vitest from the real path of the current folder.
// A shell that starts in "c:\..." makes Node and Vite see two spellings of every path, so React loads twice
// and every component test fails with "Invalid hook call". The real path has the drive letter in its true case.
import { spawnSync } from 'node:child_process'
import { realpathSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const cwd = realpathSync.native(process.cwd())
process.chdir(cwd)
const entry = join(dirname(createRequire(join(cwd, 'package.json')).resolve('vitest/package.json')), 'vitest.mjs')
const result = spawnSync(process.execPath, [entry, ...process.argv.slice(2)], { stdio: 'inherit', cwd })
if (result.error) console.error(`Could not start Vitest: ${result.error.message}`)
process.exit(result.status ?? 1)
