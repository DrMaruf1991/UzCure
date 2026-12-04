import {test,expect} from '@playwright/test';
import {mockRehabApi,PATIENT_ID,RUN_JOB} from './fixtures/rehab-generation';
import longCase from './fixtures/recovery-long-case.json';

for(const viewport of [{width:1440,height:900},{width:1180,height:720},{width:1180,height:620}]) {
 test(`long earlier case recovery remains clickable without overlap ${viewport.width}x${viewport.height}`,async({page},testInfo)=>{
  await page.setViewportSize(viewport);
  await page.addInitScript(()=>{
   localStorage.setItem('myrehab_lang','en');
   sessionStorage.setItem('uzcure.intakeDraft',JSON.stringify({patientId:42,scope:'1:qa',history:'Keep this newer unsent clinical history.',gender:'female',language:'ru'}));
  });
  await mockRehabApi(page);
  await page.route('**/case-input?*',route=>route.fulfill({json:{job_id:RUN_JOB,patient_id:PATIENT_ID,case_history_text:longCase.text,patient_gender:'female',output_language:'en',attachments_require_review:false}}));
  await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}&source_job_id=${RUN_JOB}`);
  await page.getByText('Review the earlier case',{exact:true}).click();
  const preview=page.getByTestId('submitted-case-recovery').locator('[data-recovery-case-text]');
  await expect(preview).toHaveText(longCase.text);
  expect(await preview.evaluate(e=>e.getBoundingClientRect().height)).toBeLessThanOrEqual(256);
  // From xl the editor gives way to the earlier case down to its 6rem floor
  // (the rebuilt intake, 2026-09-28); below xl it keeps its 12 rows.
  const floor=viewport.width>=1280?96:192;
  expect(await page.locator('#composer-history').evaluate(e=>e.getBoundingClientRect().height)).toBeGreaterThanOrEqual(floor);
  await expect(page.getByTestId('composer-generate')).toBeInViewport();
  await page.screenshot({path:testInfo.outputPath('expanded-before-click.png')});
  // Normal click must succeed: force:true would hide the actual live pointer interception.
  await page.getByRole('button',{name:'Use this earlier case',exact:true}).click({timeout:5000});
  await expect(page.locator('#composer-history')).toHaveValue(longCase.text);
  const editor=page.locator('#composer-history');
  expect(await editor.evaluate(e=>e.getBoundingClientRect().height)).toBeGreaterThanOrEqual(floor);
  const generate=page.getByTestId('composer-generate');
  await expect(generate).toBeInViewport();
  // The case card (SectionRow since the Align rebuild, 8c863cd1: a title
  // column beside a body column from @2xl, stacked below it) and the body's
  // own rows (recovery panel, editor) never overlap one another. Overlap is
  // measured as intersecting boxes, so it holds for the side-by-side and the
  // stacked layout alike; the retired WbCard header hook is not read.
  const overlaps=await page.locator('[data-composer-editor]').evaluate(card=>{
   const boxes=(root:Element)=>[...root.children].map(e=>({name:e.tagName,rect:e.getBoundingClientRect()})).filter(e=>e.rect.width&&e.rect.height);
   const clash=(root:Element)=>{
    const items=boxes(root);
    const hits:string[]=[];
    items.forEach((a,i)=>items.slice(i+1).forEach(b=>{
     const w=Math.min(a.rect.right,b.rect.right)-Math.max(a.rect.left,b.rect.left);
     const h=Math.min(a.rect.bottom,b.rect.bottom)-Math.max(a.rect.top,b.rect.top);
     if(w>1&&h>1)hits.push(`${a.name}/${b.name}`);
    }));
    return hits;
   };
   const body=card.lastElementChild;
   return [...clash(card),...(body&&body!==card.firstElementChild?clash(body):['no body'])];
  });
  expect(overlaps).toEqual([]);
  await page.getByRole('button',{name:'Restore my previous draft',exact:true}).click();
  await expect(editor).toHaveValue('Keep this newer unsent clinical history.');
 });
}
