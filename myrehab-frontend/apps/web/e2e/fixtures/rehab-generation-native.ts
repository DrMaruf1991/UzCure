/* Native-language clinical payloads, for the four-language gate the board
 * asked for (round 2, D19/D21): the plan BODY in Russian and in Uzbek Latin,
 * as the generator writes it for a patient in that language, so the visual
 * and language-of-parts assertions run on real Cyrillic and Latin Uzbek text
 * rather than on the English fixture under a translated interface.
 *
 * Shaped exactly like PLAN_RESULT (rehab-generation.ts); only the clinical
 * strings differ. Keep both in step with that fixture's structure. */
import { PLAN_RESULT } from './rehab-generation';

type Dict = Record<string, unknown>;

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

export const PLAN_RESULT_RU: Dict = (() => {
  const r = clone(PLAN_RESULT) as Dict;
  const meta = r.plan_metadata as Dict;
  meta.patient_name = 'Дильшод Каримов';
  meta.diagnosis_short = 'Постинсультный левосторонний гемипарез, подострая фаза';
  meta.post_discharge_note = 'Домашнюю программу начинать после того, как физиотерапевт отделения подтвердит безопасность перемещений.';
  const phases = r.phases as Dict[];
  const ph = [
    {
      phase_name: 'Стойка и безопасные перемещения',
      goal: 'Стоять две минуты без опоры и пересаживаться с кровати на стул без помощи',
      entry_criteria: 'Сидит без опоры пять минут; артериальное давление ниже 160/100 перед занятием',
      progression_criteria: 'Шкала Берга выше 36 и ни одного эпизода почти падения за неделю',
      regression_criteria: 'Падение или систолическое давление в покое выше 170 мм рт. ст.',
      exercises: [
        { name: 'Вставание со стула с приподнятым сиденьем', instructions: 'Стопы на ширине плеч, нос над носками, оттолкнуться обеими ногами и выпрямиться; садиться медленно, за три секунды.', precautions: 'Первую неделю под присмотром, пока не пройдёт неделя без почти падений', monitoring: 'Головокружение при вставании; отдых и повторное измерение давления при его появлении', intensity: 'Лёгкая или умеренная нагрузка', regression: 'Опора на руки, если колено подгибается' },
        { name: 'Перенос веса стоя у кухонной стойки', instructions: 'Руки на стойке, перенести вес на левую ногу и удерживать; бедро над стопой.', monitoring: 'Переразгибание левого колена', intensity: 'Лёгкая', regression: 'Вернуться к опоре обеими руками' },
        { name: 'Тыльное сгибание стопы сидя с эспандером', instructions: 'Лента вокруг переднего отдела стопы, закреплена за ножку стула; тянуть носок к голени и медленно опускать.', precautions: 'Ослабить ленту, если стопа бледнеет или немеет', monitoring: 'Судорога икры', intensity: 'Лёгкая лента', regression: 'Выполнять без ленты' },
      ],
    },
    {
      phase_name: 'Восстановление ходьбы и лестница',
      goal: 'Пройти 100 м в помещении с тростью и подняться на шесть ступеней с перилами',
      entry_criteria: 'Две минуты стоя без опоры; перемещения самостоятельно',
      progression_criteria: 'Десятиметровый тест ходьбы быстрее 20 с с тростью',
      regression_criteria: 'Подгибание левого колена более одного раза за занятие',
      exercises: [
        { name: 'Подъёмы на ступеньку 10 см', instructions: 'Начинать с левой ноги, ставить всю стопу на ступеньку, полностью выпрямить колено перед спуском.', contraindications: 'Не выполнять, если систолическое давление в покое выше 160/100 или было падение за последние сутки', precautions: 'Перила или супруга в пределах досягаемости', monitoring: 'Пульс выше 120 или одышка, мешающая говорить', intensity: 'Умеренная', regression: 'Ступенька 5 см или опора на руку' },
      ],
    },
    {
      phase_name: 'Ходьба вне дома и выносливость',
      goal: 'Пройти 400 м на улице с тростью и остановками для отдыха',
      entry_criteria: '100 м в помещении с тростью и без почти падений две недели',
      progression_criteria: 'Шестиминутный тест ходьбы более 200 м',
      regression_criteria: 'Две остановки для отдыха на первых 100 м',
      exercises: [
        { name: 'Интервальная ходьба на улице', instructions: 'Идти три минуты, отдыхать минуту сидя, повторить пять раз; первую неделю рядом супруга.', precautions: 'Ровная дорога, светлое время, телефон с собой', monitoring: 'Боль в груди, новая слабость или нарушение речи: остановиться и позвонить в клинику', intensity: 'Разговорный темп', regression: 'Двухминутные интервалы' },
      ],
    },
  ];
  const RU_FREQ: Record<string, string> = { 'Twice daily': 'Дважды в день', Daily: 'Ежедневно', 'Every other day': 'Через день' };
  const RU_WEEKS = ['Недели 1–3', 'Недели 4–6', 'Недели 7–8'];
  phases.forEach((phase, i) => {
    Object.assign(phase, { phase_name: ph[i].phase_name, goal: ph[i].goal, entry_criteria: ph[i].entry_criteria, progression_criteria: ph[i].progression_criteria, regression_criteria: ph[i].regression_criteria, duration: RU_WEEKS[i] ?? phase.duration });
    (phase.exercises as Dict[]).forEach((ex, j) => {
      Object.assign(ex, ph[i].exercises[j]);
      const f = String(ex.frequency ?? '');
      if (RU_FREQ[f]) ex.frequency = RU_FREQ[f];
    });
  });
  (r.medication_schedule as Dict[]).forEach((m, i) => {
    m.instructions = i === 0 ? 'Принимать перед утренним занятием; измерить давление через 30 минут в дни занятий.' : 'Во время еды; на прогулках иметь при себе таблетки глюкозы.';
  });
  const inter = (r.drug_interactions as Dict[])[0];
  inter.title = 'Амлодипин + физическая нагрузка';
  inter.description = 'Вазодилатация при нагрузке может вызвать головокружение при вставании; подниматься медленно после упражнений сидя или на полу.';
  (r.safety_alerts as Dict[])[0] = { alert: 'Задокументировано почти падение на 12-й день', detail: 'Упражнения стоя первую неделю под присмотром; без упражнений на одной ноге, пока шкала Берга не превысит 36.' };
  /* The remaining clinical strings, so the Russian plan carries no English
     (the four-language audit found them rendered as Russian). */
  (r.plan_metadata as Dict).reward_day = 'Воскресенье: облегчённый день, только ходьба';
  const RU_PROGRESSION = [
    ['Понизить стул на одну подушку, когда восемь повторений даются легко', 'Оторвать кончики пальцев от стойки на время удержания', 'Лента средней жёсткости, когда двенадцать повторений легко даются два занятия подряд'],
    ['Ступенька 15 см'],
    ['Четырёхминутные интервалы'],
  ];
  phases.forEach((phase, i) => (phase.exercises as Dict[]).forEach((ex, j) => { if (RU_PROGRESSION[i]?.[j]) ex.progression = RU_PROGRESSION[i][j]; }));
  Object.assign((r.medication_schedule as Dict[])[0], { medication: 'Амлодипин', dose: '5 мг' });
  Object.assign((r.medication_schedule as Dict[])[1], { medication: 'Метформин', dose: '1000 мг' });
  r.diet_plan = { additional_recommendations: ['Белок 1,2 г/кг в сутки для восстановления мышц', 'Соль менее 5 г в сутки для контроля давления'] };
  return r;
})();

export const PLAN_RESULT_UZ: Dict = (() => {
  const r = clone(PLAN_RESULT) as Dict;
  const meta = r.plan_metadata as Dict;
  meta.patient_name = 'Dilshod Karimov';
  meta.diagnosis_short = 'Insultdan keyingi chap tomonlama gemiparez, subakut bosqich';
  meta.post_discharge_note = 'Uy dasturini bo‘lim fizioterapevti xavfsiz ko‘chishni tasdiqlagandan keyin boshlang.';
  const phases = r.phases as Dict[];
  const ph = [
    {
      phase_name: 'Tik turish va xavfsiz ko‘chish',
      goal: 'Ikki daqiqa tayanchsiz tik turish va yordamsiz karavotdan stulga o‘tish',
      entry_criteria: 'Besh daqiqa tayanchsiz o‘tiradi; mashqdan oldin qon bosimi 160/100 dan past',
      progression_criteria: 'Berg shkalasi 36 dan yuqori va bir hafta davomida yiqilishga yaqin holat yo‘q',
      regression_criteria: 'Yiqilish yoki tinch holatda sistolik bosim 170 mm sim. ust. dan yuqori',
      exercises: [
        { name: 'Balandlashtirilgan stuldan turish', instructions: 'Oyoqlar yelka kengligida, burun oyoq uchlari ustida, ikkala oyoq bilan itarib tik turing; uch soniya davomida sekin o‘tiring.', precautions: 'Birinchi hafta nazorat ostida, yiqilishga yaqin holatsiz bir hafta o‘tguncha', monitoring: 'Turganda bosh aylanishi; paydo bo‘lsa dam oling va bosimni qayta o‘lchang', intensity: 'Yengil yoki o‘rtacha kuch', regression: 'Tizza bukilsa qo‘l tayanchidan foydalaning' },
        { name: 'Oshxona peshtaxtasi oldida tik turib vaznni ko‘chirish', instructions: 'Qo‘llar peshtaxtada, vaznni chap oyoqqa o‘tkazing va ushlab turing; son oyoq ustida bo‘lsin.', monitoring: 'Chap tizzaning ortiqcha yozilishi', intensity: 'Yengil', regression: 'Ikkala qo‘lni peshtaxtaga qaytaring' },
        { name: 'O‘tirgan holda rezina lenta bilan oyoq panjasini yuqoriga tortish', instructions: 'Lenta oyoq panjasining old qismida, stul oyog‘iga mahkamlangan; barmoqlarni boldirga tomon torting va sekin tushiring.', precautions: 'Oyoq oqarsa yoki uvishsa lentani bo‘shating', monitoring: 'Boldir tirishishi', intensity: 'Yengil lenta', regression: 'Lentasiz bajaring' },
      ],
    },
    {
      phase_name: 'Yurishni tiklash va zinapoya',
      goal: 'Xonada tayoq bilan 100 m yurish va panjarali oltita zinadan ko‘tarilish',
      entry_criteria: 'Ikki daqiqa tayanchsiz tik turish; mustaqil ko‘chish',
      progression_criteria: 'O‘n metrlik yurish testi tayoq bilan 20 s dan tez',
      regression_criteria: 'Bir mashg‘ulotda chap tizzaning birdan ortiq bukilishi',
      exercises: [
        { name: '10 sm zinaga ko‘tarilish', instructions: 'Chap oyoqdan boshlang, butun tovonni zinaga qo‘ying, tushishdan oldin tizzani to‘liq yozing.', contraindications: 'Tinch holatda sistolik bosim 160/100 dan yuqori bo‘lsa yoki so‘nggi sutkada yiqilgan bo‘lsa bajarmang', precautions: 'Panjara yoki turmush o‘rtog‘i qo‘l yetar joyda', monitoring: 'Puls 120 dan yuqori yoki gapirishga xalaqit beradigan nafas qisishi', intensity: 'O‘rtacha', regression: '5 sm zina yoki qo‘l tayanchi' },
      ],
    },
    {
      phase_name: 'Ko‘chada yurish va chidamlilik',
      goal: 'Ko‘chada tayoq bilan va dam olish uchun to‘xtab 400 m yurish',
      entry_criteria: 'Xonada tayoq bilan 100 m va ikki hafta yiqilishga yaqin holatsiz',
      progression_criteria: 'Olti daqiqalik yurish testi 200 m dan ortiq',
      regression_criteria: 'Dastlabki 100 m da ikki marta dam olish zarurati',
      exercises: [
        { name: 'Ko‘chada intervalli yurish', instructions: 'Uch daqiqa yuring, bir daqiqa o‘tirib dam oling, besh marta takrorlang; birinchi hafta turmush o‘rtog‘i yonida.', precautions: 'Tekis yo‘l, kunduzgi vaqt, telefon yonda', monitoring: 'Ko‘krak og‘rig‘i, yangi kuchsizlik yoki nutq buzilishi: to‘xtang va klinikaga qo‘ng‘iroq qiling', intensity: 'Gaplashib yuradigan sur’at', regression: 'Ikki daqiqalik intervallar' },
      ],
    },
  ];
  const UZ_FREQ: Record<string, string> = { 'Twice daily': 'Kuniga ikki marta', Daily: 'Har kuni', 'Every other day': 'Kunora' };
  const UZ_WEEKS = ['1–3-haftalar', '4–6-haftalar', '7–8-haftalar'];
  phases.forEach((phase, i) => {
    Object.assign(phase, { phase_name: ph[i].phase_name, goal: ph[i].goal, entry_criteria: ph[i].entry_criteria, progression_criteria: ph[i].progression_criteria, regression_criteria: ph[i].regression_criteria, duration: UZ_WEEKS[i] ?? phase.duration });
    (phase.exercises as Dict[]).forEach((ex, j) => {
      Object.assign(ex, ph[i].exercises[j]);
      const f = String(ex.frequency ?? '');
      if (UZ_FREQ[f]) ex.frequency = UZ_FREQ[f];
    });
  });
  (r.medication_schedule as Dict[]).forEach((m, i) => {
    m.instructions = i === 0 ? 'Ertalabki mashg‘ulotdan oldin qabul qiling; mashg‘ulot kunlari 30 daqiqadan keyin bosimni o‘lchang.' : 'Ovqat bilan; ko‘chada yurganda glyukoza tabletkalarini olib yuring.';
  });
  const inter = (r.drug_interactions as Dict[])[0];
  inter.title = 'Amlodipin + jismoniy yuklama';
  inter.description = 'Yuklamada tomirlar kengayishi turganda bosh aylanishiga olib kelishi mumkin; o‘tirgan yoki yerdagi mashqlardan keyin sekin turing.';
  (r.safety_alerts as Dict[])[0] = { alert: '12-kuni yiqilishga yaqin holat qayd etilgan', detail: 'Tik turib bajariladigan mashqlar birinchi hafta nazorat ostida; Berg shkalasi 36 dan oshguncha bir oyoqda mashq yo‘q.' };
  /* The remaining clinical strings, so the Uzbek plan carries no English. */
  (r.plan_metadata as Dict).reward_day = 'Yakshanba: yengil kun, faqat yurish';
  const UZ_PROGRESSION = [
    ['Sakkiz takrorlash oson bo‘lganda stulni bir yostiqqa pasaytiring', 'Ushlab turish vaqtida barmoq uchlarini peshtaxtadan ko‘taring', 'Ikki mashg‘ulot davomida o‘n ikki takrorlash oson bo‘lsa, o‘rtacha lenta'],
    ['15 sm zina'],
    ['To‘rt daqiqalik intervallar'],
  ];
  phases.forEach((phase, i) => (phase.exercises as Dict[]).forEach((ex, j) => { if (UZ_PROGRESSION[i]?.[j]) ex.progression = UZ_PROGRESSION[i][j]; }));
  Object.assign((r.medication_schedule as Dict[])[0], { medication: 'Amlodipin', dose: '5 mg' });
  Object.assign((r.medication_schedule as Dict[])[1], { medication: 'Metformin', dose: '1000 mg' });
  r.diet_plan = { additional_recommendations: ['Mushaklar tiklanishi uchun oqsil kuniga 1,2 g/kg', 'Qon bosimini nazorat qilish uchun tuz kuniga 5 g dan kam'] };
  return r;
})();
