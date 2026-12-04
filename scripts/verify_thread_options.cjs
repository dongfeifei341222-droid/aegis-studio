'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const reportRoot=path.resolve(__dirname,'../reports');
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  async function generate(){
    const response=page.waitForResponse(r=>r.url().endsWith('/api/screws/plan'));
    await page.locator('#planBtn').click();const result=await (await response).json();assert(result.document,JSON.stringify(result));return result;
  }
  async function build(){
    const jobResponse=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST');
    await page.locator('#applyPlanBtn').click();const job=await(await jobResponse).json();
    for(let i=0;i<100;i++){
      const response=await page.request.get('http://127.0.0.1:8000/api/jobs/'+job.id);const state=await response.json();
      if(['failed','timeout','cancelled'].includes(state.state))throw Error(JSON.stringify(state.diagnostics));
      if(state.state==='succeeded'){
        await page.waitForFunction(()=>document.querySelector('#exportLinks a[href*="format=step"]'),{},{timeout:10000});
        return state.result;
      }
      await page.waitForTimeout(500);
    }
    throw Error('Thread build did not complete');
  }
  try{
    await page.goto('http://127.0.0.1:4173/index.html');
    await page.locator('#commandInput').fill('生成 M8x20 六角头螺丝');
    await page.locator('#screwOptionsBtn').click();
    assert.equal(await page.locator('#commandInput').inputValue(),'生成 M8x20 六角头螺丝');
    assert(await page.locator('#screwOptions').isVisible());
    await page.locator('#screwMode').selectOption('real');
    await page.locator('#screwSpec').selectOption('8');
    await page.locator('#screwPitch').fill('1.25');
    await page.locator('#screwExtent').selectOption('partial');
    await page.locator('#screwThreadLength').fill('12');
    await page.locator('#screwHand').selectOption('left');
    await page.screenshot({path:path.join(reportRoot,'thread-options-desktop.png'),fullPage:true});
    const plan=await generate();assert.equal(plan.document.features[1].params.handedness,'left');
    const real=await build();assert.equal(real.stats.solidCount,1);
    const step=await page.request.get('http://127.0.0.1:8000'+real.files.step);assert(step.ok());
    fs.writeFileSync(path.join(reportRoot,'thread-options-left.step'),await step.body());
    await page.screenshot({path:path.join(reportRoot,'thread-options-real.png'),fullPage:true});
    await page.getByRole('button',{name:'修改螺纹 / 规格选项'}).click();
    assert.equal(await page.locator('#screwHand').inputValue(),'left');
    assert.equal(await page.locator('#screwThreadLength').inputValue(),'12');
    await page.locator('#screwMode').selectOption('simplified');
    assert(await page.locator('#screwPitch').isDisabled());
    const simplePlan=await generate();assert.equal(simplePlan.document.documentId,plan.document.documentId);
    const simple=await build();assert(simple.stats.volumeMm3>real.stats.volumeMm3+50);
    await page.getByRole('button',{name:'修改螺纹 / 规格选项'}).click();
    await page.locator('#screwMode').selectOption('real');await page.locator('#screwExtent').selectOption('partial');
    await page.locator('#screwThreadLength').fill('100');
    const invalid=page.waitForResponse(r=>r.url().endsWith('/api/screws/plan'));
    await page.locator('#planBtn').click();assert.equal((await invalid).status(),422);
    await page.waitForFunction(()=>!document.querySelector('#planBtn').disabled);
    assert((await page.locator('#referenceError').innerText()).includes('螺纹长度'));
    const mobile=await browser.newPage({viewport:{width:390,height:844}});
    await mobile.goto('http://127.0.0.1:4173/index.html');await mobile.locator('#screwOptionsBtn').click();
    await mobile.screenshot({path:path.join(reportRoot,'thread-options-mobile.png'),fullPage:true});
    assert(await mobile.locator('#screwOptions').isVisible());
    assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await mobile.close();
    assert.deepEqual(errors,[]);
    const report={status:'passed',choices:plan.screwOptions,realStats:real.stats,simplifiedStats:simple.stats,documentIdPreserved:true,pageErrors:errors};
    fs.writeFileSync(path.join(reportRoot,'thread-options-browser.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify({status:'passed',realVolume:real.stats.volumeMm3,simplifiedVolume:simple.stats.volumeMm3,realTriangles:real.stats.triangles,pageErrors:errors}));
  }catch(error){console.log('UI',await page.locator('#statusMessage').innerText());await page.screenshot({path:path.join(reportRoot,'thread-options-failure.png'),fullPage:true});throw error;}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
