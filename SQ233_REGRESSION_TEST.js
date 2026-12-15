'use strict';
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');
const { Worker } = require('worker_threads');
const { execFileSync } = require('child_process');

const apk = process.argv[2];
if (!apk || !fs.existsSync(apk)) throw new Error('Usage: node SQ233_REGRESSION_TEST.js <V233 APK>');
const html = execFileSync('unzip', ['-p', apk, 'assets/index.html'], { maxBuffer: 80 * 1024 * 1024 }).toString('utf8');
const script = (id) => {
  const escaped = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const re = new RegExp(`<script\\b[^>]*\\bid=(?:\"${escaped}\"|'${escaped}')[^>]*>([\\s\\S]*?)<\\/script>`, 'i');
  const m = html.match(re);
  assert(m, 'missing script ' + id);
  return m[1];
};

// Every inline JavaScript block must parse after patching.
let syntaxCount = 0;
for (const m of html.matchAll(/<script\b([^>]*)>([\s\S]*?)<\/script\s*>/gi)) {
  const attrs = m[1], body = m[2];
  if (!body.trim() || /type\s*=\s*["'](?:application\/json|application\/octet-stream|importmap)["']/i.test(attrs)) continue;
  new vm.Script(body, { filename: 'inline-' + syntaxCount + '.js' });
  syntaxCount++;
}
assert(syntaxCount >= 19, 'expected all original and patched inline scripts');

const runtime = script('sq233-runtime-hardening');
for (const marker of [
  'SQ233_RUNTIME_PATCH', 'sq233RequireWorker: true', 'sq233TransferInput: true',
  'worker.postMessage({ targetBuffer, sourceBuffer }, [targetBuffer, sourceBuffer])',
  'mergeRawDxfBoards(target,source)', 'const LOG_KEY'
]) assert(runtime.includes(marker), 'missing runtime hardening marker: ' + marker);
assert(!runtime.includes('new TextDecoder(\'windows-1252\').decode(merged.bytes)'), 'large result must not be decoded to one giant string on the UI thread');
assert(html.includes("'sq232-home-traverse':'traverseCard'"), 'Traverse button route missing');
assert(html.includes("'traverseCard':'traverse'"), 'Traverse expected route missing');
assert(html.includes('SQ233_TRAVERSE_PROJECT_RETRY_INSERTION_BOWDITCH_LEVEL_BY_LAYER'), 'Traverse retry version missing');
assert(html.includes('sq233ProjectInsertObserver'), 'Traverse MutationObserver retry missing');
assert(html.includes('sq233ProjectInsertTimer'), 'Traverse interval retry missing');
assert(html.includes('workerTimeoutMs=Number(options.dwgTimeoutMs)'), 'dynamic DWG timeout missing');
assert(!html.includes('options.unlimitedCadRead?0:90000'), 'unlimited worker wait must be removed');

// Run the existing Traverse engine in a deliberately late-loading DOM. The
// home menu and app container appear only after DOMContentLoaded, simulating
// the race that left the project absent in V232.
const traverseSource = script('sq232-traverse-project');
class FakeElement {
  constructor(tag) {
    this.tagName = tag.toUpperCase(); this.children = []; this.dataset = {};
    this.style = {}; this.listeners = {}; this.className = ''; this.parentElement = null;
    this.firstChild = null; this.textContent = ''; this._id = ''; this._innerHTML = '';
    this.classList = { add(){}, remove(){}, contains(){ return false; } };
  }
  set id(v) { this._id = v; }
  get id() { return this._id; }
  set innerHTML(v) { this._innerHTML = v; if (this.id === 'traverseCard') this._heading = new FakeElement('h3'); }
  get innerHTML() { return this._innerHTML; }
  appendChild(child) { child.parentElement = this; this.children.push(child); if (!this.firstChild) this.firstChild = child; return child; }
  insertBefore(child) { child.parentElement = this; this.children.unshift(child); this.firstChild = child; return child; }
  setAttribute() {}
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  querySelector(sel) {
    if (this.id === 'traverseCard' && sel === 'h3') return this._heading || null;
    if (this.tagName === 'H3' && sel === '.sq233-title-icon') return this.children.find(x => String(x.className).includes('sq233-title-icon')) || null;
    return null;
  }
  insertAdjacentElement(where, element) { return this.parentElement ? this.parentElement.appendChild(element) : element; }
  remove() { if (this.parentElement) this.parentElement.children = this.parentElement.children.filter(x => x !== this); }
}
const pendingDom = {};
const elements = [];
const doc = {
  readyState: 'loading', documentElement: new FakeElement('html'), body: new FakeElement('body'),
  head: new FakeElement('head'), container: null, menu: null,
  addEventListener(type, fn) { pendingDom[type] = fn; },
  createElement(tag) { const e = new FakeElement(tag); elements.push(e); return e; },
  getElementById(id) {
    const search = node => { if (!node) return null; if (node.id === id) return node; for (const c of node.children || []) { const found = search(c); if (found) return found; } return null; };
    return search(this.body) || search(this.head) || search(this.container) || search(this.menu);
  },
  querySelector(sel) { if (sel === '.container') return this.container; if (sel === '#homeMenu .home-menu') return this.menu; return null; }
};
let observerCallback = null, intervalCallback = null, intervalCleared = false, opened = '';
class FakeMutationObserver { constructor(fn) { observerCallback = fn; } observe() {} disconnect() {} }
const storage = new Map();
const win = {
  document: doc, localStorage: { getItem:k=>storage.get(k)||null, setItem:(k,v)=>storage.set(k,String(v)), removeItem:k=>storage.delete(k) },
  console, fetch: async()=>({ok:false}), addEventListener(){}, setInterval(fn){intervalCallback=fn;return 41;}, clearInterval(id){if(id===41)intervalCleared=true;},
  MutationObserver: FakeMutationObserver, ResizeObserver: undefined, escapeHtml:v=>String(v), openProjectPage:id=>{opened=id;},
  Math, Number, String, Array, Map, Set, Error, Date, JSON, Object, RegExp, Uint8Array, TextEncoder, TextDecoder,
};
vm.runInNewContext(traverseSource, { window: win, document: doc, console, Math, Number, String, Array, Map, Set, Error, Date, JSON, Object, RegExp, Uint8Array, TextEncoder, TextDecoder });
assert(pendingDom.DOMContentLoaded, 'Traverse did not wait for DOM readiness');
pendingDom.DOMContentLoaded();
assert(observerCallback, 'Traverse did not register a MutationObserver retry');
assert(intervalCallback && !intervalCleared, 'Traverse did not register a bounded interval retry');
// The two app containers are inserted after the original one-shot init attempt.
doc.container = new FakeElement('main'); doc.container.className = 'container';
doc.menu = new FakeElement('div'); doc.menu.className = 'home-menu';
observerCallback();
assert(doc.getElementById('sq232-home-traverse'), 'Traverse home icon was not inserted after delayed menu creation');
assert(doc.getElementById('traverseCard'), 'Traverse project card was not inserted after delayed container creation');
assert(intervalCleared, 'Traverse retry interval did not stop after successful insertion');
const traverseButton = doc.getElementById('sq232-home-traverse');
assert(traverseButton.listeners.click && traverseButton.listeners.click.length === 1, 'Traverse click handler missing/duplicated');
traverseButton.listeners.click[0]();
assert.strictEqual(opened, 'traverseCard', 'Traverse menu icon did not open the correct project');
const traverseApi = win.SurveyQuantV233;
assert(traverseApi && typeof traverseApi.computeTraverseCorrection === 'function', 'Traverse API V233 was not exposed');
assert.strictEqual(traverseApi.currentVersionCode, 1000233, 'wrong V233 mandatory-update version');
assert.strictEqual(traverseApi.parseVersion('v1.0.233'), 1000233, 'release tag parser wrong');
assert(traverseApi.parseVersion('v1.0.234') > traverseApi.currentVersionCode, 'future release should be detected');

// Bowditch computations, reversed path, total-station fields and DXF content.
const pts = [
  {id:'1001',e:0,n:0,z:10}, {id:'1002',e:100,n:0,z:10.1},
  {id:'1003',e:100,n:100,z:10.2}, {id:'1004',e:0.4,n:0.3,z:10.3}
];
const result = traverseApi.computeTraverseCorrection(pts, [0,1,2,3]);
assert.strictEqual(result.corrected.length, 4);
assert(Math.abs(result.misclosure - 0.5) < 1e-9);
assert(Math.abs(result.corrected[3].e - result.corrected[0].e) < 1e-12);
assert(Math.abs(result.corrected[3].n - result.corrected[0].n) < 1e-12);
const reverse = traverseApi.computeTraverseCorrection(pts, [3,2,1,0]);
assert(Math.abs(reverse.corrected[3].e - reverse.corrected[0].e) < 1e-12);
assert(Math.abs(reverse.corrected[3].n - reverse.corrected[0].n) < 1e-12);
const station = traverseApi.toStationPoints(result);
assert.strictEqual(station[1].easting, result.corrected[1].e);
assert.strictEqual(station[1].northing, result.corrected[1].n);
assert.strictEqual(station[1].elevation, result.corrected[1].z);
const entities = traverseApi.buildDxfEntities(result);
assert(entities.some(x => x.layer === 'TRAVERSE_COMPARE_TABLE'));
assert(entities.some(x => x.type === 'LINE' && x.layer === 'TRAVERSE_LINES'));

// Exercise the exact raw CAD merge engine in a true background thread with
// synthetic, valid DXF boards sized to 15 MiB and 12 MiB. These intentionally
// large comment records model file byte volume without corrupting geometry.
const engineSource = script('sq176-cad-engine');
function buildDxf(label, entityCount, targetBytes) {
  const head = '0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n0\nENDSEC\n' +
    '0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLTYPE\n70\n1\n' +
    '0\nLTYPE\n5\n2\n100\nAcDbSymbolTableRecord\n100\nAcDbLinetypeTableRecord\n2\nCONTINUOUS\n70\n0\n3\nSolid line\n72\n65\n73\n0\n40\n0\n0\nENDTAB\n' +
    '0\nTABLE\n2\nLAYER\n70\n1\n0\nLAYER\n5\n10\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\n0\n70\n0\n62\n7\n6\nCONTINUOUS\n0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n';
  let lines = '';
  for (let i=0;i<entityCount;i++) {
    const handle = (label === 'T' ? 1000+i : 300000+i).toString(16).toUpperCase();
    lines += `0\nLINE\n5\n${handle}\n100\nAcDbEntity\n8\n0\n100\nAcDbLine\n10\n${i}\n20\n0\n30\n0\n11\n${i+10}\n21\n0\n31\n0\n`;
  }
  const prefix = head + lines;
  const tail = '0\nENDSEC\n0\nEOF\n';
  const paddingLength = targetBytes - Buffer.byteLength(prefix) - Buffer.byteLength('999\n') - Buffer.byteLength(tail) - 1;
  assert(paddingLength > 1024, 'synthetic DXF payload too small');
  const text = prefix + '999\n' + 'X'.repeat(paddingLength) + '\n' + tail;
  const bytes = new TextEncoder().encode(text);
  assert.strictEqual(bytes.byteLength, targetBytes, 'synthetic DXF not exact requested size');
  return bytes;
}
function workerMerge(target, source) {
  return new Promise((resolve, reject) => {
    const boot = "const {parentPort}=require('worker_threads');globalThis.self=globalThis;self.postMessage=(v,t)=>parentPort.postMessage(v,t);";
    const handler = `\nparentPort.on('message',message=>{const data=message;try{const engine=self.SurveyQuantCAD176;if(!engine||typeof engine.mergeRawDxfBoards!=='function')throw new Error('merge engine missing');const target=new Uint8Array(data.targetBuffer),source=new Uint8Array(data.sourceBuffer);if(engine.fingerprintBytes&&engine.fingerprintBytes(target)===engine.fingerprintBytes(source))throw new Error('identical files');const merged=engine.mergeRawDxfBoards(target,source);const bytes=merged.bytes instanceof Uint8Array?merged.bytes:new Uint8Array(merged.bytes);const exact=bytes.byteOffset===0&&bytes.byteLength===bytes.buffer.byteLength?bytes:new Uint8Array(bytes);self.postMessage({ok:true,buffer:exact.buffer,entities:merged.importedEntities},[exact.buffer]);}catch(error){self.postMessage({ok:false,error:String(error&&error.message||error)});}});`;
    const worker = new Worker(boot + engineSource + handler, {eval:true});
    worker.once('error', reject);
    worker.once('message', message => { worker.terminate(); if (!message.ok) reject(new Error(message.error)); else resolve(message); });
    worker.postMessage({targetBuffer:target.buffer,sourceBuffer:source.buffer},[target.buffer,source.buffer]);
  });
}
(async()=>{
  const target = buildDxf('T', 100, 15 * 1024 * 1024);
  const source = buildDxf('S', 100, 12 * 1024 * 1024);
  let heartbeats = 0;
  const heartbeat = setInterval(() => heartbeats++, 5);
  const started = Date.now();
  let merged;
  try { merged = await workerMerge(target, source); }
  finally { clearInterval(heartbeat); }
  assert(merged.buffer instanceof ArrayBuffer && merged.buffer.byteLength > 20 * 1024 * 1024, 'merged DXF output is unexpectedly small');
  assert.strictEqual(merged.entities, 100, 'source CAD entity count not preserved in merge result');
  assert(heartbeats >= 2, 'main event loop stalled during background CAD merge');
  const bytes = new Uint8Array(merged.buffer);
  const head = new TextDecoder().decode(bytes.subarray(0, 128));
  const tail = new TextDecoder().decode(bytes.subarray(bytes.length - 128));
  assert(head.includes('SECTION') && tail.trim().endsWith('EOF'), 'merged DXF framing is invalid');
  console.log('PASS: all inline JavaScript syntax (' + syntaxCount + ' blocks)');
  console.log('PASS: Traverse delayed home insertion, observer retry and click routing');
  console.log('PASS: Traverse Bowditch closure, reverse path, Total Station fields and DXF entities');
  console.log('PASS: background CAD merge 15 MiB + 12 MiB (' + (Date.now()-started) + ' ms, UI heartbeats ' + heartbeats + ')');
})().catch(error => { console.error(error && error.stack || error); process.exitCode = 1; });
