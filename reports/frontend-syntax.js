


    (() => {
      const $ = (id) => document.getElementById(id);
      const clone = (obj) => JSON.parse(JSON.stringify(obj));
      const initialState = {
        revision: 1, name: '未命名设计', units: 'mm', template: null, selected: null,
        model: {}, features: []
      };
      let state = clone(initialState);
      let past = [], future = [], pendingPlan = null;
      let scene, camera, renderer, controls, modelGroup, gridHelper;
      const API='http://127.0.0.1:8000';
      let currentDocument=null, buildResult=null, buildError=null, buildBusy=false;
      let activeController=null, planController=null, requestSerial=0, planSerial=0, rebuildTimer, activeJobId=null;
      let referenceImageData=null, referenceSerial=0, generationConfig=null, connectionBusy=false;
      const templateNames={bracket:'L 型安装支架',flange:'法兰传动轴',gearbox:'齿轮箱壳体',box:'基础盒体'};
      const opTypes={create_sketch:'sketch',extrude:'extrude',extrude_wall:'extrude_wall',rib:'rib',fillet:'fillet',hole_wizard:'hole',revolve:'revolve',flange:'flange',keyway:'keyway',shell:'shell',boss:'boss',create_box:'body',box:'solid',cylinder:'solid',sphere:'solid',cone:'solid',union:'union',cut:'cut',intersect:'intersect',translate:'translate',rotate:'rotate',linear_pattern:'linear_pattern',circular_pattern:'circular_pattern'};
      const isGenericDocument=doc=>!!doc&&(String(doc.schemaVersion).startsWith('2')||!!doc.outputId);
      const resolvedParam=value=>typeof value==='string'&&value.startsWith('$')?(state.genericDocument?.parameters?.[value.slice(1)]??value):Array.isArray(value)?value.map(resolvedParam):value;
      const parameterLabel=key=>{
        const labels={width:'宽度',depth:'深度',height:'高度',length:'长度',thickness:'厚度',wall:'壁厚',wallThickness:'壁厚',outer_width:'外宽',outer_height:'外高',outer_depth:'外深',diameter:'直径',radius:'半径',holeDiameter:'孔径',hole_diameter:'孔径',hole_count:'孔数量',holeCount:'孔数量',count:'数量',angle:'角度',plate_width:'底板宽度',plate_depth:'底板深度',plate_height:'底板厚度',boss_diameter:'凸台直径',bossDiameter:'凸台直径',boss_height:'凸台高度',bossHeight:'凸台高度',centralBoreDiameter:'中心孔径',shaft_diameter:'轴直径',shaft_length:'轴长度',spacingX:'孔距 X',spacingY:'孔距 Y',holeEdgeMargin:'孔中心距边',module:'模数',toothCount:'齿数',pressureAngle:'压力角',outerDiameter:'外径'};
        if(labels[key])return labels[key];
        const sourceLabels={totalWidth:'总宽度',totalHeight:'总高度',verticalArmWidth:'竖臂宽度',horizontalArmHeight:'横臂高度',bossCenterFromRight:'凸台中心距右边',bossCenterFromBottom:'凸台中心距底边',holeCenterFromLeft:'孔中心距左边',holeCenterFromTop:'孔中心距顶边',chamferDistance:'倒角距离'};if(sourceLabels[key])return sourceLabels[key];
        const holeCoordinate=/^hole(\d+)(X|Y|Z)$/.exec(key);if(holeCoordinate)return '孔 '+holeCoordinate[1]+' · '+holeCoordinate[2];
        const parts=key.split('_');return parts.map(part=>({base:'底板',plate:'板',boss:'凸台',shaft:'轴',hole:'孔',outer:'外部',inner:'内部',wall:'壁',width:'宽度',depth:'深度',height:'高度',length:'长度',thickness:'厚度',diameter:'直径',radius:'半径',count:'数量',angle:'角度',offset:'偏移',x:'X',y:'Y',z:'Z'}[part]||part)).join(' / ');
      };
      function referencedParameters(doc){const used=new Set();const visit=value=>{if(typeof value==='string'&&value.startsWith('$'))used.add(value.slice(1));else if(Array.isArray(value))value.forEach(visit);else if(value&&typeof value==='object')Object.values(value).forEach(visit);};doc.features.forEach(feature=>visit(feature.params));const expanded=new Set(),expressions=doc.parameterExpressions||{};while([...used].some(key=>Object.hasOwn(expressions,key)&&!expanded.has(key))){[...used].forEach(key=>{if(Object.hasOwn(expressions,key)&&!expanded.has(key)){expanded.add(key);visit(expressions[key]);}});}return used;}

      function disposeModel(){
        if(!modelGroup)return;
        scene.remove(modelGroup);
        modelGroup.traverse(obj=>{obj.geometry?.dispose();if(Array.isArray(obj.material))obj.material.forEach(m=>m.dispose());else obj.material?.dispose();});
        modelGroup=null;
      }
      function invalidateBuild(){
        invalidatePlan();
        requestSerial++;activeController?.abort();cancelActiveJob();clearTimeout(rebuildTimer);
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
        if(isGenericDocument(cadDocument)){
          state.genericDocument=clone(cadDocument);state.template=null;
          state.name=cadDocument.name||cadDocument.title||'自动生成的零件';state.model=clone(cadDocument.parameters||{});
          state.features=[{id:'body-1',type:'body',name:state.name,subtype:'生成实体 · 参数',status:'pending'},...cadDocument.features.map(f=>({id:f.id,type:opTypes[f.op]||f.op,name:f.label||f.op,subtype:f.op+(f.inputs?.length?' ← '+f.inputs.join(', '):' · 基础几何'),status:f.suppressed?'suppressed':'pending',params:clone(f.params||{}),inputs:clone(f.inputs||[])}))];
          state.selected=state.features.some(f=>f.id===selected)?selected:'body-1';
          document.querySelectorAll('.template-btn').forEach(b=>b.classList.remove('active'));return;
        }
        delete state.genericDocument;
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
        if(!response.ok){const error=new Error(data.diagnostics?.map(d=>d.message).join('；')||data.message||(typeof data.detail==='string'?data.detail:null)||'请求失败 ('+response.status+')');error.diagnostics=data.diagnostics||[];error.featureStates=data.featureStates||[];if(!error.diagnostics.length&&Array.isArray(data.detail)){error.diagnostics=data.detail.map(item=>({severity:'error',field:item.loc?.join('.'),message:item.msg}));}throw error;}
        return data;
      }
      function renderGenerationSource(){
        const selected=$('providerSelect').value||'auto',providers=generationConfig?.providers||{};
        const label={deepseek:'DeepSeek AI',codex:'本机 AI',openai:'API AI',local:'离线解析',auto:'自动选择'}[selected];
        if(!generationConfig){$('generationSource').textContent='生成服务未连接；请启动本地服务后重试。';return;}
        const provider=selected==='auto'?(generationConfig.defaultProvider||'local'):selected;
        const available=providers[provider]?.available;
        $('generationSource').textContent=available===false?label+' 未配置。可在项目 .env 填入密钥并重启，或点击连接模型。':provider==='local'?(referenceImageData?'离线支持黑白 / 透明正视轮廓＋总宽、总高和厚度拉伸；无法还原任意照片。':'离线模式解析有限的文字几何；复杂描述可切换 DeepSeek。'):provider==='deepseek'?(referenceImageData?'图片与描述将发送到 DeepSeek，生成后请核对尺寸。':'DeepSeek 根据描述生成建模步骤；执行前可检查尺寸与假设。'):(referenceImageData?'参考图和描述将发送至所选 AI 生成服务。':'AI 根据描述生成建模步骤；执行前可检查尺寸与假设。');
      }
      async function loadGenerationConfig(){try{generationConfig=await fetchJson('/api/generation/config');if(generationConfig.defaultProvider)$('providerSelect').value='auto';renderGenerationSource();}catch{generationConfig=null;renderGenerationSource();}}
      function toggleModelConnection(show=true){
        $('modelConnection').classList.toggle('show',show);$('connectModelBtn').setAttribute('aria-expanded',String(show));
        $('deepseekKey').value='';$('modelConnectionMessage').textContent='';
        if(show){$('deepseekModel').value=generationConfig?.providers?.deepseek?.model||'deepseek-flash';$('deepseekKey').focus();}else $('connectModelBtn').focus();
      }
      async function saveModelConnection(disconnect=false){
        if(connectionBusy)return;const apiKey=disconnect?'':$('deepseekKey').value.trim(),model=$('deepseekModel').value.trim()||'deepseek-flash';
        if(!disconnect&&!apiKey){$('modelConnectionMessage').textContent='请输入 API 密钥。';$('deepseekKey').focus();return;}
        connectionBusy=true;$('saveModelBtn').disabled=true;$('disconnectModelBtn').disabled=true;$('deepseekKey').value='';$('modelConnectionMessage').textContent='';invalidatePlan();
        const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),15000);
        try{
          await fetchJson('/api/generation/config',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({provider:'deepseek',apiKey,model}),signal:controller.signal});
          await loadGenerationConfig();if(!disconnect){$('providerSelect').value='deepseek';renderGenerationSource();toggleModelConnection(false);showToast('模型已设置，生成时验证连接。');}else {$('modelConnectionMessage').textContent='本次连接已移除。';renderGenerationSource();}
        }catch(error){$('modelConnectionMessage').textContent=error.name==='AbortError'?'连接设置超过 15 秒，请检查本地服务。':'连接设置失败：'+error.message;}
        finally{clearTimeout(timer);connectionBusy=false;$('saveModelBtn').disabled=false;$('disconnectModelBtn').disabled=false;$('deepseekKey').value='';}
      }
      function removeReferenceImage(){referenceSerial++;referenceImageData=null;$('referenceImageHolder').replaceChildren();$('referencePreview').classList.remove('show');$('referenceFile').value='';$('referenceError').textContent='';invalidatePlan();renderGenerationSource();}
      async function uploadReferenceImage(event){
        const file=event.target.files?.[0];if(!file)return;
        const serial=++referenceSerial;invalidatePlan();$('referenceError').textContent='';
        try{
          if(!['image/png','image/jpeg','image/webp'].includes(file.type))throw new Error('请使用 PNG、JPEG 或 WebP 图片。');
          if(file.size>8*1024*1024)throw new Error('图片超过 8 MiB，请压缩后再添加。');
          if(!file.size)throw new Error('图片为空，请选择其他图片。');
          const data=await new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(new Error('图片读取失败，请重新选择。'));reader.readAsDataURL(file);});
          if(serial!==referenceSerial)return;
          if(typeof data!=='string'||!data.startsWith('data:'+file.type+';base64,'))throw new Error('图片格式无效，请选择其他图片。');
          invalidatePlan();referenceImageData=data;const thumbnail=document.createElement('img');thumbnail.id='referenceImage';thumbnail.alt='本次建模的参考图';thumbnail.src=data;$('referenceImageHolder').replaceChildren(thumbnail);$('referenceName').textContent=file.name+' · '+(file.size/1024/1024).toFixed(2)+' MiB';$('referencePreview').classList.add('show');renderGenerationSource();
        }catch(error){if(serial===referenceSerial)$('referenceError').textContent=error.message;}finally{event.target.value='';}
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
        loadGenerationConfig();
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
        $('canvasEmpty').classList.toggle('hidden',!!buildResult?.mesh?.vertices?.length||!!buildBusy);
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
        const title=document.createElement('div'); title.className='tree-section'; title.textContent='建模步骤与依赖'; root.appendChild(title);
        if(!state.features.length){const empty=document.createElement('div');empty.className='tree-empty';empty.textContent='生成零件后，参数和建模步骤会显示在这里。';root.appendChild(empty);}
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
      function selectFeature(id) { state.selected=id; renderTree(); renderInspector(); const f=selectedFeature(); if(f)$('selectionChip').textContent=f.name+' · '+(state.genericDocument?'建模步骤':'参数'); }
      function renderInspector() {
        const f=selectedFeature(); if(!f){$('selectedId').textContent='—';$('selectionName').textContent='尚未生成零件';$('selectionType').textContent='添加描述，或参考图与描述';$('selectionSymbol').textContent='—';$('paramGrid').replaceChildren();renderDiagnostics();return;}
        $('selectedId').textContent='F-'+String(state.features.indexOf(f)+1).padStart(3,'0');
        $('selectionName').textContent=f.name; $('selectionType').textContent=f.subtype+' · editable'; $('selectionSymbol').textContent=iconFor(f.type);
        const grid=$('paramGrid'); grid.replaceChildren();
        const addParam=(label,key,value,unit='mm',full=false,type='number',options=[])=>{
          const wrap=document.createElement('div'); wrap.className='param'+(full?' full':'');
          const input=type==='select'?document.createElement('select'):document.createElement('input');
          if(type!=='select') input.type=type; input.value=value ?? ''; input.dataset.key=key;
          if(type==='number'){const count=key.endsWith('Count');input.step=count?'1':'any';if(!state.genericDocument){input.min=key==='radius'||count?'0':'0.1';input.max=count?'16':key==='radius'?'1000':'2000';}}
          const editable={bracket:['width','depth','height','radius','holeDiameter','holeCount','spacingX','spacingY','wallHeight','wallThickness','ribCount'],flange:['shaftDiameter','shaftLength','flangeDiameter','flangeThickness','holeDiameter','holeCount','pitchDiameter','keyWidth','keyDepth','keyLength'],gearbox:['width','depth','height','wallThicknessBox','radius','holeDiameter'],box:['width','depth','height']}[state.template||'box'];
          if(!state.genericDocument&&!editable.includes(key)){input.disabled=true;input.title='该字段由旧版模板固定';}
          const problem=buildError?.diagnostics.find(d=>d.field==='model.'+key||d.field==='parameters.'+key);if(problem){wrap.classList.add('invalid');input.setAttribute('aria-invalid','true');input.title=problem.message;}
          const labelEl=document.createElement('label'); labelEl.textContent=label;input.id='parameter-'+key;labelEl.htmlFor=input.id;
          const ctrl=document.createElement('div'); ctrl.className='param-control'; ctrl.appendChild(input);
          if(type==='select'){(options.length?options:['XY','YZ','ZX']).forEach(v=>{const o=document.createElement('option');o.value=v;o.textContent=v;input.appendChild(o)});input.value=value;}
          if(unit){const u=document.createElement('span');u.className='param-unit';u.textContent=unit;ctrl.appendChild(u)}
          wrap.append(labelEl,ctrl); input.addEventListener('change',()=>updateParam(key,input.value)); grid.appendChild(wrap);
        };
        const m=state.model, p=f.params||{};
        if(state.genericDocument){
          const labels=state.genericDocument.parameterLabels||{};
          const genericParams=state.genericDocument.parameters||{};
          const used=referencedParameters(state.genericDocument),expressions=state.genericDocument.parameterExpressions||{},readOnly=new Set(state.genericDocument.readOnlyParameters||[]);
          Object.entries(genericParams).forEach(([key,value])=>{
            if((!used.has(key)&&!readOnly.has(key))||Object.hasOwn(expressions,key)||/CutHeight|CutDepth|tool_/i.test(key))return;
            const numeric=typeof value==='number',unit=/count|number|quantity/i.test(key)?'':/angle|rotation/i.test(key)?'°':'mm'; addParam(labels[key]||parameterLabel(key),key,value,numeric?unit:'',false,numeric?'number':'text');
            if(readOnly.has(key)){const wrap=grid.children[grid.children.length-1],input=wrap.querySelector('input');input.readOnly=true;input.setAttribute('aria-readonly','true');input.title='轮廓已固定；请修改描述后重新生成。';wrap.classList.add('param-readonly');const note=document.createElement('div');note.className='hint';note.textContent='修改描述后重新生成';note.style.fontSize='10px';note.style.marginTop='5px';wrap.appendChild(note);}
          });
          if(!grid.children.length){const empty=document.createElement('div');empty.className='hint';empty.textContent='该文档没有可直接修改的尺寸，请编辑建模步骤。';grid.appendChild(empty);}
          renderDiagnostics(); return;
        }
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
        if(state.genericDocument){
          if(!Object.hasOwn(state.genericDocument.parameters||{},key))return;
          if((state.genericDocument.readOnlyParameters||[]).includes(key)){showToast('该尺寸决定已采样轮廓，请修改描述后重新生成。');renderInspector();return;}
          if(Object.hasOwn(state.genericDocument.parameterExpressions||{},key)||!referencedParameters(state.genericDocument).has(key)){showToast('该字段由建模步骤计算，请修改原始尺寸。');renderInspector();return;}
          const original=state.genericDocument.parameters[key],next=typeof original==='number'?Number(value):value;
          if(typeof original==='number'&&(String(value).trim()===''||!Number.isFinite(next))){showToast('参数无效，请输入有限数值。');renderInspector();return;}
          pushHistory();state.genericDocument.parameters[key]=next;state.model[key]=next;state.revision++;scheduleRebuild();showToast('参数已更新，正在重建 · '+key);return;
        }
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
      function renderAll(){ renderModel(); renderTree(); renderInspector(); const f=selectedFeature(); $('selectionChip').textContent=f?f.name+' · '+(state.genericDocument?'生成步骤':'模板参数'):'等待生成';$('undoBtn').disabled=!past.length;$('redoBtn').disabled=!future.length;$('editFeaturesBtn').disabled=!currentDocument&&!state.genericDocument;$('moreBtn').disabled=!state.features.length||buildBusy;$('applyPlanBtn').disabled=buildBusy||!!pendingPlan?.needsClarification||!pendingPlan?.document;$('cancelBuildBtn').style.display=buildBusy&&state.genericDocument?'inline-flex':'none';$('canvasEmpty').classList.toggle('hidden',!!buildResult?.mesh?.vertices?.length||!!buildBusy); }

      function formatActionParams(params={},documentParameters={}) { const labels={width:'宽',depth:'深',height:'高',distance:'长度',wallHeight:'立板',thickness:'厚度',radius:'R',diameter:'Ø',count:'数量',spacingX:'间距X',spacingY:'间距Y',plane:'平面',length:'长度',pattern:'阵列',position:'位置',points:'轮廓',translation:'平移',rotation:'旋转'}; const resolve=value=>typeof value==='string'&&value.startsWith('$')?(documentParameters[value.slice(1)]??value):Array.isArray(value)?value.map(resolve):value;const parts=[]; Object.entries(params).forEach(([k,raw])=>{const v=resolve(raw);if(v===undefined||v===null||v==='')return; const label=labels[k]||k; const text=typeof v==='object'?JSON.stringify(v):String(v);parts.push(label+' '+text+(typeof v==='number'&&['width','depth','height','distance','wallHeight','thickness','radius','diameter','spacingX','spacingY','length'].includes(k)?' mm':''));}); return parts.slice(0,4).join(' · ')||'无数值参数'; }
      function showPlan(plan) {
        pendingPlan=plan;$('planPrompt').textContent='“'+(plan.prompt||'建模文档')+'”';
        const actions=plan.actions||plan.document?.features||[],needsClarification=!!plan.needsClarification||!plan.document;
        const displayParameters={...(plan.document?.parameters||{}),...Object.fromEntries((plan.parameters||[]).filter(p=>p.field&&p.value!==undefined).map(p=>[p.field,p.value])),...(plan.resolvedParameters||{})};
        $('applyPlanBtn').disabled=needsClarification;$('planBadge').textContent=needsClarification?'请补充信息':'检查尺寸后构建';
        const head=document.querySelector('.plan-title');head?.querySelector('.plan-meta')?.remove();
        const meta=document.createElement('span');meta.className='plan-meta';meta.textContent=actions.length+' 步'+(plan.provider?' · '+({deepseek:'DeepSeek',openai:'API AI',codex:'本机 AI',local:'离线解析'}[plan.provider]||plan.provider):'');head?.appendChild(meta);
        const notes=$('planNotes');notes.replaceChildren();
        const addNote=(title,text,kind='')=>{const note=document.createElement('div');note.className='plan-note '+kind;const label=document.createElement('strong');label.textContent=title;const content=document.createElement('div');content.textContent=text;note.append(label,content);notes.appendChild(note);};
        const questions=[...(plan.questions||[]),...(plan.missingDimensions||[]).map(item=>typeof item==='string'?item:item.question||item.field)].filter(Boolean);
        [...new Set(questions)].forEach(q=>addNote('待补充',q,'missing'));
        (plan.assumptions||[]).forEach(q=>addNote('建模假设',typeof q==='string'?q:JSON.stringify(q)));
        (plan.warnings||[]).forEach(q=>addNote('注意',typeof q==='string'?q:q.message||JSON.stringify(q),'warning'));
        if(referenceImageData&&plan.imageEvidence){const evidence=plan.imageEvidence,contour=evidence.mode==='silhouette-extrusion'||(Array.isArray(evidence.pixelBounds)&&Number(evidence.processedWidth)>0);const text=typeof evidence==='string'?evidence:Array.isArray(evidence.observations)&&evidence.observations.length?evidence.observations.join('；'):contour?'已根据参考图提取可见轮廓，生成平面拉伸件；请核对总宽、总高和厚度。':evidence.used?'已将参考图用于生成，请核对可见特征与隐藏结构。':'参考图未参与此次建模，请检查生成方式。';addNote('图片识别',text);}
        const inferred=(plan.parameters||[]).filter(p=>!['prompt','explicit','description','user_hint','derived'].includes(p.source));
        if(inferred.length)addNote('尺寸来源待核对',inferred.slice(0,8).map(p=>parameterLabel(p.field)+' = '+p.value+' ('+({image:'参考图',assumed:'假设',inferred:'推断'}[p.source]||'推断')+')').join('；')+(inferred.length>8?'；另有 '+(inferred.length-8)+' 项，请在参数中核对。':''),'warning');
        if(needsClarification&&!questions.length)addNote('请补充描述','当前信息不足以生成可执行的零件，请说明主要尺寸与需要的加工特征。','missing');
        const list=$('actionList');list.replaceChildren();
        actions.forEach((action,index)=>{
          const chip=document.createElement('div');chip.className='action-chip';
          const addText=(parent,className,text)=>{const span=document.createElement('span');span.className=className;span.textContent=text;parent.appendChild(span);return span;};
          addText(chip,'action-index',String(index+1).padStart(2,'0'));
          const main=addText(chip,'action-main','');addText(main,'action-label',action.label||action.op);addText(main,'action-op',action.op+(action.inputs?.length?' ← '+action.inputs.join(', '):''));
          const summary=addText(chip,'action-summary',formatActionParams(action.params||action.parameters,displayParameters));summary.title=summary.textContent;
          list.appendChild(chip);
        });
        const body=$('planDock').querySelector('.plan-body');if(body)body.scrollTop=0;$('planDock').classList.add('show');
      }
      function cancelActiveJob(){const id=activeJobId;activeJobId=null;if(id)void fetchJson('/api/jobs/'+encodeURIComponent(id)+'/cancel',{method:'POST'}).catch(()=>{});}
      function cancelBuild(){
        if(!buildBusy)return;requestSerial++;activeController?.abort();cancelActiveJob();clearTimeout(rebuildTimer);buildBusy=false;buildResult=null;buildError={message:'构建已取消，可修改描述或参数后重新构建。',diagnostics:[]};state.features.forEach(f=>f.status=f.status==='suppressed'?'suppressed':'pending');renderAll();$('pipelineText').textContent=buildError.message;$('statusMessage').textContent='构建已取消';
      }
      async function buildWithJob(doc,serial,controller){
        let job=await fetchJson('/api/jobs',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({document:doc,export:['mesh','step','stl'],timeoutSeconds:60})});
        const checkCurrent=()=>{if(serial!==requestSerial)return false;if(controller.signal.aborted){const error=new Error('Aborted');error.name='AbortError';throw error;}return true;};
        if(serial!==requestSerial||controller.signal.aborted){void fetchJson('/api/jobs/'+encodeURIComponent(job.id)+'/cancel',{method:'POST'}).catch(()=>{});if(serial===requestSerial)checkCurrent();return null;}
        activeJobId=job.id;
        while(!['succeeded','failed','cancelled','timeout'].includes(job.state)){
          if(!checkCurrent())return null;
          $('pipelineText').textContent=job.state==='queued'?'实体构建已排队，可取消。':'正在计算真实实体，可取消。';$('statusMessage').textContent=job.state==='queued'?'等待计算资源':'正在计算实体与导出文件';
          await new Promise(resolve=>setTimeout(resolve,500));
          if(!checkCurrent())return null;
          job=await fetchJson('/api/jobs/'+encodeURIComponent(job.id),{signal:controller.signal});
        }
        if(serial!==requestSerial)return null;activeJobId=null;
        if(job.result)return job.result;
        const error=new Error(job.diagnostics?.map(d=>d.message).join('；')||(job.state==='timeout'?'实体计算超过 60 秒，已终止计算。':job.state==='cancelled'?'构建已取消。':'实体计算失败，请检查建模步骤。'));error.diagnostics=job.diagnostics||[];throw error;
      }
      async function buildWithBackend(plan){
        if(buildBusy&&plan?.document)return;
        if(!plan?.document&&!state.genericDocument&&!state.features.length){buildBusy=false;buildResult=null;buildError=null;$('saveBtn').disabled=true;$('pipelineText').textContent='先添加描述或参考图，生成建模步骤。';renderAll();return;}
        const serial=++requestSerial;activeController?.abort();cancelActiveJob();
        const controller=new AbortController();activeController=controller;
        const generic=isGenericDocument(plan?.document)||!!state.genericDocument,timeout=generic?75000:60000;
        const timer=setTimeout(()=>{controller.abort();cancelActiveJob();},timeout);
        buildBusy=true;buildError=null;buildResult=null;$('saveBtn').disabled=true;$('exportLinks').replaceChildren();renderAll();
        try{
          $('pipelineText').textContent='正在校验参数并计算实体…';
          const doc=plan?.document||(state.genericDocument?clone(state.genericDocument):(await fetchJson('/api/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({template:state.template||'box',model:state.model}),signal:controller.signal})).document);
          if(serial!==requestSerial)return;doc.documentId=state.documentId||doc.documentId;
          if(!isGenericDocument(doc)&&!plan?.document&&state.documentMeta){doc.tolerance=state.documentMeta.tolerance;doc.features.forEach(f=>{if(Object.hasOwn(state.documentMeta.labels,f.id))f.label=state.documentMeta.labels[f.id];});}
          adoptDocument(doc);renderTree();renderInspector();
          const result=isGenericDocument(doc)?await buildWithJob(doc,serial,controller):await fetchJson('/api/build',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({document:doc,export:['mesh','step','stl']}),signal:controller.signal});
          if(!result)return;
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
          buildBusy=false;buildError={message:error.name==='AbortError'?'请求超过 '+timeout/1000+' 秒；请检查本地服务后重试':error.message,diagnostics:error.diagnostics||[]};
          const featureStates=new Map((error.featureStates||[]).map(f=>[f.id,f.state]));state.features.forEach(f=>f.status=featureStates.get(f.id)||'pending');
          renderAll();$('pipelineText').textContent=error instanceof TypeError?'本地服务未连接，请启动服务后点击重新构建。':buildError.message;
          $('statusMessage').textContent='构建未通过 · 请修正参数或重新构建';
        }finally{clearTimeout(timer);if(serial===requestSerial)buildBusy=false;}
      }
      function applyPlan(){ if(!pendingPlan?.document||pendingPlan.needsClarification)return;const plan=pendingPlan;pushHistory();invalidateBuild();delete state.documentId;adoptDocument(plan.document);state.revision++;renderAll();$('planDock').classList.remove('show');pendingPlan=null;buildWithBackend(plan); }

      function newDesign(){pushHistory();invalidateBuild();state=clone(initialState);removeReferenceImage();$('commandInput').value='';$('featureEditor').classList.remove('show');renderAll();$('commandInput').focus();$('pipelineText').textContent='先添加描述或参考图，生成建模步骤。';$('statusMessage').textContent='添加描述或参考图开始建模';}
      function downloadState(){if(!currentDocument||!buildResult){showToast('先成功构建再保存设计');return;}const blob=new Blob([JSON.stringify(currentDocument,null,2)],{type:'application/json'});const url=URL.createObjectURL(blob),a=document.createElement('a');a.href=url;a.download=(state.template||'generated-part')+'-rev-'+state.revision+'.aegis.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);showToast('版本化设计文件已保存');}
      function adjustViewScale(max){camera.near=Math.max(.001,max/10000);camera.far=Math.max(2000,max*25);camera.updateProjectionMatrix();controls.maxDistance=max*12;scene.fog.near=max*6;scene.fog.far=max*15;gridHelper.scale.setScalar(Math.max(1,max/180));}
      function fitView(){if(!modelGroup?.children.length)return;const box=new THREE.Box3().setFromObject(modelGroup),size=box.getSize(new THREE.Vector3()),center=box.getCenter(new THREE.Vector3()),max=Math.max(size.x,size.y,size.z);adjustViewScale(max);camera.position.set(center.x+max*2.15,center.y+max*1.6,center.z+max*2.15);controls.target.copy(center);camera.lookAt(center);controls.update();}
      function setView(kind){if(!modelGroup?.children.length)return;const box=new THREE.Box3().setFromObject(modelGroup),c=box.getCenter(new THREE.Vector3()),size=box.getSize(new THREE.Vector3()),d=Math.max(size.x,size.y,size.z)*3.1;camera.position.copy(c);if(kind==='front')camera.position.z+=d;if(kind==='top'){camera.position.y+=d;camera.position.z+=.01;}controls.target.copy(c);camera.lookAt(c);controls.update();}
      let toastTimer; function showToast(text){const el=$('toast');el.textContent=text;el.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('show'),2200);}

      const examplePrompts={plate:'生成铝制底板：140×90×12 mm，中央 Ø32 通孔，四角 Ø6 通孔，孔中心距板边 12 mm。顶面中央增加 Ø50、高 18 mm 的圆柱凸台，中央孔贯穿凸台。',shaft:'生成一根沿 Z 轴的三段阶梯轴：下段 Ø40×25 mm，中段 Ø24×80 mm，上段 Ø18×20 mm，同轴连成一个实体。',enclosure:'生成顶部开口的矩形外壳：外长 150 mm，外宽 100 mm，外高 60 mm，壁厚和底厚均为 4 mm。',bracket:'生成一块 L 型安装支架：底板 120×80×8，立板高 90×8，内侧 R6，底板四孔 Ø10，两条三角加强筋',flange:'做一个法兰传动轴：轴长 180，主轴 Ø30，两端 Ø60 法兰厚 12，法兰 6×Ø8 等分孔，键槽 8×4×50',gearbox:'做一个齿轮箱壳体：外包络 160×120×80，壁厚 6，顶部开口，四角安装座 Ø10，边缘圆角 R3'};
      async function requestPlan(template){
        const prompt=$('commandInput').value.trim();if(!prompt){showToast('先描述零件');return;}
        const provider=$('providerSelect').value||'auto';
        invalidatePlan();$('referenceError').textContent='';clearTimeout(toastTimer);$('toast').classList.remove('show');const serial=planSerial,controller=new AbortController();planController=controller;const timeout=template?15000:180000;const timer=setTimeout(()=>controller.abort(),timeout);$('planBtn').disabled=true;$('planBtn').textContent='正在生成…';$('statusMessage').textContent='正在生成建模步骤，完成后请检查尺寸。';
        try{const data=await fetchJson(template?'/api/plan':'/api/generate/plan',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(template?{prompt,template}:{prompt,image:referenceImageData,provider,hints:{}}),signal:controller.signal});if(serial!==planSerial)return;$('referenceError').textContent='';clearTimeout(toastTimer);$('toast').classList.remove('show');showPlan({...data,prompt});$('statusMessage').textContent=data.needsClarification?'需要补充信息后才能构建':'建模步骤已生成，检查后构建实体。';}
        catch(error){if(serial!==planSerial)return;const message=error.name==='AbortError'?'计划请求超过 '+(timeout/1000)+' 秒，请检查本地服务后重试':error instanceof TypeError?'本地服务未连接，请启动后重试':error.message;showToast(message);$('statusMessage').textContent='计划未生成 · '+message;$('referenceError').textContent=message;}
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
      function editFeatures(){
        const doc=currentDocument||state.genericDocument;if(!doc)return;
        $('featureJson').value=JSON.stringify(doc,null,2);$('featureEditorMessage').textContent='';$('featureEditor').classList.add('show');$('featureJson').focus();
      }
      async function validateFeatureEdit(){
        invalidatePlan();const serial=planSerial;$('validateFeaturesBtn').disabled=true;$('featureEditorMessage').textContent='';
        try{
          const candidate=JSON.parse($('featureJson').value);const validated=await fetchJson('/api/document/validate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(candidate)});
          if(serial!==planSerial)return;pushHistory();invalidateBuild();delete state.documentId;adoptDocument(validated.document);state.revision++;renderAll();$('featureEditor').classList.remove('show');buildWithBackend({document:validated.document});
        }catch(error){if(serial===planSerial)$('featureEditorMessage').textContent='校验未通过：'+(error instanceof SyntaxError?'JSON 格式错误，请检查逗号、括号和引号。':error.message);}
        finally{$('validateFeaturesBtn').disabled=false;}
      }
      function loadTemplate(template){$('commandInput').value=examplePrompts[template]||'';$('commandInput').dispatchEvent(new Event('input'));$('commandInput').focus();showToast('示例已填入，可修改描述再生成。');}
      document.querySelectorAll('.template-btn').forEach(btn=>btn.addEventListener('click',()=>loadTemplate(btn.dataset.template)));
      document.querySelectorAll('.example-chip').forEach(btn=>btn.addEventListener('click',()=>loadTemplate(btn.dataset.example)));
      $('planBtn').addEventListener('click',()=>requestPlan());
      $('applyPlanBtn').addEventListener('click',applyPlan); $('closePlanBtn').addEventListener('click',invalidatePlan); $('editPlanBtn').addEventListener('click',()=>{invalidatePlan();$('commandInput').focus();});
      $('undoBtn').addEventListener('click',undo); $('redoBtn').addEventListener('click',redo); $('newBtn').addEventListener('click',newDesign); $('saveBtn').addEventListener('click',downloadState);$('openBtn').addEventListener('click',()=>$('openFile').click());$('openFile').addEventListener('change',openDesign); $('fitBtn').addEventListener('click',fitView); $('frontBtn').addEventListener('click',()=>setView('front')); $('topBtn').addEventListener('click',()=>setView('top')); $('moreBtn').textContent='↻';$('moreBtn').title='重新构建';$('moreBtn').setAttribute('aria-label','重新构建');$('moreBtn').addEventListener('click',()=>buildWithBackend());
      $('uploadImageBtn').addEventListener('click',()=>$('referenceFile').click());$('referenceFile').addEventListener('change',uploadReferenceImage);$('removeImageBtn').addEventListener('click',removeReferenceImage);$('providerSelect').addEventListener('change',()=>{invalidatePlan();renderGenerationSource();});$('editFeaturesBtn').addEventListener('click',editFeatures);$('validateFeaturesBtn').addEventListener('click',validateFeatureEdit);$('closeFeaturesBtn').addEventListener('click',()=>$('featureEditor').classList.remove('show'));
      $('connectModelBtn').addEventListener('click',()=>toggleModelConnection(!$('modelConnection').classList.contains('show')));$('closeModelBtn').addEventListener('click',()=>toggleModelConnection(false));$('saveModelBtn').addEventListener('click',()=>saveModelConnection());$('disconnectModelBtn').addEventListener('click',()=>saveModelConnection(true));
      $('cancelBuildBtn').addEventListener('click',cancelBuild);
      $('commandInput').addEventListener('keydown',(e)=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('planBtn').click();}});
      $('commandInput').addEventListener('input',(e)=>{invalidatePlan();e.target.style.height='auto';e.target.style.height=Math.min(e.target.scrollHeight,84)+'px';});
      document.addEventListener('keydown',(e)=>{if(!(e.ctrlKey||e.metaKey))return;const key=e.key.toLowerCase();if(key==='s'){e.preventDefault();downloadState();return;}if(e.target.matches('input,textarea,select')||e.target.isContentEditable)return;if(key==='z'){e.preventDefault();e.shiftKey?redo():undo();}if(key==='y'){e.preventDefault();redo();}});
      try { initScene(); } catch (error) { console.error(error); $('engineBadge').textContent='视口不可用'; showToast('3D 引擎未加载'); } renderAll();buildWithBackend();
    })();
  