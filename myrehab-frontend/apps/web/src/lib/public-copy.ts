import type { LanguageCode } from "@/lib/i18n";

type PublicCopy = {
  nav: [string, string, string, string];
  rolesEyebrow: string;
  rolesTitle: string;
  rolesNote: string;
  roles: string[];
  /** All seven roles as one sentence. The login page states the same
      coverage the landing page lists, so no role is advertised in one
      surface and absent from the other. */
  sevenRoles: string;
  doctorPreview: {
    workspace: string;
    demoNote: string;
    protectedTitle: string;
    protectedBody: string;
    loadWorkspace: string;
    loading: string;
    error: string;
    openWorkspace: string;
    frameTitle: string;
  };
  integrationEyebrow: string;
  integrationTitle: string;
  integrationBody: string;
  integrations: string[];
  loginBadge: string;
  loginEyebrow: string;
  loginTitle: string;
  loginBody: string;
  privacyTitle: string;
  privacyBody: string;
  signInTitle: string;
  assurances: [string, string][];
  carePrinciplesLabel: string;
  homeLabel: string;
  rehabilitationLabel: string;
  copyright: string;
};

export const publicCopy: Record<LanguageCode, PublicCopy> = {
  en: {
    nav: ["Capabilities", "Platform", "Plans", "Questions"], rolesEyebrow: "Workspace coverage", rolesTitle: "Seven roles, one coordinated care journey.", rolesNote: "Explore every role safely before signing in.",
    roles: ["Doctor", "General practitioner", "Clinic administrator", "Patronage nurse", "Patient", "Caregiver", "System administrator"],
    sevenRoles: "Doctor, General practitioner, Clinic administrator, Patronage nurse, Patient, Caregiver, and System administrator",
    doctorPreview: { workspace: "Doctor workspace", demoNote: "Live protected demonstration workspace · no real patient data", protectedTitle: "See the real doctor dashboard", protectedBody: "Start the system's protected doctor demonstration session to load the same working Today screen used by doctors. The preview follows live authorization and service states and clearly identifies demonstration records.", loadWorkspace: "Load live doctor workspace", loading: "Opening protected workspace…", error: "The live doctor workspace could not be opened. Try again.", openWorkspace: "Open full workspace", frameTitle: "Live UzCure doctor dashboard" },
    integrationEyebrow: "Connected care", integrationTitle: "The everyday services a rehabilitation team needs.", integrationBody: "Communication, payments, visits, reports, documents, and clinic coordination stay together in one clear care journey.",
    integrations: ["Telegram reminders", "Payments", "Visit schedule", "Clinical reports", "Care-team messages", "Patient documents", "Care coordination", "Clinic network"],
    loginBadge: "Secure care-team access", loginEyebrow: "Your rehabilitation workspace", loginTitle: "Continue care with the right people, plan, and next step.", loginBody: "UzCure brings doctors, general practitioners, nurses, caregivers, clinic teams, and patients together around one coordinated rehabilitation plan.",
    privacyTitle: "Patient information is visible only to authorized care-team members.", privacyBody: "Your identity, access, and clinical permissions are checked securely each time you enter.", signInTitle: "Sign in to UzCure",
    assurances: [["Doctor-approved plans", "Clinicians create and approve rehabilitation plans before patient use."], ["Team-based care", "Doctors, nurses, caregivers, clinic teams, and patients stay aligned."], ["Secure access", "Role-based access protects patient information and clinical workflows."], ["Local care model", "Designed for care pathways in Uzbekistan and the CIS."]], carePrinciplesLabel: "UzCure care principles", homeLabel: "UzCure home", rehabilitationLabel: "UzCure rehabilitation", copyright: "Copyright 2026 UzCure. All rights reserved.",
  },
  uz: {
    nav: ["Imkoniyatlar", "Platforma", "Tariflar", "Savollar"], rolesEyebrow: "Ish maydonlari", rolesTitle: "Yetti rol — yagona muvofiqlashtirilgan davolash jarayoni.", rolesNote: "Kirishdan oldin har bir rolni xavfsiz koʻrib chiqing.",
    roles: ["Shifokor", "Umumiy amaliyot shifokori", "Klinika administratori", "Patronaj hamshirasi", "Bemor", "Parvarishlovchi", "Tizim administratori"],
    sevenRoles: "Shifokor, Umumiy amaliyot shifokori, Klinika administratori, Patronaj hamshirasi, Bemor, Parvarishlovchi va Tizim administratori",
    doctorPreview: { workspace: "Shifokor ish maydoni", demoNote: "Jonli himoyalangan namoyish ish maydoni · haqiqiy bemor maʼlumotlarisiz", protectedTitle: "Haqiqiy shifokor panelini koʻring", protectedBody: "Shifokorlar foydalanadigan ayni ishlaydigan Bugun ekranini tizimning himoyalangan shifokor namoyish seansi orqali yuklang. Koʻrinish haqiqiy ruxsat va xizmat holatlariga amal qiladi hamda namoyish yozuvlarini aniq belgilaydi.", loadWorkspace: "Jonli shifokor ish maydonini yuklash", loading: "Himoyalangan ish maydoni ochilmoqda…", error: "Jonli shifokor ish maydonini ochib boʻlmadi. Qayta urinib koʻring.", openWorkspace: "Toʻliq ish maydonini ochish", frameTitle: "UzCure shifokorining jonli paneli" },
    integrationEyebrow: "Bogʻlangan davolash", integrationTitle: "Reabilitatsiya jamoasiga kerak boʻlgan kundalik xizmatlar.", integrationBody: "Aloqa, toʻlovlar, tashriflar, hisobotlar, hujjatlar va klinik hamkorlik yagona aniq jarayonda birlashadi.",
    integrations: ["Telegram eslatmalari", "Toʻlovlar", "Tashriflar jadvali", "Klinik hisobotlar", "Jamoa xabarlari", "Bemor hujjatlari", "Davolashni muvofiqlashtirish", "Klinikalar tarmogʻi"],
    loginBadge: "Davolash jamoasi uchun xavfsiz kirish", loginEyebrow: "Sizning reabilitatsiya ish maydoningiz", loginTitle: "Kerakli jamoa, reja va keyingi qadam bilan davolashni davom ettiring.", loginBody: "UzCure shifokorlar, umumiy amaliyot shifokorlari, hamshiralar, parvarishlovchilar, klinika jamoalari va bemorlarni yagona reabilitatsiya rejasi atrofida birlashtiradi.",
    privacyTitle: "Bemor maʼlumotlari faqat vakolatli davolash jamoasiga koʻrinadi.", privacyBody: "Shaxsingiz, kirish huquqingiz va klinik vakolatlaringiz har safar xavfsiz tekshiriladi.", signInTitle: "UzCure tizimiga kirish",
    assurances: [["Shifokor tasdiqlagan rejalar", "Reabilitatsiya rejalari bemor foydalanishidan oldin mutaxassislar tomonidan tuziladi va tasdiqlanadi."], ["Jamoaviy davolash", "Shifokorlar, hamshiralar, parvarishlovchilar, klinika jamoalari va bemorlar hamjihat ishlaydi."], ["Xavfsiz kirish", "Rolga asoslangan kirish bemor maʼlumotlari va klinik jarayonlarni himoya qiladi."], ["Mahalliy davolash modeli", "Oʻzbekiston va MDH davolash jarayonlari uchun ishlab chiqilgan."]], carePrinciplesLabel: "UzCure davolash tamoyillari", homeLabel: "UzCure bosh sahifasi", rehabilitationLabel: "UzCure reabilitatsiyasi", copyright: "Mualliflik huquqi © 2026 UzCure. Barcha huquqlar himoyalangan.",
  },
  ru: {
    nav: ["Возможности", "Платформа", "Тарифы", "Вопросы"], rolesEyebrow: "Рабочие пространства", rolesTitle: "Семь ролей — единый согласованный путь лечения.", rolesNote: "Безопасно изучите каждую роль перед входом.",
    roles: ["Врач", "Врач общей практики", "Администратор клиники", "Патронажная медсестра", "Пациент", "Помощник по уходу", "Системный администратор"],
    sevenRoles: "Врач, Врач общей практики, Администратор клиники, Патронажная медсестра, Пациент, Помощник по уходу и Системный администратор",
    doctorPreview: { workspace: "Рабочее пространство врача", demoNote: "Живое защищённое демонстрационное пространство · без данных реальных пациентов", protectedTitle: "Посмотрите реальную панель врача", protectedBody: "Запустите защищённую демонстрационную сессию врача, чтобы загрузить тот же рабочий экран «Сегодня», которым пользуются врачи. Предпросмотр следует реальным правилам доступа и состояниям сервиса и явно помечает демонстрационные записи.", loadWorkspace: "Загрузить живое пространство врача", loading: "Открываем защищённое пространство…", error: "Не удалось открыть живое пространство врача. Повторите попытку.", openWorkspace: "Открыть полное пространство", frameTitle: "Живая панель врача UzCure" },
    integrationEyebrow: "Связанное лечение", integrationTitle: "Повседневные сервисы реабилитационной команды.", integrationBody: "Связь, платежи, визиты, отчёты, документы и координация клиник объединены в понятный путь лечения.",
    integrations: ["Напоминания в Telegram", "Платежи", "Расписание визитов", "Клинические отчёты", "Сообщения команды", "Документы пациента", "Координация лечения", "Сеть клиник"],
    loginBadge: "Безопасный доступ команды", loginEyebrow: "Ваше пространство реабилитации", loginTitle: "Продолжайте лечение с нужной командой, планом и следующим шагом.", loginBody: "UzCure объединяет врачей, врачей общей практики, медсестёр, помощников, команды клиник и пациентов вокруг единого плана реабилитации.",
    privacyTitle: "Данные пациента видны только уполномоченным членам команды.", privacyBody: "Личность, доступ и клинические права безопасно проверяются при каждом входе.", signInTitle: "Войти в UzCure",
    assurances: [["Планы, одобренные врачом", "Специалисты создают и утверждают планы реабилитации до их использования пациентом."], ["Командное лечение", "Врачи, медсёстры, помощники, сотрудники клиник и пациенты работают согласованно."], ["Безопасный доступ", "Ролевой доступ защищает данные пациентов и клинические процессы."], ["Местная модель лечения", "Разработано для маршрутов лечения в Узбекистане и СНГ."]], carePrinciplesLabel: "Принципы лечения UzCure", homeLabel: "Главная страница UzCure", rehabilitationLabel: "Реабилитация UzCure", copyright: "© 2026 UzCure. Все права защищены.",
  },
  "uz-Cyrl": {
    nav: ["Имкониятлар", "Платформа", "Тарифлар", "Саволлар"], rolesEyebrow: "Иш майдонлари", rolesTitle: "Етти рол — ягона мувофиқлаштирилган даволаш жараёни.", rolesNote: "Киришдан олдин ҳар бир ролни хавфсиз кўриб чиқинг.",
    roles: ["Шифокор", "Умумий амалиёт шифокори", "Клиника администратори", "Патронаж ҳамшираси", "Бемор", "Парваришловчи", "Тизим администратори"],
    sevenRoles: "Шифокор, Умумий амалиёт шифокори, Клиника администратори, Патронаж ҳамшираси, Бемор, Парваришловчи ва Тизим администратори",
    doctorPreview: { workspace: "Шифокор иш майдони", demoNote: "Жонли ҳимояланган намойиш иш майдони · ҳақиқий бемор маълумотларисиз", protectedTitle: "Ҳақиқий шифокор панелини кўринг", protectedBody: "Шифокорлар фойдаланадиган айни ишлайдиган Бугун экранини тизимнинг ҳимояланган шифокор намойиш сеанси орқали юкланг. Кўриниш ҳақиқий рухсат ва хизмат ҳолатларига амал қилади ҳамда намойиш ёзувларини аниқ белгилайди.", loadWorkspace: "Жонли шифокор иш майдонини юклаш", loading: "Ҳимояланган иш майдони очилмоқда…", error: "Жонли шифокор иш майдонини очиб бўлмади. Қайта уриниб кўринг.", openWorkspace: "Тўлиқ иш майдонини очиш", frameTitle: "UzCure шифокорининг жонли панели" },
    integrationEyebrow: "Боғланган даволаш", integrationTitle: "Реабилитация жамоасига керак бўлган кундалик хизматлар.", integrationBody: "Алоқа, тўловлар, ташрифлар, ҳисоботлар, ҳужжатлар ва клиник ҳамкорлик ягона аниқ жараёнда бирлашади.",
    integrations: ["Telegram эслатмалари", "Тўловлар", "Ташрифлар жадвали", "Клиник ҳисоботлар", "Жамоа хабарлари", "Бемор ҳужжатлари", "Даволашни мувофиқлаштириш", "Клиникалар тармоғи"],
    loginBadge: "Даволаш жамоаси учун хавфсиз кириш", loginEyebrow: "Сизнинг реабилитация иш майдонингиз", loginTitle: "Керакли жамоа, режа ва кейинги қадам билан даволашни давом эттиринг.", loginBody: "UzCure шифокорлар, умумий амалиёт шифокорлари, ҳамширалар, парваришловчилар, клиника жамоалари ва беморларни ягона реабилитация режаси атрофида бирлаштиради.",
    privacyTitle: "Бемор маълумотлари фақат ваколатли даволаш жамоасига кўринади.", privacyBody: "Шахсингиз, кириш ҳуқуқингиз ва клиник ваколатларингиз ҳар сафар хавфсиз текширилади.", signInTitle: "UzCure тизимига кириш",
    assurances: [["Шифокор тасдиқлаган режалар", "Реабилитация режалари бемор фойдаланишидан олдин мутахассислар томонидан тузилади ва тасдиқланади."], ["Жамоавий даволаш", "Шифокорлар, ҳамширалар, парваришловчилар, клиника жамоалари ва беморлар ҳамжиҳат ишлайди."], ["Хавфсиз кириш", "Ролга асосланган кириш бемор маълумотлари ва клиник жараёнларни ҳимоя қилади."], ["Маҳаллий даволаш модели", "Ўзбекистон ва МДҲ даволаш жараёнлари учун ишлаб чиқилган."]], carePrinciplesLabel: "UzCure даволаш тамойиллари", homeLabel: "UzCure бош саҳифаси", rehabilitationLabel: "UzCure реабилитацияси", copyright: "Муаллифлик ҳуқуқи © 2026 UzCure. Барча ҳуқуқлар ҳимояланган.",
  },
};
