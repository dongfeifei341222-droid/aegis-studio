(() => {
      const $ = (id) => document.getElementById(id);
      const clone = (obj) => JSON.parse(JSON.stringify(obj));
      const initialState = {
        revision: 1, name: 'L 型安装支架', units: 'mm', template: 'bracket', selected: 'body-1',
        model: { width: 120, depth: 80, height: 8, radius: 6, holeDiameter: 10, holeCount: 4, spacingX: 80, spacingY: 40, wallHeight: 90, wallThickness: 8, ribCount: 2, flangeDiameter: 60, shaftDiameter: 30, shaftLength: 180, flangeThickness: 12, wallThicknessBox: 6 },
        features: [
          { id:'body-1', type:'body', name:'L 型安装支架', subtype:'实体 · 模板参数', status:'pending' }
        ]
      };
      let state = clone(initialState);
      let past = [], future = [], pendingPlan = null;
      let scene, camera, renderer, controls, modelGroup, gridHelper;
      const API='http://127.0.0.1:8000';
      let currentDocument=null, buildResult=null, buildError=null, buildBusy=false;
      let activeController=null, planController=null, requestSerial=0, planSerial=0, rebuildTimer;
      const templateNames={bracket:'L 型安装支架',flange:'法兰传动轴',gearbox:'齿轮箱壳体',box:'基础盒体'};
      const opTypes={create_sketch:'sketch',extrude:'extrude',extrude_wall:'extrude_wall',rib:'rib',fillet:'fillet',hole_wizard:'hole',revolve:'revolve',flange:'flange',keyway:'keyway',shell:'shell',boss:'boss',create_box:'body'};

      function disposeModel(){
        if(!modelGroup)return;
        scene.remove(modelGroup);
        modelGroup.traverse(obj=>{obj.geometry?.dispose();if(Array.isArray(obj.material))obj.material.forEach(m=>m.dispose());else obj.material?.dispose();});
        modelGroup=null;
      }
      function invalidateBuild(){
        invalidatePlan();
        requestSerial++;activeController?.abort();clearTimeout(rebuildTimer);
        buildResult=null;buildError=null;buildBusy=false;currentDocument=null;
        state.features.forEach(f=>f.status='pending');
        $('exportLinks').replaceChildren();$('saveBtn').disabled=true;
        $('pipelineText').textContent='参数已变化，等待实体重建。';$('statusMessage').textContent='等待构建';
      }
      function invalidatePlan(){
        planSerial++;pendingPlan=null;$('planDock').classList.remove('show');
        planController?.abort();planController=null;
        $('planBtn').disabled=false;$('planBtn').textContent='生成计划';
      }
      function scheduleRebuild(){
        invalidateBuild();renderAll();
        rebuildTimer=setTimeout(()=>buildWithBackend(),300);
      }
      function adoptDocument(cadDocument){
        const selected=state.selected;
        currentDocument=clone(cadDocument);state.documentId=cadDocument.documentId;state.template=cadDocument.template;
        state.documentMeta={tolerance:cadDocument.tolerance,labels:Object.fromEntries(cadDocument.features.map(f=>[f.id,f.label]))};
        state.name=templateNames[cadDocument.template]||cadDocument.template;
        state.model=clone(cadDocument.model);
        state.features=[{id:'body-1',type:'body',name:state.name,subtype:'实体 · 模板参数',status:'pending'},
          ...cadDocument.features.map(f=>({id:f.id,type:opTypes[f.op]||f.op,name:f.label||f.op,subtype:'模板阶段 · '+f.op,status:f.state==='suppressed'?'suppressed':'pending',params:f.parameters}))];
        state.selected=state.features.some(f=>f.id===selected)?selected:state.features[0].id;
        document.querySelectorAll('.template-btn').forEach(b=>b.classList.toggle('active',b.dataset.template===cadDocument.template));
      }
      async function fetchJson(url,options={}){
        const response=await fetch(API+url,options), data=await response.json();
        if(!response.ok){const error=new Error(data.diagnostics?.map(d=>d.message).join('；')||data.detail||'请求失败 ('+response.status+')');error.diagnostics=data.diagnostics||[];if(!error.diagnostics.length&&Array.isArray(data.detail)){error.diagnostics=data.detail.map(item=>({severity:'error',field:item.loc?.join('.'),message:item.msg}));}throw error;}
        return data;
      }

      function initScene() {
        const wrap = $('canvas-wrap');
        scene = new THREE.Scene();
        scene.fog = new THREE.Fog(0xf3f7f5, 320, 820);
        camera = new THREE.PerspectiveCamera(33, 1, .1, 2000);
        camera.position.set(190, 150, 210);
        renderer = new THREE.WebGLRenderer({ antialias:true, alpha:true });
        renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
        renderer.setSize(wrap.clientWidth, wrap.clientHeight);
        renderer.outputColorSpace = THREE.SRGBColorSpace;
        renderer.shadowMap.enabled = true;
        renderer.shadowMap.type = THREE.PCFSoftShadowMap;
        wrap.appendChild(renderer.domElement);
        // OrbitControls is optional in the first HTML prototype. The fallback keeps
        // the modeler usable when a CDN blocks the example helper script.
        controls = THREE.OrbitControls
          ? new THREE.OrbitControls(camera, renderer.domElement)
          : { target: new THREE.Vector3(), update() {}, enableDamping: false };
        renderer.domElement.setAttribute('aria-label','3D 视口：拖动旋转，滚轮缩放，右键平移');
        renderer.domElement.style.cursor='grab';
        renderer.domElement.addEventListener('pointerdown',()=>renderer.domElement.style.cursor='grabbing');
        renderer.domElement.addEventListener('pointerup',()=>renderer.domElement.style.cursor='grab');
        controls.enableDamping = true; controls.dampingFactor = .08; controls.target.set(0, 18, 0); controls.maxPolarAngle = Math.PI * .88;
        const hemi = new THREE.HemisphereLight(0xffffff, 0xc6d9d3, 2.1); scene.add(hemi);
        const key = new THREE.DirectionalLight(0xffffff, 3.2); key.position.set(140,220,130); key.castShadow = true; scene.add(key);
        const rim = new THREE.DirectionalLight(0x8bc8ff, 1.3); rim.position.set(-170, 80, -190); scene.add(rim);
        gridHelper = new THREE.GridHelper(420, 42, 0x93bcb4, 0xcfe0da); gridHelper.position.y = -0.5; gridHelper.material.opacity=.34; gridHelper.material.transparent=true; scene.add(gridHelper);
        const axes = new THREE.AxesHelper(42); axes.position.set(-160, 0, 120); axes.material.transparent = true; axes.material.opacity = .65; scene.add(axes);
        camera.lookAt(controls.target);
        window.addEventListener('resize', resizeScene);
        animate();
      }
      function resizeScene() { if (!renderer) return; const wrap=$('canvas-wrap'); camera.aspect=wrap.clientWidth/wrap.clientHeight; camera.updateProjectionMatrix(); renderer.setSize(wrap.clientWidth,wrap.clientHeight); }
      function animate() { requestAnimationFrame(animate); controls?.update(); renderer?.render(scene,camera); }

      function makePartMaterial(color=0x168b82){return new THREE.MeshStandardMaterial({color,roughness:.24,metalness:.34});}
      function renderDiagnostics() {
        if(buildBusy || buildResult || buildError || !currentDocument){
          const diagnostics=buildError?.diagnostics||buildResult?.diagnostics||[];
          const problems=diagnostics.filter(d=>d.severity!=='info');
          $('healthStatus').className=buildError?'status-warn':buildResult?'status-ok':'hint';
          $('healthStatus').textContent=buildBusy?'正在重建实体':buildError?'构建未通过':buildResult?'实体有效 · 1 solid':'等待构建';
          $('healthText').textContent=problems.length+' 条诊断';
          const list=$('diagnosticList');list.replaceChildren();
          if(buildError && !diagnostics.length){const item=document.createElement('div');item.textContent=buildError.message;list.appendChild(item);}
          problems.forEach(d=>{const feature=state.features.find(f=>f.id===d.featureId);const item=document.createElement(feature?'button':'div');if(feature){item.type='button';item.addEventListener('click',()=>selectFeature(feature.id));item.title='定位特征：'+feature.name;}item.className='diagnostic-item';item.textContent=(feature?feature.name+'：':'')+d.message+(d.suggestion?' · '+d.suggestion:'');list.appendChild(item);});
          if(!problems.length&&!buildError) list.textContent=buildResult?'体积、网格和导出均来自同一个 OCCT 实体。':'参数确认后生成真实实体。';
          return;
        }
      }
      function renderModel() {
        if (!scene || !THREE) return;
        disposeModel();modelGroup=new THREE.Group();scene.add(modelGroup);
        if(buildResult?.mesh?.vertices?.length){
          const data=buildResult.mesh,geometry=new THREE.BufferGeometry();
          geometry.setAttribute('position',new THREE.Float32BufferAttribute(data.vertices.flat(),3));
          geometry.setIndex(data.faces.flat());geometry.computeVertexNormals();
          const body=new THREE.Mesh(geometry,makePartMaterial());body.castShadow=true;body.receiveShadow=true;modelGroup.add(body);
          modelGroup.add(new THREE.LineSegments(new THREE.EdgesGeometry(geometry,28),new THREE.LineBasicMaterial({color:0x0a4d47,transparent:true,opacity:.42})));
        }
        $('volumeStat').textContent=buildResult?(buildResult.stats.volumeMm3/1000).toFixed(2)+' cm³':'—';
        $('weightStat').textContent=buildResult?(buildResult.stats.buildMs/1000).toFixed(2)+' s':'—';
        $('revisionText').textContent='REV '+state.revision; $('statusRevision').textContent=state.revision;
        $('featureCount').textContent=String(state.features.length).padStart(2,'0')+' FEATURES'; $('docName').textContent=state.name; $('viewTitleText') && ($('viewTitleText').textContent=state.name);
        $('engineBadge').textContent=buildBusy?'正在构建':buildError?'构建失败':buildResult?'OCCT / B-REP':'待构建'; renderDiagnostics();
      }

      const iconFor = (type) => ({body:'●',sketch:'⌁',extrude:'↥',revolve:'⟳',flange:'◎',shell:'▣',pocket:'▾',boss:'▰',rib:'◢',fillet:'◒',hole:'◉',linear_pattern:'≡',circular_pattern:'◌',mirror:'◇',keyway:'⌑'}[type] || '·');
      const featureStateLabels={pending:'待构建',succeeded:'已完成',failed:'失败',suppressed:'已抑制'};
      function featureState(feature){
        if(buildBusy)return feature.status==='suppressed'?'suppressed':'pending';
        if(feature.type==='body')return buildError?'failed':buildResult?'succeeded':'pending';
        if(buildError?.diagnostics.some(d=>d.severity==='error'&&d.featureId===feature.id))return 'failed';
        if(buildError?.diagnostics.some(d=>d.severity==='error'&&d.operation===Object.keys(opTypes).find(op=>opTypes[op]===feature.type)))return 'failed';
        return ['succeeded','failed','suppressed'].includes(feature.status)?feature.status:'pending';
      }
      function renderTree() {
        const root=$('featureTree'); root.replaceChildren();
        const title=document.createElement('div'); title.className='tree-section'; title.textContent='DESIGN HISTORY'; root.appendChild(title);
        state.features.forEach((f,i)=>{
          const statusValue=featureState(f),statusText=buildBusy&&statusValue==='pending'?'构建中':featureStateLabels[statusValue];
          const node=document.createElement('button'); node.className='tree-node '+(i?'indent-1':'')+(state.selected===f.id?' active':''); node.dataset.id=f.id;node.dataset.state=statusValue;node.setAttribute('aria-label',f.name+'，'+statusText);node.setAttribute('aria-pressed',String(state.selected===f.id));
          const chev=document.createElement('span'); chev.className='node-chevron'; chev.textContent=i===0?'⌄':'·'; node.appendChild(chev);
          const ico=document.createElement('span'); ico.className='node-icon '+(f.type==='body'?'body':f.type==='sketch'?'sketch':f.type==='fillet'||f.type==='hole'?'detail':'feature'); ico.textContent=iconFor(f.type); node.appendChild(ico);
          const copy=document.createElement('span');copy.className='node-copy';const name=document.createElement('span'),type=document.createElement('span');name.className='node-name';type.className='node-type';name.textContent=f.name;type.textContent=f.subtype;copy.append(name,type);node.appendChild(copy);
          const status=document.createElement('span'); status.className='node-state';status.textContent=statusValue==='failed'?'!':statusValue==='succeeded'?'✓':statusValue==='suppressed'?'−':'…';status.title=statusText;status.setAttribute('aria-hidden','true');node.appendChild(status); node.addEventListener('click',()=>selectFeature(f.id)); root.appendChild(node);
        });
      }
      function selectedFeature() { return state.features.find(f=>f.id===state.selected) || state.features[0]; }
      function selectFeature(id) { state.selected=id; renderTree(); renderInspector(); const f=selectedFeature(); $('selectionChip').textContent=f.name+' · '+((f.params&&f.params.radius)?'R'+f.params.radius:'editable'); }
      function renderInspector() {
        const f=selectedFeature(); if(!f) return;
        $('selectedId').textContent='F-'+String(state.features.indexOf(f)+1).padStart(3,'0');
        $('selectionName').textContent=f.name; $('selectionType').textContent=f.subtype+' · editable'; $('selectionSymbol').textContent=iconFor(f.type);
        const grid=$('paramGrid'); grid.replaceChildren();
        const addParam=(label,key,value,unit='mm',full=false,type='number',options=[])=>{
          const wrap=document.createElement('div'); wrap.className='param'+(full?' full':'');
          const input=type==='select'?document.createElement('select'):document.createElement('input');
          if(type!=='select') input.type=type; input.value=value ?? ''; input.dataset.key=key;
          if(type==='number'){const count=key.endsWith('Count');input.step=count?'1':'0.1'; input.min=key==='radius'||count?'0':'0.1';input.max=count?'16':key==='radius'?'1000':'2000';}
          const editable={bracket:['width','depth','height','radius','holeDiameter','holeCount','spacingX','spacingY','wallHeight','wallThickness','ribCount'],flange:['shaftDiameter','shaftLength','flangeDiameter','flangeThickness','holeDiameter','holeCount','pitchDiameter','keyWidth','keyDepth','keyLength'],gearbox:['width','depth','height','wallThicknessBox','radius','holeDiameter'],box:['width','depth','height']}[state.template||'box'];
          if(!editable.includes(key)){input.disabled=true;input.title='该字段由模板固定，当前版本仅支持模板尺寸编辑';}
          const problem=buildError?.diagnostics.find(d=>d.field==='model.'+key);if(problem){wrap.classList.add('invalid');input.setAttribute('aria-invalid','true');input.title=problem.message;}
          const labelEl=document.createElement('label'); labelEl.textContent=label;input.id='parameter-'+key;labelEl.htmlFor=input.id;
          const ctrl=document.createElement('div'); ctrl.className='param-control'; ctrl.appendChild(input);
          if(type==='select'){(options.length?options:['XY','YZ','ZX']).forEach(v=>{const o=document.createElement('option');o.value=v;o.textContent=v;input.appendChild(o)});input.value=value;}
          if(unit){const u=document.createElement('span');u.className='param-unit';u.textContent=unit;ctrl.appendChild(u)}
          wrap.append(labelEl,ctrl); input.addEventListener('change',()=>updateParam(key,input.value)); grid.appendChild(wrap);
        };
        const m=state.model, p=f.params||{};
        if(f.type==='body'){
          const keys=state.template==='flange'?['shaftDiameter','shaftLength','flangeDiameter','flangeThickness','pitchDiameter','holeDiameter','holeCount','keyWidth','keyDepth','keyLength']:state.template==='gearbox'?['width','depth','height','wallThicknessBox','radius','holeDiameter']:state.template==='box'?['width','depth','height']:['width','depth','height','wallHeight','wallThickness','radius','holeDiameter','holeCount','spacingX','spacingY','ribCount'];
          const labels={width:'宽度',depth:'深度',height:'高度 / 底板厚度',wallHeight:'立板高度',wallThickness:'立板厚度',radius:'圆角半径',holeDiameter:'孔径',holeCount:'孔数量',spacingX:'孔距 X',spacingY:'孔距 Y',ribCount:'加强筋数量',shaftDiameter:'主轴直径',shaftLength:'轴长',flangeDiameter:'法兰直径',flangeThickness:'法兰厚度',pitchDiameter:'孔节圆直径',keyWidth:'键槽宽度',keyDepth:'键槽深度',keyLength:'键槽长度',wallThicknessBox:'壁厚'};
          keys.forEach(key=>addParam(labels[key],key,m[key],key.endsWith('Count')?'':'mm'));
        }
        else if(f.type==='sketch'){ addParam('PLANE','plane',p.plane||'XY','',false,'select',['XY','YZ','ZX']); addParam('WIDTH','width',m.width); addParam('DEPTH','depth',m.depth); addParam('PROFILE','profile',p.profile||'Parametric profile','',true,'text'); }
        else if(f.type==='extrude'){ addParam('EXTRUSION HEIGHT','height',p.distance??m.height); addParam('PROFILE','profile',p.profile||'Base profile','',true,'text'); }
        else if(f.type==='extrude_wall'){ addParam('WALL HEIGHT','wallHeight',m.wallHeight); addParam('WALL THICKNESS','wallThickness',m.wallThickness); }
        else if(f.type==='rib'){ addParam('RIB COUNT','ribCount',m.ribCount,'',false,'number'); addParam('RIB THICKNESS','ribThickness',p.thickness||8); }
        else if(f.type==='fillet'){ addParam('RADIUS','radius',m.radius); addParam('AFFECTED EDGES','edges',p.edges||'inside edges','',true,'text'); }
        else if(f.type==='hole'){ addParam('孔径','holeDiameter',m.holeDiameter); addParam('孔数量','holeCount',m.holeCount,'');if(state.template==='flange')addParam('孔节圆直径','pitchDiameter',m.pitchDiameter);else{addParam('孔距 X','spacingX',m.spacingX);addParam('孔距 Y','spacingY',m.spacingY);} }
        else if(f.type==='linear_pattern'){ addParam('INSTANCE COUNT','holeCount',m.holeCount,'',false,'number'); addParam('SPACING X','spacingX',m.spacingX); addParam('DIRECTION','direction',p.direction||'X','',false,'select',['X','Y']); }
        else if(f.type==='mirror'){ addParam('MIRROR PLANE','plane',p.plane||'YZ','',false,'select',['XY','YZ','ZX']); }
        else if(f.type==='revolve'){ addParam('SHAFT DIAMETER','shaftDiameter',m.shaftDiameter); addParam('SHAFT LENGTH','shaftLength',m.shaftLength); addParam('AXIS','axis',p.axis||'Y','',false,'select',['X','Y','Z']); }
        else if(f.type==='flange'){ addParam('FLANGE DIAMETER','flangeDiameter',m.flangeDiameter); addParam('FLANGE THICKNESS','flangeThickness',m.flangeThickness); addParam('END COUNT','endCount',2,'',false,'number'); }
        else if(f.type==='circular_pattern'){ addParam('INSTANCE COUNT','circularCount',p.count||6,'',false,'number'); addParam('PITCH DIAMETER','pitchDiameter',p.pitchDiameter||m.flangeDiameter*.68); }
        else if(f.type==='keyway'){ addParam('KEY WIDTH','keyWidth',p.width||8); addParam('KEY DEPTH','keyDepth',p.depth||4); addParam('KEY LENGTH','keyLength',p.length||50); }
        else if(f.type==='shell'){ addParam('WALL THICKNESS','wallThicknessBox',m.wallThicknessBox); addParam('OPENING','opening',p.opening||'top','',false,'select',['top','bottom','side']); }
        else if(f.type==='pocket'){ addParam('CUT DEPTH','pocketDepth',p.depth||20); addParam('PROFILE','profile',p.profile||'service opening','',true,'text'); }
        else if(f.type==='boss'){ addParam('BOSS COUNT','bossCount',p.count||4,'',false,'number'); addParam('BOSS DIAMETER','bossDiameter',p.diameter||10); }
        else { addParam('OPERATION','operation',f.type,'',true,'text'); }
        renderDiagnostics();
      }
      function updateParam(key,value) {
        const numericKeys=['width','depth','height','radius','holeDiameter','holeCount','spacingX','spacingY','wallHeight','wallThickness','ribCount','shaftDiameter','shaftLength','flangeDiameter','flangeThickness','wallThicknessBox','circularCount','pitchDiameter','keyWidth','keyDepth','keyLength','pocketDepth','bossCount','bossDiameter','ribThickness'];
        const n=Number(value);
        if(numericKeys.includes(key) && (String(value).trim()===''||!Number.isFinite(n)||n<0||(['width','depth','height','wallHeight','shaftLength'].includes(key)&&n===0))){showToast('参数无效 · 请输入正数');renderInspector();return;}
        if(key.endsWith('Count')&&(!Number.isInteger(n)||n>16)){showToast('数量必须为 0 到 16 的整数');renderInspector();return;}
        if(key==='radius' && n>=Math.min(state.model.width,state.model.depth)/2){showToast('圆角半径必须小于短边的一半');renderInspector();return;}
        if(key==='holeDiameter' && state.template!=='flange' && n>=Math.min(state.model.width,state.model.depth)){showToast('孔径不能大于零件包络');renderInspector();return;}
        pushHistory(); const f=selectedFeature();
        const modelKeys=['width','depth','height','radius','holeDiameter','holeCount','spacingX','spacingY','wallHeight','wallThickness','ribCount','shaftDiameter','shaftLength','flangeDiameter','flangeThickness','wallThicknessBox','pitchDiameter','keyWidth','keyDepth','keyLength'];
        if(modelKeys.includes(key)) state.model[key]=n; else if(f){f.params=f.params||{}; f.params[key]=numericKeys.includes(key)?n:value;}
        syncFeatureParams(); state.revision++; scheduleRebuild(); showToast('参数已更新，正在重建 · '+key);
      }
      function syncFeatureParams() { state.features.forEach(f=>{ const p=f.params||{}; if(f.type==='sketch') p.profile=state.model.width+' × '+state.model.depth+' mm'; if(f.type==='extrude') p.distance=state.model.height; if(f.type==='extrude_wall') Object.assign(p,{wallHeight:state.model.wallHeight,thickness:state.model.wallThickness}); if(f.type==='rib') p.count=state.model.ribCount; if(f.type==='fillet') p.radius=state.model.radius; if(f.type==='hole'||f.type==='hole_wizard'||f.type==='linear_pattern') Object.assign(p,{diameter:state.model.holeDiameter,count:state.model.holeCount,spacingX:state.model.spacingX,spacingY:state.model.spacingY}); if(f.type==='revolve') Object.assign(p,{diameter:state.model.shaftDiameter,length:state.model.shaftLength}); if(f.type==='flange') Object.assign(p,{diameter:state.model.flangeDiameter,thickness:state.model.flangeThickness}); if(f.type==='shell') p.thickness=state.model.wallThicknessBox; f.params=p; }); }
      function pushHistory() { past.push(clone(state)); if(past.length>30) past.shift(); future=[]; }
      function undo() { if(!past.length){showToast('没有可撤销的操作');return;} future.push(clone(state)); state=past.pop(); scheduleRebuild(); showToast('已撤销，正在重建'); }
      function redo() { if(!future.length){showToast('没有可重做的操作');return;} past.push(clone(state)); state=future.pop(); scheduleRebuild(); showToast('已重做，正在重建'); }
      function renderAll(){ renderModel(); renderTree(); renderInspector(); const f=selectedFeature(); $('selectionChip').textContent=f.name+' · '+((f.params&&f.params.radius)?'R'+f.params.radius:'模板参数');$('undoBtn').disabled=!past.length;$('redoBtn').disabled=!future.length; }

      function formatActionParams(params={}) { const labels={width:'W',depth:'D',height:'H',distance:'长度',wallHeight:'立板',thickness:'厚度',radius:'R',diameter:'Ø',count:'数量',spacingX:'间距X',spacingY:'间距Y',plane:'平面',length:'长度',pattern:'阵列',width:'宽度'}; const parts=[]; Object.entries(params).forEach(([k,v])=>{if(v===undefined||v===null||v==='')return; const label=labels[k]||k; parts.push(label+(typeof v==='number'&&['width','depth','height','distance','wallHeight','thickness','radius','diameter','spacingX','spacingY','length'].includes(k)?v+' mm':v));}); return parts.slice(0,4).join(' · ')||'自动推断参数'; }
      function showPlan(plan) {
        pendingPlan=plan;$('planPrompt').textContent='“'+(plan.prompt||'模板计划')+'”';
        const head=document.querySelector('.plan-title');head?.querySelector('.plan-meta')?.remove();
        const meta=document.createElement('span');meta.className='plan-meta';meta.textContent=plan.actions.length+' 步';head?.appendChild(meta);
        const list=$('actionList');list.replaceChildren();
        plan.actions.forEach((action,index)=>{
          const chip=document.createElement('div');chip.className='action-chip';
          const addText=(parent,className,text)=>{const span=document.createElement('span');span.className=className;span.textContent=text;parent.appendChild(span);return span;};
          addText(chip,'action-index',String(index+1).padStart(2,'0'));
          const main=addText(chip,'action-main','');addText(main,'action-label',action.label||action.op);addText(main,'action-op',action.op);
          const summary=addText(chip,'action-summary',formatActionParams(action.params));summary.title=summary.textContent;
          list.appendChild(chip);
        });
        const body=$('planDock').querySelector('.plan-body');if(body)body.scrollTop=0;$('planDock').classList.add('show');
      }
      async function buildWithBackend(plan){
        const serial=++requestSerial;activeController?.abort();
        const controller=new AbortController();activeController=controller;
        const timer=setTimeout(()=>controller.abort(),60000);
        buildBusy=true;buildError=null;buildResult=null;$('saveBtn').disabled=true;$('exportLinks').replaceChildren();renderAll();
        try{
          $('pipelineText').textContent='正在校验参数并计算实体…';
          const doc=plan?.document|| (await fetchJson('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({template:state.template||'box',model:state.model}),signal:controller.signal})).document;
          if(serial!==requestSerial)return;doc.documentId=state.documentId||doc.documentId;
          if(!plan?.document&&state.documentMeta){doc.tolerance=state.documentMeta.tolerance;doc.features.forEach(f=>{if(Object.hasOwn(state.documentMeta.labels,f.id))f.label=state.documentMeta.labels[f.id];});}
          adoptDocument(doc);renderTree();renderInspector();
          const result=await fetchJson('/api/build',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({document:doc,export:['mesh','step','stl']}),signal:controller.signal});
          if(serial!==requestSerial)return;
          if(result.status!=='ok'||result.stats.valid!==true){const error=new Error(result.diagnostics?.filter(d=>d.severity==='error').map(d=>d.message).join('；')||'实体构建失败');error.diagnostics=result.diagnostics||[];error.featureStates=result.featureStates||[];throw error;}
          adoptDocument(result.document);buildResult=result;buildBusy=false;
          const featureStates=new Map((result.featureStates||[]).map(f=>[f.id,f.state]));state.features.forEach(f=>f.status=featureStates.get(f.id)||'pending');
          renderAll();fitView();$('saveBtn').disabled=false;
          $('pipelineText').textContent='实体校验通过，可保存设计文件或导出 STEP / STL。';
          const links=$('exportLinks');Object.entries(result.files||{}).forEach(([format,url])=>{const a=document.createElement('a');a.href=API+url;a.textContent='导出 '+format.toUpperCase();links.appendChild(a);});
          $('statusMessage').textContent='实体有效 · '+result.stats.triangles+' 三角面 · '+(result.stats.buildMs/1000).toFixed(2)+' 秒';
          if(plan)showToast('真实 CAD 实体已生成');
        }catch(error){
          if(serial!==requestSerial)return;
          buildBusy=false;buildError={message:error.name==='AbortError'?'请求超过 60 秒；请检查本地服务后重试':error.message,diagnostics:error.diagnostics||[]};
          const featureStates=new Map((error.featureStates||[]).map(f=>[f.id,f.state]));state.features.forEach(f=>f.status=featureStates.get(f.id)||'pending');
          renderAll();$('pipelineText').textContent=error instanceof TypeError?'本地服务未连接，请启动服务后点击重新构建。':buildError.message;
          $('statusMessage').textContent='构建未通过 · 请修正参数或重新构建';
        }finally{clearTimeout(timer);if(serial===requestSerial)buildBusy=false;}
      }
      function applyPlan(){ if(!pendingPlan)return;const plan=pendingPlan;pushHistory();invalidateBuild();delete state.documentId;adoptDocument(plan.document);state.revision++;renderAll();$('planDock').classList.remove('show');pendingPlan=null;buildWithBackend(plan); }

      function newDesign(){pushHistory();planSerial++;pendingPlan=null;$('planDock').classList.remove('show');invalidateBuild();state={revision:1,name:'基础盒体',units:'mm',template:'box',selected:'body-1',model:{width:80,depth:50,height:30},features:[{id:'body-1',type:'body',name:'基础盒体',subtype:'模板参数',params:{}}]};renderAll();buildWithBackend();}
      function downloadState(){if(!currentDocument||!buildResult){showToast('先成功构建再保存设计');return;}const blob=new Blob([JSON.stringify(currentDocument,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=state.template+'-rev-'+state.revision+'.aegis.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);showToast('版本化设计文件已保存');}
      function adjustViewScale(max){camera.near=Math.max(.001,max/10000);camera.far=Math.max(2000,max*25);camera.updateProjectionMatrix();controls.maxDistance=max*12;scene.fog.near=max*6;scene.fog.far=max*15;gridHelper.scale.setScalar(Math.max(1,max/180));}
      function fitView(){if(!modelGroup?.children.length)return;const box=new THREE.Box3().setFromObject(modelGroup),size=box.getSize(new THREE.Vector3()),center=box.getCenter(new THREE.Vector3()),max=Math.max(size.x,size.y,size.z);adjustViewScale(max);camera.position.set(center.x+max*2.15,center.y+max*1.6,center.z+max*2.15);controls.target.copy(center);camera.lookAt(center);controls.update();}
      function setView(kind){if(!modelGroup?.children.length)return;const box=new THREE.Box3().setFromObject(modelGroup),c=box.getCenter(new THREE.Vector3()),size=box.getSize(new THREE.Vector3()),d=Math.max(size.x,size.y,size.z)*3.1;camera.position.copy(c);if(kind==='front')camera.position.z+=d;if(kind==='top'){camera.position.y+=d;camera.position.z+=.01;}controls.target.copy(c);camera.lookAt(c);controls.update();}
      let toastTimer; function showToast(text){const el=$('toast');el.textContent=text;el.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('show'),2200);}

      const examplePrompts={bracket:'生成一块 L 型安装支架：底板 120×80×8，立板高 90×8，内侧 R6，底板四孔 Ø10，两条三角加强筋',flange:'做一个法兰传动轴：轴长 180，主轴 Ø30，两端 Ø60 法兰厚 12，法兰 6×Ø8 等分孔，键槽 8×4×50',gearbox:'做一个齿轮箱壳体：外包络 160×120×80，壁厚 6，顶部开口，四角安装座 Ø10，边缘圆角 R3'};
      async function requestPlan(template){
        const prompt=$('commandInput').value.trim();if(!prompt){showToast('先描述零件');return;}
        invalidatePlan();const serial=planSerial,controller=new AbortController();planController=controller;const timer=setTimeout(()=>controller.abort(),15000);$('planBtn').disabled=true;$('planBtn').textContent='校验中…';
        try{const data=await fetchJson('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({prompt,...(template?{template}:{})}),signal:controller.signal});if(serial!==planSerial)return;showPlan({...data,prompt});}
        catch(error){if(serial!==planSerial)return;const message=error.name==='AbortError'?'计划请求超过 15 秒，请检查本地服务后重试':error instanceof TypeError?'本地服务未连接，请启动后重试':error.message;showToast(message);$('statusMessage').textContent='计划未生成 · '+message;}
        finally{clearTimeout(timer);if(serial===planSerial){planController=null;$('planBtn').disabled=false;$('planBtn').textContent='生成计划';}}
      }
      async function openDesign(event){
        const file=event.target.files[0];if(!file)return;
        invalidatePlan();const serial=planSerial;
        try{
          if(file.size>1000000)throw new Error('设计文件超过 1 MB，请检查文件');
          const document=JSON.parse(await file.text());
          const validated=await fetchJson('/api/document/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(document)});
          if(serial!==planSerial)return;
          pushHistory();invalidateBuild();delete state.documentId;adoptDocument(validated.document);state.revision++;renderAll();buildWithBackend({document:validated.document});
        }catch(error){if(serial===planSerial)showToast('打开失败：'+error.message);}finally{event.target.value='';}
      }
      function loadTemplate(template){$('commandInput').value=examplePrompts[template];$('commandInput').dispatchEvent(new Event('input'));document.querySelectorAll('.template-btn').forEach(b=>b.classList.toggle('active',b.dataset.template===template));requestPlan(template);}
      document.querySelectorAll('.template-btn').forEach(btn=>btn.addEventListener('click',()=>loadTemplate(btn.dataset.template)));
      document.querySelectorAll('.example-chip').forEach(btn=>btn.addEventListener('click',()=>loadTemplate(btn.dataset.example)));
      $('planBtn').addEventListener('click',()=>requestPlan());
      $('applyPlanBtn').addEventListener('click',applyPlan); $('closePlanBtn').addEventListener('click',invalidatePlan); $('editPlanBtn').addEventListener('click',()=>{invalidatePlan();$('commandInput').focus();});
      $('undoBtn').addEventListener('click',undo); $('redoBtn').addEventListener('click',redo); $('newBtn').addEventListener('click',newDesign); $('saveBtn').addEventListener('click',downloadState);$('openBtn').addEventListener('click',()=>$('openFile').click());$('openFile').addEventListener('change',openDesign); $('fitBtn').addEventListener('click',fitView); $('frontBtn').addEventListener('click',()=>setView('front')); $('topBtn').addEventListener('click',()=>setView('top')); $('moreBtn').textContent='↻';$('moreBtn').title='重新构建';$('moreBtn').setAttribute('aria-label','重新构建');$('moreBtn').addEventListener('click',()=>buildWithBackend());
      $('commandInput').addEventListener('keydown',(e)=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('planBtn').click();}});
      $('commandInput').addEventListener('input',(e)=>{invalidatePlan();e.target.style.height='auto';e.target.style.height=Math.min(e.target.scrollHeight,84)+'px';});
      document.addEventListener('keydown',(e)=>{if(!(e.ctrlKey||e.metaKey))return;const key=e.key.toLowerCase();if(key==='s'){e.preventDefault();downloadState();return;}if(e.target.matches('input,textarea,select')||e.target.isContentEditable)return;if(key==='z'){e.preventDefault();e.shiftKey?redo():undo();}if(key==='y'){e.preventDefault();redo();}});
      try { initScene(); } catch (error) { console.error(error); $('engineBadge').textContent='视口不可用'; showToast('3D 引擎未加载'); } renderAll();buildWithBackend();
    })();
