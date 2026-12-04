'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const reports=path.resolve(__dirname,'../reports');
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true});
  const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[],built=[];
  page.on('pageerror',error=>errors.push(error.message));
  page.on('request',request=>{assert(!request.url().includes('/api/generate/'),'Library must not call cloud planning');});
  async function open(family){
    await page.locator('#standardLibraryBtn').click();
    await page.locator('[data-family="'+family+'"]').click();
  }
  async function insert(){
    const response=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST');
    await page.locator('#insertLibraryPartBtn').click();const job=await(await response).json();
    await page.waitForFunction(()=>document.querySelector('#exportLinks a[href*="format=step"]'),{},{timeout:70000});
    const result=await(await page.request.get('http://127.0.0.1:8000/api/jobs/'+job.id)).json();
    assert.equal(result.state,'succeeded');assert.equal(result.result.stats.solidCount,1);built.push(result.result);
    return result.result;
  }
  try{
    await page.goto('http://127.0.0.1:4173/index.html');
    await open('iso4762');assert.equal(await page.locator('.library-family').count(),24);
    await page.locator('#librarySearch').fill('ISO 7089');assert.equal(await page.locator('.library-family').count(),1);
    await page.locator('#librarySearch').fill('not-a-standard');assert.equal(await page.locator('.library-family').count(),0);assert(await page.locator('#insertLibraryPartBtn').isDisabled());
    await page.locator('#librarySearch').fill('');await page.locator('[data-family="iso4762"]').click();
    assert.equal(await page.locator('#libraryThread').inputValue(),'real');await page.locator('#libraryLength').selectOption('16');
    await page.screenshot({path:path.join(reports,'standard-library-desktop.png'),fullPage:true});
    const screw=await insert();assert.equal(await page.locator('#partCount').innerText(),'1 件');
    assert(screw.document.features.some(f=>f.op==='external_thread'));
    const step=await page.request.get('http://127.0.0.1:8000'+screw.files.step);assert(step.ok());assert((await step.body()).length>1000);
    await open('iso7089');assert(await page.locator('#libraryThreadField').isHidden());
    await insert();assert.equal(await page.locator('#partCount').innerText(),'2 件');
    const thickness=page.locator('#parameter-thickness');const rebuildRequest=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST');await thickness.fill('2');await thickness.press('Tab');await rebuildRequest;
    await page.waitForFunction(()=>document.querySelector('#exportLinks a[href*="format=step"]')&&document.querySelector('#parameter-thickness')?.value==='2',{},{timeout:60000});
    await page.locator('.part-select').first().click();
    assert((await page.locator('#viewTitleText').innerText()).includes('ISO 4762'));
    assert(await page.locator('#exportLinks a[href*="format=step"]').isVisible());
    await page.locator('.part-select').nth(1).click();assert.equal(await thickness.inputValue(),'2');
    await open('iso4032');assert((await page.locator('#libraryGeometryNote').innerText()).includes('无真实内螺纹'));
    await insert();assert.equal(await page.locator('#partCount').innerText(),'3 件');
    await page.screenshot({path:path.join(reports,'standard-library-inserted.png'),fullPage:true});
    await open('iso4017');await page.locator('#librarySize').selectOption('M10-1.5');await page.locator('#libraryLength').selectOption('100');await page.locator('#libraryThread').selectOption('real');
    assert(await page.locator('#insertLibraryPartBtn').isDisabled());assert((await page.locator('#libraryMessage').innerText()).includes('64'));
    await page.locator('#librarySearch').focus();await page.keyboard.press('Escape');assert(await page.locator('#standardLibrary').isHidden());
    assert.equal(await page.locator('#standardLibraryBtn').evaluate(el=>el===document.activeElement),true);
    // A rejected plan preserves the current part and gives a visible reason.
    await open('iso7089');
    await page.route('**/api/library/plan',route=>route.fulfill({status:422,contentType:'application/json',body:JSON.stringify({detail:'测试规格无效，请重新选择'})}));
    await page.locator('#insertLibraryPartBtn').click();await page.waitForFunction(()=>document.querySelector('#libraryMessage').textContent.includes('测试规格无效'));
    assert.equal(await page.locator('#partCount').innerText(),'3 件');await page.unroute('**/api/library/plan');
    await page.locator('#closeLibraryBtn').click();
    // Existing smooth parts can gain real thread without replacing the part,
    // resetting edited dimensions or losing their socket feature.
    await open('iso4762');await page.locator('#libraryLength').selectOption('16');await page.locator('#libraryThread').selectOption('simplified');
    const smooth=await insert();assert.equal(await page.locator('#partCount').innerText(),'4 件');
    const threadedResponse=page.waitForResponse(r=>r.url().endsWith('/api/library/thread'));
    await page.locator('#addLibraryThreadBtn').click();const threadedPlan=await(await threadedResponse).json();
    assert.equal(threadedPlan.document.documentId,smooth.document.documentId);assert.deepEqual(threadedPlan.document.parameters,smooth.document.parameters);
    await page.waitForFunction(()=>document.querySelector('#exportLinks a[href*="format=step"]')&&document.querySelector('#viewTitleText').textContent.includes('真实牙'),{},{timeout:70000});
    assert.equal(await page.locator('#partCount').innerText(),'4 件');assert.equal(await page.locator('#addLibraryThreadBtn').count(),0);
    await page.screenshot({path:path.join(reports,'standard-library-thread-converted.png'),fullPage:true});
    // Late planning cannot insert into a newly created part.
    await open('iso7089');let release;const held=new Promise(resolve=>release=resolve);
    await page.route('**/api/library/plan',async route=>{const response=await route.fetch();await held;await route.fulfill({response});});
    const pending=page.waitForRequest('**/api/library/plan');await page.locator('#insertLibraryPartBtn').click();await pending;
    await page.locator('#addPartBtn').click();release();await page.waitForTimeout(700);
    assert.equal(await page.locator('#partCount').innerText(),'5 件');assert.equal(await page.locator('#exportLinks a').count(),0);
    const mobile=await browser.newPage({viewport:{width:390,height:844}});await mobile.goto('http://127.0.0.1:4173/index.html');
    await mobile.locator('#standardLibraryBtn').click();await mobile.locator('[data-family="iso7089"]').click();
    assert(await mobile.locator('#insertLibraryPartBtn').isVisible());assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await mobile.screenshot({path:path.join(reports,'standard-library-mobile.png'),fullPage:true});await mobile.close();
    assert.deepEqual(errors,[]);
    const report={status:'passed',inserted:built.map(r=>({name:r.document.name,stats:r.stats})),defaultRealThread:true,existingSmoothConversion:true,partPreservation:true,parameterEditing:true,rejectionPreservesPart:true,staleResponseIgnored:true,mobile:true,pageErrors:errors};
    fs.writeFileSync(path.join(reports,'standard-library-browser.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
  }catch(error){await page.screenshot({path:path.join(reports,'standard-library-failure.png'),fullPage:true});throw error;}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
