#!/usr/bin/env node
// Size guard (docs/BUDGET.md): the repository stays below 1 GB, each area within its line of the budget table, no file over
// 50 MB. Reads the budget from docs/BUDGET.md itself (the table is the one source), the areas' folders from tools/size-areas.json,
// and the files from git (tracked, or staged in a pull request's merge commit). A file in no area counts as code.
//   node tools/size-guard.mjs [repo]            exit 0 GREEN, 1 RED, 2 could not run
//   SIZE_GUARD_BUDGET=<file> SIZE_GUARD_AREAS=<file>   other budget or areas files (used by the guard's own test)
// MB here is 1,000,000 bytes, so 1,000 MB is 1 GB exactly and "below 1 GB" means below 1,000,000,000 bytes.
// Lane DATA-1, Drone View swarm, 7 December 2026. Apache-2.0.
import { execFileSync } from 'node:child_process';
import { readFileSync, statSync } from 'node:fs';
import path from 'node:path';

const MB = 1000000, FILE_MAX = 50 * MB, TOTAL_MAX = 1000 * MB;

export function readBudget(md) {
  const rows = [];
  for (const line of md.split('\n')) {
    const m = /^\|\s*([^|]+?)\s*\|\s*([\d.]+)\s*MB\s*\|/.exec(line);
    if (m) rows.push({ area: m[1], mb: +m[2] });
  }
  if (!rows.length) throw new Error('no "| area | N MB |" rows in the budget table');
  return rows;
}

export function guard(repo, { budgetFile, areasFile } = {}) {
  const budget = readBudget(readFileSync(budgetFile || path.join(repo, 'docs/BUDGET.md'), 'utf8'));
  const areas = JSON.parse(readFileSync(areasFile || path.join(repo, 'tools/size-areas.json'), 'utf8'));
  const files = execFileSync('git', ['-C', repo, 'ls-files', '-z', '--cached'], { encoding: 'buffer', maxBuffer: 1 << 28 }).toString('utf8').split('\0').filter(Boolean);
  const code = Object.keys(areas.areas).find(a => areas.areas[a].default) || null;
  const use = Object.fromEntries(budget.map(b => [b.area, 0]));
  const lines = [], red = [];
  let total = 0;
  for (const f of files) {
    let size;
    try { size = statSync(path.join(repo, f)).size; } catch (e) { continue; }   // deleted in the working tree: not in the tree being checked
    total += size;
    if (size > FILE_MAX) red.push(`${f}: ${(size / MB).toFixed(1)} MB, over the 50 MB a file may be`);
    const area = Object.keys(areas.areas).find(a => (areas.areas[a].paths || []).some(p => f === p || f.startsWith(p))) || code;
    if (!(area in use)) { red.push(`${f}: area "${area}" has no line in the budget table`); continue; }
    use[area] += size;
  }
  for (const b of budget) {
    const ok = use[b.area] <= b.mb * MB;
    lines.push(`${ok ? 'ok ' : 'RED'}  ${b.area}: ${(use[b.area] / MB).toFixed(2)} MB of ${b.mb} MB`);
    if (!ok) red.push(`${b.area}: ${(use[b.area] / MB).toFixed(2)} MB, over its ${b.mb} MB`);
  }
  const sum = budget.reduce((s, b) => s + b.mb, 0);
  if (sum > 1000) red.push(`the budget table adds up to ${sum} MB, over 1 GB`);
  if (total >= TOTAL_MAX) red.push(`the repository is ${(total / MB).toFixed(1)} MB, not below 1 GB`);
  lines.push(`     total: ${(total / MB).toFixed(2)} MB in ${files.length} files, below 1,000 MB: ${total < TOTAL_MAX}`);
  return { ok: red.length === 0, lines, red, total, use };
}

if (import.meta.url === `file://${process.argv[1]}`) {
  try {
    const r = guard(path.resolve(process.argv[2] || '.'), { budgetFile: process.env.SIZE_GUARD_BUDGET, areasFile: process.env.SIZE_GUARD_AREAS });
    for (const l of r.lines) console.log(l);
    for (const l of r.red) console.log('RED  ' + l);
    console.log(`size guard: ${r.ok ? 'GREEN' : 'RED'}`);
    process.exit(r.ok ? 0 : 1);
  } catch (e) {
    console.log(`size guard: COULD NOT RUN (${e.message})`);
    process.exit(2);
  }
}
