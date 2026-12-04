'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {createHarness,flush,fileEvent,generatedDocument}=require('./frontend_generated_regression.cjs');
const cases=[];
const test=(name,run)=>cases.push({name,run});
const copy=x=>JSON.parse(JSON.stringify(x));
const source=h=>copy(h.api.snapshot().currentSketchWorkspace);
const sketch=h=>source(h).sketches[0];
function response(sk,status='under_constrained',dof=3){const out=copy(sk);out.solver={status,degreesOfFreedom:dof,residual:0,iterations:1,version:'b-stage-solver-1',failedConstraintIds:[],redundantConstraintIds:[]};return {sketch:out,status,diagnostics:[]};}
async function edit(h,command){const pending=h.api.editSketchCommand(command),call=h.pending('/api/parametric/sketch/edit');const next=copy(call.body.sketch);if(command.kind==='update_entity')next.entities.find(e=>e.id===command.entityId).geometry=copy(command.geometry);if(command.kind==='add_constraint')next.constraints.push(copy(command.constraint));if(command.kind==='delete_constraint')next.constraints=next.constraints.filter(c=>c.id!==command.constraintId);call.resolve({valid:true,sketch:next});await pending;}

test('empty workbench can create standalone sketch without a solid document or template',async()=>{
  const h=createHarness();h.api.renderAll();assert(h.node('solveSketchBtn').disabled);h.api.createSketchEditor();
  assert.equal(source(h).schemaVersion,'sketch-1.0');assert.equal(h.api.snapshot().currentDocument,null);assert.equal(h.api.snapshot().state.genericDocument,undefined);assert.equal(h.calls.length,0);
  assert(!h.node('solveSketchBtn').disabled);assert(h.node('sketchCanvasPanel').classList.contains('show'));assert(h.node('moreBtn').disabled);await h.api.buildWithBackend();assert.equal(h.calls.length,0);
});
test('all four entity kinds and rectangle keep stable UUIDs across undo redo and save',async()=>{
  const h=createHarness();h.api.createSketchEditor();['line','circle','arc','point'].forEach(kind=>h.api.appendSketchEntity(kind));h.api.appendSketchRectangle();const saved=source(h);assert.equal(sketch(h).entities.length,8);assert.equal(sketch(h).constraints.length,8);const ids=sketch(h).entities.map(e=>e.id);assert.equal(new Set(ids).size,8);
  h.api.undo();assert.equal(sketch(h).entities.length,4);h.api.redo();assert.deepEqual(sketch(h).entities.map(e=>e.id),ids);h.api.saveSketchWorkspace();assert.deepEqual(JSON.parse(await h.downloads[0].text()),source(h));assert.equal(h.calls.length,0);assert.equal(saved.documentId,source(h).documentId);
});
test('valid editor change clears previous solver result and is undoable',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');const id=sketch(h).entities[0].id;const solving=h.api.solveSketchEditor();h.pending('/api/parametric/sketch/solve').resolve(response(sketch(h),'solved',0));await solving;assert.equal(sketch(h).solver.status,'solved');
  await edit(h,{kind:'update_entity',entityId:id,geometry:{start:[0,0],end:[60,8]}});assert.equal(sketch(h).solver.status,'not_solved');assert.equal(sketch(h).solver.residual,null);h.api.undo();assert.equal(sketch(h).solver.status,'solved');assert.equal(sketch(h).entities[0].geometry.end[0],40);h.api.redo();assert.equal(sketch(h).entities[0].geometry.end[0],60);
});
test('constraint add delete and redo keep constraint ID without building solids',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');const id=sketch(h).entities[0].id,cid=require('node:crypto').randomUUID();await edit(h,{kind:'add_constraint',constraint:{id:cid,kind:'horizontal',entities:[id]}});assert.equal(sketch(h).constraints[0].id,cid);await edit(h,{kind:'delete_constraint',constraintId:cid});assert.equal(sketch(h).constraints.length,0);h.api.undo();assert.equal(sketch(h).constraints[0].id,cid);h.api.redo();assert.equal(sketch(h).constraints.length,0);assert(h.calls.every(c=>c.path.startsWith('/api/parametric/sketch/')));
});
test('inconsistent solve preserves source geometry and exposes conflict without deleting constraints',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('circle');const before=sketch(h),solving=h.api.solveSketchEditor(),result=response(before,'inconsistent',2);result.sketch.entities[0].geometry.radius=999;result.sketch.solver.failedConstraintIds=['invalid-mark'];h.pending('/api/parametric/sketch/solve').resolve(result);await solving;
  assert.deepEqual(sketch(h).entities,before.entities);assert.deepEqual(sketch(h).constraints,before.constraints);assert.equal(sketch(h).solver.status,'inconsistent');assert(h.node('sketchStatus').textContent.includes('原始几何已保留'));assert(!h.node('solveSketchBtn').disabled);
});
test('solve is single flight and late result cannot write into another part',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');const first=sketch(h),solving=h.api.solveSketchEditor(),call=h.pending('/api/parametric/sketch/solve');await h.api.solveSketchEditor();assert.equal(h.calls.length,1);h.api.newDesign();h.api.createSketchEditor();h.api.appendSketchEntity('circle');const second=sketch(h);assert(call.options.signal.aborted);call.resolve(response(first,'solved',0));await solving;assert.deepEqual(sketch(h),second);h.api.switchPart('part-1');assert.equal(sketch(h).solver.status,'not_solved');assert.equal(sketch(h).entities[0].kind,'line');
});
test('switching part cancels validation and restores its independent sketch and history',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');const id=sketch(h).entities[0].id,pending=h.api.editSketchCommand({kind:'update_entity',entityId:id,geometry:{start:[0,0],end:[100,0]}}),call=h.pending('/api/parametric/sketch/edit');h.api.newDesign();h.api.createSketchEditor();h.api.appendSketchEntity('circle');call.resolve({valid:true,sketch:{...copy(call.body.sketch),entities:[]}});await pending;assert.equal(sketch(h).entities[0].kind,'circle');h.api.switchPart('part-1');assert.equal(sketch(h).entities[0].geometry.end[0],40);h.api.undo();assert.equal(sketch(h).entities.length,0);h.api.switchPart('part-2');assert.equal(sketch(h).entities.length,1);
});
test('saved workspace opens with stable IDs and never submits an empty solid',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');h.api.saveSketchWorkspace();const saved=JSON.parse(await h.downloads[0].text());const opening=h.api.openSketchWorkspace(fileEvent(saved));await flush();h.pending('/api/parametric/sketch/workspace/validate').resolve({valid:true,workspace:saved});await opening;assert.deepEqual(source(h),saved);assert.equal(h.api.snapshot().currentDocument,null);assert.equal(h.api.snapshot().state.genericDocument,undefined);assert.equal(h.api.snapshot().parts.length,2);await h.api.buildWithBackend();assert.equal(h.calls.filter(c=>c.path==='/api/jobs'||c.path==='/api/plan').length,0);
});
test('late opened workspace cannot replace newer selected part',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');const saved=source(h),opening=h.api.openSketchWorkspace(fileEvent(saved));await flush();const call=h.pending('/api/parametric/sketch/workspace/validate');h.api.newDesign();h.api.createSketchEditor();h.api.appendSketchEntity('circle');const second=source(h);call.resolve({valid:true,workspace:saved});await opening;assert.deepEqual(source(h),second);assert.equal(h.api.snapshot().parts.length,2);
});
test('failed validation leaves IDs geometry and history intact',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');const before=source(h),history=h.api.snapshot().past.length,pending=h.api.editSketchCommand({kind:'update_entity',entityId:sketch(h).entities[0].id,geometry:{start:[0,0],end:[0,0]}});h.pending('/api/parametric/sketch/edit').resolve({diagnostics:[{message:'草图实体无效'}]},422);await pending;assert.deepEqual(source(h),before);assert.equal(h.api.snapshot().past.length,history);assert(h.node('sketchStatus').textContent.includes('编辑未提交'));
});
test('parameter edit sends binding intact and derived parameters remain read only',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('circle');h.node('sketchParameterName').value='width';h.node('sketchParameterValue').value='60';const updating=h.api.setSketchParameter(),call=h.pending('/api/parametric/sketch/solve');assert.equal(call.body.parameters.width,60);call.resolve(response(call.body.sketch));await updating;assert.equal(source(h).parameters.width,60);assert(h.node('sketchParameterList').textContent.includes('width = 60'));
});
test('solve timeout unlocks controls and preserves original geometry',async()=>{
  const h=createHarness({honorAbort:true});h.api.createSketchEditor();h.api.appendSketchEntity('line');const before=sketch(h),solving=h.api.solveSketchEditor();h.clock.advance(30000);await solving;assert.deepEqual(sketch(h),before);assert(!h.node('solveSketchBtn').disabled);assert(h.node('sketchStatus').textContent.includes('超时'));
});
test('switch to empty part hides sketch and disables controls until restored',async()=>{
  const h=createHarness();h.api.createSketchEditor();h.api.appendSketchEntity('line');h.api.newDesign();assert(!h.node('sketchCanvasPanel').classList.contains('show'));assert(h.node('solveSketchBtn').disabled);assert(h.node('sketchControls').hidden);h.api.switchPart('part-1');assert(h.node('sketchCanvasPanel').classList.contains('show'));assert(!h.node('solveSketchBtn').disabled);
});
test('hostile workspace and sketch names render as plain text',async()=>{
  const h=createHarness();h.api.createSketchEditor();const saved=source(h);saved.name='<img src=x onerror=attack()>';saved.sketches[0].name='<script>attack()</script>';const opening=h.api.openSketchWorkspace(fileEvent(saved));await flush();h.pending('/api/parametric/sketch/workspace/validate').resolve({valid:true,workspace:saved});await opening;assert.equal(h.dom.htmlSinkWrites.length,0);assert(h.node('sketchStatus').textContent.includes('<script>'));assert(h.node('featureTree').textContent.includes('<img'));
});
(async()=>{const results=[];for(const {name,run}of cases){try{await run();results.push({name,status:'passed'});process.stdout.write('PASS '+name+'\n');}catch(e){results.push({name,status:'failed',error:e.message,stack:e.stack});process.stdout.write('FAIL '+name+': '+e.message+'\n');}}const failed=results.filter(r=>r.status==='failed').length;fs.writeFileSync(path.resolve(__dirname,'../reports/frontend-sketch-regression.json'),JSON.stringify({suite:'B stage sketch UI behavior',total:results.length,passed:results.length-failed,failed,generatedAt:new Date().toISOString(),limitations:['Minimal DOM; pointer rendering verified separately in browser'],results},null,2)+'\n');process.stdout.write((results.length-failed)+'/'+results.length+' passed\n');process.exitCode=failed?1:0;})().catch(e=>{console.error(e);process.exitCode=1;});
