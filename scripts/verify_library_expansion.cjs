'use strict';
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const {chromium}=require('playwright');
const reports=path.resolve(__dirname,'../reports');
(async()=>{
  const browser=await chromium.launch({channel:'msedge',headless:true}),errors=[],results=[];
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  page.on('pageerror',error=>errors.push(error.message));
  try{
    await page.goto('http://127.0.0.1:4173/index.html');await page.locator('#standardLibraryBtn').click();
    await page.locator('[data-family="iso4017"]').waitFor();
    assert.equal(await page.locator('.library-family').count(),24);
    assert((await page.locator('#libraryCatalogSummary').innerText()).includes('391'));
    await page.locator('#libraryCategory').selectOption('轴承');assert.equal(await page.locator('.library-family').count(),5);
    await page.locator('#librarySearch').fill('608');assert(await page.locator('.library-family').count()>0);
    await page.locator('[data-family="bearing_deep"]').click();
    assert((await page.locator('#librarySize option:checked').innerText()).includes('608'));
    assert(await page.locator('#libraryThreadField').isHidden());assert((await page.locator('#libraryGeometryNote').innerText()).includes('不含滚动体'));
    await page.screenshot({path:path.join(reports,'expanded-library-desktop.png'),fullPage:true});
    await page.locator('#librarySearch').fill('');await page.locator('#libraryCategory').selectOption('');
    const families=['din1662','din1665','iso7380_1','iso7380_2','iso1207','iso1580','iso4026','din557','din1665_nut','bearing_deep','bearing_capped','bearing_angular','bearing_roller','bearing_tapered'];
    for(const family of families){
      if(await page.locator('#standardLibrary').isHidden())await page.locator('#standardLibraryBtn').click();
      await page.locator('[data-family="'+family+'"]').click();
      if(await page.locator('#libraryThreadField').isVisible())await page.locator('#libraryThread').selectOption('simplified');
      const planned=page.waitForResponse(r=>r.url().endsWith('/api/library/plan'));
      const jobResponse=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST');
      await page.locator('#insertLibraryPartBtn').click();const plan=await(await planned).json();assert(plan.document);
      const job=await(await jobResponse).json();
      await page.waitForFunction(()=>!!document.querySelector('#exportLinks a[href*="format=step"]'),{},{timeout:70000});
      const built=await(await page.request.get('http://127.0.0.1:8000/api/jobs/'+job.id)).json();
      assert.equal(built.state,'succeeded');assert.equal(built.result.stats.solidCount,1);
      const exported=await page.request.get('http://127.0.0.1:8000'+built.result.files.step);assert(exported.ok());assert((await exported.body()).length>1000);
      results.push({family,name:built.result.document.name,valid:built.result.stats.valid,solidCount:built.result.stats.solidCount});
    }
    assert.equal(await page.locator('#partCount').innerText(),'14 件');
    await page.screenshot({path:path.join(reports,'expanded-library-parts.png'),fullPage:true});
    const mobile=await browser.newPage({viewport:{width:390,height:844}});mobile.on('pageerror',error=>errors.push(error.message));
    await mobile.goto('http://127.0.0.1:4173/index.html');await mobile.locator('#standardLibraryBtn').click();await mobile.locator('[data-family="bearing_deep"]').waitFor();
    await mobile.locator('#libraryCategory').selectOption('轴承');await mobile.locator('#librarySearch').fill('608');await mobile.locator('[data-family="bearing_deep"]').click();
    assert(await mobile.locator('#insertLibraryPartBtn').isEnabled());assert(await mobile.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await mobile.screenshot({path:path.join(reports,'expanded-library-mobile.png'),fullPage:true});await mobile.close();
    assert.deepEqual(errors,[]);const report={status:'passed',familyCount:24,sizeCount:391,variantCount:1728,searchByBearingDesignation:true,categories:true,inserted:results,mobile:true,pageErrors:errors};
    fs.writeFileSync(path.join(reports,'expanded-library-browser.json'),JSON.stringify(report,null,2));console.log(JSON.stringify(report));
  }catch(error){await page.screenshot({path:path.join(reports,'expanded-library-failure.png'),fullPage:true});throw error;}
  finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
