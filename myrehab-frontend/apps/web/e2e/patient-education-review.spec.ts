import { expect, test, type Page } from '@playwright/test';
import { API_GLOB } from './support/local-api';
const hash='a'.repeat(64), revision='b'.repeat(64);
const card={id:91,content_hash:hash,delivery_authorized:false,latest_review:null,content:{patient_id:42,title_en:'Synthetic English card',content_en:'Recorded English content',action_item:'Recorded English action',title_ru:'Сохранённая карточка',content_ru:'Сохранённый русский текст',title_uz:'Saqlangan kartochka',content_uz:'Saqlangan matn',original_language:'en',was_translated:true}};
const evidence={card_id:91,content_hash:hash,plan_id:7,plan_revision:revision,evidence:[{evidence_id:'PMID:12345',title:'Synthetic retrieved source',passage:'Exact retrieved passage shown for clinician review.',url:'https://pubmed.ncbi.nlm.nih.gov/12345/',source:'pubmed',retraction_status:'not_retracted',publication_types:['Clinical Trial']}]};
async function mount(page:Page,locale='en',mode='ok') {
 let authorized=false,revoked=false;const writes:unknown[]=[];
 await page.addInitScript(locale=>localStorage.setItem('uzcure.lang',locale),locale);
 await page.route(API_GLOB,async route=>{const p=new URL(route.request().url()).pathname.replace(/^\/api/,'');const json=(body:unknown,status=200)=>route.fulfill({status,json:body});
 if(p==='/auth/session-context')return json({role:'doctor',user_id:1,current_clinic_slug:'qa',workspace_read_only:mode==='read_only'});
 if(p==='/doctor-patient/my')return json([{patient_id:42,name:'Synthetic Patient A'}]);
 if(p==='/doctor-patient/patient/42/chart')return json({patient_id:42,medications:[],recent_symptoms:[],alerts:[],recent_task_executions:[]});
 if(p==='/plans/patient/42')return json([{plan_id:7,version_number:2,status:'approved'}]);
 if(p==='/plans/jobs')return json({items:[]});
 if(p==='/patient-vitals/42')return json({vitals:[]});
 if(p==='/doctor/education/patients/42/cards')return json({cards:[{...card,content:mode==='wrong_patient'?{...card.content,patient_id:43}:card.content,delivery_authorized:authorized,latest_review:authorized||revoked?{review_id:11,valid_until:'2099-01-01T00:00:00Z',revoked_at:revoked?'2026-10-07T00:00:00Z':null}:null}],offset:0,limit:20});
 if(p.endsWith('/review-context'))return json(mode==='citation_only'?{...evidence,evidence:[{...evidence.evidence[0],passage:''}]}:evidence);
 if(p.endsWith('/reviews')&&route.request().method()==='POST') {writes.push(route.request().postDataJSON());if(mode==='stale')return json({detail:'education_review_revision_changed'},409);if(mode==='uncertain')return route.abort();authorized=true;return json({review_id:11,content_hash:hash,plan_revision:revision,valid_until:'2099-01-01T00:00:00Z'},201);}
 if(p.endsWith('/revoke')){writes.push({revoke:true});authorized=false;revoked=true;return json({review_id:11,revoked:true});}
 return json({},404);
 });
 await page.goto('/dashboard/patient-chart?patient_id=42#p360-education',{waitUntil:'domcontentloaded'});
 await expect(page.locator('[data-patient-education-review]')).toBeVisible();return writes;
}
const cardName = /Card 91|Карточка 91|Kartochka 91/;
async function prepare(page:Page){const row=page.locator('[data-education-card]');await row.getByText(cardName).click();await row.getByRole('combobox',{name:/Choose the current approved plan|Выберите текущий утверждённый план|Joriy tasdiqlangan rejani tanlang|Жорий тасдиқланган режани танланг/}).selectOption('7');await row.getByRole('button',{name:/Load retrieved evidence|Загрузить полученные источники|Olingan dalillarni yuklash|Олинган далилларни юклаш/}).click();return row;}
for(const locale of ['en','ru','uz','uz-Cyrl']) test(`explicit card evidence review and revoke: ${locale}`,async({page})=>{
 const writes=await mount(page,locale);const row=await prepare(page);
 await expect(row.locator('[data-education-language]')).toHaveCount(3);
 await expect(row.getByText(evidence.evidence[0].passage,{exact:true})).toBeVisible();
 await expect(row.locator('input[type=checkbox]:checked')).toHaveCount(0);
 await expect(row.locator('input[type=datetime-local]')).toHaveValue('');
 const save=row.locator('[data-education-record-review]');await expect(save).toBeDisabled();
 await row.locator('input[type=checkbox]').first().check();await expect(save).toBeDisabled();
 await row.locator('input[type=datetime-local]').fill('2099-01-01T12:00');await expect(save).toBeDisabled();
 await row.locator('input[type=checkbox]').last().check();await expect(save).toBeEnabled();
 if(locale==='en')await page.screenshot({path:`../../../../outputs/patient-information-review-${test.info().project.name}.png`,fullPage:true});
 await save.click();await expect(page.locator('[data-education-authorized=true]')).toBeVisible();
 expect(writes).toHaveLength(1);expect(writes[0]).toMatchObject({plan_id:7,expected_content_hash:hash,expected_plan_revision:revision,evidence_ids:['PMID:12345'],reviewed_content_and_evidence:true});
 await page.locator('[data-education-card]').getByText(cardName).click();await page.locator('[data-education-card]').getByRole('button',{name:/Revoke this review|Отозвать эту проверку|Bu koʻrib chiqishni bekor qilish|Бу кўриб чиқишни бекор қилиш/}).click();
 await expect(page.locator('[data-education-authorized=false]')).toBeVisible();expect(writes).toHaveLength(2);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth)).toBe(true);
});
for(const mode of ['stale','uncertain'])test(`no false card authorization on ${mode}`,async({page})=>{const writes=await mount(page,'en',mode);const row=await prepare(page);await row.locator('input[type=checkbox]').first().check();await row.locator('input[type=datetime-local]').fill('2099-01-01T12:00');await row.locator('input[type=checkbox]').last().check();await row.locator('[data-education-record-review]').click();await expect(row.getByRole('alert')).toBeVisible();await expect(row.locator('[data-education-authorized=false]')).toBeVisible();expect(writes).toHaveLength(1);if(mode==='stale')await expect(row.locator('[data-education-review-context]')).toHaveCount(0);else await expect(row.locator('[data-education-record-review]')).toBeDisabled();});
for(const mode of ['wrong_patient','citation_only'])test(`card scope rejects ${mode}`,async({page})=>{const writes=await mount(page,'en',mode);if(mode==='wrong_patient'){await expect(page.locator('[data-patient-education-review] [role=alert]')).toBeVisible();await expect(page.locator('[data-education-card]')).toHaveCount(0);}else{const row=await prepare(page);await expect(row.getByRole('alert')).toBeVisible();await expect(row.locator('[data-education-review-context]')).toHaveCount(0);}expect(writes).toHaveLength(0);});

test('read-only workspace cannot record a card review',async({page})=>{const writes=await mount(page,'en','read_only');const row=await prepare(page);await row.locator('input[type=checkbox]').first().check();await row.locator('input[type=datetime-local]').fill('2099-01-01T12:00');await row.locator('input[type=checkbox]').last().check();await expect(row.locator('[data-education-record-review]')).toBeDisabled();expect(writes).toHaveLength(0);});
