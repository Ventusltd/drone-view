// The size guard (tools/size-guard.mjs) passes this repository and fails a tree that breaks a line of the budget.
import test from 'node:test';
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, writeFileSync, mkdirSync, truncateSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { guard, readBudget } from '../tools/size-guard.mjs';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

test('this repository is within every line of docs/BUDGET.md', () => {
  const r = guard(ROOT);
  assert.ok(r.ok, r.red.join('; '));
  assert.deepEqual(readBudget(readFileSync(path.join(ROOT, 'docs/BUDGET.md'), 'utf8')).map(b => b.mb), [50, 300, 200, 300, 50, 100]);
});

function tree(files) {
  const d = mkdtempSync(path.join(tmpdir(), 'size-guard-'));
  mkdirSync(path.join(d, 'docs')); mkdirSync(path.join(d, 'tools'));
  writeFileSync(path.join(d, 'docs/BUDGET.md'), readFileSync(path.join(ROOT, 'docs/BUDGET.md')));
  writeFileSync(path.join(d, 'tools/size-areas.json'), readFileSync(path.join(ROOT, 'tools/size-areas.json')));
  for (const [f, bytes] of Object.entries(files)) { mkdirSync(path.dirname(path.join(d, f)), { recursive: true }); writeFileSync(path.join(d, f), ''); truncateSync(path.join(d, f), bytes); }
  execFileSync('git', ['init', '-q', d]); execFileSync('git', ['-C', d, 'add', '-A']);
  return d;
}

test('a file over 50 MB is refused', () => {
  const d = tree({ 'data/search/big.parquet': 51 * 1000000 });
  try { const r = guard(d); assert.equal(r.ok, false); assert.match(r.red.join(' '), /big\.parquet: 51\.0 MB, over the 50 MB/); } finally { rmSync(d, { recursive: true, force: true }); }
});

test('an area over its line is refused, and code is the default area', () => {
  const files = {}; for (let i = 0; i < 6; i++) files[`data/search/p${i}.parquet`] = 49 * 1000000;   // 294 MB: within 300
  files['data/search/q.parquet'] = 10 * 1000000;                                                        // 304 MB: over
  files['notes/a.bin'] = 1000;
  const d = tree(files);
  try {
    const r = guard(d);
    assert.equal(r.ok, false);
    assert.match(r.red.join(' '), /Search plane \(Parquet for DuckDB-WASM\): 304\.00 MB, over its 300 MB/);
    assert.equal(r.use['Code (shell + cartridges)'] >= 1000, true);
  } finally { rmSync(d, { recursive: true, force: true }); }
});

test('LiDAR products under lidar/ count to the LiDAR line, not to code', () => {
  const d = tree({ 'lidar/terrain/TR06/202612070000-run/14/1/1.png': 60 * 1000000 / 2, 'lidar/README.md': 100 });
  try {
    const r = guard(d);
    assert.equal(r.ok, true, r.red.join('; '));
    assert.ok(r.use['LiDAR (derived height tiles, pmtiles, hillshade)'] >= 30 * 1000000);
    assert.ok(r.use['Code (shell + cartridges)'] < 1000000);
  } finally { rmSync(d, { recursive: true, force: true }); }
});
