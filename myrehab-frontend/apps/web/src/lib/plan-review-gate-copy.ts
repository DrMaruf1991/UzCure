export const PLAN_REVIEW_GATE_COPY = {
  en: {
    unavailable: 'Verified review data is unavailable for this revision. You can read the plan, but editing and clinical decisions are unavailable. Reload to check for updated server data.',
    blocked: 'The server requires the review tasks below before this decision can be submitted.',
    request: 'These answers are sent with your decision. The server validates them before approval; the saved review status does not change until the server confirms it.',
    reload: 'Reload saved plan',
  },
  ru: {
    unavailable: 'Для этой редакции недоступны проверенные данные проверки. План можно читать, но редактирование и клинические решения недоступны. Обновите страницу, чтобы получить данные сервера.',
    blocked: 'Перед отправкой решения сервер требует выполнить указанные ниже задачи проверки.',
    request: 'Эти ответы отправляются вместе с решением. Сервер проверяет их перед утверждением; сохранённый статус проверки меняется только после подтверждения сервера.',
    reload: 'Обновить сохранённый план',
  },
  uz: {
    unavailable: 'Bu tahrir uchun tasdiqlangan koʻrik maʼlumotlari mavjud emas. Rejani oʻqish mumkin, ammo tahrirlash va klinik qarorlar mavjud emas. Server maʼlumotlarini tekshirish uchun sahifani yangilang.',
    blocked: 'Qarorni yuborishdan oldin server quyidagi koʻrik vazifalarini bajarishni talab qiladi.',
    request: 'Bu javoblar qaroringiz bilan yuboriladi. Server ularni tasdiqlashdan oldin tekshiradi; saqlangan koʻrik holati faqat server tasdigʻidan keyin oʻzgaradi.',
    reload: 'Saqlangan rejani yangilash',
  },
  'uz-Cyrl': {
    unavailable: 'Бу таҳрир учун тасдиқланган кўрик маълумотлари мавжуд эмас. Режани ўқиш мумкин, аммо таҳрирлаш ва клиник қарорлар мавжуд эмас. Сервер маълумотларини текшириш учун саҳифани янгиланг.',
    blocked: 'Қарорни юборишдан олдин сервер қуйидаги кўрик вазифаларини бажаришни талаб қилади.',
    request: 'Бу жавоблар қарорингиз билан юборилади. Сервер уларни тасдиқлашдан олдин текширади; сақланган кўрик ҳолати фақат сервер тасдиғидан кейин ўзгаради.',
    reload: 'Сақланган режани янгилаш',
  },
} as const;
