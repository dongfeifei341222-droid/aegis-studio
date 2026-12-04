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
const reportPath = path.join(projectRoot, 'reports', 'frontend-generated-regression.json');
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
  requestPlan, openDesign, buildWithBackend, showPlan, adoptDocument, applyPlan,
  uploadReferenceImage, removeReferenceImage, renderGenerationSource, loadGenerationConfig, newDesign,
  saveModelConnection, toggleModelConnection,
  cancelBuild,
  addCurrentLibraryThread,
  updateParam, invalidatePlan, invalidateBuild, renderAll, renderTree,
  undo, redo, downloadState,
  switchPart, togglePart, toggleAllParts,
  createSketchEditor, appendSketchEntity, appendSketchRectangle, selectSketchEntity, editSketchCommand, addSketchConstraint, deleteSketchConstraint,
  solveSketchEditor, saveSketchWorkspace, openSketchWorkspace, setSketchParameter, applySketchGeometry, currentSketch,
  snapshot: () => clone({state, currentDocument, currentSketchWorkspace, sketchBusy, sketchSelection, buildResult, buildError, buildBusy,
    pendingPlan, requestSerial, planSerial, past, future, referenceImageData, parts, activePartId})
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
  removeAttribute(name) { delete this.attributes[name]; }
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
  dom.getElementById('providerSelect').value='auto';
  const context = vm.createContext({document: dom, window: {}, console, fetch, AbortController, crypto,
    FileReader: class { readAsDataURL(file) { this.result=file.data || 'data:'+file.type+';base64,dGVzdA=='; this.onload(); } },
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

test('planning can be cancelled and late results cannot reopen the review',async()=>{
  const h=createHarness();h.node('commandInput').value='帮我生成个螺丝';
  const planning=h.api.requestPlan(),call=h.pending('/api/generate/plan');
  assert.equal(h.node('cancelPlanBtn').hidden,false);
  h.clock.advance(10000);assert(h.node('statusMessage').textContent.includes('180'));
  h.node('cancelPlanBtn').click();
  assert.equal(call.options.signal.aborted,true);
  assert.equal(h.node('planBtn').disabled,false);
  assert.equal(h.node('cancelPlanBtn').hidden,true);
  call.resolve({document:generatedDocument(),needsClarification:false});await planning;
  assert.equal(h.api.snapshot().pendingPlan,null);
  assert(h.node('statusMessage').textContent.includes('已取消'));
});

test('screw options submit the user choices to local geometry without changing the prompt',async()=>{
  const h=createHarness();h.node('commandInput').value='生成 M8x40 螺丝';h.node('screwOptionsBtn').click();
  assert.equal(h.node('screwOptions').hidden,false);
  h.node('screwSpec').value='10';h.node('screwMode').value='real';h.node('screwHand').value='left';h.node('screwExtent').value='partial';h.node('screwThreadLength').value='12';
  h.node('screwPitch').value='1.5';const planning=h.api.requestPlan(),call=h.pending('/api/screws/plan');
  assert(call);assert.equal(call.body.prompt,'生成 M8x40 螺丝');
  assert.equal(call.body.options.diameter,10);assert.equal(call.body.options.pitch,1.5);assert.equal(call.body.options.handedness,'left');assert.equal(call.body.options.threadLength,12);
  call.resolve({document:generatedDocument(),provider:'local',needsClarification:false,screwOptions:call.body.options});await planning;
  assert(h.node('planBadge').textContent.includes('真实螺纹'));
});

test('screw controls disable irrelevant fields and keep independent part drafts',()=>{
  const h=createHarness();h.node('screwOptionsBtn').click();h.node('screwLength').value='30';
  h.node('screwMode').value='simplified';h.node('screwMode').dispatchEvent({type:'change'});
  assert.equal(h.node('screwPitch').disabled,true);assert.equal(h.node('screwThreadLength').disabled,true);
  h.node('screwSpec').value='custom';h.node('screwSpec').dispatchEvent({type:'change'});assert.equal(h.node('screwDiameter').disabled,false);
  h.api.newDesign();assert.equal(h.node('screwOptions').hidden,true);assert.equal(h.node('screwLength').value,'');
  h.api.switchPart('part-1');assert.equal(h.node('screwOptions').hidden,false);assert.equal(h.node('screwLength').value,'30');assert.equal(h.node('screwMode').value,'simplified');
});

test('screw options refuse missing partial length and do not discard attached images',async()=>{
  const h=createHarness();h.node('screwOptionsBtn').click();h.node('screwExtent').value='partial';
  await h.api.requestPlan();assert.equal(h.calls.length,0);assert(h.node('referenceError').textContent.includes('螺纹长度'));
  await h.api.uploadReferenceImage(imageEvent());await h.api.requestPlan();assert.equal(h.calls.length,0);assert(h.node('referenceError').textContent.includes('参考图'));
});

test('planning timeout restores controls and leaves an actionable error',async()=>{
  const h=createHarness({honorAbort:true});h.node('commandInput').value='复杂螺丝';
  const planning=h.api.requestPlan();h.clock.advance(180000);await planning;
  assert.equal(h.node('planBtn').disabled,false);
  assert.equal(h.node('cancelPlanBtn').hidden,true);
  assert(h.node('referenceError').textContent.includes('180'));
});
function generatedDocument(width=140,label='自由孔板') {
  return {schemaVersion:'2.0',documentId:ids.document,name:label,units:'mm',tolerance:0.01,
    parameters:{plate_width:width,plate_depth:90,plate_height:12},outputId:'body',
    features:[{id:'body',op:'box',label,inputs:[],params:{width:'$plate_width',depth:'$plate_depth',height:'$plate_height'},suppressed:false}]};
}
function generatedResult(doc,marker='generated') {
  const result=resultFor(cadDocument(doc.parameters.plate_width),marker);result.document=clone(doc);result.featureStates=doc.features.map(f=>({id:f.id,state:'succeeded'}));return result;
}
async function completeGeneratedBuild(h,marker='generated') {
  await flush();const call=h.calls.filter(call=>call.path==='/api/jobs'&&!call.settled).at(-1);assert(call,'Expected generic job submission');call.resolve({id:marker,state:'succeeded',result:generatedResult(call.body.document,marker)});await flush();return call;
}
const imageEvent=(type='image/png',size=100,name='reference.png')=>({target:{value:name,files:[{type,size,name}]}});

test('empty first run does not construct a predefined part',async()=>{
  const h=createHarness();assert.equal(h.api.snapshot().state.features.length,0);assert.equal(h.api.snapshot().state.template,null);await h.api.buildWithBackend();assert.equal(h.calls.length,0);assert.equal(h.node('saveBtn').disabled,true);assert(h.node('pipelineText').textContent.includes('描述或参考图'));
});

test('main flow sends description to generation endpoint without template selection',async()=>{
  const h=createHarness();h.node('commandInput').value='140×90×12 孔板与中央凸台';
  const planning=h.api.requestPlan();const call=h.pending('/api/generate/plan');assert(call);
  assert.equal(call.body.provider,'auto');assert.equal(call.body.image,null);assert.equal(call.body.template,undefined);
  call.resolve({document:generatedDocument(),provider:'deepseek',needsClarification:false,questions:[],assumptions:[]});await planning;
  h.api.applyPlan();const build=await completeGeneratedBuild(h);assert.equal(build.body.document.outputId,'body');
  assert.equal(h.api.snapshot().state.genericDocument.parameters.plate_width,140);assert.equal(h.calls.filter(c=>c.path==='/api/plan').length,0);
});

test('image upload is forwarded together with description and can be removed',async()=>{
  const h=createHarness();await h.api.uploadReferenceImage(imageEvent());assert(h.node('referencePreview').classList.contains('show'));
  h.node('commandInput').value='按此图做，外宽 140 mm';h.node('providerSelect').value='deepseek';const planning=h.api.requestPlan();const call=h.pending('/api/generate/plan');assert.equal(call.body.image,'data:image/png;base64,dGVzdA==');
  call.resolve({document:null,provider:'deepseek',needsClarification:true,questions:['厚度是多少？']});await planning;
  h.api.removeReferenceImage();assert.equal(h.api.snapshot().referenceImageData,null);assert.equal(h.api.snapshot().pendingPlan,null);assert(!h.node('referencePreview').classList.contains('show'));
});

test('unsupported image and image over 8 MiB fail before any request',async()=>{
  const h=createHarness();await h.api.uploadReferenceImage(imageEvent('image/svg+xml'));assert(h.node('referenceError').textContent.includes('PNG'));assert.equal(h.api.snapshot().referenceImageData,null);
  await h.api.uploadReferenceImage(imageEvent('image/png',8*1024*1024+1));assert(h.node('referenceError').textContent.includes('8 MiB'));assert.equal(h.calls.length,0);
});

test('offline contour mode forwards image without claiming arbitrary photo reconstruction',async()=>{
  const h=createHarness();await h.api.uploadReferenceImage(imageEvent());h.node('providerSelect').value='local';h.node('commandInput').value='轮廓宽 140 mm、厚 12 mm';const planning=h.api.requestPlan();const call=h.pending('/api/generate/plan');assert.equal(call.body.provider,'local');assert.equal(call.body.image,'data:image/png;base64,dGVzdA==');call.resolve({document:null,provider:'local',needsClarification:true,questions:['请提供正视轮廓图']});await planning;assert(h.node('planNotes').textContent.includes('正视轮廓图'));
});

test('local contour evidence confirms the reference image was used',async()=>{
  const h=createHarness();await h.api.uploadReferenceImage(imageEvent());h.api.showPlan({document:generatedDocument(),provider:'local',needsClarification:false,imageEvidence:{pixelBounds:[5,5,125,85],processedWidth:130,processedHeight:90}});assert(h.node('planNotes').textContent.includes('根据参考图提取可见轮廓'));assert(!h.node('planNotes').textContent.includes('未参与'));
  h.api.showPlan({document:generatedDocument(),provider:'local',needsClarification:false,imageEvidence:{used:true,mode:'silhouette-extrusion'}});assert(h.node('planNotes').textContent.includes('平面拉伸件'));
});

test('clarification plan renders questions and assumptions as text and blocks execution',async()=>{
  const h=createHarness(),attack='<img src=x onerror=alert(1)>';h.api.showPlan({document:generatedDocument(),provider:'deepseek',needsClarification:true,questions:[attack],missingDimensions:[{field:'wall',question:'壁厚是多少？'}],assumptions:['暂按铝材加工'],parameters:[{field:'height',value:12,source:'inferred'}]});
  assert(h.node('planNotes').textContent.includes(attack));assert(h.node('planNotes').textContent.includes('壁厚'));assert(h.node('planNotes').textContent.includes('尺寸来源待核对'));assert.equal(h.node('applyPlanBtn').disabled,true);h.api.applyPlan();assert.equal(h.calls.length,0);assert.equal(h.dom.htmlSinkWrites.length,0);
});

test('complex plan keeps action footer outside scrolling content and labels only uncertain dimensions',async()=>{
  const planMarkup=html.slice(html.indexOf('<div class="plan-dock"'),html.indexOf('<div class="command-dock"'));
  assert(/id="actionList"><\/div><\/div><div class="plan-actions">/.test(planMarkup));assert(html.includes('.plan-dock.show~.command-dock{display:none}'));
  const h=createHarness();h.api.showPlan({document:generatedDocument(),needsClarification:false,parameters:[{field:'holeCutHeight',value:14,source:'derived'},{field:'plate_width',value:140,source:'description'},{field:'boss_height',value:18,source:'assumed'}]});
  assert.equal(h.node('applyPlanBtn').disabled,false);assert(!h.node('planNotes').textContent.includes('holeCutHeight'));assert(h.node('planNotes').textContent.includes('凸台高度'));assert(h.node('planNotes').textContent.includes('假设'));
});

test('generic parameter rebuild uses original graph and metadata instead of replanning a template',async()=>{
  const h=createHarness(),doc=generatedDocument(140,'客户孔板');doc.tolerance=.03;h.api.adoptDocument(doc);h.api.updateParam('plate_width','190');h.clock.advance(300);
  const call=await completeGeneratedBuild(h);assert.equal(call.body.document.parameters.plate_width,190);assert.equal(call.body.document.features[0].params.width,'$plate_width');assert.equal(call.body.document.documentId,doc.documentId);assert.equal(call.body.document.tolerance,.03);assert.equal(h.calls.filter(c=>c.path==='/api/plan').length,0);
  h.api.downloadState();assert.equal(JSON.parse(await h.downloads[0].text()).schemaVersion,'2.0');
});

test('generic inspector exposes referenced inputs and hides unused or derived metadata',async()=>{
  const h=createHarness(),doc=generatedDocument();doc.parameters.holeCount=4;doc.parameters.holeCutHeight=14;doc.parameters.derivedWidth=70;doc.features[0].params.position=['$derivedWidth',0,0];doc.parameterExpressions={derivedWidth:{op:'multiply',args:['$plate_width',0.5]}};h.api.adoptDocument(doc);h.api.renderAll();const inputs=h.node('paramGrid').querySelectorAll('input').map(node=>node.dataset.key);assert(inputs.includes('plate_width'));assert(!inputs.includes('holeCount'));assert(!inputs.includes('holeCutHeight'));assert(!inputs.includes('derivedWidth'));
});

test('derived coordinate exposes original input dependency without allowing direct computed edit',async()=>{
  const h=createHarness(),doc=generatedDocument();doc.parameters.offsetBase=8;doc.parameters.offsetDerived=16;doc.parameterExpressions={offsetDerived:{op:'multiply',args:['$offsetBase',2]}};doc.features[0].params.position=['$offsetDerived',0,0];h.api.adoptDocument(doc);h.api.renderAll();const inputs=h.node('paramGrid').querySelectorAll('input').map(node=>node.dataset.key);assert(inputs.includes('offsetBase'));assert(!inputs.includes('offsetDerived'));h.api.updateParam('offsetDerived','999');assert.equal(h.api.snapshot().state.genericDocument.parameters.offsetDerived,16);assert.equal(h.calls.length,0);
});

test('sampled contour dimensions remain visibly read-only after save and reopen',async()=>{
  const h=createHarness(),doc=generatedDocument();doc.parameters.profile_width=140;doc.readOnlyParameters=['profile_width'];h.api.adoptDocument(doc);const building=h.api.buildWithBackend({document:doc});await completeGeneratedBuild(h);await building;h.api.downloadState();const saved=JSON.parse(await h.downloads[0].text());assert.deepEqual(saved.readOnlyParameters,['profile_width']);
  const opening=h.api.openDesign(fileEvent(saved));await flush();h.pending('/api/document/validate').resolve({valid:true,document:saved});await opening;await completeGeneratedBuild(h);h.api.renderAll();const input=h.node('paramGrid').querySelectorAll('input').find(n=>n.dataset.key==='profile_width');assert(input);assert.equal(input.readOnly,true);assert.equal(input.getAttribute('aria-readonly'),'true');assert(h.node('paramGrid').textContent.includes('修改描述后重新生成'));h.api.updateParam('profile_width','200');assert.equal(h.api.snapshot().state.genericDocument.parameters.profile_width,140);
});

test('generic undo and redo rebuild original dimensions and graph',async()=>{
  const h=createHarness();h.api.adoptDocument(generatedDocument());h.api.updateParam('plate_width','180');h.clock.advance(300);await completeGeneratedBuild(h);
  h.api.undo();h.clock.advance(300);const back=await completeGeneratedBuild(h);assert.equal(back.body.document.parameters.plate_width,140);
  h.api.redo();h.clock.advance(300);const forward=await completeGeneratedBuild(h);assert.equal(forward.body.document.parameters.plate_width,180);assert.equal(forward.body.document.features[0].id,'body');
});

test('late generated plan cannot reopen after new design clears input',async()=>{
  const h=createHarness();h.node('commandInput').value='旧计划';const planning=h.api.requestPlan();const old=h.pending('/api/generate/plan');h.api.newDesign();old.resolve({document:generatedDocument(),needsClarification:false});await planning;
  assert.equal(h.api.snapshot().pendingPlan,null);assert.equal(h.api.snapshot().state.features.length,0);assert.equal(h.node('commandInput').value,'');assert(!h.node('planDock').classList.contains('show'));
});

test('generation request timeout remains pending for long AI work then permits retry',async()=>{
  const h=createHarness({honorAbort:true});h.node('commandInput').value='新零件';const planning=h.api.requestPlan();h.clock.advance(15000);await flush();assert.equal(h.node('planBtn').disabled,true);h.clock.advance(165000);await planning;assert.equal(h.node('planBtn').disabled,false);assert(h.node('statusMessage').textContent.includes('180 秒'));
});

test('successful generation after provider failure clears previous error and toast',async()=>{
  const h=createHarness();h.node('commandInput').value='新孔板';h.node('providerSelect').value='deepseek';const failure=h.api.requestPlan();h.pending('/api/generate/plan').resolve({message:'模型输出无效'},422);await failure;assert(h.node('referenceError').textContent.includes('模型输出无效'));assert(h.node('toast').classList.contains('show'));
  h.node('providerSelect').value='local';const retry=h.api.requestPlan();assert.equal(h.node('referenceError').textContent,'');assert(!h.node('toast').classList.contains('show'));h.pending('/api/generate/plan').resolve({document:generatedDocument(),provider:'local',needsClarification:false});await retry;assert.equal(h.node('referenceError').textContent,'');assert(!h.node('statusMessage').textContent.includes('输出无效'));h.api.applyPlan();await completeGeneratedBuild(h);assert.equal(h.node('referenceError').textContent,'');
});

test('DeepSeek configuration produces an honest cloud disclosure for image upload',async()=>{
  const h=createHarness();const loading=h.api.loadGenerationConfig();h.pending('/api/generation/config').resolve({defaultProvider:'deepseek',providers:{deepseek:{available:true,supportsImages:true},local:{available:true}}});await loading;
  await h.api.uploadReferenceImage(imageEvent());assert(h.node('providerSelect').title.includes('发送到 DeepSeek'));h.node('providerSelect').value='local';h.api.renderGenerationSource();assert(h.node('providerSelect').title.includes('无法还原任意照片'));
});

test('DeepSeek connection clears password input immediately and stores no browser secret',async()=>{
  assert(/id="deepseekKey" type="password" autocomplete="off"/.test(html));assert.equal(/localStorage|sessionStorage|indexedDB/.test(originalScript),false);
  const h=createHarness();h.api.toggleModelConnection(true);h.node('deepseekKey').value='sk-unit-secret';h.node('deepseekModel').value='deepseek-flash';
  const saving=h.api.saveModelConnection();const call=h.pending('/api/generation/config');assert.equal(call.options.method,'POST');assert.equal(call.body.apiKey,'sk-unit-secret');assert.equal(h.node('deepseekKey').value,'');
  call.resolve({configured:true});await flush();const refresh=h.pending('/api/generation/config');assert.equal(refresh.options.method,undefined);refresh.resolve({defaultProvider:'deepseek',providers:{deepseek:{available:true,model:'deepseek-flash'},local:{available:true}}});await saving;
  assert.equal(h.node('deepseekKey').value,'');assert.equal(h.node('providerSelect').value,'deepseek');assert(!h.node('modelConnection').classList.contains('show'));assert(!JSON.stringify(h.api.snapshot()).includes('sk-unit-secret'));
});

test('failed DeepSeek settings keep password empty and show recovery text',async()=>{
  const h=createHarness();h.api.toggleModelConnection(true);h.node('deepseekKey').value='sk-unit-secret';const saving=h.api.saveModelConnection();h.pending('/api/generation/config').resolve({message:'本地服务拒绝设置'},422);await saving;assert.equal(h.node('deepseekKey').value,'');assert(h.node('modelConnectionMessage').textContent.includes('拒绝设置'));assert.equal(h.node('saveModelBtn').disabled,false);
});

test('generated jobs poll until completed and show a cancellable computing state',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend({document:doc});h.pending('/api/jobs').resolve({id:'job_one',state:'running',result:null});await flush();assert.equal(h.node('cancelBuildBtn').style.display,'inline-flex');assert(h.node('pipelineText').textContent.includes('可取消'));
  h.clock.advance(500);await flush();h.pending('/api/jobs/job_one').resolve({id:'job_one',state:'succeeded',result:generatedResult(doc)});await building;assert.equal(h.api.snapshot().buildResult.id,'generated');assert.equal(h.node('cancelBuildBtn').style.display,'none');
});

test('selection edit keeps the last successful mesh visible until atomic replacement',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);
  const first=h.api.buildWithBackend({document:doc});await completeGeneratedBuild(h,'before-edit');await first;
  const candidate=generatedDocument(145);const editing=h.api.buildWithBackend({_selectionEdit:true,document:candidate});
  await flush();
  assert.equal(h.api.snapshot().buildBusy,true);
  assert.equal(h.api.snapshot().buildResult.id,'before-edit');
  const call=h.pending('/api/build');assert(call,'Expected selection edit to use the in-process build endpoint');
  call.resolve(generatedResult(candidate,'after-edit'));await editing;
  assert.equal(h.api.snapshot().buildResult.id,'after-edit');
  assert.equal(h.api.snapshot().buildBusy,false);
});

test('cancel generated job terminates its server job and ignores subsequent state',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend({document:doc});h.pending('/api/jobs').resolve({id:'job_cancel',state:'running',result:null});await flush();h.api.cancelBuild();const cancel=h.pending('/api/jobs/job_cancel/cancel');assert(cancel);cancel.resolve({id:'job_cancel',state:'cancelled'});h.clock.advance(500);await building;assert.equal(h.api.snapshot().buildResult,null);assert.equal(h.node('saveBtn').disabled,true);assert(h.node('statusMessage').textContent.includes('取消'));
});

test('late accepted job is immediately cancelled after a new design invalidates submission',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend({document:doc});const submission=h.pending('/api/jobs');h.api.newDesign();submission.resolve({id:'job_late',state:'queued',result:null});await building;assert(h.pending('/api/jobs/job_late/cancel'));assert.equal(h.api.snapshot().state.features.length,0);assert.equal(h.api.snapshot().buildResult,null);
});

test('repeated build clicks do not create duplicate generated jobs',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const first=h.api.buildWithBackend({document:doc});await h.api.buildWithBackend({document:doc});assert.equal(h.calls.filter(c=>c.path==='/api/jobs').length,1);await completeGeneratedBuild(h);await first;
});

test('generic request timeout reports failure and requests process cancellation',async()=>{
  const h=createHarness({honorAbort:true}),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend({document:doc});h.pending('/api/jobs').resolve({id:'job_timeout',state:'queued',result:null});await flush();h.clock.advance(75000);await building;assert(h.pending('/api/jobs/job_timeout/cancel'));assert.equal(h.api.snapshot().buildBusy,false);assert(h.api.snapshot().buildError.message.includes('75 秒'));assert.equal(h.node('saveBtn').disabled,true);assert.equal(h.node('cancelBuildBtn').style.display,'none');
});

function failedGenerated(doc,code='CUT_NO_EFFECT') {const result=generatedResult(doc,'failed');result.status='error';result.stats.valid=false;result.files={};result.diagnostics=[{severity:'error',code,featureId:'body',operation:'cut',message:'工具坐标没有穿过输入零件',suggestion:'统一参考坐标原点'}];result.featureStates=[{id:'body',state:'failed'}];return result;}
function repairPlan(doc,provider='deepseek',image=null) {return {document:doc,provider,needsClarification:false,_allowKernelRepair:true,_generationInput:{prompt:'原始孔板要求 140×90×12 mm',image,provider}};}

test('first cloud execution repairs real kernel failure once using immutable original context',async()=>{
  const h=createHarness(),doc=generatedDocument(),image='data:image/png;base64,b3JpZ2luYWw=';h.api.adoptDocument(doc);const building=h.api.buildWithBackend(repairPlan(doc,'deepseek',image));h.pending('/api/jobs').resolve({id:'failed_first',state:'failed',result:failedGenerated(doc)});await flush();const repair=h.pending('/api/generate/repair');assert(repair);assert.equal(repair.body.image,image);assert.equal(repair.body.prompt,'原始孔板要求 140×90×12 mm');assert.equal(repair.body.diagnostics[0].code,'CUT_NO_EFFECT');assert(h.node('pipelineText').textContent.includes('1/1'));
  const fixed=generatedDocument(150);repair.resolve({document:fixed,provider:'deepseek',needsClarification:false});await flush();h.pending('/api/document/validate').resolve({valid:true,document:fixed});await flush();await completeGeneratedBuild(h,'fixed');await building;assert.equal(h.api.snapshot().buildResult.id,'fixed');assert.equal(h.api.snapshot().currentDocument.parameters.plate_width,150);assert.equal(h.calls.filter(c=>c.path==='/api/generate/repair').length,1);assert(h.node('pipelineText').textContent.includes('一次内核反馈修复'));
});

test('text-only cloud repair is allowed but repeated kernel failure never loops',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend(repairPlan(doc,'openai'));h.pending('/api/jobs').resolve({id:'first',state:'failed',result:failedGenerated(doc)});await flush();const repair=h.pending('/api/generate/repair');assert.equal(repair.body.image,null);repair.resolve({document:doc,needsClarification:false});await flush();h.pending('/api/document/validate').resolve({valid:true,document:doc});await flush();h.pending('/api/jobs').resolve({id:'second',state:'failed',result:failedGenerated(doc)});await building;assert.equal(h.calls.filter(c=>c.path==='/api/generate/repair').length,1);assert.equal(h.api.snapshot().buildResult,null);assert(h.api.snapshot().buildError);
});

test('automatic repair preserves assumptions and hostile warning text in inspector',async()=>{
  const h=createHarness(),doc=generatedDocument(),hostile='<img src=x onerror=alert(1)>';h.api.adoptDocument(doc);const building=h.api.buildWithBackend(repairPlan(doc));h.pending('/api/jobs').resolve({id:'first',state:'failed',result:failedGenerated(doc)});await flush();h.pending('/api/generate/repair').resolve({document:doc,needsClarification:false,assumptions:['孔与凸台采用同一个坐标原点'],warnings:[hostile],parameters:[{field:'boss_height',value:18,source:'assumed'}]});await flush();h.pending('/api/document/validate').resolve({valid:true,document:doc});await flush();await completeGeneratedBuild(h,'fixed');await building;const text=h.node('modelReview').textContent;assert(text.includes('孔与凸台'));assert(text.includes(hostile));assert(text.includes('凸台高度'));assert(text.includes('实体有效仅表示几何'));assert.equal(h.node('modelReview').querySelectorAll('img').length,0);assert.equal(h.dom.htmlSinkWrites.length,0);
});

test('repair clarification questions stop rebuilding and preserve blocked execution',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend(repairPlan(doc));h.pending('/api/jobs').resolve({id:'first',state:'failed',result:failedGenerated(doc)});await flush();h.pending('/api/generate/repair').resolve({document:null,needsClarification:true,questions:['孔中心相对哪条边测量？']});await building;assert.equal(h.api.snapshot().buildBusy,false);assert(h.node('planNotes').textContent.includes('哪条边'));assert.equal(h.node('applyPlanBtn').disabled,true);assert.equal(h.calls.filter(c=>c.path==='/api/jobs').length,1);assert.equal(h.node('saveBtn').disabled,true);
});

test('local and manually opened documents never trigger cloud kernel repair',async()=>{
  for(const provider of ['local',null]){const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const plan=provider?repairPlan(doc,provider):{document:doc};const building=h.api.buildWithBackend(plan);h.pending('/api/jobs').resolve({id:'failure',state:'failed',result:failedGenerated(doc)});await building;assert.equal(h.calls.filter(c=>c.path==='/api/generate/repair').length,0);}
});

test('worker timeout and model errors never trigger geometry repair',async()=>{
  for(const code of ['JOB_TIMEOUT','MODEL_AUTH_FAILED','BUILD_FAILED']){const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend(repairPlan(doc));h.pending('/api/jobs').resolve({id:'failure',state:'failed',result:failedGenerated(doc,code)});await building;assert.equal(h.calls.filter(c=>c.path==='/api/generate/repair').length,0);}
});

test('new part keeps built geometry, export links and editable parameters of previous part',async()=>{
  const h=createHarness(),doc=generatedDocument(140,'安装底板');
  h.api.adoptDocument(doc);const building=h.api.buildWithBackend({document:doc});
  const result=generatedResult(doc,'plate');result.files={step:'/api/export/plate?format=step'};
  h.pending('/api/jobs').resolve({id:'plate',state:'succeeded',result});await building;
  h.node('commandInput').value='原始底板描述';h.api.newDesign();
  assert.equal(h.api.snapshot().parts.length,2);assert.equal(h.api.snapshot().buildResult,null);
  assert.equal(h.node('saveBtn').disabled,true);assert.equal(h.node('exportLinks').children.length,0);
  h.api.switchPart('part-1');assert.equal(h.api.snapshot().state.name,'安装底板');
  assert.equal(h.api.snapshot().state.model.plate_width,140);assert.equal(h.api.snapshot().buildResult.id,'plate');
  assert.equal(h.node('commandInput').value,'原始底板描述');assert.equal(h.node('saveBtn').disabled,false);
  assert.equal(h.node('exportLinks').children[0].href,'http://127.0.0.1:8000/api/export/plate?format=step');
});

test('opening two copies creates independent directory entries and selects features in the correct part',async()=>{
  const h=createHarness(),first=generatedDocument(140,'底板'),second=generatedDocument(80,'滑块');
  for(const doc of [first,second]){const opening=h.api.openDesign(fileEvent(doc));await flush();h.pending('/api/document/validate').resolve({valid:true,document:doc});await opening;await completeGeneratedBuild(h,doc.name);}
  assert.equal(h.api.snapshot().parts.length,2);assert.equal(h.api.snapshot().activePartId,'part-2');
  const firstFeature=h.node('featureTree').querySelectorAll('.tree-node').find(node=>node.dataset.partId==='part-1'&&node.dataset.id==='body');
  firstFeature.click();assert.equal(h.api.snapshot().activePartId,'part-1');assert.equal(h.api.snapshot().state.selected,'body');
  assert.equal(h.api.snapshot().buildResult.id,'底板');assert.equal(h.api.snapshot().state.model.plate_width,140);
  assert(h.node('paramGrid').querySelectorAll('input').some(input=>input.value===140));
  const selected=h.node('featureTree').querySelectorAll('.tree-node').filter(node=>node.getAttribute('aria-pressed')==='true');
  assert.equal(selected.length,1);assert.equal(selected[0].dataset.partId,'part-1');
});

test('part histories stay independent across parameter edits, switches and undo',async()=>{
  const h=createHarness(),first=generatedDocument(140,'底板'),second=generatedDocument(80,'滑块');
  h.api.adoptDocument(first);let building=h.api.buildWithBackend({document:first});await completeGeneratedBuild(h,'first');await building;
  h.api.updateParam('plate_width','160');h.clock.advance(300);await completeGeneratedBuild(h,'edited');
  h.api.newDesign();h.api.adoptDocument(second);building=h.api.buildWithBackend({document:second});await completeGeneratedBuild(h,'second');await building;
  assert.equal(h.api.snapshot().past.length,0);h.api.switchPart('part-1');assert.equal(h.api.snapshot().past.length,1);
  h.api.undo();h.clock.advance(300);await completeGeneratedBuild(h,'undo');assert.equal(h.api.snapshot().state.model.plate_width,140);
  h.api.switchPart('part-2');assert.equal(h.api.snapshot().state.model.plate_width,80);assert.equal(h.api.snapshot().past.length,0);assert.equal(h.api.snapshot().buildResult.id,'second');
  h.api.switchPart('part-1');h.api.redo();h.clock.advance(300);await completeGeneratedBuild(h,'redo');assert.equal(h.api.snapshot().state.model.plate_width,160);
});

test('reference image, draft prompt and unbuilt plan return with their own part',async()=>{
  const h=createHarness();h.node('commandInput').value='图片零件描述';await h.api.uploadReferenceImage(imageEvent());
  h.api.showPlan({prompt:'图片零件描述',document:generatedDocument(),needsClarification:false});h.api.newDesign();
  assert.equal(h.api.snapshot().parts.length,2);assert.equal(h.api.snapshot().referenceImageData,null);
  h.node('commandInput').value='第二个零件';h.api.switchPart('part-1');
  assert.equal(h.node('commandInput').value,'图片零件描述');assert(h.api.snapshot().referenceImageData.startsWith('data:image/png'));
  assert(h.node('referencePreview').classList.contains('show'));assert(h.node('planDock').classList.contains('show'));assert.equal(h.node('applyPlanBtn').disabled,false);
  h.api.switchPart('part-2');assert.equal(h.node('commandInput').value,'第二个零件');assert.equal(h.api.snapshot().referenceImageData,null);assert(!h.node('planDock').classList.contains('show'));
});

test('per-part expansion and expand-all leave selection and model unchanged',async()=>{
  const h=createHarness();h.api.adoptDocument(generatedDocument());h.api.renderAll();h.api.newDesign();
  h.api.togglePart('part-1');assert.equal(h.api.snapshot().activePartId,'part-2');
  assert.equal(h.node('featureTree').querySelectorAll('.part-features')[0].hidden,true);
  h.api.toggleAllParts();assert(h.api.snapshot().parts.every(part=>!part.expanded));
  h.api.toggleAllParts();assert(h.api.snapshot().parts.every(part=>part.expanded));assert.equal(h.api.snapshot().state.features.length,0);
});

test('switching during kernel work cancels the job and rejects late geometry for another part',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);h.api.renderAll();h.api.newDesign();
  h.api.adoptDocument(generatedDocument(80,'第二零件'));const building=h.api.buildWithBackend({document:generatedDocument(80,'第二零件')});
  h.pending('/api/jobs').resolve({id:'slow',state:'running',result:null});await flush();h.clock.advance(500);await flush();
  const poll=h.pending('/api/jobs/slow');assert(poll);h.api.switchPart('part-1');assert(h.pending('/api/jobs/slow/cancel'));
  poll.resolve({id:'slow',state:'succeeded',result:generatedResult(generatedDocument(80),'late')});await building;
  assert.equal(h.api.snapshot().state.model.plate_width,140);assert.equal(h.api.snapshot().buildResult,null);
  h.api.switchPart('part-2');assert.equal(h.api.snapshot().buildResult,null);assert(h.api.snapshot().buildError.message.includes('取消'));assert.equal(h.node('saveBtn').disabled,true);
});

test('switching cancels unsent parameter rebuild without rebuilding the newly selected part',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);h.api.renderAll();h.api.newDesign();
  h.api.adoptDocument(generatedDocument(80));h.api.renderAll();h.api.switchPart('part-1');
  h.api.updateParam('plate_width','160');h.api.switchPart('part-2');h.clock.advance(300);await flush();assert.equal(h.calls.length,0);
  h.api.switchPart('part-1');assert.equal(h.api.snapshot().state.model.plate_width,160);assert.equal(h.api.snapshot().buildResult,null);assert.equal(h.node('saveBtn').disabled,true);
});

test('late model and open validation cannot replace a switched part',async()=>{
  const h=createHarness();h.api.adoptDocument(generatedDocument());h.api.renderAll();h.api.newDesign();h.node('commandInput').value='待生成的第二零件';
  const planning=h.api.requestPlan(),latePlan=h.pending('/api/generate/plan');h.api.switchPart('part-1');
  latePlan.resolve({document:generatedDocument(200),needsClarification:false});await planning;
  assert.equal(h.api.snapshot().state.model.plate_width,140);assert.equal(h.api.snapshot().pendingPlan,null);
  const opening=h.api.openDesign(fileEvent(generatedDocument(300)));await flush();const validation=h.pending('/api/document/validate');h.api.switchPart('part-2');
  validation.resolve({valid:true,document:generatedDocument(300)});await opening;assert.equal(h.api.snapshot().parts.length,2);assert.equal(h.api.snapshot().state.features.length,0);
});

test('failed feature status in inactive part stays local and labels remain safe text',async()=>{
  const h=createHarness(),doc=generatedDocument(140,'<script>catalogAttack()</script>');h.api.adoptDocument(doc);
  const building=h.api.buildWithBackend({document:doc});h.pending('/api/jobs').resolve({id:'failed',state:'failed',result:failedGenerated(doc)});await building;
  h.api.newDesign();const bad=h.node('featureTree').querySelectorAll('.tree-node').find(node=>node.dataset.partId==='part-1'&&node.dataset.id==='body-1');
  assert.equal(bad.dataset.state,'failed');assert(h.node('featureTree').textContent.includes(doc.name));assert.equal(h.dom.htmlSinkWrites.length,0);
  assert.equal(h.api.snapshot().buildError,null);h.api.switchPart('part-1');assert(h.api.snapshot().buildError);assert.equal(h.node('exportLinks').children.length,0);
});

test('new generation aborts in-flight repair and ignores a late repair response',async()=>{
  const h=createHarness(),doc=generatedDocument();h.api.adoptDocument(doc);const building=h.api.buildWithBackend(repairPlan(doc));h.pending('/api/jobs').resolve({id:'first',state:'failed',result:failedGenerated(doc)});await flush();const stale=h.pending('/api/generate/repair');h.node('commandInput').value='新的零件 80×50×20 mm';const planning=h.api.requestPlan();assert.equal(stale.options.signal.aborted,true);stale.resolve({document:generatedDocument(200),needsClarification:false});await building;assert.equal(h.calls.filter(c=>c.path==='/api/document/validate').length,0);h.pending('/api/generate/plan').resolve({document:generatedDocument(80),provider:'local',needsClarification:false});await planning;assert.equal(h.api.snapshot().pendingPlan.document.parameters.plate_width,80);
});

function smoothLibraryScrew(){
  return {...generatedDocument(),name:'ISO 4762 M8（简化光杆）',parameters:{nominalDiameter:8,nominalLength:16,threadPitch:1.25,headHeight:8,headDiameter:13.27},outputId:'std_body',features:[
    {id:'std_shaft',op:'cylinder',params:{diameter:'$nominalDiameter',height:'$nominalLength'},inputs:[],suppressed:false},
    {id:'std_head',op:'cylinder',params:{diameter:'$headDiameter',height:'$headHeight',position:[0,0,'$nominalLength']},inputs:[],suppressed:false},
    {id:'std_body',op:'union',params:{},inputs:['std_shaft','std_head'],suppressed:false}]};
}
function threadedLibraryScrew(doc){const result=clone(doc);result.name=result.name.replace('简化光杆','真实牙');result.features.find(f=>f.id==='std_body').inputs[0]='std_thread';result.features.splice(1,0,{id:'std_thread',op:'external_thread',params:{diameter:'$nominalDiameter',pitch:'$threadPitch',length:'$nominalLength',handedness:'right'},inputs:['std_shaft'],suppressed:false});return result;}
test('existing smooth standard screw gets real geometry in the same part and can undo',async()=>{
  const h=createHarness(),doc=smoothLibraryScrew();h.api.adoptDocument(doc);await h.api.renderAll();assert(h.node('paramGrid').textContent.includes('生成真实外螺纹'));
  const work=h.api.addCurrentLibraryThread();const call=h.pending('/api/library/thread');assert(call);assert.equal(call.body.document.documentId,doc.documentId);
  await h.api.addCurrentLibraryThread();assert.equal(h.calls.filter(c=>c.path==='/api/library/thread').length,1);
  call.resolve({document:threadedLibraryScrew(doc),warnings:['近似真实牙型']});await flush();await completeGeneratedBuild(h);await work;
  assert.equal(h.api.snapshot().parts.length,1);assert(h.api.snapshot().currentDocument.features.some(f=>f.op==='external_thread'));
  assert.equal(h.api.snapshot().currentDocument.documentId,doc.documentId);
  h.api.undo();h.clock.advance(300);await completeGeneratedBuild(h);assert(!h.api.snapshot().currentDocument.features.some(f=>f.op==='external_thread'));
});
test('rejected thread conversion keeps the original geometry and gives a reason',async()=>{
  const h=createHarness(),doc=smoothLibraryScrew();h.api.adoptDocument(doc);const building=h.api.buildWithBackend({document:doc});await completeGeneratedBuild(h,'smooth');await building;
  const before=h.api.snapshot();const work=h.api.addCurrentLibraryThread();h.pending('/api/library/thread').resolve({detail:'真实螺纹超过 64 圈'},422);await work;
  assert.equal(h.api.snapshot().buildResult.id,before.buildResult.id);assert.equal(h.api.snapshot().past.length,before.past.length);assert(h.node('statusMessage').textContent.includes('64'));
});
test('late thread conversion cannot alter another part or an edited document',async()=>{
  const h=createHarness(),doc=smoothLibraryScrew();h.api.adoptDocument(doc);const work=h.api.addCurrentLibraryThread();const call=h.pending('/api/library/thread');h.api.newDesign();call.resolve({document:threadedLibraryScrew(doc),warnings:[]});await work;
  assert.equal(h.api.snapshot().state.features.length,0);assert.equal(h.calls.filter(c=>c.path==='/api/jobs').length,0);
  h.api.switchPart('part-1');const second=h.api.addCurrentLibraryThread(),late=h.pending('/api/library/thread');h.api.updateParam('nominalLength','20');late.resolve({document:threadedLibraryScrew(doc),warnings:[]});await second;
  assert.equal(h.api.snapshot().state.genericDocument.parameters.nominalLength,20);assert(!h.api.snapshot().state.genericDocument.features.some(f=>f.op==='external_thread'));
});

module.exports = {createHarness, flush, generatedDocument, completeGeneratedBuild, fileEvent};
if(require.main===module)(async()=>{
  const started=Date.now(),results=[];
  for(const {name,run} of cases){try{await run();results.push({name,status:'passed'});process.stdout.write('PASS '+name+'\n');}catch(error){results.push({name,status:'failed',error:error.message,stack:error.stack});process.stdout.write('FAIL '+name+': '+error.message+'\n');}}
  const failed=results.filter(r=>r.status==='failed').length;const report={suite:'Aegis generated CAD UI behavior',source:'index.html',sourceSha256:crypto.createHash('sha256').update(html).digest('hex'),generatedAt:new Date().toISOString(),total:results.length,passed:results.length-failed,failed,durationMs:Date.now()-started,limitations:['Minimal DOM; does not test actual WebGL, browser layout, image decode, or CAD kernel'],results};
  fs.mkdirSync(path.dirname(reportPath),{recursive:true});fs.writeFileSync(reportPath,JSON.stringify(report,null,2)+'\n');process.stdout.write(report.passed+'/'+report.total+' passed\n');process.exitCode=failed?1:0;
})().catch(error=>{console.error(error);process.exitCode=1;});

