/* Repeatable behavior tests for the real inline Aegis UI functions.
 * Run: node tests/frontend_regression.cjs
 * No browser or npm install is needed. The DOM intentionally rejects HTML
 * sinks; fetch responses and time are controlled to reproduce races.
 */
'use strict';

const assert = require('node:assert/strict');
const crypto = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const projectRoot = path.resolve(__dirname, '..');
const htmlPath = path.join(projectRoot, 'index.html');
const reportPath = path.join(projectRoot, 'reports', 'frontend-regression.json');
const html = fs.readFileSync(htmlPath, 'utf8');
const scriptStart = html.lastIndexOf('<script>');
const scriptEnd = html.indexOf('</script>', scriptStart);
assert(scriptStart >= 0 && scriptEnd > scriptStart, 'Inline application script must exist');
const originalScript = html.slice(scriptStart + '<script>'.length, scriptEnd);
const boot = /try\s*\{\s*initScene\(\);\s*\}\s*catch\s*\(error\)\s*\{[^\n]*\}\s*renderAll\(\);\s*buildWithBackend\(\);/;
assert.equal((originalScript.match(boot) || []).length, 1, 'Expected exactly one application boot block');
// All real functions, DOM renderers, and event listeners stay intact. Only
// startup of the Three.js scene/network is replaced with a test entry point.
const instrumented = originalScript.replace(boot, `globalThis.__aegisTests = {
  requestPlan, openDesign, buildWithBackend, showPlan, adoptDocument,
  updateParam, invalidatePlan, invalidateBuild, renderAll, renderTree,
  undo, redo, downloadState,
  snapshot: () => clone({state, currentDocument, buildResult, buildError, buildBusy,
    pendingPlan, requestSerial, planSerial, past, future})
};`);

class MiniElement {
  constructor(tagName, owner) {
    this.tagName = tagName.toUpperCase(); this.owner = owner;
    this.children = []; this.parentNode = null; this.dataset = {};
    this.attributes = {}; this.listeners = new Map(); this.style = {};
    this.className = ''; this.disabled = false; this.value = ''; this._text = '';
    this.scrollHeight = 32; this.scrollTop = 0; this.isContentEditable = false;
    this.classList = {
      add: (...names) => this._classes(names, true),
      remove: (...names) => this._classes(names, false),
      contains: name => this.className.split(/\s+/).includes(name),
      toggle: (name, force) => this._classes([name], force ?? !this.classList.contains(name)),
    };
  }
  _classes(names, include) {
    const classes = new Set(this.className.split(/\s+/).filter(Boolean));
    names.forEach(name => include ? classes.add(name) : classes.delete(name));
    this.className = [...classes].join(' '); return include;
  }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(''); }
  set textContent(value) { this.replaceChildren(); this._text = String(value ?? ''); }
  get innerHTML() { return this.textContent; }
  set innerHTML(value) { this.owner.htmlSinkWrites.push(String(value)); throw new Error('Unsafe innerHTML sink used'); }
  set outerHTML(value) { this.owner.htmlSinkWrites.push(String(value)); throw new Error('Unsafe outerHTML sink used'); }
  insertAdjacentHTML(_position, value) { this.owner.htmlSinkWrites.push(String(value)); throw new Error('Unsafe insertAdjacentHTML sink used'); }
  appendChild(child) { child.parentNode?.removeChild(child); this.children.push(child); child.parentNode = this; return child; }
  append(...children) { children.forEach(child => this.appendChild(child)); }
  replaceChildren(...children) { this.children.forEach(child => child.parentNode = null); this.children = []; this._text = ''; children.forEach(child => this.appendChild(child)); }
  removeChild(child) { this.children = this.children.filter(item => item !== child); child.parentNode = null; }
  remove() { this.parentNode?.removeChild(this); }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  getAttribute(name) { return this.attributes[name] ?? null; }
  addEventListener(name, listener) { if (!this.listeners.has(name)) this.listeners.set(name, []); this.listeners.get(name).push(listener); }
  dispatchEvent(event) { event.target ||= this; (this.listeners.get(event.type) || []).forEach(listener => listener(event)); }
  click() { if (!this.disabled) this.dispatchEvent({type: 'click', target: this}); }
  focus() { this.owner.activeElement = this; }
  matches(selector) {
    return selector.split(',').some(part => {
      const token = part.trim();
      if (token.startsWith('.')) return this.classList.contains(token.slice(1));
      return this.tagName.toLowerCase() === token;
    });
  }
  querySelectorAll(selector) {
    const result = [];
    const visit = node => node.children.forEach(child => { if (child.matches(selector)) result.push(child); visit(child); });
    visit(this); return result;
  }
  querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}

function createDom() {
  const owner = {htmlSinkWrites: [], activeElement: null, listeners: new Map()};
  const ids = new Map();
  owner.createElement = tag => new MiniElement(tag, owner);
  owner.getElementById = id => { if (!ids.has(id)) { const node = owner.createElement('div'); node.id = id; ids.set(id, node); } return ids.get(id); };
  owner.body = owner.createElement('body');
  const planDock = owner.getElementById('planDock');
  const planHead = owner.createElement('div'); planHead.className = 'plan-title';
  const planBody = owner.createElement('div'); planBody.className = 'plan-body';
  planDock.append(planHead, planBody); owner.body.appendChild(planDock);
  const templates = ['bracket', 'flange', 'gearbox'].map(template => { const node = owner.createElement('button'); node.className = 'template-btn'; node.dataset.template = template; return node; });
  templates.forEach(node => owner.body.appendChild(node));
  owner.querySelector = selector => owner.body.querySelector(selector);
  owner.querySelectorAll = selector => owner.body.querySelectorAll(selector);
  owner.addEventListener = (name, listener) => { if (!owner.listeners.has(name)) owner.listeners.set(name, []); owner.listeners.get(name).push(listener); };
  return owner;
}

class ControlledClock {
  constructor() { this.now = 0; this.next = 1; this.tasks = new Map(); }
  setTimeout(callback, delay = 0) { const id = this.next++; this.tasks.set(id, {callback, at: this.now + Number(delay)}); return id; }
  clearTimeout(id) { this.tasks.delete(id); }
  advance(milliseconds) {
    const target = this.now + milliseconds;
    for (;;) {
      const due = [...this.tasks.entries()].filter(([, task]) => task.at <= target).sort((a, b) => a[1].at - b[1].at || a[0] - b[0]);
      if (!due.length) break;
      const [id, task] = due[0]; this.tasks.delete(id); this.now = task.at; task.callback();
    }
    this.now = target;
  }
}

function clone(value) { return JSON.parse(JSON.stringify(value)); }
function createHarness({honorAbort = false} = {}) {
  const dom = createDom(), clock = new ControlledClock(), calls = [];
  const fetch = (url, options = {}) => new Promise((resolve, reject) => {
    const call = {url, path: new URL(url).pathname, options, body: options.body ? JSON.parse(options.body) : null, settled: false};
    call.resolve = (body, status = 200) => { if (!call.settled) { call.settled = true; resolve({ok: status >= 200 && status < 300, status, json: async () => clone(body)}); } };
    call.reject = error => { if (!call.settled) { call.settled = true; reject(error); } };
    if (honorAbort && options.signal) {
      const abort = () => { const error = new Error('Aborted'); error.name = 'AbortError'; call.reject(error); };
      options.signal.addEventListener('abort', abort, {once: true});
      if (options.signal.aborted) abort();
    }
    calls.push(call);
  });
  const downloads = [];
  const context = vm.createContext({document: dom, window: {}, console, fetch, AbortController,
    setTimeout: clock.setTimeout.bind(clock), clearTimeout: clock.clearTimeout.bind(clock),
    Event: class { constructor(type) { this.type = type; } },
    URL: {createObjectURL: blob => { downloads.push(blob); return 'blob:test-download'; }, revokeObjectURL() {}}, Blob,
    THREE: {}, requestAnimationFrame() { throw new Error('Unexpected Three.js startup'); },
  });
  vm.runInContext(instrumented, context, {filename: 'index.html:inline', timeout: 1000});
  return {api: context.__aegisTests, dom, clock, calls, context, downloads,
    node: id => dom.getElementById(id),
    pending: route => calls.find(call => call.path === route && !call.settled),
  };
}

async function flush() { for (let index = 0; index < 12; index++) await Promise.resolve(); }
const ids = {document: '522d74b9-b5da-52e9-aa66-17d9b2ea94a2', feature: 'e8f039f7-1e09-5f55-8c6f-7f614b62f755'};
function cadDocument(width = 80, label = '基础盒体', tolerance = 0.01) {
  return {schemaVersion: '1.0', documentId: ids.document, units: 'mm', coordinateSystem: 'RH_Z_UP', tolerance,
    template: 'box', model: {width, depth: 50, height: 30},
    features: [{id: ids.feature, op: 'create_box', label, parentIds: [], references: [], state: 'active', parameters: {width, depth: 50, height: 30}}]};
}
function planFor(doc) { return {template: doc.template, model: clone(doc.model), document: clone(doc), warnings: [], diagnostics: [], actions: doc.features.map(feature => ({id: feature.id, op: feature.op, label: feature.label, params: feature.parameters}))}; }
function resultFor(doc, marker = 'current') {
  return {id: marker, template: doc.template, status: 'ok', engine: 'cadquery-occt', document: clone(doc), files: {}, diagnostics: [],
    mesh: {vertices: [[0, 0, 0], [1, 0, 0], [0, 1, 0]], faces: [[0, 1, 2]], normals: [], units: 'mm'},
    stats: {valid: true, solidCount: 1, volumeMm3: doc.model.width * 50 * 30, buildMs: 25, triangles: 1},
    featureStates: doc.features.map(feature => ({id: feature.id, state: 'succeeded'}))};
}
function fileEvent(doc) { return {target: {value: 'selected.aegis.json', files: [{size: 200, text: async () => JSON.stringify(doc)}]}}; }
async function completeLatestBuild(harness, marker = 'built') {
  await flush();
  const call = harness.calls.filter(call => call.path === '/api/build' && !call.settled).at(-1); assert(call, 'Expected a real build request');
  call.resolve(resultFor(call.body.document, marker)); await flush(); return call;
}

const cases = [];
function test(name, run) { cases.push({name, run}); }

test('showPlan renders hostile prompt, label and parameters as text', async () => {
  const h = createHarness(), hostile = '<img src=x onerror="globalThis.reviewXss=true">';
  const plan = planFor(cadDocument(80, hostile)); plan.prompt = hostile; plan.actions[0].params = {profile: hostile};
  h.api.showPlan(plan);
  assert(h.node('actionList').textContent.includes(hostile));
  assert(h.node('planPrompt').textContent.includes(hostile));
  assert.equal(h.dom.htmlSinkWrites.length, 0);
  assert.equal(h.node('actionList').querySelectorAll('img').length, 0);
  assert.equal(h.context.reviewXss, undefined);
});

test('openDesign renders hostile persisted feature label without HTML sinks', async () => {
  const h = createHarness(), label = '<svg onload="globalThis.reviewXss=true"></svg>';
  const doc = cadDocument(80, label), event = fileEvent(doc), opening = h.api.openDesign(event);
  await flush(); h.pending('/api/document/validate').resolve({valid: true, document: doc});
  await opening; await completeLatestBuild(h);
  assert(h.node('featureTree').textContent.includes(label));
  assert.equal(h.node('featureTree').querySelectorAll('svg').length, 0);
  assert.equal(h.dom.htmlSinkWrites.length, 0); assert.equal(h.context.reviewXss, undefined);
  assert.equal(event.target.value, '');
});

test('late plan response cannot reopen plan after openDesign wins', async () => {
  const h = createHarness(); h.node('commandInput').value = '创建旧盒体';
  const planning = h.api.requestPlan('box'); const oldPlanCall = h.pending('/api/plan');
  const newDoc = cadDocument(100, '打开的新文档'); const opening = h.api.openDesign(fileEvent(newDoc));
  await flush(); h.pending('/api/document/validate').resolve({valid: true, document: newDoc});
  await opening; await completeLatestBuild(h, 'opened');
  oldPlanCall.resolve(planFor(cadDocument(80, '旧计划'))); await planning;
  const current = h.api.snapshot();
  assert.equal(current.state.model.width, 100); assert.equal(current.pendingPlan, null);
  assert.equal(h.node('planDock').classList.contains('show'), false);
  assert.equal(h.node('planBtn').disabled, false);
});

test('late document validation cannot replace a newer opened document', async () => {
  const h = createHarness(), first = cadDocument(80, '先打开'), second = cadDocument(140, '后打开');
  const openingFirst = h.api.openDesign(fileEvent(first)); await flush(); const oldValidation = h.pending('/api/document/validate');
  const openingSecond = h.api.openDesign(fileEvent(second)); await flush();
  const newValidation = h.calls.filter(call => call.path === '/api/document/validate' && !call.settled).at(-1);
  newValidation.resolve({valid: true, document: second}); await openingSecond; await completeLatestBuild(h, 'second');
  oldValidation.resolve({valid: true, document: first}); await openingFirst;
  assert.equal(h.api.snapshot().state.model.width, 140);
  assert.equal(h.api.snapshot().buildResult.id, 'second');
});

test('late previous plan cannot enable button while the newer plan is pending', async () => {
  const h = createHarness(); h.node('commandInput').value = '旧计划';
  const first = h.api.requestPlan('box'); const oldRequest = h.pending('/api/plan');
  h.node('commandInput').value = '新计划'; const second = h.api.requestPlan('box');
  const newerRequest = h.calls.filter(call => call.path === '/api/plan' && !call.settled).at(-1);
  oldRequest.resolve(planFor(cadDocument(80, '旧计划'))); await first;
  assert.equal(h.node('planBtn').disabled, true); assert.equal(h.api.snapshot().pendingPlan, null);
  newerRequest.resolve(planFor(cadDocument(140, '新计划'))); await second;
  assert.equal(h.node('planBtn').disabled, false);
  assert.equal(h.api.snapshot().pendingPlan.document.model.width, 140);
});

test('a rejected opened document leaves the currently built design intact', async () => {
  const h = createHarness(), original = cadDocument(80, '原设计'); h.api.adoptDocument(original);
  const initialBuild = h.api.buildWithBackend({document: original}); await completeLatestBuild(h, 'original'); await initialBuild;
  const event = fileEvent(cadDocument(999, '坏文件')), opening = h.api.openDesign(event); await flush();
  h.pending('/api/document/validate').resolve({status: 'error', diagnostics: [{code: 'DSL_INVALID', message: '文件被拒绝'}]}, 422);
  await opening;
  assert.equal(h.api.snapshot().state.model.width, 80); assert.equal(h.api.snapshot().buildResult.id, 'original');
  assert.equal(h.node('saveBtn').disabled, false); assert.equal(event.target.value, '');
  assert.equal(h.calls.filter(call => call.path === '/api/build').length, 1);
});

test('late previous build response cannot overwrite parameter rebuild', async () => {
  const h = createHarness(), original = cadDocument(80); h.api.adoptDocument(original);
  const previous = h.api.buildWithBackend({document: original}); const staleBuild = h.pending('/api/build');
  h.api.updateParam('width', '140'); h.clock.advance(300); await flush();
  const newPlan = h.pending('/api/plan'); assert.equal(newPlan.body.model.width, 140);
  newPlan.resolve(planFor(cadDocument(140))); await completeLatestBuild(h, 'new-parameters');
  staleBuild.resolve(resultFor(original, 'stale')); await previous;
  const current = h.api.snapshot();
  assert.equal(current.state.model.width, 140); assert.equal(current.buildResult.id, 'new-parameters');
  assert.equal(current.buildBusy, false); assert.equal(h.node('saveBtn').disabled, false);
});

test('late previous replan cannot submit a build for stale parameters', async () => {
  const h = createHarness(); h.api.adoptDocument(cadDocument(80));
  const stale = h.api.buildWithBackend(); const oldReplan = h.pending('/api/plan');
  h.api.updateParam('width', '150'); h.clock.advance(300); await flush();
  const newReplan = h.calls.filter(call => call.path === '/api/plan' && !call.settled).at(-1);
  newReplan.resolve(planFor(cadDocument(150))); await completeLatestBuild(h, 'new-replan');
  oldReplan.resolve(planFor(cadDocument(80))); await stale;
  assert.equal(h.calls.filter(call => call.path === '/api/build').length, 1);
  assert.equal(h.api.snapshot().state.model.width, 150);
});

test('parameter rebuild preserves document identity, tolerance and custom labels', async () => {
  const h = createHarness(), label = '客户自定义标签 <零件 A>', doc = cadDocument(80, label, 0.025);
  h.api.adoptDocument(doc); h.api.updateParam('width', '120'); h.clock.advance(300); await flush();
  const replacement = cadDocument(120, '服务器模板默认标签', 0.01); replacement.documentId = '112b1a3f-8b11-59e0-9bb0-a4d057580d42';
  h.pending('/api/plan').resolve(planFor(replacement)); const buildCall = await completeLatestBuild(h);
  assert.equal(buildCall.body.document.documentId, doc.documentId);
  assert.equal(buildCall.body.document.tolerance, 0.025);
  assert.equal(buildCall.body.document.features[0].label, label);
  const current = h.api.snapshot().currentDocument;
  assert.equal(current.tolerance, 0.025); assert.equal(current.features[0].label, label);
  h.api.downloadState(); assert.equal(h.downloads.length, 1);
  assert.deepEqual(JSON.parse(await h.downloads[0].text()), clone(current));
});

test('undo and redo preserve metadata while rebuilding the restored dimensions', async () => {
  const h = createHarness(), doc = cadDocument(80, '自定义标签', 0.03); h.api.adoptDocument(doc);
  h.api.updateParam('width', '120'); h.clock.advance(300); await flush();
  h.pending('/api/plan').resolve(planFor(cadDocument(120))); await completeLatestBuild(h);
  h.api.undo(); h.clock.advance(300); await flush();
  assert.equal(h.pending('/api/plan').body.model.width, 80);
  h.pending('/api/plan').resolve(planFor(cadDocument(80))); const undoBuild = await completeLatestBuild(h);
  assert.equal(undoBuild.body.document.tolerance, 0.03); assert.equal(undoBuild.body.document.features[0].label, doc.features[0].label);
  h.api.redo(); h.clock.advance(300); await flush();
  assert.equal(h.pending('/api/plan').body.model.width, 120);
  h.pending('/api/plan').resolve(planFor(cadDocument(120))); const redoBuild = await completeLatestBuild(h);
  assert.equal(redoBuild.body.document.tolerance, 0.03);
  assert.equal(h.api.snapshot().currentDocument.model.width, 120);
});

test('plan timeout restores button and allows a later successful retry', async () => {
  const h = createHarness({honorAbort: true}); h.node('commandInput').value = '创建盒体';
  const first = h.api.requestPlan('box'); assert.equal(h.node('planBtn').disabled, true);
  h.clock.advance(15000); await first;
  assert.equal(h.node('planBtn').disabled, false); assert.equal(h.node('planBtn').textContent, '生成计划');
  assert(h.node('statusMessage').textContent.includes('15 秒')); assert.equal(h.api.snapshot().pendingPlan, null);
  const retry = h.api.requestPlan('box'); h.pending('/api/plan').resolve(planFor(cadDocument(80))); await retry;
  assert.equal(h.node('planBtn').disabled, false); assert(h.api.snapshot().pendingPlan);
});

test('build timeout clears busy state, blocks save and allows later rebuild', async () => {
  const h = createHarness({honorAbort: true}), doc = cadDocument(80); h.api.adoptDocument(doc);
  const first = h.api.buildWithBackend({document: doc}); h.clock.advance(60000); await first;
  assert.equal(h.api.snapshot().buildBusy, false); assert.equal(h.api.snapshot().buildResult, null);
  assert.equal(h.node('saveBtn').disabled, true); assert(h.api.snapshot().buildError.message.includes('60 秒'));
  const retry = h.api.buildWithBackend({document: doc}); await completeLatestBuild(h, 'retried'); await retry;
  assert.equal(h.api.snapshot().buildResult.id, 'retried'); assert.equal(h.node('saveBtn').disabled, false);
});

test('a failed feature is displayed as failed and has no save or export links', async () => {
  const h = createHarness(), doc = cadDocument(80); h.api.adoptDocument(doc);
  const building = h.api.buildWithBackend({document: doc}); const call = h.pending('/api/build');
  call.resolve({status: 'error', stats: {valid: false}, document: doc, featureStates: [{id: ids.feature, state: 'failed'}], diagnostics: [{code: 'TEST_FAILURE', severity: 'error', featureId: ids.feature, operation: 'create_box', message: '故意失败', suggestion: '修正尺寸'}], files: {}});
  await building;
  const failed = h.node('featureTree').querySelectorAll('.tree-node').find(node => node.dataset.id === ids.feature);
  assert.equal(failed.dataset.state, 'failed'); assert(failed.textContent.includes('!'));
  assert.equal(h.node('saveBtn').disabled, true); assert.equal(h.node('exportLinks').children.length, 0);
  assert.equal(h.api.snapshot().buildResult, null); assert.equal(h.api.snapshot().buildBusy, false);
});

(async () => {
  const started = Date.now(), results = [];
  for (const {name, run} of cases) {
    const caseStart = Date.now();
    try { await run(); results.push({name, status: 'passed', durationMs: Date.now() - caseStart}); process.stdout.write(`PASS ${name}\n`); }
    catch (error) { results.push({name, status: 'failed', durationMs: Date.now() - caseStart, error: error.message, stack: error.stack}); process.stdout.write(`FAIL ${name}: ${error.message}\n`); }
  }
  const failed = results.filter(result => result.status === 'failed').length;
  const report = {suite: 'Aegis real-inline-script frontend behavior regression', generatedAt: new Date().toISOString(),
    runtime: process.version, source: 'index.html', sourceSha256: crypto.createHash('sha256').update(html).digest('hex'),
    method: 'Node vm, original inline functions and DOM renderers, minimal DOM rejecting HTML sinks, controlled fetch and virtual timers; only Three.js startup replaced',
    limitations: ['No real browser layout, WebGL rendering, browser event propagation, or server geometry is tested'],
    total: results.length, passed: results.length - failed, failed, durationMs: Date.now() - started, results};
  fs.mkdirSync(path.dirname(reportPath), {recursive: true}); fs.writeFileSync(reportPath, JSON.stringify(report, null, 2) + '\n');
  process.stdout.write(`${report.passed}/${report.total} passed; report: reports/frontend-regression.json\n`);
  process.exitCode = failed ? 1 : 0;
})().catch(error => { console.error(error); process.exitCode = 1; });
