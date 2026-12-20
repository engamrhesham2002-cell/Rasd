// Copies the Tauri NSIS installer produced by `tauri build` to a stable release
// filename: `RasdSetup.exe` (next to the generated installer), then prints its
// size and SHA-256 digest.
// Usage: node scripts/finalize-installer.mjs [--debug]
//
// Tauri's Cargo target directory can be either the workspace root `target/`
// or `src-tauri/target/` depending on the workspace layout, so both are checked.

import { createHash } from 'node:crypto';
import { copyFileSync, existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const isDebug = process.argv.includes('--debug');
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const profile = isDebug ? 'debug' : 'release';
const candidatesDirs = [
  join(root, 'target', profile, 'bundle', 'nsis'),
  join(root, 'src-tauri', 'target', profile, 'bundle', 'nsis'),
];
const bundleDir = candidatesDirs.find((dir) => existsSync(dir));

if (!bundleDir) {
  console.error(`[finalize-installer] NSIS output folder not found. Checked:\n  ${candidatesDirs.join('\n  ')}`);
  process.exit(1);
}

const candidates = readdirSync(bundleDir)
  .filter((name) => name.toLowerCase().endsWith('.exe') && name.toLowerCase() !== 'rasdsetup.exe')
  .map((name) => ({ name, path: join(bundleDir, name), mtime: statSync(join(bundleDir, name)).mtimeMs }))
  .sort((a, b) => b.mtime - a.mtime);

if (candidates.length === 0) {
  console.error(`[finalize-installer] No NSIS installer (.exe) found in ${bundleDir}`);
  process.exit(1);
}

const source = candidates[0].path;
const target = join(bundleDir, 'RasdSetup.exe');
copyFileSync(source, target);

const bytes = readFileSync(target);
const sha256 = createHash('sha256').update(bytes).digest('hex');
const sizeMb = (bytes.length / (1024 * 1024)).toFixed(2);

console.log(`[finalize-installer] ${source}`);
console.log(`[finalize-installer] -> ${target}`);
console.log(`[finalize-installer] size: ${sizeMb} MB`);
console.log(`[finalize-installer] sha256: ${sha256}`);
