import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const jobId = 'set2-risk-0001';

const cases = [
  {
    id: 'set2-c1', locale: 'en', patient: 'Search by patient name or ID', historyLabel: 'Case history', verdict: 'Contraindicated', reject: 'Reject', nutrition: 'Individualized diet plan', closure: 'Clinical closure required',
    history: 'A 55-year-old woman is 5 months after right modified radical mastectomy and axillary dissection for invasive ductal carcinoma pT2N2aM0, ER+/PR+/HER2−. She completed four dose-dense doxorubicin/cyclophosphamide cycles and 7 of 12 weekly paclitaxel doses, remaining in active adjuvant treatment. She has obesity, controlled hypertension and prediabetes. She reports right-arm swelling, shoulder restriction, fatigue 7/10, distal numbness, reduced walking endurance and two recent near-falls. BP 118/72, HR 104, temperature 37.8°C. Right shoulder flexion 108°, abduction 92°; arm circumference exceeds left by 2.4--3.1 cm. QuickDASH 58/100; 6-minute walk 386 m. A new warm erythematous 6×8 cm area is present on the medial upper arm. LVEF declined from 63% pre-treatment to 49%. Hb 9.2 g/dL, WBC 2.4×10⁹/L, ANC 0.8×10⁹/L, platelets 104×10⁹/L, CRP 31 mg/L. Current treatment: paclitaxel 80 mg/m² IV weekly; amlodipine 5 mg daily, ondansetron 8 mg every 8 hours as needed, dexamethasone 8 mg according to chemotherapy protocol, paracetamol up to 3 g/day and omeprazole 20 mg daily. Last night temperature reached 38.4°C; she reports new exertional palpitations and worsening breathlessness.',
  },
  {
    id: 'set2-c2', locale: 'ru', patient: 'Поиск по имени пациента или ID', historyLabel: 'История болезни', verdict: 'Противопоказано', reject: 'Отклонить', nutrition: 'Индивидуальный план питания', closure: 'Требуется клиническое закрытие',
    history: 'Мужчина 68 лет, 6-я неделя после ишемического инсульта в вертебробазилярном бассейне с инфарктами правого полушария мозжечка и латеральных отделов продолговатого мозга, ранняя подострая стадия. В остром периоде были выраженная атаксия, дизартрия и дисфагия. Анамнез: АГ, СД2, дислипидемия, ХОБЛ GOLD 2 и хроническая сенсоневральная тугоухость. До инсульта полностью самостоятельный. Сейчас выраженная туловищная и правосторонняя конечностная атаксия, широкая база ходьбы, головокружение при поворотах головы, дизартрия и дисфагия. Berg 19/56, FAC 2, Barthel 55/100. FEES выявляет остатки в грушевидных синусах и эпизоды проникновения жидкости в преддверие гортани. SpO2 93% в покое, снижается до 89% после 100 м. КТ грудной клетки: эмфизема без острой инфильтрации. Hb 13,5 г/дл, WBC 8,1×10⁹/л, Na 132 ммоль/л, K 4,2 ммоль/л, креатинин 1,0 мг/дл, HbA1c 8,0%. Принимает клопидогрел 75 мг/сут, аторвастатин 40 мг/сут, периндоприл 5 мг/сут, индапамид 1,5 мг/сут, метформин 1000 мг 2 раза/сут, инсулин гларгин 16 ЕД/сут, тиотропий 18 мкг ингаляционно 1 раз/сут и сальбутамол 100 мкг 1--2 ингаляции при необходимости. За последние сутки дважды возникала рвота после выраженного головокружения; сегодня натрий 132 ммоль/л против 137 неделю назад.',
  },
  {
    id: 'set2-c3', locale: 'uz', patient: 'Bemor ismi yoki ID boʻyicha qidiring', historyLabel: 'Kasallik tarixi', verdict: 'Qarshi koʻrsatilgan', reject: 'Rad etish', nutrition: 'Individual ovqatlanish rejasi', closure: 'Klinik yopish talab etiladi',
    history: "63 yoshli ayol 4 oy oldin L4--L5 degenerativ spondilolistez va og'ir markaziy stenoz sababli dekompressiya va instrumentatsiyalangan fusion operatsiyasini o'tkazgan. Hozir kech subakut postoperativ bosqich. Anamnezida 2-tur diabet, osteoporoz, semizlik, gipertoniya va ikki tomonlama tizza osteoartriti bor. Operatsiyagacha neurogenic claudication sabab 80--100 m dan ortiq yura olmagan. Hozir bel og'rig'i 4/10, chap oyoqda radikulyar og'riq 5/10, oyoqlarda kuchsizlik va zinada qiyinchilik bor. Chap ankle dorsiflexion 3+/5, great-toe extension 3/5; o'ng 4+/5. TUG 18.9 soniya, 6 daqiqalik yurish 298 m. Nazorat KTda konstruksiya joyida, ammo L5--S1 darajada og'ir degenerativ disk kasalligi mavjud. Hb 10.7 g/dL, vitamin D 13 ng/mL, kreatinin 0.88 mg/dL, HbA1c 8.3%, CRP 8 mg/L. Dorilar: metformin 1000 mg 2 mahal, gliclazide MR 60 mg ertalab, losartan 50 mg/kun, amlodipine 5 mg/kun, alendronate 70 mg haftasiga bir marta, cholecalciferol 2000 IU/kun, pregabalin 75 mg 2 mahal va paracetamol maksimal 3 g/kun. Oxirgi 36 soatda chap oyoq dorsifleksiyasi avvalgidan yomonlashganini, perineal sohada yangi uvishish va siyishni boshlash qiyinlashganini aytadi.",
  },
  {
    id: 'set2-c4', locale: 'uz-Cyrl', patient: 'Бемор исми ёки ID бўйича қидиринг', historyLabel: 'Касаллик тарихи', verdict: 'Қарши кўрсатилган', reject: 'Рад этиш', nutrition: 'Индивидуал овқатланиш режаси', closure: 'Клиник ёпиш талаб этилади',
    history: '70 ёшли эркак Паркинсон касаллиги билан 9 йилдан бери касал, ҳозир Hoehn--Yahr III босқич, мотор флуктуациялар ва freezing of gait мавжуд. Қўшимча касалликлар: ортостатик гипотензия, простата бези гиперплазияси, сурункали қабзият, енгил когнитив бузилиш ва бел умуртқасида дегенератив ўзгаришлар. Охирги 6 ойда 5 марта йиқилган. Уйда рафиқаси билан яшайди, кийиниш ва душда қисман ёрдам талаб қилади. MDS-UPDRS III "ON" ҳолатда 36 балл. TUG оддий 17,4 с, dual-task TUG 27,8 с. 6 дақиқалик юриш 310 м. АД 132/78 ётган ҳолда ва 98/62 тик турганидан 3 дақиқа кейин. MoCA 23/30. Дорилар: levodopa/carbidopa 100/25 mg 1,5 таблетка соат 07:00, 11:00, 15:00 ва 19:00; entacapone 200 mg ҳар бир levodopa дозаси билан; rasagiline 1 mg эрталаб; tamsulosin 0,4 mg кечқурун; polyethylene glycol 17 g/сут. Охирги ҳафтада эрталабки "OFF" даври узайган, икки марта қисқа ҳушдан кетишга яқин ҳолат бўлган. Кеча кечқурун рафиқаси беморнинг янги пайдо бўлган визуал галлюцинацияларини ва тунги безовталигини қайд этган.',
  },
] as const;

async function mockDoctor(page: import('@playwright/test').Page, locale: string) {
  await page.addInitScript((language) => localStorage.setItem('myrehab_lang', language), locale);
  await page.route('**/auth/session-context', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ role: 'doctor', user_id: 7 }) }));
  await page.route('**/doctor-patient/my', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify([{ patient_id: 42, name: 'Set 2 patient', diagnosis: 'Risk review' }]) }));
  await page.route('**/plans/jobs?patient_id=*', (route) => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ items: [] }) }));
}

for (const fixture of cases) {
  test(`${fixture.id} preserves localized intake and urgent closure hierarchy`, async ({ page }) => {
    await mockDoctor(page, fixture.locale);
    await page.setViewportSize({ width: 360, height: 780 });
    await page.goto(`${basePath}/dashboard/composer`, { waitUntil: 'domcontentloaded' });
    /* The patient field is a combobox over the roster, labelled by its search
       prompt; since the Align rebuild (8c863cd1) the word "Patient" names the
       SECTION that holds it (aria-labelledby composer-patient-section), so a
       label match on it resolved to the section. Typing the ID binds them. */
    const patient = page.getByRole('combobox', { name: fixture.patient, exact: true });
    await patient.fill('42');
    await expect(page.locator('#composer-generate-target')).toContainText('42');
    const history = page.getByRole('textbox', { name: fixture.historyLabel, exact: true });
    await history.fill(fixture.history);
    await expect(history).toHaveValue(fixture.history);
    await expect(page.getByRole('button', { name: /Generate|Создать|yaratish|яратиш/i })).toBeEnabled();
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
    const accessibility = await new AxeBuilder({ page }).include('main').withTags(['wcag2a', 'wcag2aa']).analyze();
    expect(accessibility.violations).toEqual([]);

    await page.route(`**/plans/jobs/${jobId}`, (route) => route.fulfill({
      status: 200, contentType: 'application/json', body: JSON.stringify({
        job_id: jobId, status: 'succeeded', progress_step: 'done', verdict: 'contraindicated', is_actionable: false, liveness: 'terminal',
        result: { verdict: 'contraindicated', abstention_reason: 'Urgent medical review is required.', phases: [], plan_metadata: { patient_name: 'Set 2 patient', total_duration_weeks: 12 }, diet_plan: { recommended_foods: [{ category: 'Secondary nutrition' }] } },
      }),
    }));
    await page.goto(`${basePath}/dashboard/composer?job_id=${jobId}`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByText(fixture.verdict, { exact: true }).first()).toBeVisible();
    await expect(page.getByText(fixture.closure, { exact: true })).toBeVisible();
    await expect(page.getByRole('heading', { name: fixture.nutrition })).toHaveCount(0);
    await expect(page.locator('[data-plan-timeline]')).toHaveCount(0);
    await expect(page.locator('[data-plan-tile]').filter({ hasText: /Total duration|Общая продолжительность|Umumiy davomiylik|Умумий давомийлик/ })).toHaveCount(0);
    // The decision bar's one Reject action (screen.rejectAction since the Align
    // rebuild, 8c863cd1); the reason form's heading still says "Reject plan".
    await expect(page.getByRole('button', { name: fixture.reject, exact: true })).toHaveCount(1);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
}
