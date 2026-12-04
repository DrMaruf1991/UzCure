"""Deterministic localization of server-owned review states, never source quotes.

The typed kind selects the sentence. Original forensic detail, clinical subject,
source quotation and stable decision identity are not translated or rewritten.
"""
from copy import deepcopy


_LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
_TEXT = {
    "MEDICATION_AWAITING_DOCTOR": (
        "This current medicine is documented in the case, but verification could not confirm part of its record. It is kept in the schedule as recorded; confirm or edit it.",
        "Это текущее лекарство указано в материалах случая, но проверка не смогла подтвердить часть его записи. Оно сохранено в схеме приёма в исходном виде; подтвердите или исправьте его.",
        "Bu joriy dori holat maʼlumotlarida qayd etilgan, biroq tekshiruv uning yozuvining bir qismini tasdiqlay olmadi. U jadvalda qayd etilganidek qoldirildi; uni tasdiqlang yoki tahrirlang.",
        "Бу жорий дори ҳолат маълумотларида қайд этилган, бироқ текширув унинг ёзувининг бир қисмини тасдиқлай олмади. У жадвалда қайд этилганидек қолдирилди; уни тасдиқланг ёки таҳрирланг.",
    ),
    "PATIENT_SEX_SOURCES_DISAGREE": (
        "The case and the submitted patient details state different sexes for this patient. Confirm the patient's sex in the record before approval.",
        "История болезни и переданные данные пациента указывают разный пол пациента. Перед утверждением подтвердите пол пациента в карте.",
        "Kasallik tarixi va yuborilgan bemor maʼlumotlarida bemorning jinsi turlicha koʻrsatilgan. Tasdiqlashdan oldin bemorning jinsini kartada tasdiqlang.",
        "Касаллик тарихи ва юборилган бемор маълумотларида беморнинг жинси турлича кўрсатилган. Тасдиқлашдан олдин беморнинг жинсини картада тасдиқланг.",
    ),
    "MEDICATION_LABEL_NOT_REQUESTED": (
        "Not every required medicine question has a recorded regulatory-label request. Review the recorded lookup coverage and complete the missing interaction or precaution checks before approval.",
        "Не для каждого необходимого вопроса о лекарстве зарегистрирован запрос официальной инструкции. Проверьте зарегистрированный охват поиска и выполните недостающие проверки взаимодействий или мер предосторожности перед утверждением.",
        "Dori boʻyicha har bir zarur savol uchun rasmiy yoʻriqnoma soʻrovi qayd etilmagan. Qayd etilgan qidiruv qamrovini koʻrib chiqing va tasdiqlashdan oldin yetishmayotgan oʻzaro taʼsir yoki ehtiyot chorasi tekshiruvlarini bajaring.",
        "Дори бўйича ҳар бир зарур савол учун расмий йўриқнома сўрови қайд этилмаган. Қайд этилган қидирув қамровини кўриб чиқинг ва тасдиқлашдан олдин етишмаётган ўзаро таъсир ёки эҳтиёт чораси текширувларини бажаринг.",
    ),
    "MEDICATION_PAIRS_NOT_ASSESSED": (
        "Some combinations of this medicine with the patient's other current medicines were not assessed for interactions, because no interaction section of either label reached the plan. Review these combinations before approval.",
        "Некоторые сочетания этого лекарства с другими текущими лекарствами пациента не проверены на взаимодействие: ни один раздел о взаимодействиях из их инструкций не вошёл в план. Перед утверждением проверьте эти сочетания.",
        "Ushbu dorining bemorning boshqa joriy dorilari bilan ayrim birikmalari oʻzaro taʼsir boʻyicha baholanmadi: ikkala yoʻriqnomaning oʻzaro taʼsir boʻlimi ham rejaga kirmadi. Tasdiqlashdan oldin bu birikmalarni tekshiring.",
        "Ушбу дорининг беморнинг бошқа жорий дорилари билан айрим бирикмалари ўзаро таъсир бўйича баҳоланмади: иккала йўриқноманинг ўзаро таъсир бўлими ҳам режага кирмади. Тасдиқлашдан олдин бу бирикмаларни текширинг.",
    ),
    "MEDICATION_IDENTITY_WITHHELD": (
        "The entire medication record, including its dose and schedule, was removed because its identity was not verified. Review the original record before adding a replacement.",
        "Вся запись о лекарстве, включая дозу и схему приёма, исключена, поскольку его наименование не подтверждено. Перед добавлением новой записи проверьте исходный документ.",
        "Dori nomi tasdiqlanmagani sababli uning dozasi va qabul tartibi bilan birga butun yozuv chiqarib tashlandi. Yangi yozuv qoʻshishdan oldin asl hujjatni tekshiring.",
        "Дори номи тасдиқланмагани сабабли унинг дозаси ва қабул тартиби билан бирга бутун ёзув чиқариб ташланди. Янги ёзув қўшишдан олдин асл ҳужжатни текширинг.",
    ),
    "EVIDENCE_RETRACTION_STATUS_LIMITED": (
        "Some cited-literature sources were not checked against current PubMed retraction status, so their current status is not certified. Review these sources before approval.",
        "Часть литературных источников не проверена по текущему статусу отзыва в PubMed, поэтому их актуальный статус не подтверждён. Проверьте эти источники перед утверждением.",
        "Ayrim adabiyot manbalari PubMedʼdagi joriy qaytarib olinganlik holati boʻyicha tekshirilmagan, shuning uchun ularning hozirgi holati tasdiqlanmagan. Tasdiqlashdan oldin bu manbalarni tekshiring.",
        "Айрим адабиёт манбалари PubMed’даги жорий қайтариб олинганлик ҳолати бўйича текширилмаган, шунинг учун уларнинг ҳозирги ҳолати тасдиқланмаган. Тасдиқлашдан олдин бу манбаларни текширинг.",
    ),
    "SOURCE_PREPARATION_REDACTION": (
        "For privacy, potentially identifying source text was withheld from AI processing, and the plan was prepared without it. This may include clinical words that overlap a known name. Check the original case text and add any clinical information the plan lacks.",
        "Для защиты конфиденциальности текст, который мог бы идентифицировать человека, не передавался ИИ, и план подготовлен без него. Это может включать клинические слова, совпадающие с известным именем. Проверьте исходный текст случая и добавьте недостающие клинические сведения.",
        "Maxfiylikni himoyalash uchun shaxsni tanitishi mumkin boʻlgan manba matni sunʼiy intellektga yuborilmadi va reja usiz tayyorlandi. Bunga maʼlum ism bilan bir xil boʻlgan klinik soʻzlar ham kirishi mumkin. Asl holat matnini tekshiring va rejada yetishmayotgan klinik maʼlumotlarni qoʻshing.",
        "Махфийликни ҳимоялаш учун шахсни танитиши мумкин бўлган манба матни сунъий интеллектга юборилмади ва режа усиз тайёрланди. Бунга маълум исм билан бир хил бўлган клиник сўзлар ҳам кириши мумкин. Асл ҳолат матнини текширинг ва режада етишмаётган клиник маълумотларни қўшинг.",
    ),
    "DRAFT_REGISTRY_BINDING_DROPPED": (
        "The correction did not preserve the internal registry association and was rejected.",
        "Исправление не сохранило связь с внутренним реестром и было отклонено.",
        "Tuzatish ichki reyestr bilan bogʻlanishni saqlamadi va rad etildi.",
        "Тузатиш ички реестр билан боғланишни сақламади ва рад этилди.",
    ),
    "CLINICAL_PROPOSAL_AWAITING_DOCTOR": (
        "This proposal has unresolved verification or authored requirements. Explicit Doctor review is required before Patient delivery.",
        "Для этого предложения остаются нерешённые вопросы проверки или требования автора. Перед передачей пациенту необходима явная проверка врачом.",
        "Bu taklif boʻyicha tekshiruv masalalari yoki muallif talablari hal etilmagan. Bemorga yuborishdan oldin shifokorning aniq tekshiruvi talab qilinadi.",
        "Бу таклиф бўйича текширув масалалари ёки муаллиф талаблари ҳал этилмаган. Беморга юборишдан олдин шифокорнинг аниқ текшируви талаб қилинади.",
    ),
    "TIMELINE_AWAITING_DOCTOR": (
        "The programme duration was not independently verified. Review and confirm or edit it before approval.",
        "Продолжительность программы не подтверждена независимой проверкой. Проверьте и подтвердите или измените её перед утверждением.",
        "Davomiylik mustaqil tekshiruvda tasdiqlanmagan. Rejani tasdiqlashdan oldin uni tekshiring va tasdiqlang yoki oʻzgartiring.",
        "Давомийлик мустақил текширувда тасдиқланмаган. Режани тасдиқлашдан олдин уни текширинг ва тасдиқланг ёки ўзгартиринг.",
    ),
    "UNREPAIRED_CLAIMS_WITHHELD": (
        "Unverified content could not be corrected using the supplied support and was withheld. Review the affected item and complete any retained draft before approval.",
        "Неподтверждённый текст не удалось исправить на основании предоставленных источников, поэтому он исключён. Проверьте указанный пункт и дополните сохранённый черновик перед утверждением.",
        "Tasdiqlanmagan matnni berilgan manbalar asosida tuzatib boʻlmadi va u chiqarib tashlandi. Tegishli bandni tekshiring va saqlangan qoralamani tasdiqlashdan oldin toʻldiring.",
        "Тасдиқланмаган матнни берилган манбалар асосида тузатиб бўлмади ва у чиқариб ташланди. Тегишли бандни текширинг ва сақланган қораламани тасдиқлашдан олдин тўлдиринг.",
    ),
    "FACT_SOURCE_QUOTE_ALIGNED": (
        "The quotation was aligned with the original source without another model request. No numeric value was changed.",
        "Цитата приведена в соответствие с исходным источником без дополнительного запроса к модели. Числовые значения не изменены.",
        "Iqtibos modelga qoʻshimcha soʻrovsiz asl manbaga moslashtirildi. Sonli qiymatlar oʻzgartirilmadi.",
        "Иқтибос моделга қўшимча сўровсиз асл манбага мослаштирилди. Сонли қийматлар ўзгартирилмади.",
    ),
    "UNDISCLOSED_EMPTY_SECTIONS": (
        "This section is empty and no reason for its omission was recorded. Review whether it needs to be completed before approval.",
        "Раздел пуст, причина его отсутствия не указана. Перед утверждением проверьте, требуется ли его заполнить.",
        "Bu boʻlim boʻsh va uni qoldirish sababi qayd etilmagan. Tasdiqlashdan oldin uni toʻldirish zarurligini tekshiring.",
        "Бу бўлим бўш ва уни қолдириш сабаби қайд этилмаган. Тасдиқлашдан олдин уни тўлдириш зарурлигини текширинг.",
    ),
    "EXERCISE_AWAITING_DOCTOR": (
        "This exercise was not independently supported as written. Review its applicability, dose and instructions; confirm, edit or remove it before approval.",
        "Упражнение в предложенном виде не получило независимого подтверждения. Проверьте применимость, дозировку и инструкции; подтвердите, измените или удалите его перед утверждением.",
        "Mashq taklif qilingan koʻrinishda mustaqil tasdiqlanmagan. Mosligi, miqdori va koʻrsatmalarini tekshiring; tasdiqlashdan oldin uni tasdiqlang, tahrirlang yoki olib tashlang.",
        "Машқ таклиф қилинган кўринишда мустақил тасдиқланмаган. Мослиги, миқдори ва кўрсатмаларини текширинг; тасдиқлашдан олдин уни тасдиқланг, таҳрирланг ёки олиб ташланг.",
    ),
    "PHASE_STRUCTURE_DIFFERS_FROM_ASSESSMENT": (
        "The number of phases in this plan differs from the progression the case assessment stated for this patient. Review the phase structure before approval.",
        "Число фаз в этом плане отличается от прогрессии, указанной в оценке случая для этого пациента. Проверьте структуру фаз перед утверждением.",
        "Ushbu rejadagi bosqichlar soni holatni baholashda ushbu bemor uchun koʻrsatilgan bosqichma-bosqichlikdan farq qiladi. Tasdiqlashdan oldin bosqichlar tuzilishini tekshiring.",
        "Ушбу режадаги босқичлар сони ҳолатни баҳолашда ушбу бемор учун кўрсатилган босқичма-босқичликдан фарқ қилади. Тасдиқлашдан олдин босқичлар тузилишини текширинг.",
    ),
    "REGISTRY_ROWS_UNTRANSLATED": (
        "Some matching library exercises have no reviewed name in this plan's language and were not offered to the plan. Review the plan's exercises; the library rows need a reviewed translation.",
        "Некоторые подходящие упражнения из библиотеки не имеют проверенного названия на языке этого плана и не были предложены для плана. Проверьте упражнения плана; строкам библиотеки нужен проверенный перевод.",
        "Kutubxonadagi mos keladigan ayrim mashqlarning ushbu reja tilida tekshirilgan nomi yoʻq va ular rejaga taklif qilinmadi. Reja mashqlarini tekshiring; kutubxona yozuvlariga tekshirilgan tarjima kerak.",
        "Кутубхонадаги мос келадиган айрим машқларнинг ушбу режа тилида текширилган номи йўқ ва улар режага таклиф қилинмади. Режа машқларини текширинг; кутубхона ёзувларига текширилган таржима керак.",
    ),
    # Audit 2026-10-06 (P6): a registry exercise whose row never recorded its
    # safety fields. Unknown, never "none" (domain/registry_recording.py).
    "REGISTRY_SAFETY_METADATA_NOT_RECORDED": (
        "The exercise library has no recorded contraindications or precautions for this exercise. This means they are unknown, not that there are none. Check them for this patient before approval.",
        "В библиотеке упражнений для этого упражнения не записаны противопоказания и меры предосторожности. Это означает, что они неизвестны, а не что их нет. Проверьте их для этого пациента перед утверждением.",
        "Mashqlar kutubxonasida ushbu mashq uchun qarshi koʻrsatmalar va ehtiyot choralari qayd etilmagan. Bu ular yoʻq degani emas, balki nomaʼlum degani. Tasdiqlashdan oldin ularni ushbu bemor uchun tekshiring.",
        "Машқлар кутубхонасида ушбу машқ учун қарши кўрсатмалар ва эҳтиёт чоралари қайд этилмаган. Бу улар йўқ дегани эмас, балки номаълум дегани. Тасдиқлашдан олдин уларни ушбу бемор учун текширинг.",
    ),
    "REGISTRY_CONTRAINDICATIONS_NOT_RECORDED": (
        "The exercise library has no recorded contraindications for this exercise. This means they are unknown, not that there are none. Check them for this patient before approval.",
        "В библиотеке упражнений для этого упражнения не записаны противопоказания. Это означает, что они неизвестны, а не что их нет. Проверьте их для этого пациента перед утверждением.",
        "Mashqlar kutubxonasida ushbu mashq uchun qarshi koʻrsatmalar qayd etilmagan. Bu ular yoʻq degani emas, balki nomaʼlum degani. Tasdiqlashdan oldin ularni ushbu bemor uchun tekshiring.",
        "Машқлар кутубхонасида ушбу машқ учун қарши кўрсатмалар қайд этилмаган. Бу улар йўқ дегани эмас, балки номаълум дегани. Тасдиқлашдан олдин уларни ушбу бемор учун текширинг.",
    ),
    "REGISTRY_PRECAUTIONS_NOT_RECORDED": (
        "The exercise library has no recorded precautions for this exercise. This means they are unknown, not that there are none. Check them for this patient before approval.",
        "В библиотеке упражнений для этого упражнения не записаны меры предосторожности. Это означает, что они неизвестны, а не что их нет. Проверьте их для этого пациента перед утверждением.",
        "Mashqlar kutubxonasida ushbu mashq uchun ehtiyot choralari qayd etilmagan. Bu ular yoʻq degani emas, balki nomaʼlum degani. Tasdiqlashdan oldin ularni ushbu bemor uchun tekshiring.",
        "Машқлар кутубхонасида ушбу машқ учун эҳтиёт чоралари қайд этилмаган. Бу улар йўқ дегани эмас, балки номаълум дегани. Тасдиқлашдан олдин уларни ушбу бемор учун текширинг.",
    ),
    "REQUIRED_EVIDENCE_DEADLINE_REACHED": (
        "Some evidence questions did not finish within the evidence search window and were not answered; sources found for the other questions were kept. No plan content is presented as supported by evidence for them. Decide on these gaps before approval.",
        "Часть вопросов поиска доказательств не завершилась в отведённое время и осталась без ответа; источники по остальным вопросам сохранены. Содержание плана не представлено как подтверждённое доказательствами по этим вопросам. Примите решение по этим пробелам перед утверждением.",
        "Ayrim dalil qidiruvi savollari ajratilgan vaqt ichida yakunlanmadi va javobsiz qoldi; boshqa savollar boʻyicha topilgan manbalar saqlandi. Reja mazmuni bu savollar boʻyicha dalil bilan tasdiqlangan deb koʻrsatilmaydi. Tasdiqlashdan oldin bu boʻshliqlar boʻyicha qaror qabul qiling.",
        "Айрим далил қидируви саволлари ажратилган вақт ичида якунланмади ва жавобсиз қолди; бошқа саволлар бўйича топилган манбалар сақланди. Режа мазмуни бу саволлар бўйича далил билан тасдиқланган деб кўрсатилмайди. Тасдиқлашдан олдин бу бўшлиқлар бўйича қарор қабул қилинг.",
    ),
    "EVIDENCE_DEADLINE_REACHED": (
        "Some evidence questions did not finish within the evidence search window and were not answered; sources found for the other questions were kept.",
        "Часть вопросов поиска доказательств не завершилась в отведённое время и осталась без ответа; источники по остальным вопросам сохранены.",
        "Ayrim dalil qidiruvi savollari ajratilgan vaqt ichida yakunlanmadi va javobsiz qoldi; boshqa savollar boʻyicha topilgan manbalar saqlandi.",
        "Айрим далил қидируви саволлари ажратилган вақт ичида якунланмади ва жавобсиз қолди; бошқа саволлар бўйича топилган манбалар сақланди.",
    ),
    "SCHEDULING_AWAITING_DOCTOR": (
        "The independent check did not accept the plan's scheduling details. Set the start date (and a rest day, if wanted) and confirm the discharge week limit before approval.",
        "Независимая проверка не подтвердила параметры расписания плана. Перед утверждением укажите дату начала (и день отдыха, если нужен) и подтвердите ограничение недель после выписки.",
        "Mustaqil tekshiruv rejaning jadval maʼlumotlarini tasdiqlamadi. Tasdiqlashdan oldin boshlanish sanasini (va kerak boʻlsa dam olish kunini) belgilang hamda kasalxonadan chiqqandan keyingi haftalar chegarasini tasdiqlang.",
        "Мустақил текширув режанинг жадвал маълумотларини тасдиқламади. Тасдиқлашдан олдин бошланиш санасини (ва керак бўлса дам олиш кунини) белгиланг ҳамда касалхонадан чиққандан кейинги ҳафталар чегарасини тасдиқланг.",
    ),
    "OUTPUT_TRUNCATED": (
        "The AI answer exceeded its output limit twice, the second time at the model's maximum, so no plan was produced. This is a technical limit, not a clinical decision; a new generation can be started.",
        "Ответ ИИ дважды превысил допустимый объём, второй раз — на максимальном пределе модели, поэтому план не сформирован. Это техническое ограничение, а не клиническое решение; можно запустить новую генерацию.",
        "Sunʼiy intellekt javobi ikki marta chiqish hajmi chegarasidan oshdi, ikkinchi marta modelning eng yuqori chegarasida, shuning uchun reja tuzilmadi. Bu klinik qaror emas, texnik cheklov; yangi generatsiyani boshlash mumkin.",
        "Сунъий интеллект жавоби икки марта чиқиш ҳажми чегарасидан ошди, иккинчи марта моделнинг энг юқори чегарасида, шунинг учун режа тузилмади. Бу клиник қарор эмас, техник чеклов; янги генерацияни бошлаш мумкин.",
    ),
    "MEDICATION_NOT_ADDRESSED": (
        "A current medicine recorded in the case is neither in the plan's medication schedule nor declared omitted. Review the schedule before approval.",
        "Текущее лекарство, указанное в материалах случая, не включено в схему приёма плана и не отмечено как исключённое. Проверьте схему приёма перед утверждением.",
        "Holat maʼlumotlarida qayd etilgan joriy dori rejaning dori qabul jadvaliga kiritilmagan va chiqarib tashlangan deb belgilanmagan. Tasdiqlashdan oldin jadvalni tekshiring.",
        "Ҳолат маълумотларида қайд этилган жорий дори режанинг дори қабул жадвалига киритилмаган ва чиқариб ташланган деб белгиланмаган. Тасдиқлашдан олдин жадвални текширинг.",
    ),
    "UNLINKED_EVIDENCE_GAP": (
        "The independent check found that this delivered item lacks sufficient evidence, and no assessed need covers it. Decide whether to keep, edit or remove it before approval.",
        "Независимая проверка установила, что для этого пункта плана недостаточно доказательств, и он не связан ни с одной оценённой потребностью. Перед утверждением решите, оставить, изменить или удалить его.",
        "Mustaqil tekshiruv ushbu reja bandi uchun dalillar yetarli emasligini aniqladi va u baholangan birorta ehtiyojga bogʻlanmagan. Tasdiqlashdan oldin uni qoldirish, tahrirlash yoki olib tashlashni hal qiling.",
        "Мустақил текширув ушбу режа банди учун далиллар етарли эмаслигини аниқлади ва у баҳоланган бирорта эҳтиёжга боғланмаган. Тасдиқлашдан олдин уни қолдириш, таҳрирлаш ёки олиб ташлашни ҳал қилинг.",
    ),
    "DOMAIN_POSSIBLY_MISSING": (
        "The independent check found a rehabilitation need in the case that this plan does not address. Nothing was added; decide whether the plan should cover it.",
        "Независимая проверка обнаружила в случае реабилитационную потребность, которую этот план не охватывает. Ничего не добавлено; решите, должен ли план её учитывать.",
        "Mustaqil tekshiruv holatda ushbu reja qamrab olmagan reabilitatsiya ehtiyojini aniqladi. Hech narsa qoʻshilmadi; reja uni qamrab olishi kerakmi, hal qiling.",
        "Мустақил текширув ҳолатда ушбу режа қамраб олмаган реабилитация эҳтиёжини аниқлади. Ҳеч нарса қўшилмади; режа уни қамраб олиши керакми, ҳал қилинг.",
    ),
    "PROGRESSION_CRITERIA_UNSOURCED": (
        "No source is cited for these progression criteria. They are shown as written; confirm or edit them before approval.",
        "Для этих критериев перехода не указан источник. Они показаны в исходном виде; подтвердите или измените их перед утверждением.",
        "Ushbu oʻtish mezonlari uchun manba koʻrsatilmagan. Ular yozilganidek koʻrsatilgan; tasdiqlashdan oldin ularni tasdiqlang yoki tahrirlang.",
        "Ушбу ўтиш мезонлари учун манба кўрсатилмаган. Улар ёзилганидек кўрсатилган; тасдиқлашдан олдин уларни тасдиқланг ёки таҳрирланг.",
    ),
    "PHASE_EXERCISES_AWAITING_DOCTOR": (
        "No exercise of this phase was independently supported, so the phase is delivered without exercises. Add at least one exercise before approval.",
        "Ни одно упражнение этой фазы не получило независимого подтверждения, поэтому фаза передана без упражнений. Добавьте хотя бы одно упражнение перед утверждением.",
        "Ushbu bosqichning birorta mashqi mustaqil tasdiqlanmadi, shuning uchun bosqich mashqlarsiz taqdim etildi. Tasdiqlashdan oldin kamida bitta mashq qoʻshing.",
        "Ушбу босқичнинг бирорта машқи мустақил тасдиқланмади, шунинг учун босқич машқларсиз тақдим этилди. Тасдиқлашдан олдин камида битта машқ қўшинг.",
    ),
    "UNOFFERED_REGISTRY_EXERCISE_WITHHELD": (
        "This exercise named a catalogue entry that was not offered for this patient, so it was withheld from the plan. Add a catalogue exercise in its place if one is needed.",
        "Это упражнение ссылалось на запись каталога, не предложенную для этого пациента, поэтому оно исключено из плана. При необходимости добавьте вместо него упражнение из каталога.",
        "Bu mashq ushbu bemor uchun taklif qilinmagan katalog yozuviga havola qilgan, shuning uchun rejadan chiqarildi. Kerak boʻlsa, uning oʻrniga katalogdan mashq qoʻshing.",
        "Бу машқ ушбу бемор учун таклиф қилинмаган каталог ёзувига ҳавола қилган, шунинг учун режадан чиқарилди. Керак бўлса, унинг ўрнига каталогдан машқ қўшинг.",
    ),
    # SPEC-NO-INVENTED-EXERCISES / SPEC-ORCHESTRATOR / SPEC-FORCE-MATCH (2026-10-05).
    "AUTHORED_EXERCISE_UNCITED_WITHHELD": (
        "This exercise is not in the internal exercise library and cited no published source found for this patient, so it was withheld from the plan. Add a library exercise or an exercise you choose before approval if one is needed.",
        "Этого упражнения нет во внутренней библиотеке упражнений, и оно не ссылалось ни на один опубликованный источник, найденный для этого пациента, поэтому оно исключено из плана. При необходимости перед утверждением добавьте упражнение из библиотеки или выбранное вами упражнение.",
        "Bu mashq ichki mashqlar kutubxonasida yoʻq va ushbu bemor uchun topilgan birorta nashr etilgan manbaga havola qilmagan, shuning uchun rejadan chiqarildi. Kerak boʻlsa, tasdiqlashdan oldin kutubxonadan mashq yoki oʻzingiz tanlagan mashqni qoʻshing.",
        "Бу машқ ички машқлар кутубхонасида йўқ ва ушбу бемор учун топилган бирорта нашр этилган манбага ҳавола қилмаган, шунинг учун режадан чиқарилди. Керак бўлса, тасдиқлашдан олдин кутубхонадан машқ ёки ўзингиз танлаган машқни қўшинг.",
    ),
    "REGISTRY_EXERCISE_NEED_UNBOUND_WITHHELD": (
        "This library exercise was not one of those found for the need it was used for, so it was withheld from the plan. Add a suitable exercise in its place if one is needed.",
        "Это упражнение из библиотеки не входило в число найденных для той потребности, ради которой оно было выбрано, поэтому оно исключено из плана. При необходимости добавьте вместо него подходящее упражнение.",
        "Bu kutubxona mashqi u tanlangan ehtiyoj uchun topilgan mashqlar qatoriga kirmagan, shuning uchun rejadan chiqarildi. Kerak boʻlsa, uning oʻrniga mos mashq qoʻshing.",
        "Бу кутубхона машқи у танланган эҳтиёж учун топилган машқлар қаторига кирмаган, шунинг учун режадан чиқарилди. Керак бўлса, унинг ўрнига мос машқ қўшинг.",
    ),
    "PRESENTATION_FIDELITY_UNJUDGED": (
        "The independent check returned no judgement for some translated sentences, so they are held as unverified. They were not found to differ from the English plan; the check simply did not cover them. Review them before approval.",
        "Независимая проверка не вернула заключение по части переведённых предложений, поэтому они удержаны как непроверенные. Расхождений с английским планом не выявлено — проверка их просто не охватила. Просмотрите их перед утверждением.",
        "Mustaqil tekshiruv ayrim tarjima qilingan jumlalar boʻyicha xulosa qaytarmadi, shuning uchun ular tekshirilmagan sifatida ushlab turildi. Ular inglizcha rejadan farq qilishi aniqlanmagan — tekshiruv ularni shunchaki qamrab olmagan. Tasdiqlashdan oldin ularni koʻrib chiqing.",
        "Мустақил текширув айрим таржима қилинган жумлалар бўйича хулоса қайтармади, шунинг учун улар текширилмаган сифатида ушлаб турилди. Улар инглизча режадан фарқ қилиши аниқланмаган — текширув уларни шунчаки қамраб олмаган. Тасдиқлашдан олдин уларни кўриб чиқинг.",
    ),
    "REGISTRY_EXERCISE_NEED_MISMATCH_WITHHELD": (
        "The independent check found that this library exercise does not fit the need it was chosen for, so it was withheld from the plan. Add a suitable exercise in its place if one is needed.",
        "Независимая проверка установила, что это упражнение из библиотеки не соответствует потребности, ради которой оно выбрано, поэтому оно исключено из плана. При необходимости добавьте вместо него подходящее упражнение.",
        "Mustaqil tekshiruv bu kutubxona mashqi u tanlangan ehtiyojga mos kelmasligini aniqladi, shuning uchun rejadan chiqarildi. Kerak boʻlsa, uning oʻrniga mos mashq qoʻshing.",
        "Мустақил текширув бу кутубхона машқи у танланган эҳтиёжга мос келмаслигини аниқлади, шунинг учун режадан чиқарилди. Керак бўлса, унинг ўрнига мос машқ қўшинг.",
    ),
    # Without a recorded search receipt (results stored before EXT), the row
    # states what is known and claims no search it cannot show.
    "REGISTRY_GAP_EXERCISE_WITHHELD": (
        "For this exercise need no exercise in the internal library fits, and no exercise was added. This record does not state whether an external search was run for it. Decide how the plan addresses this need before approval.",
        "Для этой потребности в упражнениях во внутренней библиотеке нет подходящего упражнения, и упражнение не добавлено. В этой записи не указано, выполнялся ли для неё внешний поиск. Перед утверждением решите, как план учитывает эту потребность.",
        "Ushbu mashq ehtiyoji uchun ichki kutubxonada mos mashq yoʻq va mashq qoʻshilmadi. Bu yozuvda u uchun tashqi qidiruv oʻtkazilgan-oʻtkazilmagani koʻrsatilmagan. Tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        "Ушбу машқ эҳтиёжи учун ички кутубхонада мос машқ йўқ ва машқ қўшилмади. Бу ёзувда у учун ташқи қидирув ўтказилган-ўтказилмагани кўрсатилмаган. Тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.",
    ),
    "REGISTRY_RETRIEVAL_LEXICAL_ONLY": (
        "The exercise library was searched by exercise names only, because the meaning-based search was not available. Some suitable library exercises may not have been offered; review the plan's exercises.",
        "Поиск по библиотеке упражнений выполнялся только по названиям упражнений, так как поиск по смыслу был недоступен. Часть подходящих упражнений библиотеки могла не быть предложена; проверьте упражнения плана.",
        "Mashqlar kutubxonasi faqat mashq nomlari boʻyicha qidirildi, chunki maʼno boʻyicha qidiruv mavjud emas edi. Ayrim mos kutubxona mashqlari taklif qilinmagan boʻlishi mumkin; reja mashqlarini tekshiring.",
        "Машқлар кутубхонаси фақат машқ номлари бўйича қидирилди, чунки маъно бўйича қидирув мавжуд эмас эди. Айрим мос кутубхона машқлари таклиф қилинмаган бўлиши мумкин; режа машқларини текширинг.",
    ),
    "REGISTRY_RETRIEVAL_NEEDS_BY_NAME": (
        "Some exercise needs were searched by exercise names only, because their wording looked like a personal identifier and was not sent for meaning-based search. Suitable library exercises may not have been offered for those needs; review the plan's exercises.",
        "Часть потребностей в упражнениях искали только по названиям упражнений, так как их формулировка походила на персональный идентификатор и не отправлялась на поиск по смыслу. Для этих потребностей подходящие упражнения библиотеки могли быть не предложены; проверьте упражнения плана.",
        "Ayrim mashq ehtiyojlari faqat mashq nomlari boʻyicha qidirildi, chunki ularning matni shaxsiy identifikatorga oʻxshardi va maʼno boʻyicha qidiruvga yuborilmadi. Bu ehtiyojlar uchun mos kutubxona mashqlari taklif qilinmagan boʻlishi mumkin; reja mashqlarini tekshiring.",
        "Айрим машқ эҳтиёжлари фақат машқ номлари бўйича қидирилди, чунки уларнинг матни шахсий идентификаторга ўхшарди ва маъно бўйича қидирувга юборилмади. Бу эҳтиёжлар учун мос кутубхона машқлари таклиф қилинмаган бўлиши мумкин; режа машқларини текширинг.",
    ),
    "PRESENTATION_TEXT_NOT_EQUIVALENT": (
        "The independent check did not confirm these sentences as equivalent to the English master. Resolve the listed sentences before releasing the plan. Each language has its own review state.",
        "Независимая проверка не подтвердила равнозначность этих предложений английскому оригиналу. Перед выдачей плана устраните замечания к перечисленным предложениям. У каждого языка своё состояние проверки.",
        "Mustaqil tekshiruv bu jumlalar inglizcha asl matn bilan teng maʼnoli ekanini tasdiqlamadi. Rejani berishdan oldin sanab oʻtilgan jumlalar boʻyicha tekshiruvni yakunlang. Har bir tilning tekshiruv holati alohida.",
        "Мустақил текширув бу жумлалар инглизча асл матн билан тенг маъноли эканини тасдиқламади. Режани беришдан олдин санаб ўтилган жумлалар бўйича текширувни якунланг. Ҳар бир тилнинг текширув ҳолати алоҳида.",
    ),
    "EVIDENCE_NOT_RETRIEVED_SINGLE_REQUEST": (
        "No external literature was retrieved to answer these questions in this experimental strategy. Review the supplied case and exercise-registry support and the unresolved evidence questions before release.",
        "В этой экспериментальной стратегии для ответа на перечисленные вопросы внешняя литература не извлекалась. Перед выдачей плана проверьте опору на материалы случая и библиотеку упражнений, а также нерешённые вопросы доказательного обоснования.",
        "Bu eksperimental strategiyada sanab oʻtilgan savollarga javob berish uchun tashqi adabiyotlar olinmadi. Rejani berishdan oldin holat maʼlumotlari va mashqlar kutubxonasidagi asoslarni hamda dalillarga oid ochiq savollarni koʻrib chiqing.",
        "Бу экспериментал стратегияда санаб ўтилган саволларга жавоб бериш учун ташқи адабиётлар олинмади. Режани беришдан олдин ҳолат маълумотлари ва машқлар кутубхонасидаги асосларни ҳамда далилларга оид очиқ саволларни кўриб чиқинг.",
    ),
    "REGISTRY_RETRIEVAL_PARTIAL": (
        "Part of the exercise library was searched by exercise names only, because its meaning-based index was not up to date. Some suitable library exercises may not have been offered; review the plan's exercises.",
        "Часть библиотеки упражнений просматривалась только по названиям упражнений, так как её смысловой индекс не был актуален. Часть подходящих упражнений библиотеки могла не быть предложена; проверьте упражнения плана.",
        "Mashqlar kutubxonasining bir qismi faqat mashq nomlari boʻyicha qidirildi, chunki uning maʼno boʻyicha indeksi yangilanmagan edi. Ayrim mos kutubxona mashqlari taklif qilinmagan boʻlishi mumkin; reja mashqlarini tekshiring.",
        "Машқлар кутубхонасининг бир қисми фақат машқ номлари бўйича қидирилди, чунки унинг маъно бўйича индекси янгиланмаган эди. Айрим мос кутубхона машқлари таклиф қилинмаган бўлиши мумкин; режа машқларини текширинг.",
    ),
    "DRUG_LABEL_NOT_READ": (
        "The regulatory label lookup did not return readable evidence for these medicines. Review the available sources before approval.",
        "Поиск официальных инструкций для этих лекарств не вернул доступных для чтения сведений. Перед утверждением проверьте доступные источники.",
        "Ushbu dorilarning rasmiy yoʻriqnomalarini qidirish oʻqish mumkin boʻlgan maʼlumot bermadi. Tasdiqlashdan oldin mavjud manbalarni tekshiring.",
        "Ушбу дориларнинг расмий йўриқномаларини қидириш ўқиш мумкин бўлган маълумот бермади. Тасдиқлашдан олдин мавжуд манбаларни текширинг.",
    ),
    "DRUG_LABEL_NOT_IN_EVIDENCE_PACK": (
        "Regulatory label sections were retrieved for these medicines, but no section matching this question was included in the plan's evidence pack. Review the relevant label evidence before approval.",
        "Разделы официальных инструкций этих лекарств получены, но ни один раздел по этому вопросу не вошёл в набор источников плана. Перед утверждением проверьте соответствующие сведения в инструкциях.",
        "Ushbu dorilarning rasmiy yoʻriqnoma boʻlimlari olindi, lekin bu savolga mos boʻlim rejaning manbalar toʻplamiga kiritilmadi. Tasdiqlashdan oldin tegishli yoʻriqnoma maʼlumotlarini tekshiring.",
        "Ушбу дориларнинг расмий йўриқнома бўлимлари олинди, лекин бу саволга мос бўлим режанинг манбалар тўпламига киритилмади. Тасдиқлашдан олдин тегишли йўриқнома маълумотларини текширинг.",
    ),
    "DRUG_LABEL_SECTION_UNAVAILABLE": (
        "Regulatory labels were retrieved for these medicines, but the returned records contain none of the sections requested for this question. Review the relevant label sections or another appropriate source before approval.",
        "Официальные инструкции этих лекарств получены, но в возвращённых записях нет разделов, запрошенных по этому вопросу. Перед утверждением проверьте соответствующие разделы инструкций или другой подходящий источник.",
        "Ushbu dorilarning rasmiy yoʻriqnomalari olindi, lekin olingan yozuvlarda bu savol uchun soʻralgan boʻlimlar yoʻq. Tasdiqlashdan oldin tegishli yoʻriqnoma boʻlimlarini yoki boshqa mos manbani tekshiring.",
        "Ушбу дориларнинг расмий йўриқномалари олинди, лекин олинган ёзувларда бу савол учун сўралган бўлимлар йўқ. Тасдиқлашдан олдин тегишли йўриқнома бўлимларини ёки бошқа мос манбани текширинг.",
    ),
    "REGISTRY_IDENTITY_CONFLICT_WITHHELD": (
        "The exercise library lists an exercise named for this patient more than once for the same specialty with different safety levels, so those library rows were not offered to the plan. The library entry needs clinical review; add a suitable exercise yourself if one is required.",
        "В библиотеке упражнений упражнение, названное для этого пациента, указано несколько раз для одной специальности с разными уровнями безопасности, поэтому эти записи библиотеки не были предложены для плана. Запись библиотеки требует клинической проверки; при необходимости добавьте подходящее упражнение самостоятельно.",
        "Mashqlar kutubxonasida ushbu bemor uchun nomlangan mashq bitta mutaxassislik uchun turli xavfsizlik darajalari bilan bir necha marta keltirilgan, shuning uchun bu kutubxona yozuvlari rejaga taklif qilinmadi. Kutubxona yozuvi klinik tekshiruvni talab qiladi; kerak boʻlsa, mos mashqni oʻzingiz qoʻshing.",
        "Машқлар кутубхонасида ушбу бемор учун номланган машқ битта мутахассислик учун турли хавфсизлик даражалари билан бир неча марта келтирилган, шунинг учун бу кутубхона ёзувлари режага таклиф қилинмади. Кутубхона ёзуви клиник текширувни талаб қилади; керак бўлса, мос машқни ўзингиз қўшинг.",
    ),
    "REGISTRY_NAME_VARIANT_SAFETY_DIFFERS": (
        "An exercise offered for this plan has the same name as a library exercise for another patient group with a different safety level. The plan's exercise refers to its own library entry; check that it is the version intended for this patient.",
        "Упражнение, предложенное для этого плана, носит то же название, что и упражнение библиотеки для другой группы пациентов с другим уровнем безопасности. Упражнение плана ссылается на собственную запись библиотеки; проверьте, что это вариант, предназначенный для этого пациента.",
        "Ushbu reja uchun taklif qilingan mashq boshqa bemorlar guruhi uchun boshqa xavfsizlik darajasiga ega kutubxona mashqi bilan bir xil nomga ega. Reja mashqi oʻzining kutubxona yozuviga tayanadi; bu bemor uchun moʻljallangan variant ekanini tekshiring.",
        "Ушбу режа учун таклиф қилинган машқ бошқа беморлар гуруҳи учун бошқа хавфсизлик даражасига эга кутубхона машқи билан бир хил номга эга. Режа машқи ўзининг кутубхона ёзувига таянади; бу бемор учун мўлжалланган вариант эканини текширинг.",
    ),
    "REGISTRY_EXERCISE_OTHER_CONDITIONS": (
        "The exercise library records this exercise for other conditions than this patient's; it was offered because fewer exercises recorded for this patient's conditions were found. Check that it suits this patient before approval.",
        "В библиотеке упражнений это упражнение указано для других состояний, чем у этого пациента; оно предложено, потому что упражнений, указанных для состояний этого пациента, найдено меньше. Перед утверждением проверьте, подходит ли оно этому пациенту.",
        "Mashqlar kutubxonasida bu mashq ushbu bemornikidan boshqa holatlar uchun qayd etilgan; ushbu bemor holatlari uchun qayd etilgan mashqlar kamroq topilgani sababli taklif qilindi. Tasdiqlashdan oldin uning ushbu bemorga mosligini tekshiring.",
        "Машқлар кутубхонасида бу машқ ушбу беморникидан бошқа ҳолатлар учун қайд этилган; ушбу бемор ҳолатлари учун қайд этилган машқлар камроқ топилгани сабабли таклиф қилинди. Тасдиқлашдан олдин унинг ушбу беморга мослигини текширинг.",
    ),
    "REGISTRY_DECISION_NOT_DELIVERED": (
        "The library exercise chosen for this need was withheld from the plan, so the need now has no exercise. Add a suitable exercise or decide how the plan addresses this need before approval.",
        "Упражнение из библиотеки, выбранное для этой потребности, исключено из плана, поэтому для неё сейчас нет упражнения. Перед утверждением добавьте подходящее упражнение или решите, как план учитывает эту потребность.",
        "Bu ehtiyoj uchun tanlangan kutubxona mashqi rejadan chiqarildi, shuning uchun hozir unga mashq yoʻq. Tasdiqlashdan oldin mos mashq qoʻshing yoki reja bu ehtiyojga qanday javob berishini hal qiling.",
        "Бу эҳтиёж учун танланган кутубхона машқи режадан чиқарилди, шунинг учун ҳозир унга машқ йўқ. Тасдиқлашдан олдин мос машқ қўшинг ёки режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.",
    ),
    "REGISTRY_GAP_LIBRARY_ROWS_FOUND": (
        "A second search of the exercise library found exercises for this need after the plan was written; none of them was chosen. Review them and add one if it suits this patient, or decide how the plan addresses this need before approval.",
        "Повторный поиск по библиотеке упражнений нашёл упражнения для этой потребности уже после составления плана; ни одно из них не было выбрано. Проверьте их и добавьте подходящее этому пациенту либо решите, как план учитывает эту потребность, перед утверждением.",
        "Mashqlar kutubxonasidagi takroriy qidiruv reja tuzilgandan keyin bu ehtiyoj uchun mashqlar topdi; ulardan hech biri tanlanmagan. Ularni koʻrib chiqing va ushbu bemorga mosini qoʻshing yoki tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        "Машқлар кутубхонасидаги такрорий қидирув режа тузилгандан кейин бу эҳтиёж учун машқлар топди; улардан ҳеч бири танланмаган. Уларни кўриб чиқинг ва ушбу беморга мосини қўшинг ёки тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.",
    ),
    "REGISTRY_NEEDS_NOT_SEARCHED": (
        "Some exercise needs named for this patient were not searched in the exercise library, because one generation searches a bounded number of needs. Add exercises for these needs if they are required.",
        "Некоторые потребности в упражнениях, названные для этого пациента, не искались в библиотеке упражнений, так как одна генерация выполняет ограниченное число поисков. При необходимости добавьте упражнения для этих потребностей.",
        "Ushbu bemor uchun nomlangan ayrim mashq ehtiyojlari mashqlar kutubxonasida qidirilmadi, chunki bitta generatsiya cheklangan miqdordagi ehtiyojlarni qidiradi. Kerak boʻlsa, bu ehtiyojlar uchun mashqlar qoʻshing.",
        "Ушбу бемор учун номланган айрим машқ эҳтиёжлари машқлар кутубхонасида қидирилмади, чунки битта генерация чекланган миқдордаги эҳтиёжларни қидиради. Керак бўлса, бу эҳтиёжлар учун машқлар қўшинг.",
    ),
    # EXT: why an exercise need ended without an exercise, from its search receipt.
    "REGISTRY_GAP_REASON_EXTERNAL_SEARCH_NOT_PLANNED": (
        'No library exercise fits this exercise need and no external search was run for it, so nothing was added. Decide how the plan addresses this need before approval.',
        'Для этой потребности в упражнениях нет подходящего упражнения в библиотеке, и внешний поиск для неё не выполнялся, поэтому ничего не добавлено. Перед утверждением решите, как план учитывает эту потребность.',
        "Ushbu mashq ehtiyojiga kutubxonada mos mashq yoʻq va u uchun tashqi qidiruv oʻtkazilmadi, shuning uchun hech narsa qoʻshilmadi. Tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        'Ушбу машқ эҳтиёжига кутубхонада мос машқ йўқ ва у учун ташқи қидирув ўтказилмади, шунинг учун ҳеч нарса қўшилмади. Тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.',
    ),
    "REGISTRY_GAP_REASON_EXTERNAL_SEARCH_CAPPED": (
        'No library exercise fits this exercise need, and its external search was not run because this generation reached its limit of searches, so nothing was added. Decide how the plan addresses this need before approval.',
        'Для этой потребности в упражнениях нет подходящего упражнения в библиотеке, а внешний поиск для неё не выполнен, так как генерация достигла предела числа поисков, поэтому ничего не добавлено. Перед утверждением решите, как план учитывает эту потребность.',
        "Ushbu mashq ehtiyojiga kutubxonada mos mashq yoʻq, generatsiya qidiruvlar chegarasiga yetgani sababli u uchun tashqi qidiruv oʻtkazilmadi, shuning uchun hech narsa qoʻshilmadi. Tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        'Ушбу машқ эҳтиёжига кутубхонада мос машқ йўқ, генерация қидирувлар чегарасига етгани сабабли у учун ташқи қидирув ўтказилмади, шунинг учун ҳеч нарса қўшилмади. Тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.',
    ),
    "REGISTRY_GAP_REASON_EXTERNAL_SEARCH_TIMED_OUT": (
        'No library exercise fits this exercise need, and its external search did not finish within the generation time, so nothing was added. Decide how the plan addresses this need before approval.',
        'Для этой потребности в упражнениях нет подходящего упражнения в библиотеке, а внешний поиск для неё не завершился за время генерации, поэтому ничего не добавлено. Перед утверждением решите, как план учитывает эту потребность.',
        "Ushbu mashq ehtiyojiga kutubxonada mos mashq yoʻq va u uchun tashqi qidiruv generatsiya vaqtida tugamadi, shuning uchun hech narsa qoʻshilmadi. Tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        'Ушбу машқ эҳтиёжига кутубхонада мос машқ йўқ ва у учун ташқи қидирув генерация вақтида тугамади, шунинг учун ҳеч нарса қўшилмади. Тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.',
    ),
    "REGISTRY_GAP_REASON_EXTERNAL_SOURCE_UNAVAILABLE": (
        'No library exercise fits this exercise need, and the external evidence source could not be read for it, so nothing was added. Decide how the plan addresses this need before approval.',
        'Для этой потребности в упражнениях нет подходящего упражнения в библиотеке, а внешний источник доказательств для неё был недоступен, поэтому ничего не добавлено. Перед утверждением решите, как план учитывает эту потребность.',
        "Ushbu mashq ehtiyojiga kutubxonada mos mashq yoʻq va u uchun tashqi dalil manbasini oʻqib boʻlmadi, shuning uchun hech narsa qoʻshilmadi. Tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        'Ушбу машқ эҳтиёжига кутубхонада мос машқ йўқ ва у учун ташқи далил манбасини ўқиб бўлмади, шунинг учун ҳеч нарса қўшилмади. Тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.',
    ),
    "REGISTRY_GAP_REASON_EXTERNAL_SEARCH_NO_RESULTS": (
        'No library exercise fits this exercise need, and its external search returned no published source, so nothing was added. Decide how the plan addresses this need before approval.',
        'Для этой потребности в упражнениях нет подходящего упражнения в библиотеке, а внешний поиск для неё не нашёл опубликованных источников, поэтому ничего не добавлено. Перед утверждением решите, как план учитывает эту потребность.',
        "Ushbu mashq ehtiyojiga kutubxonada mos mashq yoʻq va u uchun tashqi qidiruv birorta nashr etilgan manba topmadi, shuning uchun hech narsa qoʻshilmadi. Tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        'Ушбу машқ эҳтиёжига кутубхонада мос машқ йўқ ва у учун ташқи қидирув бирорта нашр этилган манба топмади, шунинг учун ҳеч нарса қўшилмади. Тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.',
    ),
    "REGISTRY_GAP_REASON_EXTERNAL_EVIDENCE_DID_NOT_SUPPORT": (
        'No library exercise fits this exercise need; published sources were found for it, but none supported an exercise for this patient, so nothing was added. Decide how the plan addresses this need before approval.',
        'Для этой потребности в упражнениях нет подходящего упражнения в библиотеке; опубликованные источники найдены, но ни один не подтвердил упражнение для этого пациента, поэтому ничего не добавлено. Перед утверждением решите, как план учитывает эту потребность.',
        "Ushbu mashq ehtiyojiga kutubxonada mos mashq yoʻq; u uchun nashr etilgan manbalar topildi, lekin birortasi bu bemor uchun mashqni tasdiqlamadi, shuning uchun hech narsa qoʻshilmadi. Tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        'Ушбу машқ эҳтиёжига кутубхонада мос машқ йўқ; у учун нашр этилган манбалар топилди, лекин бирортаси бу бемор учун машқни тасдиқламади, шунинг учун ҳеч нарса қўшилмади. Тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.',
    ),
    # CON: a restriction for all activity no binding safety alert carries (application/case_restrictions).
    "CASE_RESTRICTION_NOT_BOUND": (
        "The record gives this restriction for all of the patient's activity, but no safety alert that applies to every exercise carries it, so the patient's exercise instructions do not state it. Add it to the plan before approval.",
        "В записи это ограничение указано для всей активности пациента, но ни одно предупреждение о безопасности, относящееся ко всем упражнениям, его не содержит, поэтому в инструкциях к упражнениям пациента оно не указано. Перед утверждением добавьте его в план.",
        "Yozuvda bu cheklov bemorning barcha faolligi uchun berilgan, lekin uni barcha mashqlarga tegishli birorta xavfsizlik ogohlantirishi oʻz ichiga olmaydi, shuning uchun bemorning mashq koʻrsatmalarida u koʻrsatilmagan. Tasdiqlashdan oldin uni rejaga qoʻshing.",
        "Ёзувда бу чеклов беморнинг барча фаоллиги учун берилган, лекин уни барча машқларга тегишли бирорта хавфсизлик огоҳлантириши ўз ичига олмайди, шунинг учун беморнинг машқ кўрсатмаларида у кўрсатилмаган. Тасдиқлашдан олдин уни режага қўшинг.",
    ),
    # PH: a task the patient does now, first scheduled after phase 1 (application/phase_baseline).
    "CURRENT_FUNCTION_DEFERRED": (
        "The record documents that the patient does this task now, but the plan first schedules it in a later phase, not from day 1. Decide whether it should start on day 1.",
        "В записи указано, что пациент уже сейчас выполняет эту задачу, но план впервые назначает её в одной из следующих фаз, а не с первого дня. Решите, следует ли начинать её с первого дня.",
        "Yozuvda bemor bu vazifani hozir bajarayotgani koʻrsatilgan, lekin reja uni birinchi kundan emas, keyingi bosqichlardan birida tayinlaydi. U birinchi kundan boshlanishi kerakmi, hal qiling.",
        "Ёзувда бемор бу вазифани ҳозир бажараётгани кўрсатилган, лекин режа уни биринчи кундан эмас, кейинги босқичлардан бирида тайинлайди. У биринчи кундан бошланиши керакми, ҳал қилинг.",
    ),
    "DOCUMENTED_PROBLEM_NOT_ADDRESSED": (
        "The record documents these current problems, but no rehabilitation need was named for them or the delivered plan does not address them. Decide whether the plan should address each one.",
        "В записи указаны эти текущие проблемы, но для них не названа реабилитационная потребность или переданный план их не учитывает. Решите, должен ли план учитывать каждую из них.",
        "Yozuvda ushbu joriy muammolar qayd etilgan, lekin ular uchun reabilitatsiya ehtiyoji koʻrsatilmagan yoki taqdim etilgan reja ularni hisobga olmaydi. Reja ularning har birini hisobga olishi kerakligini hal qiling.",
        "Ёзувда ушбу жорий муаммолар қайд этилган, лекин улар учун реабилитация эҳтиёжи кўрсатилмаган ёки тақдим этилган режа уларни ҳисобга олмайди. Режа уларнинг ҳар бирини ҳисобга олиши кераклигини ҳал қилинг.",
    ),
    "REGISTRY_NEEDS_ABSENT": (
        "The assessment named no exercise need for this patient, so the exercise library was not searched and no library exercise was offered. Add exercises if the patient needs them.",
        "В оценке не названо ни одной потребности в упражнениях для этого пациента, поэтому библиотека упражнений не просматривалась и упражнения из библиотеки не предлагались. При необходимости добавьте упражнения.",
        "Baholashda ushbu bemor uchun birorta ham mashq ehtiyoji koʻrsatilmadi, shuning uchun mashqlar kutubxonasida qidiruv oʻtkazilmadi va kutubxonadan mashq taklif qilinmadi. Bemorga kerak boʻlsa, mashqlar qoʻshing.",
        "Баҳолашда ушбу бемор учун бирорта ҳам машқ эҳтиёжи кўрсатилмади, шунинг учун машқлар кутубхонасида қидирув ўтказилмади ва кутубхонадан машқ таклиф қилинмади. Беморга керак бўлса, машқлар қўшинг.",
    ),
    "REGISTRY_ASSET_REVIEW_REQUIRED": (
        "Exercise instructions or a demonstration are missing from the library. Review any discovered source, usage rights and clinical suitability before adding it; the existing exercise is retained.",
        "В библиотеке нет инструкции к упражнению или демонстрации. Перед добавлением проверьте найденный источник, права использования и клиническую пригодность; существующее упражнение сохранено.",
        "Kutubxonada mashq yoʻriqnomasi yoki namoyishi yoʻq. Qoʻshishdan oldin topilgan manba, foydalanish huquqi va klinik mosligini tekshiring; mavjud mashq saqlanadi.",
        "Кутубхонада машқ йўриқномаси ёки намойиши йўқ. Қўшишдан олдин топилган манба, фойдаланиш ҳуқуқи ва клиник мослигини текширинг; мавжуд машқ сақланади.",
    ),
    "REGISTRY_NEED_DECISION_INVALID": (
        "An exercise selection decision is missing or invalid for these needs. Review how the plan addresses each need before approval; a related task does not establish complete coverage.",
        "Для этих потребностей решение о выборе упражнения отсутствует или некорректно. Перед утверждением проверьте, как план учитывает каждую потребность; сходная задача не означает полного покрытия.",
        "Ushbu ehtiyojlar uchun mashq tanlash qarori yoʻq yoki notoʻgʻri. Tasdiqlashdan oldin reja har bir ehtiyojni qanday qamrab olishini tekshiring; oʻxshash vazifa toʻliq qamrovni bildirmaydi.",
        "Ушбу эҳтиёжлар учун машқ танлаш қарори йўқ ёки нотўғри. Тасдиқлашдан олдин режа ҳар бир эҳтиёжни қандай қамраб олишини текширинг; ўхшаш вазифа тўлиқ қамровни билдирмайди.",
    ),
    "EXERCISE_DOSE_AWAITING_DOCTOR": (
        "The plan states no amount for this exercise (sets, repetitions, hold time or duration). Enter the dose or remove the exercise before approval.",
        "В плане не указан объём этого упражнения (подходы, повторения, время удержания или продолжительность). Перед утверждением укажите дозировку или удалите упражнение.",
        "Rejada bu mashqning hajmi koʻrsatilmagan (yondashuvlar, takrorlar, ushlab turish vaqti yoki davomiylik). Tasdiqlashdan oldin miqdorini kiriting yoki mashqni olib tashlang.",
        "Режада бу машқнинг ҳажми кўрсатилмаган (ёндашувлар, такрорлар, ушлаб туриш вақти ёки давомийлик). Тасдиқлашдан олдин миқдорини киритинг ёки машқни олиб ташланг.",
    ),
    # CAD: what an exercise's dose is missing (pipeline/plan_body.dose_awaiting_findings).
    "EXERCISE_DOSE_REASON_NO_CADENCE": (
        "The plan does not state on how many days a week this exercise is done. Enter the number of days a week or remove the exercise before approval.",
        "В плане не указано, сколько дней в неделю выполняется это упражнение. Перед утверждением укажите число дней в неделю или удалите упражнение.",
        "Rejada bu mashq haftasiga necha kun bajarilishi koʻrsatilmagan. Tasdiqlashdan oldin haftadagi kunlar sonini kiriting yoki mashqni olib tashlang.",
        "Режада бу машқ ҳафтасига неча кун бажарилиши кўрсатилмаган. Тасдиқлашдан олдин ҳафтадаги кунлар сонини киритинг ёки машқни олиб ташланг.",
    ),
    "EXERCISE_DOSE_REASON_NO_AMOUNT_NO_CADENCE": (
        "The plan states neither an amount for this exercise (sets, repetitions, hold time or duration) nor on how many days a week it is done. Enter the dose and the number of days a week, or remove the exercise before approval.",
        "В плане не указаны ни объём этого упражнения (подходы, повторения, время удержания или продолжительность), ни число дней в неделю. Перед утверждением укажите дозировку и число дней в неделю или удалите упражнение.",
        "Rejada bu mashqning hajmi ham (yondashuvlar, takrorlar, ushlab turish vaqti yoki davomiylik), haftasiga necha kun bajarilishi ham koʻrsatilmagan. Tasdiqlashdan oldin miqdorini va haftadagi kunlar sonini kiriting yoki mashqni olib tashlang.",
        "Режада бу машқнинг ҳажми ҳам (ёндашувлар, такрорлар, ушлаб туриш вақти ёки давомийлик), ҳафтасига неча кун бажарилиши ҳам кўрсатилмаган. Тасдиқлашдан олдин миқдорини ва ҳафтадаги кунлар сонини киритинг ёки машқни олиб ташланг.",
    ),
    "SAFETY_SECTION_AWAITING_DOCTOR": (
        "Required safety content needs Doctor review. Complete or confirm the named section before approval.",
        "Обязательные сведения о безопасности требуют проверки врача. Заполните или подтвердите указанный раздел перед утверждением.",
        "Majburiy xavfsizlik maʼlumotlari shifokor tekshiruvini talab qiladi. Tasdiqlashdan oldin koʻrsatilgan boʻlimni toʻldiring yoki tasdiqlang.",
        "Мажбурий хавфсизлик маълумотлари шифокор текширувини талаб қилади. Тасдиқлашдан олдин кўрсатилган бўлимни тўлдиринг ёки тасдиқланг.",
    ),
    "DISCLOSURE_AWAITING_DOCTOR": (
        "The localized disclosure was not independently verified. Review the original source statement and confirm the disclosure before approval.",
        "Перевод сообщения о недостающих данных не подтверждён независимой проверкой. Проверьте исходное сообщение и подтвердите его перед утверждением.",
        "Yetishmayotgan maʼlumotlar haqidagi xabarning tarjimasi mustaqil tasdiqlanmagan. Asl xabarni tekshiring va tasdiqlashdan oldin uni tasdiqlang.",
        "Етишмаётган маълумотлар ҳақидаги хабарнинг таржимаси мустақил тасдиқланмаган. Асл хабарни текширинг ва тасдиқлашдан олдин уни тасдиқланг.",
    ),
    "REQUIRED_EVIDENCE_COVERAGE_GAP": (
        "This required evidence question was searched, but no source passed retrieval and relevance screening. No plan content is presented as supported by evidence for this question. Decide on this gap before approval.",
        "Поиск по этому обязательному вопросу выполнен, но ни один источник не прошёл отбор по релевантности. Никакое содержание плана не представлено как подтверждённое доказательствами по этому вопросу. Примите решение по этому пробелу перед утверждением.",
        "Ushbu majburiy savol boʻyicha qidiruv oʻtkazildi, ammo birorta manba tegishlilik saralashidan oʻtmadi. Rejadagi hech qanday mazmun ushbu savol boʻyicha dalillar bilan tasdiqlangan deb koʻrsatilmagan. Tasdiqlashdan oldin ushbu boʻshliq boʻyicha qaror qabul qiling.",
        "Ушбу мажбурий савол бўйича қидирув ўтказилди, аммо бирорта манба тегишлилик саралашидан ўтмади. Режадаги ҳеч қандай мазмун ушбу савол бўйича далиллар билан тасдиқланган деб кўрсатилмаган. Тасдиқлашдан олдин ушбу бўшлиқ бўйича қарор қабул қилинг.",
    ),
    "REQUIRED_EVIDENCE_NOT_SEARCHED": (
        "This required evidence question was not searched because the search limit was reached. No plan content is presented as supported by evidence for this question. Decide on this gap before approval.",
        "Поиск по этому обязательному вопросу не выполнялся, так как достигнут лимит поиска. Никакое содержание плана не представлено как подтверждённое доказательствами по этому вопросу. Примите решение по этому пробелу перед утверждением.",
        "Qidiruv chegarasiga yetilgani sababli ushbu majburiy savol boʻyicha qidiruv oʻtkazilmadi. Rejadagi hech qanday mazmun ushbu savol boʻyicha dalillar bilan tasdiqlangan deb koʻrsatilmagan. Tasdiqlashdan oldin ushbu boʻshliq boʻyicha qaror qabul qiling.",
        "Қидирув чегарасига етилгани сабабли ушбу мажбурий савол бўйича қидирув ўтказилмади. Режадаги ҳеч қандай мазмун ушбу савол бўйича далиллар билан тасдиқланган деб кўрсатилмаган. Тасдиқлашдан олдин ушбу бўшлиқ бўйича қарор қабул қилинг.",
    ),
    "SUPPLEMENTARY_SEARCHES_NOT_REQUESTED": (
        "These supplementary evidence questions were not searched: the policy limits external searches to required evidence gaps. No plan content is presented as supported by evidence for them.",
        "Поиск по этим дополнительным вопросам не выполнялся: политика ограничивает внешний поиск обязательными пробелами в доказательствах. Никакое содержание плана не представлено как подтверждённое доказательствами по ним.",
        "Ushbu qoʻshimcha savollar boʻyicha qidiruv oʻtkazilmadi: siyosat tashqi qidiruvni faqat majburiy dalil boʻshliqlari bilan cheklaydi. Rejadagi hech qanday mazmun ular boʻyicha dalillar bilan tasdiqlangan deb koʻrsatilmagan.",
        "Ушбу қўшимча саволлар бўйича қидирув ўтказилмади: сиёсат ташқи қидирувни фақат мажбурий далил бўшлиқлари билан чеклайди. Режадаги ҳеч қандай мазмун улар бўйича далиллар билан тасдиқланган деб кўрсатилмаган.",
    ),
    "UNRESOLVED_INTAKE_COVERAGE": (
        "The delivered plan has no independently supported recommendation for this required need. Review the need and decide how the plan addresses it before approval.",
        "В представленном плане нет независимо подтверждённой рекомендации по этой обязательной потребности. Проверьте её и решите, как план её учитывает, перед утверждением.",
        "Taqdim etilgan rejada ushbu majburiy ehtiyoj boʻyicha mustaqil tasdiqlangan tavsiya yoʻq. Tasdiqlashdan oldin uni koʻrib chiqing va reja unga qanday javob berishini hal qiling.",
        "Тақдим этилган режада ушбу мажбурий эҳтиёж бўйича мустақил тасдиқланган тавсия йўқ. Тасдиқлашдан олдин уни кўриб чиқинг ва режа унга қандай жавоб беришини ҳал қилинг.",
    ),
    # Structural only: which check disagreed and what the doctor must do. It
    # names no clinical content; the item is identified by its own subject.
    "VERIFICATION_DISSENT": (
        "A second, independent check did not support this item, although the first check did. It is delivered as written; review it before approval.",
        "Повторная независимая проверка не подтвердила этот пункт, хотя первая проверка его подтвердила. Он оставлен в исходной редакции; проверьте его перед утверждением.",
        "Takroriy mustaqil tekshiruv bu bandni tasdiqlamadi, garchi birinchi tekshiruv uni tasdiqlagan boʻlsa ham. U yozilganidek qoldirildi; tasdiqlashdan oldin uni tekshiring.",
        "Такрорий мустақил текширув бу бандни тасдиқламади, гарчи биринчи текширув уни тасдиқлаган бўлса ҳам. У ёзилганидек қолдирилди; тасдиқлашдан олдин уни текширинг.",
    ),
    "WRONG_OUTPUT_SCRIPT_WITHHELD": (
        "Text in the wrong language or script was withheld. Write the missing content in the plan language before approval.",
        "Текст на другом языке или в другой письменности исключён. Перед утверждением заполните пропуски на языке плана.",
        "Boshqa til yoki yozuvdagi matn chiqarib tashlandi. Tasdiqlashdan oldin yetishmayotgan matnni reja tilida yozing.",
        "Бошқа тил ёки ёзувдаги матн чиқариб ташланди. Тасдиқлашдан олдин етишмаётган матнни режа тилида ёзинг.",
    ),
    "AI_EXERCISE_REGISTRY_REVIEW": (
        "This exercise was written by the AI, not taken from the internal exercise registry. Decide whether to keep, edit or replace it before approval.",
        "Это упражнение составлено ИИ, а не взято из внутреннего реестра упражнений. Перед утверждением решите, оставить, изменить или заменить его.",
        "Bu mashq ichki mashqlar reyestridan olinmagan, uni sunʼiy intellekt yozgan. Tasdiqlashdan oldin uni qoldirish, tahrirlash yoki almashtirishni hal qiling.",
        "Бу машқ ички машқлар реестридан олинмаган, уни сунъий интеллект ёзган. Тасдиқлашдан олдин уни қолдириш, таҳрирлаш ёки алмаштиришни ҳал қилинг.",
    ),
    "REGISTRY_GAP_REASON_MISSING": (
        "No reason was given why no registry exercise fits.",
        "Не указано, почему ни одно упражнение из реестра не подходит.",
        "Reyestrdagi birorta mashq nima uchun mos kelmasligi koʻrsatilmagan.",
        "Реестрдаги бирорта машқ нима учун мос келмаслиги кўрсатилмаган.",
    ),
    "OFFERED_REGISTRY_ROW_SIMILAR": (
        "Similar registry exercises were offered for this patient:",
        "Для этого пациента были предложены похожие упражнения из реестра:",
        "Bu bemor uchun reyestrdagi oʻxshash mashqlar taklif qilingan edi:",
        "Бу бемор учун реестрдаги ўхшаш машқлар таклиф қилинган эди:",
    ),
    "DOSE_MISSING": (
        "No dose (sets and repetitions, duration or hold) is prescribed.",
        "Дозировка (подходы и повторения, длительность или удержание) не указана.",
        "Miqdor (yondashuvlar va takrorlar, davomiylik yoki ushlab turish) belgilanmagan.",
        "Миқдор (ёндашувлар ва такрорлар, давомийлик ёки ушлаб туриш) белгиланмаган.",
    ),
    "AUTHOR_GAP_REASON": (
        "Reason given:",
        "Указанная причина:",
        "Koʻrsatilgan sabab:",
        "Кўрсатилган сабаб:",
    ),
    # RG-6, OM-73, D-20: the registry holds a video for this exercise that no
    # content review has cleared. The doctor previews and confirms it for this
    # patient's plan; the patient receives no video until then.
    "REGISTRY_VIDEO_AWAITING_CONFIRMATION": (
        "The exercise library has a demonstration video for this exercise that awaits your confirmation. Preview it and confirm it for this patient's plan, or approve the exercise without a video. The patient receives the video only after you confirm it.",
        "В библиотеке упражнений есть демонстрационное видео для этого упражнения, ожидающее вашего подтверждения. Просмотрите его и подтвердите для плана этого пациента или утвердите упражнение без видео. Пациент получит видео только после вашего подтверждения.",
        "Mashqlar kutubxonasida ushbu mashq uchun sizning tasdigʻingizni kutayotgan namoyish videosi bor. Uni koʻrib chiqing va ushbu bemor rejasi uchun tasdiqlang yoki mashqni videosiz tasdiqlang. Bemor videoni faqat siz tasdiqlaganingizdan keyin oladi.",
        "Машқлар кутубхонасида ушбу машқ учун сизнинг тасдиғингизни кутаётган намойиш видеоси бор. Уни кўриб чиқинг ва ушбу бемор режаси учун тасдиқланг ёки машқни видеосиз тасдиқланг. Бемор видеони фақат сиз тасдиқлаганингиздан кейин олади.",
    ),
    # NEVER-FAIL d30: the plan was paid for and the patient record left the
    # clinic before it was linked; it is kept, linked to no patient.
    "PLAN_PATIENT_UNAVAILABLE": (
        "The patient this plan was prepared for is no longer available in this clinic, so the plan is not linked to any patient record. Check the patient's record; the plan can be approved for a patient only after the record is available again.",
        "Пациент, для которого подготовлен этот план, больше не доступен в этой клинике, поэтому план не привязан ни к одной карте пациента. Проверьте карту пациента; утвердить план для пациента можно только после того, как карта снова станет доступна.",
        "Ushbu reja tayyorlangan bemor endi bu klinikada mavjud emas, shuning uchun reja hech qaysi bemor kartasiga bogʻlanmagan. Bemor kartasini tekshiring; reja bemor uchun faqat karta qayta mavjud boʻlgandan keyin tasdiqlanishi mumkin.",
        "Ушбу режа тайёрланган бемор энди бу клиникада мавжуд эмас, шунинг учун режа ҳеч қайси бемор картасига боғланмаган. Бемор картасини текширинг; режа бемор учун фақат карта қайта мавжуд бўлгандан кейин тасдиқланиши мумкин.",
    ),
    # NEVER-FAIL (owner 2026-10-04): a generation that could not finish a
    # verified plan is delivered as a draft for the doctor, and says exactly
    # why. One sentence per cause; nothing unverified is in the draft.
    "CLINICAL_DOCUMENT_NOT_ATTACHED": (
        "An attached document could not be used (it is not this patient's, no longer exists, or has no readable text), so it was left out of this generation and nothing from it is in the plan. Attach the correct document and start a new generation if it is needed.",
        "Приложенный документ не удалось использовать (он не относится к этому пациенту, больше не существует или не содержит читаемого текста), поэтому он не учитывался в генерации, и в плане нет сведений из него. При необходимости приложите правильный документ и запустите новую генерацию.",
        "Ilova qilingan hujjatdan foydalanib boʻlmadi (u ushbu bemorga tegishli emas, endi mavjud emas yoki oʻqiladigan matni yoʻq), shuning uchun u ushbu generatsiyada hisobga olinmadi va rejada undan maʼlumot yoʻq. Kerak boʻlsa, toʻgʻri hujjatni ilova qiling va yangi generatsiyani boshlang.",
        "Илова қилинган ҳужжатдан фойдаланиб бўлмади (у ушбу беморга тегишли эмас, энди мавжуд эмас ёки ўқиладиган матни йўқ), шунинг учун у ушбу генерацияда ҳисобга олинмади ва режада ундан маълумот йўқ. Керак бўлса, тўғри ҳужжатни илова қилинг ва янги генерацияни бошланг.",
    ),
    # Plans stored before 2026-10-11 (NEVER-FAIL d32, retired: a tenancy
    # violation now stops the job, W-5) carry this finding; it still renders.
    "PATIENT_CONTEXT_NOT_VERIFIED": (
        "The patient's recorded information (chart, history and attached documents) could not be verified as belonging to this request, so none of it was used. This plan was prepared from the case you submitted only. Check the patient's record before approving, and start a new generation if the recorded information is needed.",
        "Сведения из карты пациента (карта, анамнез и приложенные документы) не удалось подтвердить как относящиеся к этому запросу, поэтому они не использовались. План подготовлен только по отправленному вами описанию случая. Проверьте карту пациента перед утверждением и при необходимости запустите новую генерацию.",
        "Bemorning qayd etilgan maʼlumotlari (karta, anamnez va ilova qilingan hujjatlar) ushbu soʻrovga tegishli ekanligi tasdiqlanmadi, shuning uchun ulardan foydalanilmadi. Ushbu reja faqat siz yuborgan holat tavsifi asosida tayyorlandi. Tasdiqlashdan oldin bemor kartasini tekshiring va kerak boʻlsa, yangi generatsiyani boshlang.",
        "Беморнинг қайд этилган маълумотлари (карта, анамнез ва илова қилинган ҳужжатлар) ушбу сўровга тегишли эканлиги тасдиқланмади, шунинг учун улардан фойдаланилмади. Ушбу режа фақат сиз юборган ҳолат тавсифи асосида тайёрланди. Тасдиқлашдан олдин бемор картасини текширинг ва керак бўлса, янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_MODEL_OUTPUT_UNUSABLE": (
        "The AI's answer at one generation step could not be used after its permitted retry (it was incomplete or named items it was never given). No content from that step is shown, and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Ответ ИИ на одном из этапов генерации не удалось использовать даже после допустимой повторной попытки (он был неполным или ссылался на данные, которые ему не передавались). Содержание этого этапа не показано, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Generatsiyaning bir bosqichida sunʼiy intellekt javobidan ruxsat etilgan qayta urinishdan keyin ham foydalanib boʻlmadi (u toʻliq emas edi yoki unga berilmagan maʼlumotlarga havola qildi). Bu bosqich mazmuni koʻrsatilmaydi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Генерациянинг бир босқичида сунъий интеллект жавобидан рухсат этилган қайта уринишдан кейин ҳам фойдаланиб бўлмади (у тўлиқ эмас эди ёки унга берилмаган маълумотларга ҳавола қилди). Бу босқич мазмуни кўрсатилмайди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_VERIFICATION_INCOMPLETE": (
        "Independent verification could not confirm enough of the drafted plan to deliver a complete plan. Content that was not verified is withheld, and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Независимая проверка не смогла подтвердить достаточную часть подготовленного плана, чтобы передать его полностью. Неподтверждённое содержание исключено, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Mustaqil tekshiruv tayyorlangan rejaning toʻliq reja sifatida taqdim etish uchun yetarli qismini tasdiqlay olmadi. Tasdiqlanmagan mazmun chiqarib tashlandi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Мустақил текширув тайёрланган режанинг тўлиқ режа сифатида тақдим этиш учун етарли қисмини тасдиқлай олмади. Тасдиқланмаган мазмун чиқариб ташланди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_EVIDENCE_UNAVAILABLE": (
        "No published source passed retrieval and relevance screening for this case's evidence questions, and the AI declined to write a plan without evidence. Nothing in this draft is presented as supported by evidence. Complete the plan yourself or start a new generation.",
        "Ни один опубликованный источник не прошёл поиск и отбор по релевантности для вопросов этого случая, и ИИ отказался составлять план без доказательств. Ничто в этом черновике не представлено как подтверждённое доказательствами. Составьте план самостоятельно или запустите новую генерацию.",
        "Ushbu holatning dalil savollari boʻyicha birorta nashr etilgan manba qidiruv va tegishlilik saralashidan oʻtmadi va sunʼiy intellekt dalilsiz reja tuzishdan bosh tortdi. Ushbu qoralamadagi hech narsa dalil bilan tasdiqlangan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Ушбу ҳолатнинг далил саволлари бўйича бирорта нашр этилган манба қидирув ва тегишлилик саралашидан ўтмади ва сунъий интеллект далилсиз режа тузишдан бош тортди. Ушбу қораламадаги ҳеч нарса далил билан тасдиқланган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_CLINICAL_QUESTION": (
        "The AI did not write a plan because the case raises a clinical question that needs your decision; the question is listed with this draft. Answer it, then complete the plan yourself or start a new generation with the answer in the case.",
        "ИИ не составил план, поскольку случай ставит клинический вопрос, требующий вашего решения; вопрос приведён в этом черновике. Ответьте на него, затем составьте план самостоятельно или запустите новую генерацию, добавив ответ в описание случая.",
        "Sunʼiy intellekt reja tuzmadi, chunki holat sizning qaroringizni talab qiladigan klinik savol tugʻdiradi; savol ushbu qoralamada keltirilgan. Unga javob bering, soʻng rejani oʻzingiz tuzing yoki javobni holat matniga qoʻshib, yangi generatsiyani boshlang.",
        "Сунъий интеллект режа тузмади, чунки ҳолат сизнинг қарорингизни талаб қиладиган клиник савол туғдиради; савол ушбу қораламада келтирилган. Унга жавоб беринг, сўнг режани ўзингиз тузинг ёки жавобни ҳолат матнига қўшиб, янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_PRIVACY_WITHHELD": (
        "For privacy, generation stopped where information that might identify the patient could not be kept out of the AI request; nothing further was sent and no plan content is shown. Check the case text for names or identifiers, then complete the plan yourself or start a new generation.",
        "В целях конфиденциальности генерация остановлена там, где сведения, по которым можно идентифицировать пациента, не удалось исключить из запроса к ИИ; ничего больше не передавалось, содержание плана не показано. Проверьте текст случая на наличие имён и идентификаторов, затем составьте план самостоятельно или запустите новую генерацию.",
        "Maxfiylik uchun bemorni tanitishi mumkin boʻlgan maʼlumotlarni sunʼiy intellektga soʻrovdan chiqarib boʻlmagan joyda generatsiya toʻxtatildi; boshqa hech narsa yuborilmadi va reja mazmuni koʻrsatilmaydi. Holat matnida ismlar yoki identifikatorlar bor-yoʻqligini tekshiring, soʻng rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Махфийлик учун беморни танитиши мумкин бўлган маълумотларни сунъий интеллектга сўровдан чиқариб бўлмаган жойда генерация тўхтатилди; бошқа ҳеч нарса юборилмади ва режа мазмуни кўрсатилмайди. Ҳолат матнида исмлар ёки идентификаторлар бор-йўқлигини текширинг, сўнг режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_ACUTE_UNDER_PRIVACY": (
        "An acute-danger signal in this case needs clinical assessment before rehabilitation. A privacy stop withheld its details and no plan content is shown. Assess the patient, then complete the plan yourself or start a new generation.",
        "Признак острой опасности в этом случае требует клинической оценки до начала реабилитации. Из соображений конфиденциальности его подробности не показаны, содержание плана отсутствует. Оцените состояние пациента, затем составьте план самостоятельно или запустите новую генерацию.",
        "Ushbu holatdagi oʻtkir xavf belgisi reabilitatsiyadan oldin klinik baholashni talab qiladi. Maxfiylik sababli uning tafsilotlari koʻrsatilmaydi va reja mazmuni yoʻq. Bemorni baholang, soʻng rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Ушбу ҳолатдаги ўткир хавф белгиси реабилитациядан олдин клиник баҳолашни талаб қилади. Махфийлик сабабли унинг тафсилотлари кўрсатилмайди ва режа мазмуни йўқ. Беморни баҳоланг, сўнг режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_REGISTRY_BINDING": (
        "The plan could not be bound to the internal exercise library (an exercise had no reviewed library entry or translation for this plan's language), so no plan content is shown. Complete the plan yourself or start a new generation.",
        "План не удалось связать с внутренней библиотекой упражнений (для упражнения нет проверенной записи библиотеки или перевода на язык плана), поэтому содержание плана не показано. Составьте план самостоятельно или запустите новую генерацию.",
        "Rejani ichki mashqlar kutubxonasiga bogʻlab boʻlmadi (mashq uchun kutubxonada ushbu reja tilida tekshirilgan yozuv yoki tarjima yoʻq), shuning uchun reja mazmuni koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Режани ички машқлар кутубхонасига боғлаб бўлмади (машқ учун кутубхонада ушбу режа тилида текширилган ёзув ёки таржима йўқ), шунинг учун режа мазмуни кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    # {input_tokens} / {limit_tokens}: the measured request and the model's
    # input limit, filled by doctor_draft. Decision OM-81: nothing is dropped
    # silently, and the doctor is told which part did not fit.
    "GENERATION_DRAFT_CONTEXT_CAPACITY_ASSESS": (
        "The case text and attached records together were too large for the AI to read in one request (about {input_tokens} tokens against a limit of {limit_tokens}). Nothing was removed silently and no plan content is shown. Shorten the case or attach fewer records, then start a new generation, or complete the plan yourself.",
        "Текст случая вместе с приложенными документами оказался слишком большим, чтобы ИИ прочитал его за один запрос (около {input_tokens} токенов при пределе {limit_tokens}). Ничего не удалялось незаметно, содержание плана не показано. Сократите описание случая или приложите меньше документов и запустите новую генерацию либо составьте план самостоятельно.",
        "Holat matni ilova qilingan hujjatlar bilan birga sunʼiy intellekt bitta soʻrovda oʻqishi uchun juda katta boʻldi (taxminan {input_tokens} token, chegara {limit_tokens}). Hech narsa sezdirmasdan olib tashlanmadi va reja mazmuni koʻrsatilmaydi. Holat matnini qisqartiring yoki kamroq hujjat ilova qilib, yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Ҳолат матни илова қилинган ҳужжатлар билан бирга сунъий интеллект битта сўровда ўқиши учун жуда катта бўлди (тахминан {input_tokens} токен, чегара {limit_tokens}). Ҳеч нарса сездирмасдан олиб ташланмади ва режа мазмуни кўрсатилмайди. Ҳолат матнини қисқартиринг ёки камроқ ҳужжат илова қилиб, янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    "GENERATION_DRAFT_CONTEXT_CAPACITY_AUTHOR": (
        "The case facts, evidence sources and exercise library offered to the plan author were too large for one AI request (about {input_tokens} tokens against a limit of {limit_tokens}). Nothing was removed silently and no plan content is shown. Shorten the case or attach fewer records, then start a new generation, or complete the plan yourself.",
        "Факты случая, источники доказательств и библиотека упражнений, переданные автору плана, оказались слишком большими для одного запроса к ИИ (около {input_tokens} токенов при пределе {limit_tokens}). Ничего не удалялось незаметно, содержание плана не показано. Сократите описание случая или приложите меньше документов и запустите новую генерацию либо составьте план самостоятельно.",
        "Reja muallifiga berilgan holat faktlari, dalil manbalari va mashqlar kutubxonasi bitta sunʼiy intellekt soʻrovi uchun juda katta boʻldi (taxminan {input_tokens} token, chegara {limit_tokens}). Hech narsa sezdirmasdan olib tashlanmadi va reja mazmuni koʻrsatilmaydi. Holat matnini qisqartiring yoki kamroq hujjat ilova qilib, yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Режа муаллифига берилган ҳолат фактлари, далил манбалари ва машқлар кутубхонаси битта сунъий интеллект сўрови учун жуда катта бўлди (тахминан {input_tokens} токен, чегара {limit_tokens}). Ҳеч нарса сездирмасдан олиб ташланмади ва режа мазмуни кўрсатилмайди. Ҳолат матнини қисқартиринг ёки камроқ ҳужжат илова қилиб, янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    "GENERATION_DRAFT_CONTEXT_CAPACITY_VERIFY": (
        "The drafted plan with its sources was too large for one independent-verification request (about {input_tokens} tokens against a limit of {limit_tokens}), so it was not verified and is not shown. Nothing was removed silently. Shorten the case or attach fewer records, then start a new generation, or complete the plan yourself.",
        "Подготовленный план вместе с источниками оказался слишком большим для одного запроса независимой проверки (около {input_tokens} токенов при пределе {limit_tokens}), поэтому он не проверен и не показан. Ничего не удалялось незаметно. Сократите описание случая или приложите меньше документов и запустите новую генерацию либо составьте план самостоятельно.",
        "Tayyorlangan reja manbalari bilan birga bitta mustaqil tekshiruv soʻrovi uchun juda katta boʻldi (taxminan {input_tokens} token, chegara {limit_tokens}), shuning uchun u tekshirilmadi va koʻrsatilmaydi. Hech narsa sezdirmasdan olib tashlanmadi. Holat matnini qisqartiring yoki kamroq hujjat ilova qilib, yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Тайёрланган режа манбалари билан бирга битта мустақил текширув сўрови учун жуда катта бўлди (тахминан {input_tokens} токен, чегара {limit_tokens}), шунинг учун у текширилмади ва кўрсатилмайди. Ҳеч нарса сездирмасдан олиб ташланмади. Ҳолат матнини қисқартиринг ёки камроқ ҳужжат илова қилиб, янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    "GENERATION_DRAFT_OUTPUT_LIMIT": (
        "The AI's answer exceeded its output limit twice, the second time at the model's maximum, so that step produced no usable content and none is shown. This is a technical limit, not a clinical decision. Complete the plan yourself or start a new generation.",
        "Ответ ИИ дважды превысил допустимый объём, второй раз — на максимальном пределе модели, поэтому этот этап не дал пригодного содержания и оно не показано. Это техническое ограничение, а не клиническое решение. Составьте план самостоятельно или запустите новую генерацию.",
        "Sunʼiy intellekt javobi ikki marta chiqish hajmi chegarasidan oshdi, ikkinchi marta modelning eng yuqori chegarasida, shuning uchun bu bosqich yaroqli mazmun bermadi va u koʻrsatilmaydi. Bu klinik qaror emas, texnik cheklov. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Сунъий интеллект жавоби икки марта чиқиш ҳажми чегарасидан ошди, иккинчи марта моделнинг энг юқори чегарасида, шунинг учун бу босқич яроқли мазмун бермади ва у кўрсатилмайди. Бу клиник қарор эмас, техник чеклов. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_SPEND_AUTHORIZATION": (
        "This step was not sent to the AI service: the shared AI spend authorization of this environment was not available at the moment of the request, so no AI answer was bought for it. What was not verified is withheld and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation later.",
        "Этот шаг не был отправлен в сервис ИИ: общая авторизация расходов на ИИ в этой среде была недоступна в момент запроса, поэтому ответ ИИ для него не покупался. Непроверенное содержание исключено, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию позже.",
        "Bu bosqich sunʼiy intellekt xizmatiga yuborilmadi: ushbu muhitdagi sunʼiy intellekt xarajatlari uchun umumiy ruxsat soʻrov paytida mavjud emas edi, shuning uchun u uchun sunʼiy intellekt javobi sotib olinmadi. Tekshirilmagan mazmun chiqarib tashlandi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki keyinroq yangi generatsiyani boshlang.",
        "Бу босқич сунъий интеллект хизматига юборилмади: ушбу муҳитдаги сунъий интеллект харажатлари учун умумий рухсат сўров пайтида мавжуд эмас эди, шунинг учун у учун сунъий интеллект жавоби сотиб олинмади. Текширилмаган мазмун чиқариб ташланди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки кейинроқ янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_JOB_LIMIT": (
        "This generation reached its processing limit (the time, the number of AI requests or the cost reserved for one plan) before a verified plan was ready. What was not verified is withheld and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Генерация достигла своего предела обработки (времени, числа запросов к ИИ или стоимости, отведённой на один план) до того, как проверенный план был готов. Непроверенное содержание исключено, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Generatsiya tekshirilgan reja tayyor boʻlishidan oldin oʻz ishlov berish chegarasiga (vaqt, sunʼiy intellektga soʻrovlar soni yoki bitta reja uchun ajratilgan xarajat) yetdi. Tekshirilmagan mazmun chiqarib tashlandi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Генерация текширилган режа тайёр бўлишидан олдин ўз ишлов бериш чегарасига (вақт, сунъий интеллектга сўровлар сони ёки битта режа учун ажратилган харажат) етди. Текширилмаган мазмун чиқариб ташланди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    # A job bound reached while the job was held for a cause outside the case
    # (doctor_draft.held_cause): the hold is named, never the bound it spent,
    # and never a claim about the patient (directive O2).
    "GENERATION_DRAFT_SOURCE_PERMISSION": (
        "Generation was held because an evidence source this plan requires is not yet authorized for use in this service; the time reserved for this plan ran out while it waited. This is an administrative source-permission hold, not a finding about the patient or the case. Nothing unverified is shown. Ask the administrator to approve the source, then start a new generation, or complete the plan yourself.",
        "Генерация была приостановлена, потому что необходимый для этого плана источник доказательств ещё не разрешён к использованию в этом сервисе; время, отведённое на план, истекло во время ожидания. Это административная приостановка из-за отсутствия разрешения на источник, а не вывод о пациенте или о случае. Непроверенное содержание не показано. Попросите администратора одобрить источник и запустите новую генерацию либо составьте план самостоятельно.",
        "Generatsiya toʻxtatib turildi, chunki ushbu reja uchun zarur dalil manbasidan bu xizmatda foydalanishga hali ruxsat berilmagan; reja uchun ajratilgan vaqt kutish davomida tugadi. Bu bemor yoki holat haqidagi xulosa emas, balki manbaga ruxsat yoʻqligi sababli maʼmuriy toʻxtatishdir. Tekshirilmagan hech narsa koʻrsatilmaydi. Administratordan manbani tasdiqlashni soʻrang, soʻng yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Генерация тўхтатиб турилди, чунки ушбу режа учун зарур далил манбасидан бу хизматда фойдаланишга ҳали рухсат берилмаган; режа учун ажратилган вақт кутиш давомида тугади. Бу бемор ёки ҳолат ҳақидаги хулоса эмас, балки манбага рухсат йўқлиги сабабли маъмурий тўхтатишдир. Текширилмаган ҳеч нарса кўрсатилмайди. Администратордан манбани тасдиқлашни сўранг, сўнг янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    "GENERATION_DRAFT_SERVICE_UNAVAILABLE": (
        "Generation was held because a service it depends on (the AI provider or a required data source) did not respond; the time reserved for this plan ran out while it waited. This is a technical interruption, not a finding about the patient or the case. Nothing unverified is shown. Start a new generation when the service is available again, or complete the plan yourself.",
        "Генерация была приостановлена, потому что сервис, от которого она зависит (поставщик ИИ или необходимый источник данных), не отвечал; время, отведённое на план, истекло во время ожидания. Это технический сбой, а не вывод о пациенте или о случае. Непроверенное содержание не показано. Запустите новую генерацию, когда сервис снова станет доступен, либо составьте план самостоятельно.",
        "Generatsiya toʻxtatib turildi, chunki u bogʻliq boʻlgan xizmat (sunʼiy intellekt provayderi yoki zarur maʼlumot manbasi) javob bermadi; reja uchun ajratilgan vaqt kutish davomida tugadi. Bu bemor yoki holat haqidagi xulosa emas, balki texnik uzilish. Tekshirilmagan hech narsa koʻrsatilmaydi. Xizmat yana ishlay boshlaganda yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Генерация тўхтатиб турилди, чунки у боғлиқ бўлган хизмат (сунъий интеллект провайдери ёки зарур маълумот манбаси) жавоб бермади; режа учун ажратилган вақт кутиш давомида тугади. Бу бемор ёки ҳолат ҳақидаги хулоса эмас, балки техник узилиш. Текширилмаган ҳеч нарса кўрсатилмайди. Хизмат яна ишлай бошлаганда янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    # B2B (SPEC-SAFETY-DOMAINS): coverage of the safety domains Call 1 judged.
    "SAFETY_DOMAINS_NOT_ASSESSED": (
        "The assessment did not state which safety domains (interactions, medication precautions, diet, supplements, contraindications, adverse events, red flags, stopping signs, monitoring, progression limits, return to activity) are relevant to this case, so no evidence was retrieved for them. Review these areas before approval.",
        "В оценке не указано, какие области безопасности (взаимодействия, предосторожности при приёме лекарств, питание, добавки, противопоказания, нежелательные явления, тревожные признаки, признаки для прекращения, наблюдение, пределы прогрессии, возврат к активности) относятся к этому случаю, поэтому доказательства по ним не запрашивались. Проверьте эти области перед утверждением.",
        "Baholashda qaysi xavfsizlik sohalari (oʻzaro taʼsirlar, dori bilan bogʻliq ehtiyot choralari, ovqatlanish, qoʻshimchalar, qarshi koʻrsatmalar, nojoʻya hodisalar, xavf belgilari, toʻxtatish belgilari, kuzatuv, bosqichma-bosqich oshirish chegaralari, faollikka qaytish) ushbu holatga tegishli ekani koʻrsatilmagan, shuning uchun ular boʻyicha dalillar soʻralmadi. Tasdiqlashdan oldin bu sohalarni tekshiring.",
        "Баҳолашда қайси хавфсизлик соҳалари (ўзаро таъсирлар, дори билан боғлиқ эҳтиёт чоралари, овқатланиш, қўшимчалар, қарши кўрсатмалар, ножўя ҳодисалар, хавф белгилари, тўхтатиш белгилари, кузатув, босқичма-босқич ошириш чегаралари, фаолликка қайтиш) ушбу ҳолатга тегишли экани кўрсатилмаган, шунинг учун улар бўйича далиллар сўралмади. Тасдиқлашдан олдин бу соҳаларни текширинг.",
    ),
    "ASSESSMENT_FIELDS_ABSENT": (
        "The assessment omitted the exercise needs, functional targets or safety-domain relevance it should have stated; those parts of the case were not assessed. Review the case before relying on this draft.",
        "В оценке отсутствуют потребности в упражнениях, функциональные цели или оценка значимости областей безопасности, которые должны были быть указаны; эти части случая не были оценены. Проверьте случай, прежде чем полагаться на этот черновик.",
        "Baholashda koʻrsatilishi lozim boʻlgan mashq ehtiyojlari, funksional maqsadlar yoki xavfsizlik sohalarining tegishliligi tushib qolgan; holatning shu qismlari baholanmagan. Ushbu qoralamaga tayanishdan oldin holatni koʻrib chiqing.",
        "Баҳолашда кўрсатилиши лозим бўлган машқ эҳтиёжлари, функционал мақсадлар ёки хавфсизлик соҳаларининг тегишлилиги тушиб қолган; ҳолатнинг шу қисмлари баҳоланмаган. Ушбу қораламага таянишдан олдин ҳолатни кўриб чиқинг.",
    ),
    "SAFETY_DOMAIN_DENIED_WITHOUT_REASON": (
        "Some safety domains were marked not relevant without a reason bound to a case fact. Confirm each of them against the case before approval.",
        "Некоторые области безопасности отмечены как не относящиеся к случаю без причины, связанной с фактом случая. Подтвердите каждую из них по случаю до утверждения.",
        "Ayrim xavfsizlik sohalari holat faktiga bogʻlangan sababsiz tegishli emas deb belgilangan. Tasdiqlashdan oldin ularning har birini holat boʻyicha tasdiqlang.",
        "Айрим хавфсизлик соҳалари ҳолат фактига боғланган сабабсиз тегишли эмас деб белгиланган. Тасдиқлашдан олдин уларнинг ҳар бирини ҳолат бўйича тасдиқланг.",
    ),
    "SOURCE_DOSE_SENTENCES_UNCOVERED": (
        "Some sentences of the case history that carry a number are quoted by no extracted fact; the draft was built without them. Compare the case with the facts before approval.",
        "Некоторые предложения истории болезни, содержащие числа, не процитированы ни одним извлечённым фактом; черновик составлен без них. Сравните случай с фактами до утверждения.",
        "Kasallik tarixining raqam bor baʼzi jumlalari hech bir ajratib olingan faktda keltirilmagan; qoralama ularsiz tuzilgan. Tasdiqlashdan oldin holatni faktlar bilan solishtiring.",
        "Касаллик тарихининг рақам бор баъзи жумлалари ҳеч бир ажратиб олинган фактда келтирилмаган; қоралама уларсиз тузилган. Тасдиқлашдан олдин ҳолатни фактлар билан солиштиринг.",
    ),
    "SAFETY_DOMAIN_RELEVANCE_NOT_STATED": (
        "The assessment did not state whether some safety domains are relevant to this case; no evidence was retrieved for them. Review the listed domains before approval.",
        "В оценке не указано, относятся ли некоторые области безопасности к этому случаю; доказательства по ним не запрашивались. Проверьте перечисленные области перед утверждением.",
        "Baholashda ayrim xavfsizlik sohalari ushbu holatga tegishli yoki tegishli emasligi koʻrsatilmagan; ular boʻyicha dalillar soʻralmadi. Tasdiqlashdan oldin sanab oʻtilgan sohalarni tekshiring.",
        "Баҳолашда айрим хавфсизлик соҳалари ушбу ҳолатга тегишли ёки тегишли эмаслиги кўрсатилмаган; улар бўйича далиллар сўралмади. Тасдиқлашдан олдин санаб ўтилган соҳаларни текширинг.",
    ),
    "SAFETY_DOMAIN_QUESTION_MISSING": (
        "The assessment marked these safety domains as relevant to this case but asked no evidence question for them, so no evidence was retrieved. The plan carries nothing unverified for them; decide these areas before approval.",
        "В оценке эти области безопасности отмечены как относящиеся к случаю, но вопрос для поиска доказательств по ним не задан, поэтому доказательства не получены. План не содержит по ним непроверенных сведений; решите эти вопросы перед утверждением.",
        "Baholashda bu xavfsizlik sohalari ushbu holatga tegishli deb belgilangan, lekin ular boʻyicha dalil soʻrovi berilmagan, shuning uchun dalillar olinmadi. Rejada ular boʻyicha tekshirilmagan maʼlumot yoʻq; tasdiqlashdan oldin bu masalalarni hal qiling.",
        "Баҳолашда бу хавфсизлик соҳалари ушбу ҳолатга тегишли деб белгиланган, лекин улар бўйича далил сўрови берилмаган, шунинг учун далиллар олинмади. Режада улар бўйича текширилмаган маълумот йўқ; тасдиқлашдан олдин бу масалаларни ҳал қилинг.",
    ),
    "SAFETY_DOMAIN_QUESTIONS_MERGED": (
        "One evidence question per relevant safety domain was searched; further questions for the same domain were not searched.",
        "По каждой относящейся к случаю области безопасности выполнен поиск по одному вопросу; дополнительные вопросы по той же области не искались.",
        "Har bir tegishli xavfsizlik sohasi boʻyicha bitta dalil soʻrovi qidirildi; shu soha boʻyicha qoʻshimcha soʻrovlar qidirilmadi.",
        "Ҳар бир тегишли хавфсизлик соҳаси бўйича битта далил сўрови қидирилди; шу соҳа бўйича қўшимча сўровлар қидирилмади.",
    ),
    "SAFETY_DOMAIN_TOPIC_NOT_SPECIFIC": (
        "The evidence for these safety domains was searched with the same terms as another question, not with this patient's concern in the domain, so the articles found are about the condition in general. Check that the plan's content for these domains rests on evidence about the concern.",
        "Доказательства по этим областям безопасности искались по тем же терминам, что и другой вопрос, а не по проблеме этого пациента в данной области, поэтому найденные статьи касаются заболевания в целом. Проверьте, что содержание плана по этим областям основано на доказательствах именно об этой проблеме.",
        "Bu xavfsizlik sohalari boʻyicha dalillar shu bemorning ushbu sohadagi muammosi boʻyicha emas, boshqa soʻrov bilan bir xil atamalar boʻyicha qidirildi, shuning uchun topilgan maqolalar umuman kasallik haqida. Rejaning bu sohalar boʻyicha mazmuni aynan shu muammo haqidagi dalillarga asoslanganini tekshiring.",
        "Бу хавфсизлик соҳалари бўйича далиллар шу беморнинг ушбу соҳадаги муаммоси бўйича эмас, бошқа сўров билан бир хил атамалар бўйича қидирилди, шунинг учун топилган мақолалар умуман касаллик ҳақида. Режанинг бу соҳалар бўйича мазмуни айнан шу муаммо ҳақидаги далилларга асосланганини текширинг.",
    ),
    # B2B (NEVER-FAIL d4 / d6 / d8 / d18): only the affected element is withheld.
    "GENERATION_DRAFT_PLAN_INCOMPLETE": (
        "Verification did not support part of this plan's required structure. The verified part of the plan is shown; the sections that were not supported are empty and nothing unverified is presented as verified. Complete the listed parts before approval.",
        "Проверка не подтвердила часть обязательной структуры этого плана. Показана проверенная часть плана; неподтверждённые разделы пусты, и ничто непроверенное не представлено как проверенное. Заполните перечисленные части перед утверждением.",
        "Tekshiruv ushbu rejaning majburiy tuzilmasining bir qismini tasdiqlamadi. Rejaning tekshirilgan qismi koʻrsatilgan; tasdiqlanmagan boʻlimlar boʻsh va tekshirilmagan hech narsa tekshirilgan deb koʻrsatilmaydi. Tasdiqlashdan oldin sanab oʻtilgan qismlarni toʻldiring.",
        "Текширув ушбу режанинг мажбурий тузилмасининг бир қисмини тасдиқламади. Режанинг текширилган қисми кўрсатилган; тасдиқланмаган бўлимлар бўш ва текширилмаган ҳеч нарса текширилган деб кўрсатилмайди. Тасдиқлашдан олдин санаб ўтилган қисмларни тўлдиринг.",
    ),
    "PLAN_INCOMPLETE_AWAITING_DOCTOR": (
        "These parts of the plan's structure were not supported by verification and were removed. Complete them before approval.",
        "Эти части структуры плана не подтверждены проверкой и удалены. Заполните их перед утверждением.",
        "Reja tuzilmasining bu qismlari tekshiruvda tasdiqlanmadi va olib tashlandi. Tasdiqlashdan oldin ularni toʻldiring.",
        "Режа тузилмасининг бу қисмлари текширувда тасдиқланмади ва олиб ташланди. Тасдиқлашдан олдин уларни тўлдиринг.",
    ),
    "INVALID_FACTS_WITHHELD": (
        "Some facts extracted from the case did not meet the assessment format or cited a source that was not supplied; they were not used and the plan was written without them. Check the original case text.",
        "Некоторые сведения, извлечённые из случая, не соответствовали формату оценки или ссылались на непредоставленный источник; они не использованы, и план составлен без них. Проверьте исходный текст случая.",
        "Holatdan olingan ayrim maʼlumotlar baholash formatiga mos kelmadi yoki taqdim etilmagan manbaga havola qildi; ular ishlatilmadi va reja ularsiz tuzildi. Asl holat matnini tekshiring.",
        "Ҳолатдан олинган айрим маълумотлар баҳолаш форматига мос келмади ёки тақдим этилмаган манбага ҳавола қилди; улар ишлатилмади ва режа уларсиз тузилди. Асл ҳолат матнини текширинг.",
    ),
    "PRIVACY_RESIDUAL_IDENTIFIER_REDACTED": (
        "A value classified as identifying the patient remained in the assessment and was removed before anything was searched or sent. Check the original case text.",
        "Значение, отнесённое к идентифицирующим пациента, оставалось в оценке и было удалено до любого поиска или передачи. Проверьте исходный текст случая.",
        "Bemorni tanitadigan deb tasniflangan qiymat baholashda qolgan edi va har qanday qidiruv yoki yuborishdan oldin olib tashlandi. Asl holat matnini tekshiring.",
        "Беморни танитадиган деб таснифланган қиймат баҳолашда қолган эди ва ҳар қандай қидирув ёки юборишдан олдин олиб ташланди. Асл ҳолат матнини текширинг.",
    ),
    "EVIDENCE_ROUTING_INVALID": (
        "Some evidence questions could not be routed (no identity or no valid need state) and were not searched; the other questions were. Decide the uncovered areas before approval.",
        "Некоторые вопросы для поиска доказательств не удалось обработать (нет идентификатора или допустимого состояния потребности), и поиск по ним не выполнялся; по остальным вопросам поиск выполнен. Решите непокрытые вопросы перед утверждением.",
        "Ayrim dalil soʻrovlarini yoʻnaltirib boʻlmadi (identifikator yoki yaroqli ehtiyoj holati yoʻq) va ular qidirilmadi; qolgan soʻrovlar qidirildi. Tasdiqlashdan oldin qamrab olinmagan masalalarni hal qiling.",
        "Айрим далил сўровларини йўналтириб бўлмади (идентификатор ёки яроқли эҳтиёж ҳолати йўқ) ва улар қидирилмади; қолган сўровлар қидирилди. Тасдиқлашдан олдин қамраб олинмаган масалаларни ҳал қилинг.",
    ),
    "EVIDENCE_QUESTIONS_ABSENT": (
        "The assessment named no evidence question, so the plan was written without a literature pack. Every claim was still verified; decide any area that needs evidence before approval.",
        "В оценке не указан ни один вопрос для поиска доказательств, поэтому план составлен без литературы. Все утверждения всё равно проверены; решите вопросы, требующие доказательств, перед утверждением.",
        "Baholashda birorta dalil soʻrovi koʻrsatilmagan, shuning uchun reja adabiyotsiz tuzildi. Barcha daʼvolar baribir tekshirildi; tasdiqlashdan oldin dalil talab qiladigan masalalarni hal qiling.",
        "Баҳолашда бирорта далил сўрови кўрсатилмаган, шунинг учун режа адабиётсиз тузилди. Барча даъволар барибир текширилди; тасдиқлашдан олдин далил талаб қиладиган масалаларни ҳал қилинг.",
    ),
    "GENERATION_DRAFT_AI_REQUEST_FAILED": (
        "One of this generation's three AI requests failed or ran out of time before a verified plan was ready. A generation makes each request once and never repeats it. Nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Один из трёх запросов к ИИ этой генерации завершился ошибкой или не уложился во время до того, как проверенный план был готов. Генерация выполняет каждый запрос один раз и никогда не повторяет его. Ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Ushbu generatsiyaning sunʼiy intellektga yuborilgan uchta soʻrovidan biri tekshirilgan reja tayyor boʻlishidan oldin xato bilan tugadi yoki vaqti tugadi. Generatsiya har bir soʻrovni bir marta bajaradi va hech qachon takrorlamaydi. Ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Ушбу генерациянинг сунъий интеллектга юборилган учта сўровидан бири текширилган режа тайёр бўлишидан олдин хато билан тугади ёки вақти тугади. Генерация ҳар бир сўровни бир марта бажаради ва ҳеч қачон такрорламайди. Ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_SERVICE_FAULT": (
        "A technical fault in the generation service stopped this generation before a verified plan was ready; the operator has been alerted. Nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Техническая неисправность сервиса генерации остановила генерацию до того, как проверенный план был готов; оператор уведомлён. Ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Generatsiya xizmatidagi texnik nosozlik tekshirilgan reja tayyor boʻlishidan oldin generatsiyani toʻxtatdi; operatorga xabar berildi. Ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Генерация хизматидаги техник носозлик текширилган режа тайёр бўлишидан олдин генерацияни тўхтатди; операторга хабар берилди. Ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
}


# T3: the case-safety gate's and the withholding steps' own sentences (one catalogue).
from .review_localization_gate import GATE_TEXT as _GATE_TEXT  # noqa: E402

assert not set(_GATE_TEXT) & set(_TEXT), sorted(set(_GATE_TEXT) & set(_TEXT))
_TEXT.update(_GATE_TEXT)


# EXTERNAL EVIDENCE GAPS (application/evidence_gaps): one reviewed sentence per
# reason code, with the gap's domain and source named from the reviewed labels
# below. Functional copy only: what was not read and that the clinician must
# verify; never what the missing source would have said.
_GAP_TEXT = {
    "permission_required": (
        "External evidence for «{domain}» was not retrieved: this service is not authorized to use the source {source} (permission required). The plan was generated without it; content in this area is limited to the case, the exercise registry and the other sources. Clinician must verify this area before release.",
        "Внешние доказательные данные по разделу «{domain}» не получены: у сервиса нет разрешения на использование источника {source} (требуется разрешение). План составлен без них; содержание этого раздела ограничено данными случая, реестром упражнений и другими источниками. Перед выдачей плана врач должен проверить этот раздел.",
        "«{domain}» bo‘yicha tashqi dalillar olinmadi: xizmatga {source} manbasidan foydalanishga ruxsat berilmagan (ruxsat talab qilinadi). Reja ularsiz tuzildi; bu bo‘limdagi mazmun holat ma’lumotlari, mashqlar reyestri va boshqa manbalar bilan cheklangan. Rejani berishdan oldin shifokor bu bo‘limni tekshirishi shart.",
        "«{domain}» бўйича ташқи далиллар олинмади: хизматга {source} манбасидан фойдаланишга рухсат берилмаган (рухсат талаб қилинади). Режа уларсиз тузилди; бу бўлимдаги мазмун ҳолат маълумотлари, машқлар реестри ва бошқа манбалар билан чекланган. Режани беришдан олдин шифокор бу бўлимни текшириши шарт.",
    ),
    "source_unavailable": (
        "External evidence for «{domain}» was not retrieved: the source {source} was unavailable. The plan was generated without it; content in this area is limited to the case, the exercise registry and the other sources. Clinician must verify this area before release.",
        "Внешние доказательные данные по разделу «{domain}» не получены: источник {source} был недоступен. План составлен без них; содержание этого раздела ограничено данными случая, реестром упражнений и другими источниками. Перед выдачей плана врач должен проверить этот раздел.",
        "«{domain}» bo‘yicha tashqi dalillar olinmadi: {source} manbasiga ulanib bo‘lmadi. Reja ularsiz tuzildi; bu bo‘limdagi mazmun holat ma’lumotlari, mashqlar reyestri va boshqa manbalar bilan cheklangan. Rejani berishdan oldin shifokor bu bo‘limni tekshirishi shart.",
        "«{domain}» бўйича ташқи далиллар олинмади: {source} манбасига уланиб бўлмади. Режа уларсиз тузилди; бу бўлимдаги мазмун ҳолат маълумотлари, машқлар реестри ва бошқа манбалар билан чекланган. Режани беришдан олдин шифокор бу бўлимни текшириши шарт.",
    ),
    "timeout": (
        "External evidence for «{domain}» was not retrieved: the source {source} did not answer within the evidence time limit. The plan was generated without it; content in this area is limited to the case, the exercise registry and the other sources. Clinician must verify this area before release.",
        "Внешние доказательные данные по разделу «{domain}» не получены: источник {source} не ответил в отведённое для поиска доказательств время. План составлен без них; содержание этого раздела ограничено данными случая, реестром упражнений и другими источниками. Перед выдачей плана врач должен проверить этот раздел.",
        "«{domain}» bo‘yicha tashqi dalillar olinmadi: {source} manbasi dalillarni izlash uchun ajratilgan vaqt ichida javob bermadi. Reja ularsiz tuzildi; bu bo‘limdagi mazmun holat ma’lumotlari, mashqlar reyestri va boshqa manbalar bilan cheklangan. Rejani berishdan oldin shifokor bu bo‘limni tekshirishi shart.",
        "«{domain}» бўйича ташқи далиллар олинмади: {source} манбаси далилларни излаш учун ажратилган вақт ичида жавоб бермади. Режа уларсиз тузилди; бу бўлимдаги мазмун ҳолат маълумотлари, машқлар реестри ва бошқа манбалар билан чекланган. Режани беришдан олдин шифокор бу бўлимни текшириши шарт.",
    ),
}
# The evidence domains a gap can name (safety_domains.SAFETY_DOMAINS, the
# retraction check, and any other question as "evidence question").
_GAP_DOMAIN = {
    "interactions": ("drug interactions", "лекарственные взаимодействия", "dorilarning o‘zaro ta’siri", "дориларнинг ўзаро таъсири"),
    "medication_precautions": ("medication precautions", "меры предосторожности при приёме лекарств", "dorilar bilan bog‘liq ehtiyot choralari", "дорилар билан боғлиқ эҳтиёт чоралари"),
    "diet": ("diet", "питание", "ovqatlanish", "овқатланиш"),
    "supplements": ("supplements", "добавки", "qo‘shimchalar", "қўшимчалар"),
    "contraindications": ("contraindications", "противопоказания", "qarshi ko‘rsatmalar", "қарши кўрсатмалар"),
    "adverse_events": ("adverse events", "нежелательные явления", "nojo‘ya hodisalar", "ножўя ҳодисалар"),
    "red_flags_escalation": ("red flags and escalation", "тревожные признаки и эскалация", "xavfli belgilar va yuqori bosqichga yo‘naltirish", "хавфли белгилар ва юқори босқичга йўналтириш"),
    "stop_criteria": ("stopping signs", "критерии прекращения", "to‘xtatish mezonlari", "тўхтатиш мезонлари"),
    "monitoring": ("monitoring", "мониторинг", "kuzatuv", "кузатув"),
    "progression_limits": ("progression limits", "ограничения прогрессии", "bosqichma-bosqich oshirish chegaralari", "босқичма-босқич ошириш чегаралари"),
    "return_to_activity": ("return to activity", "возвращение к активности", "faollikka qaytish", "фаолликка қайтиш"),
    "retraction_status": ("source retraction status", "статус отзыва источников", "manbalarning qaytarib olinganlik holati", "манбаларнинг қайтариб олинганлик ҳолати"),
    "": ("evidence question", "вопрос доказательной базы", "dalil savoli", "далил саволи"),
}
_GAP_SOURCE = {
    "openfda_drug_label": ("openFDA (drug labels)", "openFDA (инструкции к препаратам)", "openFDA (dori yo‘riqnomalari)", "openFDA (дори йўриқномалари)"),
    "pubmed": ("PubMed", "PubMed", "PubMed", "PubMed"),
    "pubmed_publication_types": ("PubMed (publication status)", "PubMed (статус публикаций)", "PubMed (nashr holati)", "PubMed (нашр ҳолати)"),
}


def _language_key(language: str | None) -> str:
    """The canonical identifier (PlanLanguage, the one alias table; root NEW-3), or "" for none."""
    from app.features.plan_generation.domain.entities import PlanLanguage

    matched = PlanLanguage.match(str(language or "").replace("_", "-"))
    return matched.value if matched is not None else ""


def evidence_gap_detail(gap: dict, language: str | None) -> str | None:
    """The reviewed sentence for one external evidence gap, in `language`."""
    key = _language_key(language)
    if key not in _LANGUAGES or not isinstance(gap, dict):
        return None
    template = _GAP_TEXT.get(str(gap.get("reason") or ""))
    if template is None:
        return None
    index = _LANGUAGES.index(key)
    domain = _GAP_DOMAIN.get(str(gap.get("domain") or ""), _GAP_DOMAIN[""])[index]
    source_code = str(gap.get("source") or "")
    source = _GAP_SOURCE[source_code][index] if source_code in _GAP_SOURCE else source_code
    return template[index].format(domain=domain, source=source)


def review_detail(code: str, language: str | None) -> str | None:
    key = _language_key(language)
    text = _TEXT.get(str(code).upper())
    return text[_LANGUAGES.index(key)] if text is not None and key in _LANGUAGES else None


# Codes whose sentence follows the row's closed-vocabulary `reason`.
_REASONED_DETAIL = {
    "REGISTRY_GAP_EXERCISE_WITHHELD": "REGISTRY_GAP_REASON_",
    "EXERCISE_DOSE_AWAITING_DOCTOR": "EXERCISE_DOSE_REASON_",
}


def finding_detail(finding: dict, language: str | None) -> str | None:
    from .content_authority import is_statement_withholding

    code = str(finding.get("code") or finding.get("kind") or "").upper()
    if is_statement_withholding(finding):
        return review_detail("UNVERIFIED_STATEMENTS_WITHHELD", language)
    if code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and "review_requirements" not in finding:
        return None  # Do not discard unstructured authored restrictions in older records.
    if code == "EXTERNAL_EVIDENCE_GAP":
        detail = evidence_gap_detail(finding.get("gap") or {}, language)
        if detail is not None:
            return detail
        key = _language_key(language)
        generic = (
            "External evidence is incomplete. The clinician must review the affected area before release.",
            "Внешние доказательные данные неполны. Перед выдачей плана врач должен проверить соответствующий раздел.",
            "Tashqi dalillar to‘liq emas. Rejani berishdan oldin shifokor tegishli bo‘limni tekshirishi shart.",
            "Ташқи далиллар тўлиқ эмас. Режани беришдан олдин шифокор тегишли бўлимни текшириши шарт.",
        )
        return generic[_LANGUAGES.index(key)] if key in _LANGUAGES else None
    if code in _REASONED_DETAIL and finding.get("reason"):
        # The sentence states the row's own receipt: an exercise need's external
        # search (EXT) or what an exercise's dose is missing (CAD). A reason
        # with no sentence of its own reads the code's sentence.
        reasoned = review_detail(f"{_REASONED_DETAIL[code]}{str(finding['reason']).upper()}", language)
        if reasoned:
            return reasoned
    text = review_detail(code, language)
    if text and code.startswith("GENERATION_DRAFT_CONTEXT_CAPACITY"):
        return text.format(
            input_tokens=int(finding.get("input_tokens") or 0),
            limit_tokens=int(finding.get("limit_tokens") or 0),
        )
    if text and code == "AI_EXERCISE_REGISTRY_REVIEW":
        # Server-owned sentences in the plan language, then the registry's own
        # names (stored in the plan language) and the author's own words.
        parts = [text]
        for problem in finding.get("problems") or []:
            clause = review_detail(str(problem), language)
            if not clause:
                continue
            if problem == "OFFERED_REGISTRY_ROW_SIMILAR":
                names = [str(n) for n in finding.get("similar_registry_names") or [] if str(n or "").strip()]
                clause = (f"{clause} {'; '.join(dict.fromkeys(names))}." if names
                          else clause if finding.get("_names_withheld") else "")
            if clause:
                parts.append(clause)
        reason = str(finding.get("author_gap_reason") or "").strip()
        if reason:
            parts.append(f"{review_detail('AUTHOR_GAP_REASON', language)} {reason}")
        return " ".join(parts)
    if text and code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR":
        requirements = [str(value) for value in finding.get("review_requirements", []) if str(value or "").strip()]
        if requirements:
            text += " " + "; ".join(dict.fromkeys(requirements))
    return text


def draft_reason_detail(reason: str, language: str | None) -> str | None:
    text = review_detail("EXERCISE_AWAITING_DOCTOR", language)
    if text and reason == "repair:REGISTRY_BINDING_DROPPED":
        text = review_detail("DRAFT_REGISTRY_BINDING_DROPPED", language) + " " + text
    return text


# Whose words are English master or source text (domain/finding_subjects: "case" is the doctor's own
# verbatim text, "plan" is re-read from the presented body; these two are neither).
ENGLISH_MASTER_SUBJECT_SOURCES = frozenset({"assessment", "evidence"})


def _question_case_words(result: dict) -> dict[str, str]:
    """Name a question from an explicitly linked fact's verbatim case words.

    ASSESS origin_ids are source-document identities. They must never be
    joined to case_facts.fact_id. New routing records preserve the need's
    fact_ids; older conditional questions can use their stored need closure.
    Without either relationship the typed finding stays, without a guess.
    """
    meta = result.get("__meta")
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    if not isinstance(artifact, dict):
        return {}
    quotes = {
        str(fact.get("fact_id") or ""): str(fact.get("source_quote") or "").strip()
        for fact in result.get("case_facts") or [] if isinstance(fact, dict)
    }
    closure = artifact.get("need_closure")
    closure_facts = closure.get("facts") if isinstance(closure, dict) else []
    legacy_links: dict[str, list[str]] = {}
    for fact in closure_facts or []:
        if isinstance(fact, dict):
            for need_id in fact.get("need_ids") or []:
                legacy_links.setdefault(str(need_id), []).append(str(fact.get("fact_id") or ""))
    out = {}
    for question in artifact.get("evidence_need_routing") or []:
        if not isinstance(question, dict) or question.get("invalid"):
            continue
        fact_ids = question.get("fact_ids")
        if fact_ids is None:
            need_id = question.get("need_id") or question.get("conditional_need_id")
            fact_ids = legacy_links.get(str(need_id), [])
        words = next((quotes[str(f)] for f in fact_ids or [] if quotes.get(str(f))), "")
        query_id = str(question.get("query_id") or "")
        if query_id and words:
            out.setdefault(query_id, words)
    return out


def localized_review_result(result: dict, language: str | None = None, *, source_result: dict | None = None) -> dict:
    """Project typed system messages for existing persisted jobs as well as new ones.

    `language` is the READER's (T3): the language the doctor asked to read in. The
    server's own sentences come from this deterministic four-language catalogue,
    so they reach the reader in that language whether or not the plan body's
    presentation in it is ready (a not-ready presentation falls back to the
    English master; the server's sentences need no presentation). Absent, the
    result's own output language. `source_result` supplies trusted stored
    question/fact links and final withholding classifications removed from the
    public envelope. Only resolved case words and typed statement wording are
    used; none of that operator metadata is copied to output."""
    language = language or result.get("output_language")
    projected = dict(result)
    meta = result.get("__meta")
    safety = meta.get("safety") if isinstance(meta, dict) else None
    notices = safety.get("source_preparation_notices") if isinstance(safety, dict) else None
    if isinstance(notices, list):
        projected["__meta"] = {**meta, "safety": {**safety, "source_preparation_notices": [
            {**row, "detail": review_detail("SOURCE_PREPARATION_REDACTION", language), "detail_language": language}
            if isinstance(row, dict) and row.get("code") == "SOURCE_PREPARATION_REDACTION" else row
            for row in notices
        ]}}
    bindings = safety.get("media_bindings") if isinstance(safety, dict) else None
    if isinstance(bindings, list):
        # RG-6: an open question that offers a registry video says, in the
        # plan's language, that the video awaits this doctor's confirmation.
        detail = review_detail("REGISTRY_VIDEO_AWAITING_CONFIRMATION", language)
        current = projected.get("__meta", meta)
        projected["__meta"] = {**current, "safety": {**current.get("safety", safety), "media_bindings": [
            {**row, "message_key": "media.REGISTRY_VIDEO_AWAITING_CONFIRMATION",
             "detail": detail, "detail_language": language}
            if detail and isinstance(row, dict) and row.get("media_state") == "DOCTOR_MAY_ADD"
            and str(row.get("preview_candidate_url") or "").strip()
            and row.get("accepted_without_video") is not True else row
            for row in bindings
        ]}}
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    proposals = artifact.get("doctor_review_proposals") if isinstance(artifact, dict) else None
    if isinstance(result.get("findings"), list):
        from .content_authority import STATEMENT_MESSAGE_KEY, stored_statement_withholding_paths

        localized = []
        statement_paths = stored_statement_withholding_paths(source_result if source_result is not None else result)
        case_words = _question_case_words(source_result if source_result is not None else result) \
            if language and language != "en" else {}
        for row in result["findings"]:
            if not isinstance(row, dict):
                localized.append(row)
                continue
            if row.get("code") == "UNVERIFIED_CLAIMS_WITHHELD" and row.get("claim_path") in statement_paths:
                row = {**row, "message_key": STATEMENT_MESSAGE_KEY}
            context = dict(row)
            if language and language != "en" and row.get("subject_source") in ENGLISH_MASTER_SUBJECT_SOURCES:
                # A-04 (Astra, live ru/uz jobs): an ASSESS reason, a fact value or an evidence label is the
                # English master's or the source's text, never the reader's; the typed `detail` carries the
                # finding in the reader's language, and no English words are shown as Russian or Uzbek.
                row = {**row, "subject": ""}
            if language and language != "en" and row.get("subject_source") in ("plan", "registry"):
                # C7 (Fable audit 6): a subject captured from the English master is re-read from the body
                # this reader is shown; where that body names nothing (withheld, or a registry need's English
                # query), the subject stays blank: the typed copy carries the finding, never English words.
                from app.features.plan_generation.domain.finding_subjects import subject_at

                presented = subject_at(str(row.get("claim_path") or ""), plan=result)
                row = {**row, "subject": str((presented or {}).get("text") or "")
                       if (presented or {}).get("source") == "plan" else ""}
            if not row.get("subject") and (words := case_words.get(str(row.get("claim_path") or ""))):
                row = {**row, "subject": words, "subject_source": "case"}
            if language and language != "en" and (row.get("author_gap_reason") or row.get("similar_registry_names")):
                # C8 (Fable audit 6): the author's gap reason is the exercise's own registry_gap_reason, a
                # presented four-language text: the reader's body supplies it, else nothing. Library names are
                # the registry's reviewed names in the reader's language, else none (never English).
                from .plan_presentations import value_at_path

                path = str(row.get("claim_path") or "")
                node = value_at_path(result, f"{path}.registry_gap_reason") if path else None
                context["author_gap_reason"] = node if isinstance(node, str) else ""
                context["similar_registry_names"] = list(
                    ((row.get("similar_registry_names_by_language") or {}).get(language)) or [])
                context["_names_withheld"] = True
                row = {**row, "author_gap_reason": context["author_gap_reason"],
                       "similar_registry_names": context["similar_registry_names"]}
            proposal = proposals.get(row.get("claim_path")) if isinstance(proposals, dict) else None
            if row.get("code") == "EXTERNAL_EVIDENCE_GAP" and isinstance(artifact, dict):
                context["gap"] = next((g for g in artifact.get("evidence_gaps") or []
                                       if isinstance(g, dict) and g.get("gap_id") == row.get("claim_path")), {})
            if row.get("code") == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and isinstance(proposal, dict):
                context["review_requirements"] = [str(value) for constraint in proposal.get("authored_constraints", [])
                    if isinstance(constraint, dict) for value in [*(constraint.get("missing_support") or []), constraint.get("clarification_request")]
                    if str(value or "").strip()]
            detail = finding_detail(context, language)
            localized.append({**row, "detail": detail, "detail_language": language} if detail else dict(row))
        projected["findings"] = localized
    drafts = artifact.get("exercise_drafts") if isinstance(artifact, dict) else None
    detail = review_detail("EXERCISE_AWAITING_DOCTOR", language)
    if isinstance(drafts, dict) and detail:
        projected["__meta"] = {**projected.get("__meta", meta), "artifact": {**artifact, "exercise_drafts": {
            path: {**deepcopy(row), "reason_detail": draft_reason_detail(row.get("reason", ""), language),
                   "reason_message_key": "finding.EXERCISE_AWAITING_DOCTOR"}
            if isinstance(row, dict) else row for path, row in drafts.items()
        }}}
    return projected
