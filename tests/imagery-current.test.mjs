// imagery/current.json is the only pointer Drone View's dated views read (imagery/README.md). When it names a generation,
// that generation must be intact and the pointer must agree with it: every file import.json lists is there with its
// SHA-256 and nothing else is, index.json is the one named (by SHA-256), the sites listed are exactly the index's sites,
// and every caveat names a view of its site. (CVAA pointer-verifies: nothing may name a release that does not verify.)
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync, statSync } from 'node:fs';
import { createHash } from 'node:crypto';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const IMG = path.join(ROOT, 'imagery');
const cur = JSON.parse(readFileSync(path.join(IMG, 'current.json'), 'utf8'));
const named = cur.sites != null;
const sha = b => createHash('sha256').update(b).digest('hex');
const json = f => JSON.parse(readFileSync(f, 'utf8'));
function walk(dir, pre = '') {
  return readdirSync(dir).flatMap(n => {
    const p = path.join(dir, n), r = pre ? `${pre}/${n}` : n;
    return statSync(p).isDirectory() ? walk(p, r) : [r];
  });
}

test('current.json has the pointer schema, and names a generation only together with its sites', () => {
  assert.equal(cur.schema, 'drone-view.imagery-current.v1');
  if (!named) { assert.equal(cur.generation ?? null, null); return; }
  assert.match(cur.generation, /^\d{12}-\d+$/);
  assert.equal(cur.index, `sites/${cur.generation}/index.json`);
  assert.match(cur.index_sha256, /^[0-9a-f]{64}$/);
  assert.equal(typeof cur.sites, 'object');
  assert.ok(Object.keys(cur.sites).length > 0, 'sites is empty: use null when nothing is published');
});

test('the named generation is intact: every file import.json lists, with its bytes and SHA-256, and nothing else',
  { skip: !named && 'nothing is published' }, () => {
    const dir = path.join(IMG, 'sites', cur.generation);
    const imp = json(path.join(dir, 'import.json'));
    assert.equal(imp.generation, cur.generation);
    const listed = Object.keys(imp.files).sort();
    assert.deepEqual(walk(dir).filter(f => f !== 'import.json').sort(), listed);
    for (const f of listed) {
      const b = readFileSync(path.join(dir, f));
      assert.equal(b.length, imp.files[f].bytes, `${f} bytes`);
      assert.equal(sha(b), imp.files[f].sha256, `${f} SHA-256`);
    }
    assert.equal(sha(readFileSync(path.join(IMG, cur.index))), cur.index_sha256, 'index.json is not the one current.json names');
  });

test('the sites listed are exactly the index\'s sites; each manifest is the one the index names; each caveat names a view',
  { skip: !named && 'nothing is published' }, () => {
    const dir = path.join(IMG, 'sites', cur.generation);
    const idx = json(path.join(IMG, cur.index));
    assert.deepEqual(Object.keys(cur.sites).sort(), idx.sites.map(s => s.id).sort());
    for (const s of idx.sites) {
      const mb = readFileSync(path.join(dir, s.manifest));
      assert.equal(sha(mb), s.manifest_sha256, `${s.id} manifest`);
      const views = new Set(JSON.parse(mb).views.map(v => v.id));
      for (const [id, text] of Object.entries(cur.sites[s.id].caveats || {})) {
        assert.ok(views.has(id), `${s.id}: caveat for ${id}, which is not a view of this site`);
        assert.equal(typeof text, 'string');
        assert.ok(text.trim().length > 0 && text.length <= 320, `${id}: caveat text must be 1 to 320 characters`);
        assert.doesNotMatch(text, /\d\s*%/, `${id}: no percentage in a caveat`);
      }
    }
  });
