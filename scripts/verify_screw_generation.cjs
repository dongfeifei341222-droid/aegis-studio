/* Live browser + local OCCT service smoke check. Requires Playwright. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require('playwright');

(async()=>{
  const browser = await chromium.launch({channel:'msedge',headless:true});
  const page = await browser.newPage({viewport:{width:1440,height:960}});
  const errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  try {
    await page.goto('http://127.0.0.1:4173/index.html');
    await page.waitForFunction(()=>!!document.querySelector('#providerSelect').title);
    assert.equal(await page.locator('#cancelPlanBtn').isVisible(),false);
    await page.locator('#providerSelect').selectOption('auto');
    await page.locator('#commandInput').fill('帮我生成个螺丝');
    const started=Date.now();
    const response=page.waitForResponse(r=>r.url().endsWith('/api/generate/plan'));
    await page.locator('#planBtn').click();
    const plan=await (await response).json();
    const planMs=Date.now()-started;
    assert(plan.document && !plan.needsClarification);
    assert.equal(plan.planningRoute,'local-fast-path');
    await page.locator('#planDock.show').waitFor();
    assert((await page.locator('#planNotes').innerText()).includes('无真实螺纹'));
    await page.locator('#applyPlanBtn').click();
    await page.waitForFunction(()=>document.querySelector('#exportLinks a[href*="format=step"]'),{},{timeout:45000});
    assert.equal(await page.locator('#featureTree .tree-node').count() >= 3,true);
    const stepUrl=await page.locator('#exportLinks a[href*="format=step"]').getAttribute('href');
    const step=await page.request.get(stepUrl);
    assert(step.ok());
    const bytes=await step.body();
    assert(bytes.toString('utf8').includes('ISO-10303-21'));
    const reportRoot=path.resolve(__dirname,'../reports');
    fs.writeFileSync(path.join(reportRoot,'screw-browser.step'),bytes);
    assert(await page.locator('#commandInput').isVisible());
    assert(await page.locator('#commandInput').isEditable());
    assert.equal(await page.locator('#toggleCommandBtn').count(),0);
    await page.locator('#commandInput').fill('生成 M8x30 六角头螺丝');
    assert.equal(await page.locator('#commandInput').inputValue(),'生成 M8x30 六角头螺丝');
    await page.screenshot({path:path.join(reportRoot,'screw-browser.png'),fullPage:true});
    const report={prompt:'帮我生成个螺丝',planMs,planningRoute:plan.planningRoute,parameters:plan.document.parameters,
      featureCount:plan.document.features.length,stepBytes:bytes.length,pageErrors:errors,status:'passed'};
    assert.deepEqual(errors,[]);
    fs.writeFileSync(path.join(reportRoot,'screw-browser-verification.json'),JSON.stringify(report,null,2));
    console.log(JSON.stringify(report,null,2));
  } catch(error) {
    console.log('UI failure',JSON.stringify({errors,status:await page.locator('#statusMessage').innerText(),pipeline:await page.locator('#pipelineText').innerText(),diagnostics:await page.locator('#diagnosticList').innerText()}));
    await page.screenshot({path:path.resolve(__dirname,'../reports/screw-browser-failure.png'),fullPage:true});
    throw error;
  } finally {await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
