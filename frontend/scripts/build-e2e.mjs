// The build the Playwright suite runs: the normal build plus the placeholder fakes and ?scenario= (VITE_TALA_SCENARIOS=1).
// Never ship this one: `npm run build:check` fails on it.
import { spawnSync } from 'node:child_process'
import { createRequire } from 'node:module'
import { dirname, join } from 'node:path'

const bin = join(dirname(createRequire(join(process.cwd(), 'package.json')).resolve('electron-vite/package.json')), 'bin', 'electron-vite.js')
const result = spawnSync(process.execPath, [bin, 'build'], { stdio: 'inherit', env: { ...process.env, VITE_TALA_SCENARIOS: '1' } })
process.exit(result.status ?? 1)
