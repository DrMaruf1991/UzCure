import {expect,test} from '@playwright/test';
import {API_GLOB} from './support/local-api';
const titles:Record<string,string>={en:'English source notice',ru:'Русское уведомление',uz:'Lotin xabari','uz-Cyrl':'Кирилл хабар'};
for(const locale of Object.keys(titles))test(`patient page and bell retain exact notification locale: ${locale}`,async({page})=>{
 const requested:string[]=[];
 await page.addInitScript(locale=>localStorage.setItem('uzcure.lang',locale),locale);
 await page.route(API_GLOB,async route=>{const u=new URL(route.request().url()),p=u.pathname.replace(/^\/api/,'');
 if(p==='/auth/session-context'||p==='/auth/me')return route.fulfill({json:{role:'patient',user_id:101,current_clinic_slug:'qa',workspace_read_only:false}});
 if(p==='/patient/notifications'){const selected=u.searchParams.get('lang')||'';requested.push(selected);return route.fulfill({json:{unread:{count:1},important:{count:0},read:{count:0},total_count:1,has_more:false,notifications:[{id:77,title:titles[selected]||'Unknown locale',message:'Original source CASE-42',type:'system',is_read:false,is_important:false,created_at:'2026-10-07T04:00:00Z',deep_link:null}]}});}
 if(p==='/patient/notifications/unread-count')return route.fulfill({json:{unread_count:1}});
 return route.fulfill({json:{},status:404});});
 await page.goto('/dashboard/patient-notifications',{waitUntil:'domcontentloaded'});
 await expect(page.locator('main [data-notification-id="77"]')).toContainText(titles[locale]);
 await page.getByTestId('shell-notifications').click();
 await expect(page.locator('[role=menu]')).toContainText(titles[locale]);
 expect(requested.length).toBeGreaterThanOrEqual(2);expect(requested.every(value=>value===locale)).toBe(true);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1)).toBe(true);
});
