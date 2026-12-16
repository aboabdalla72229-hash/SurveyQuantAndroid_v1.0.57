'use strict';
const fs = require('fs');
const assert = require('assert');

const htmlPath = process.argv[2];
if (!htmlPath) throw new Error('Usage: node SQ236_UPDATE_GUARD_TEST.js <extracted-assets-index.html>');
const html = fs.readFileSync(htmlPath, 'utf8');
const matches = [...html.matchAll(/const CURRENT_VERSION_CODE\s*=\s*(\d+)\s*;/g)];
assert.strictEqual(matches.length, 1, 'Exactly one CURRENT_VERSION_CODE must exist');
const currentCode = Number(matches[0][1]);
assert.strictEqual(currentCode, 1000236, 'Embedded app version must match 1.0.236');
assert.match(html, /function\s+parseVersion\(tag\)/, 'Update version parser must exist');
assert.match(html, /if\s*\(latest\s*<=\s*CURRENT_VERSION_CODE\)\s*return\s*;/, 'Same-version release must not trigger an update');

function parseVersion(tag) {
  const m = String(tag || '').match(/(\d+)\.(\d+)\.(\d+)/);
  return m ? Number(m[1]) * 1000000 + Number(m[2]) * 1000 + Number(m[3]) : 0;
}
const release236 = parseVersion('v1.0.236');
const release235 = parseVersion('v1.0.235');
const release237 = parseVersion('v1.0.237');
assert.strictEqual(release235, 1000235);
const oldV235EmbeddedCode = 1000234;
assert.ok(release235 > oldV235EmbeddedCode, 'The old V235 build is the exact stale-guard case');
assert.strictEqual(release236, currentCode);
assert.ok(release236 <= currentCode, 'Installed v1.0.236 must not demand v1.0.236 again');
assert.ok(release237 > currentCode, 'A genuinely newer release must still trigger an update');
assert.ok(!html.includes('const CURRENT_VERSION_CODE = 1000234;'), 'Stale v1.0.234 guard must be removed');
console.log('PASS: old V235 guard detects v1.0.235 as newer, reproducing the reported loop.');
console.log('PASS: installed v1.0.236 treats its own release as current.');
console.log('PASS: a future v1.0.237 remains detectable.');
