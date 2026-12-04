"""Deterministic localization of server-owned review states, never source quotes.

The typed kind selects the sentence. Original forensic detail, clinical subject,
source quotation and stable decision identity are not translated or rewritten.
"""
import re
from copy import deepcopy
from typing import Any, Mapping


_LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
_TEXT = {
    "SOURCE_REFERENCE_WITHHELD": (
        "A reference to a source not supplied for this case was withheld. Review the affected clinical items against the original record; this notice does not verify them.",
        "Ссылка на источник, не предоставленный для данного случая, исключена. Проверьте затронутые клинические пункты по исходной записи; это уведомление не подтверждает их достоверность.",
        "Bu holat uchun taqdim etilmagan manbaga havola chiqarib tashlandi. Tegishli klinik bandlarni asl yozuv bilan solishtirib tekshiring; bu bildirishnoma ularning toʻgʻriligini tasdiqlamaydi.",
        "Бу ҳолат учун тақдим этилмаган манбага ҳавола чиқариб ташланди. Тегишли клиник бандларни асл ёзув билан солиштириб текширинг; бу билдиришнома уларнинг тўғрилигини тасдиқламайди.",
    ),
    "PRESENTATION_CHECK_CELLS_UNANSWERED": (
        "The independent language check did not answer every requested item. Unconfirmed text remains held for review.",
        "Независимая языковая проверка не дала ответа по всем запрошенным пунктам. Неподтверждённый текст остаётся на проверке.",
        "Mustaqil til tekshiruvi soʻralgan barcha bandlarga javob bermadi. Tasdiqlanmagan matn koʻrib chiqish uchun saqlanadi.",
        "Мустақил тил текшируви сўралган барча бандларга жавоб бермади. Тасдиқланмаган матн кўриб чиқиш учун сақланади.",
    ),
    "CHECK_REFUSAL_ITEM_RETAINED": (
        "This check reported an item for withholding. The item remains in the current clinician draft; review the finding before approval.",
        "Эта проверка указала, что элемент следует исключить. Элемент сохранён в текущем черновике для врача; рассмотрите замечание до утверждения.",
        "Bu tekshiruv bandni chiqarib tashlash kerakligini qayd etdi. Band shifokor uchun joriy qoralamada saqlangan; tasdiqlashdan oldin qaydni koʻrib chiqing.",
        "Бу текширув бандни чиқариб ташлаш кераклигини қайд этди. Банд шифокор учун жорий қораламада сақланган; тасдиқлашдан олдин қайдни кўриб чиқинг.",
    ),
    "VERIFICATION_SUBJECT_UNVERIFIED": (
        "The check's subject label has no verified language version and is not displayed.",
        "Для названия предмета проверки нет проверенной языковой версии; оно не отображается.",
        "Tekshiruv mavzusi nomining tasdiqlangan til versiyasi yoʻq; u koʻrsatilmaydi.",
        "Текширув мавзуси номининг тасдиқланган тил версияси йўқ; у кўрсатилмайди.",
    ),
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
        "The correction did not keep the link to the approved library exercise and was rejected.",
        "Исправление не сохранило связь с утверждённым упражнением библиотеки и было отклонено.",
        "Tuzatish kutubxonadagi tasdiqlangan mashq bilan bogʻlanishni saqlamadi va rad etildi.",
        "Тузатиш кутубхонадаги тасдиқланган машқ билан боғланишни сақламади ва рад этилди.",
    ),
    "UNREVIEWED_PLACEHOLDER_DOSE": (
        "Proposed dose from an unreviewed source; not verified. Confirm or edit it before approving the plan.",
        "Предложенная дозировка из непроверенного источника; она не подтверждена. Подтвердите или измените её перед утверждением плана.",
        "Taklif etilgan doza tekshirilmagan manbadan olingan; tasdiqlanmagan. Rejani tasdiqlashdan oldin dozani tasdiqlang yoki tahrirlang.",
        "Таклиф этилган доза текширилмаган манбадан олинган; тасдиқланмаган. Режани тасдиқлашдан олдин дозани тасдиқланг ёки таҳрирланг.",
    ),
    # A3 (Fable 2026-11-13): an amount withheld because the reviewed library row records that none applies
    # (placeholder_dose_admission.name_reviewed_amount_withholdings); the verifier may have supported it.
    "REVIEWED_AMOUNT_NOT_REQUIRED_WITHHELD": (
        "The reviewed exercise library records that this exercise is prescribed without an amount (sets, repetitions, hold time or duration), so the amount written for it was removed from the plan. The exercise itself stays in the plan.",
        "В проверенной библиотеке упражнений указано, что это упражнение назначается без объёма (подходов, повторений, времени удержания или продолжительности), поэтому указанный для него объём удалён из плана. Само упражнение остаётся в плане.",
        "Tekshirilgan mashqlar kutubxonasida bu mashq hajmsiz (yondashuvlar, takrorlar, ushlab turish vaqti yoki davomiylik koʻrsatilmasdan) tayinlanishi qayd etilgan, shuning uchun unga yozilgan hajm rejadan olib tashlandi. Mashqning oʻzi rejada qoladi.",
        "Текширилган машқлар кутубхонасида бу машқ ҳажмсиз (ёндашувлар, такрорлар, ушлаб туриш вақти ёки давомийлик кўрсатилмасдан) тайинланиши қайд этилган, шунинг учун унга ёзилган ҳажм режадан олиб ташланди. Машқнинг ўзи режада қолади.",
    ),
    "CLINICAL_PROPOSAL_AWAITING_DOCTOR": (
        "Independent verification did not confirm this proposal. Unless it is listed as a decision, the single Approve confirms it as shown, and the approval records it. Edit it if it needs changing.",
        "Независимая проверка не подтвердила это предложение. Если оно не указано как отдельное решение, единое утверждение подтверждает его в показанном виде, и это сохраняется в записи об утверждении. При необходимости измените его.",
        "Mustaqil tekshiruv bu taklifni tasdiqlamadi. Agar u alohida qaror sifatida koʻrsatilmagan boʻlsa, yagona tasdiqlash uni koʻrsatilganidek tasdiqlaydi va bu tasdiqlash yozuvida saqlanadi. Zarur boʻlsa, uni tahrirlang.",
        "Мустақил текширув бу таклифни тасдиқламади. Агар у алоҳида қарор сифатида кўрсатилмаган бўлса, ягона тасдиқлаш уни кўрсатилганидек тасдиқлайди ва бу тасдиқлаш ёзувида сақланади. Зарур бўлса, уни таҳрирланг.",
    ),
    # RC-21: an item the verifier SUPPORTED on which the plan author left a question open. It shared the
    # sentence above ("did not confirm"), which was false for 135 of 155 findings on the 2026-11-10 jobs.
    "CLINICAL_PROPOSAL_AUTHOR_QUESTION": (
        "The plan author left a question open on this item; independent verification supported the item as written. Unless it is listed as a decision, the single Approve confirms it as shown, and the approval records it. Edit it if it needs changing.",
        "Автор плана оставил по этому пункту открытый вопрос; независимая проверка подтвердила пункт в написанном виде. Если он не указан как отдельное решение, единое утверждение подтверждает его в показанном виде, и это сохраняется в записи об утверждении. При необходимости измените его.",
        "Reja muallifi bu band boʻyicha savolni ochiq qoldirdi; mustaqil tekshiruv bandni yozilganidek tasdiqladi. Agar u alohida qaror sifatida koʻrsatilmagan boʻlsa, yagona tasdiqlash uni koʻrsatilganidek tasdiqlaydi va bu tasdiqlash yozuvida saqlanadi. Zarur boʻlsa, uni tahrirlang.",
        "Режа муаллифи бу банд бўйича саволни очиқ қолдирди; мустақил текширув бандни ёзилганидек тасдиқлади. Агар у алоҳида қарор сифатида кўрсатилмаган бўлса, ягона тасдиқлаш уни кўрсатилганидек тасдиқлайди ва бу тасдиқлаш ёзувида сақланади. Зарур бўлса, уни таҳрирланг.",
    ),
    "PHASE_LENGTH_NOT_STATED": (
        "No usable length is stated for this phase, and the record does not give one. Write the phase length if it is known.",
        "Для этого этапа не указана пригодная продолжительность, и в записи её нет. Укажите продолжительность этапа, если она известна.",
        "Bu bosqich uchun yaroqli davomiylik koʻrsatilmagan va yozuvda ham yoʻq. Agar maʼlum boʻlsa, bosqich davomiyligini yozing.",
        "Бу босқич учун яроқли давомийлик кўрсатилмаган ва ёзувда ҳам йўқ. Агар маълум бўлса, босқич давомийлигини ёзинг.",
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
        "The quotation was aligned with the original source text automatically, without being written again. No numeric value was changed.",
        "Цитата автоматически приведена в соответствие с текстом исходного источника, без повторного составления. Числовые значения не изменены.",
        "Iqtibos asl manba matniga avtomatik ravishda moslashtirildi, qayta yozilmadi. Sonli qiymatlar oʻzgartirilmadi.",
        "Иқтибос асл манба матнига автоматик равишда мослаштирилди, қайта ёзилмади. Сонли қийматлар ўзгартирилмади.",
    ),
    "UNDISCLOSED_EMPTY_SECTIONS": (
        "This section is empty and no reason for its omission was recorded. Review whether it needs to be completed before approval.",
        "Раздел пуст, причина его отсутствия не указана. Перед утверждением проверьте, требуется ли его заполнить.",
        "Bu boʻlim boʻsh va uni qoldirish sababi qayd etilmagan. Tasdiqlashdan oldin uni toʻldirish zarurligini tekshiring.",
        "Бу бўлим бўш ва уни қолдириш сабаби қайд этилмаган. Тасдиқлашдан олдин уни тўлдириш зарурлигини текширинг.",
    ),
    "EXERCISE_AWAITING_DOCTOR": (
        "This exercise was not independently supported as written. Check its applicability, dose and instructions; edit or remove it if needed. The single Approve confirms it as shown, and the approval records it.",
        "Упражнение в предложенном виде не получило независимого подтверждения. Проверьте применимость, дозировку и инструкции; при необходимости измените или удалите его. Единое утверждение подтверждает его в показанном виде, и это сохраняется в записи об утверждении.",
        "Mashq taklif qilingan koʻrinishda mustaqil tasdiqlanmagan. Mosligi, miqdori va koʻrsatmalarini tekshiring; zarur boʻlsa, tahrirlang yoki olib tashlang. Yagona tasdiqlash uni koʻrsatilganidek tasdiqlaydi va bu tasdiqlash yozuvida saqlanadi.",
        "Машқ таклиф қилинган кўринишда мустақил тасдиқланмаган. Мослиги, миқдори ва кўрсатмаларини текширинг; зарур бўлса, таҳрирланг ёки олиб ташланг. Ягона тасдиқлаш уни кўрсатилганидек тасдиқлайди ва бу тасдиқлаш ёзувида сақланади.",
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
    "REGISTRY_SAFETY_METADATA_UNREVIEWED": (
        "The exercise library lists source-derived safety text for this exercise that has not been clinically reviewed and may not be complete. Check contraindications and precautions for this patient before approval.",
        "В библиотеке упражнений для этого упражнения приведён текст по безопасности из первоисточников, который не прошёл клиническую проверку и может быть неполным. Проверьте противопоказания и меры предосторожности для этого пациента перед утверждением.",
        "Mashqlar kutubxonasida ushbu mashq uchun birlamchi manbalardan olingan xavfsizlik matni keltirilgan; u klinik tekshiruvdan oʻtmagan va toʻliq boʻlmasligi mumkin. Tasdiqlashdan oldin ushbu bemor uchun qarshi koʻrsatmalar va ehtiyot choralarini tekshiring.",
        "Машқлар кутубхонасида ушбу машқ учун бирламчи манбалардан олинган хавфсизлик матни келтирилган; у клиник текширувдан ўтмаган ва тўлиқ бўлмаслиги мумкин. Тасдиқлашдан олдин ушбу бемор учун қарши кўрсатмалар ва эҳтиёт чораларини текширинг.",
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
        "The AI's answer was too long and was cut off before it was complete, so no plan was produced. This is a technical limit, not a clinical decision; a new generation can be started.",
        "Ответ ИИ оказался слишком длинным и был прерван до завершения, поэтому план не сформирован. Это техническое ограничение, а не клиническое решение; можно запустить новую генерацию.",
        "Sunʼiy intellekt javobi juda uzun boʻlib, tugallanmasdan uzildi, shuning uchun reja tuzilmadi. Bu klinik qaror emas, texnik cheklov; yangi generatsiyani boshlash mumkin.",
        "Сунъий интеллект жавоби жуда узун бўлиб, тугалланмасдан узилди, шунинг учун режа тузилмади. Бу клиник қарор эмас, техник чеклов; янги генерацияни бошлаш мумкин.",
    ),
    "ASSESSMENT_STATEMENT_REFUTED": (
        "The assessment made a statement about the patient's current condition that the case record does not support. It has been removed from the plan in every language. Confirm the patient's current status, or edit the plan, before approval.",
        "В оценке было утверждение о текущем состоянии пациента, которое не подтверждается материалами случая. Оно удалено из плана на всех языках. Перед утверждением подтвердите текущее состояние пациента или измените план.",
        "Baholashda bemorning hozirgi holati haqida holat maʼlumotlari tasdiqlamaydigan fikr bildirilgan. U barcha tillarda rejadan olib tashlandi. Tasdiqlashdan oldin bemorning hozirgi holatini tasdiqlang yoki rejani tahrirlang.",
        "Баҳолашда беморнинг ҳозирги ҳолати ҳақида ҳолат маълумотлари тасдиқламайдиган фикр билдирилган. У барча тилларда режадан олиб ташланди. Тасдиқлашдан олдин беморнинг ҳозирги ҳолатини тасдиқланг ёки режани таҳрирланг.",
    ),
    "MEDICATION_IDENTITY_UNRESOLVED": (
        "The plan names a medicine that is not established as the medicine the case documents for this entry. It is kept as written and is not verified. Decide whether it is the documented medicine before approval.",
        "В плане указано лекарство, но не установлено, что это то же лекарство, которое записано в материалах случая для этой позиции. Оно оставлено как написано и не проверено. Перед утверждением решите, то же ли это лекарство.",
        "Rejada koʻrsatilgan dorining ushbu band uchun holat maʼlumotlarida qayd etilgan dori ekanligi aniqlanmagan. U yozilganidek qoldirilgan va tekshirilmagan. Tasdiqlashdan oldin uning qayd etilgan dori ekanligi yoki emasligini hal qiling.",
        "Режада кўрсатилган дорининг ушбу банд учун ҳолат маълумотларида қайд этилган дори эканлиги аниқланмаган. У ёзилганидек қолдирилган ва текширилмаган. Тасдиқлашдан олдин унинг қайд этилган дори эканлиги ёки эмаслигини ҳал қилинг.",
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
    # Fable Q1 (2026-11-13): the same gap when the author listed no exercise (receipt "none_listed").
    "PHASE_EXERCISES_REASON_NONE_LISTED": (
        "The plan lists no exercise for this phase, so the phase is delivered without exercises. Add at least one exercise before approval.",
        "В плане для этой фазы не указано ни одного упражнения, поэтому фаза передана без упражнений. Добавьте хотя бы одно упражнение перед утверждением.",
        "Rejada bu bosqich uchun birorta mashq koʻrsatilmagan, shuning uchun bosqich mashqlarsiz taqdim etildi. Tasdiqlashdan oldin kamida bitta mashq qoʻshing.",
        "Режада бу босқич учун бирорта машқ кўрсатилмаган, шунинг учун босқич машқларсиз тақдим этилди. Тасдиқлашдан олдин камида битта машқ қўшинг.",
    ),
    # Fable Q1: a phase stated to prescribe no exercise (pipeline/plan_body.phase_exercise_findings). One the
    # patient's schedule runs through is a decision (domain/review_gate); one waiting for its entry criteria is not.
    "PHASE_PRESCRIBES_NO_EXERCISE": (
        "This phase states that it prescribes no exercise until its entry criteria are met. Check that this is intended; approving the plan confirms it as shown.",
        "В этой фазе указано, что упражнения не назначаются, пока не выполнены её критерии начала. Проверьте, что так и задумано; утверждение плана подтверждает её в показанном виде.",
        "Bu bosqichda uning boshlanish mezonlari bajarilmaguncha mashq tayinlanmasligi koʻrsatilgan. Bu ataylab qilinganini tekshiring; rejani tasdiqlash uni koʻrsatilganidek tasdiqlaydi.",
        "Бу босқичда унинг бошланиш мезонлари бажарилмагунча машқ тайинланмаслиги кўрсатилган. Бу атайлаб қилинганини текширинг; режани тасдиқлаш уни кўрсатилганидек тасдиқлайди.",
    ),
    "SCHEDULED_PHASE_PRESCRIBES_NO_EXERCISE": (
        "This phase states that it prescribes no exercise, yet the patient's schedule runs through it: it has a length, or it is the first phase. The patient would have no exercise task for that time. Confirm that this is intended, or add exercises, before approval.",
        "В этой фазе указано, что упражнения не назначаются, однако расписание пациента её включает: у неё есть продолжительность или это первая фаза. Всё это время у пациента не будет ни одного задания с упражнениями. Перед утверждением подтвердите, что так и задумано, или добавьте упражнения.",
        "Bu bosqichda mashq tayinlanmasligi koʻrsatilgan, biroq bemorning jadvali uni oʻz ichiga oladi: uning davomiyligi bor yoki u birinchi bosqich. Shu vaqt davomida bemorda birorta mashq topshirigʻi boʻlmaydi. Tasdiqlashdan oldin bu ataylab qilinganini tasdiqlang yoki mashqlar qoʻshing.",
        "Бу босқичда машқ тайинланмаслиги кўрсатилган, бироқ беморнинг жадвали уни ўз ичига олади: унинг давомийлиги бор ёки у биринчи босқич. Шу вақт давомида беморда бирорта машқ топшириғи бўлмайди. Тасдиқлашдан олдин бу атайлаб қилинганини тасдиқланг ёки машқлар қўшинг.",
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
    # The presentation operation's own findings (owner 2026-10-19: the AUTHOR writes the
    # English master; each language is translated and independently checked afterwards).
    # A finding whose wording exists only in English (an ASSESS concern is patient-specific prose):
    # stated in the reader's language and quoted, never shown silently as English (Fable-API #7 F2).
    # ru/uz/uz-Cyrl wording: NOT reviewed by a native speaker.
    # The label before a presentation check's own recorded statement, which is quoted as written (R35).
    "PRESENTATION_CHECK_STATED": (
        "The independent check stated (in English):",
        "Независимая проверка указала (на английском языке):",
        "Mustaqil tekshiruv quyidagini qayd etdi (ingliz tilida):",
        "Мустақил текширув қуйидагини қайд этди (инглиз тилида):",
    ),
    "VERIFIER_CONCERN_WORDS_NOT_TRANSMITTED": (
        "The independent check kept this item but raised a concern about it. Its explanation was not transmitted; review this item before approval.",
        "Независимая проверка сохранила этот пункт, но высказала по нему замечание. Пояснение не было передано; проверьте этот пункт перед утверждением.",
        "Mustaqil tekshiruv ushbu bandni qoldirdi, lekin u boʻyicha eʼtiroz bildirdi. Izoh uzatilmadi; tasdiqlashdan oldin ushbu bandni tekshiring.",
        "Мустақил текширув ушбу бандни қолдирди, лекин у бўйича эътироз билдирди. Изоҳ узатилмади; тасдиқлашдан олдин ушбу бандни текширинг.",
    ),
    "FINDING_DETAIL_IN_ENGLISH": (
        "This note is written in English only; it is quoted untranslated:",
        "Это замечание сформулировано только на английском языке; приводим его без перевода:",
        "Bu eslatma faqat ingliz tilida yozilgan; u tarjimasiz keltirilgan:",
        "Бу эслатма фақат инглиз тилида ёзилган; у таржимасиз келтирилган:",
    ),
    "EXERCISE_INSTRUCTION_AWAITING_DOCTOR": (
        "This exercise has no instruction on how to perform it. Write the instruction or remove the exercise before approval.",
        "Для этого упражнения нет инструкции по выполнению. Перед утверждением напишите инструкцию или удалите упражнение.",
        "Bu mashqni bajarish boʻyicha koʻrsatma yoʻq. Tasdiqlashdan oldin koʻrsatmani yozing yoki mashqni olib tashlang.",
        "Бу машқни бажариш бўйича кўрсатма йўқ. Тасдиқлашдан олдин кўрсатмани ёзинг ёки машқни олиб ташланг.",
    ),
    "REGISTRY_ADAPTATION_NOT_ADMITTED": (
        "Some exercises show the reviewed library instructions, because the suggested rewrite did not name which instruction is wrong for this patient. Check that each exercise's precautions state this patient's restrictions.",
        "Для некоторых упражнений показаны проверенные инструкции из библиотеки, так как предложенная переработка не указала, какая инструкция не подходит этому пациенту. Проверьте, что в мерах предосторожности каждого упражнения указаны ограничения этого пациента.",
        "Baʼzi mashqlar uchun kutubxonadagi tekshirilgan koʻrsatmalar koʻrsatilgan, chunki taklif qilingan qayta yozuv qaysi koʻrsatma bu bemorga toʻgʻri kelmasligini koʻrsatmagan. Har bir mashqning ehtiyot choralarida bu bemorning cheklovlari koʻrsatilganini tekshiring.",
        "Баъзи машқлар учун кутубхонадаги текширилган кўрсатмалар кўрсатилган, чунки таклиф қилинган қайта ёзув қайси кўрсатма бу беморга тўғри келмаслигини кўрсатмаган. Ҳар бир машқнинг эҳтиёт чораларида бу беморнинг чекловлари кўрсатилганини текширинг.",
    ),
    "REGISTRY_INSTRUCTION_CONFLICT_UNRESOLVED": (
        "This exercise shows the reviewed library instructions, but the plan's author stated that a sentence of them is untrue for this patient and the rewrite could not be accepted. Decide whether the instructions stand or edit them.",
        "Для этого упражнения показаны проверенные инструкции из библиотеки, но автор плана указал, что одно из их предложений неверно для этого пациента, а переработку принять не удалось. Решите, оставить инструкции или изменить их.",
        "Bu mashq uchun kutubxonadagi tekshirilgan koʻrsatmalar koʻrsatilgan, ammo reja muallifi ulardagi bir jumla bu bemor uchun notoʻgʻri ekanini koʻrsatgan va qayta yozuvni qabul qilib boʻlmadi. Koʻrsatmalarni qoldirish yoki tahrirlashni hal qiling.",
        "Бу машқ учун кутубхонадаги текширилган кўрсатмалар кўрсатилган, аммо режа муаллифи улардаги бир жумла бу бемор учун нотўғри эканини кўрсатган ва қайта ёзувни қабул қилиб бўлмади. Кўрсатмаларни қолдириш ёки таҳрирлашни ҳал қилинг.",
    ),
    "REGISTRY_PROCEDURE_ADAPTED": (
        "These instructions differ from the reviewed library procedure for this patient at the sentence quoted here. A library video of this exercise shows the reviewed procedure, so it is released only after you confirm it for this exercise.",
        "Эти инструкции с учётом данного пациента отличаются от проверенной процедуры из библиотеки в приведённом здесь предложении. Видео этого упражнения из библиотеки показывает проверенную процедуру, поэтому оно передаётся пациенту только после вашего подтверждения для этого упражнения.",
        "Bu koʻrsatmalar bemorga moslab kutubxonadagi tekshirilgan tartibdan shu yerda keltirilgan jumlada farq qiladi. Bu mashqning kutubxona videosi tekshirilgan tartibni koʻrsatadi, shuning uchun u faqat siz shu mashq uchun tasdiqlaganingizdan keyin beriladi.",
        "Бу кўрсатмалар беморга мослаб кутубхонадаги текширилган тартибдан шу ерда келтирилган жумлада фарқ қилади. Бу машқнинг кутубхона видеоси текширилган тартибни кўрсатади, шунинг учун у фақат сиз шу машқ учун тасдиқлаганингиздан кейин берилади.",
    ),
    "REGISTRY_ADAPTATION_REASON_ADAPTATION_DROPPED_REVIEWED_SENTENCES": (
        "Some exercises show the reviewed library instructions, because the suggested rewrite left out reviewed steps or safety sentences it did not name as untrue for this patient. Check that each exercise's precautions state this patient's restrictions.",
        "Для некоторых упражнений показаны проверенные инструкции из библиотеки, так как предложенная переработка опустила проверенные шаги или предложения о безопасности, не указав их как неверные для этого пациента. Проверьте, что в мерах предосторожности каждого упражнения указаны ограничения этого пациента.",
        "Baʼzi mashqlar uchun kutubxonadagi tekshirilgan koʻrsatmalar koʻrsatilgan, chunki taklif qilingan qayta yozuv bu bemor uchun notoʻgʻri deb koʻrsatilmagan tekshirilgan bosqichlar yoki xavfsizlik jumlalarini tushirib qoldirgan. Har bir mashqning ehtiyot choralarida bu bemorning cheklovlari koʻrsatilganini tekshiring.",
        "Баъзи машқлар учун кутубхонадаги текширилган кўрсатмалар кўрсатилган, чунки таклиф қилинган қайта ёзув бу бемор учун нотўғри деб кўрсатилмаган текширилган босқичлар ёки хавфсизлик жумлаларини тушириб қолдирган. Ҳар бир машқнинг эҳтиёт чораларида бу беморнинг чекловлари кўрсатилганини текширинг.",
    ),
    "REGISTRY_ADAPTATION_REASON_ADAPTATION_OUTSIDE_QUOTED_CONFLICTS": (
        "Some exercises show the reviewed library instructions, because the suggested rewrite added or moved sentences away from the ones it named as untrue for this patient. Check that each exercise's precautions state this patient's restrictions.",
        "Для некоторых упражнений показаны проверенные инструкции из библиотеки, так как предложенная переработка добавила или переставила предложения вне тех, что она указала как неверные для этого пациента. Проверьте, что в мерах предосторожности каждого упражнения указаны ограничения этого пациента.",
        "Baʼzi mashqlar uchun kutubxonadagi tekshirilgan koʻrsatmalar koʻrsatilgan, chunki taklif qilingan qayta yozuv bu bemor uchun notoʻgʻri deb koʻrsatilgan jumlalardan tashqarida jumlalar qoʻshgan yoki ularning oʻrnini almashtirgan. Har bir mashqning ehtiyot choralarida bu bemorning cheklovlari koʻrsatilganini tekshiring.",
        "Баъзи машқлар учун кутубхонадаги текширилган кўрсатмалар кўрсатилган, чунки таклиф қилинган қайта ёзув бу бемор учун нотўғри деб кўрсатилган жумлалардан ташқарида жумлалар қўшган ёки уларнинг ўрнини алмаштирган. Ҳар бир машқнинг эҳтиёт чораларида бу беморнинг чекловлари кўрсатилганини текширинг.",
    ),
    "CASE_WORDS_QUOTED": (
        "As written in the case:",
        "Как записано в материалах случая:",
        "Holat maʼlumotlarida yozilganidek:",
        "Ҳолат маълумотларида ёзилганидек:",
    ),
    "VERIFICATION_WORDS_QUOTED": (
        "The check's own words have no verified translation and are quoted as written:",
        "Собственные слова проверки не имеют подтверждённого перевода и приводятся как написаны:",
        "Tekshiruvning oʻz soʻzlari tasdiqlangan tarjimaga ega emas va yozilganidek keltirilgan:",
        "Текширувнинг ўз сўзлари тасдиқланган таржимага эга эмас ва ёзилганидек келтирилган:",
    ),
    "PRESENTATION_LANGUAGE_NOT_TRANSLATED": (
        "The translation of the plan into one language did not complete, so that language is not shown. The plan is complete in English and in the other languages that were checked. Ask for the translation again or write that language yourself before approving it.",
        "Перевод плана на один из языков не был завершён, поэтому этот язык не показан. План полностью доступен на английском и на других проверенных языках. Перед утверждением запросите перевод повторно или напишите текст на этом языке самостоятельно.",
        "Rejaning bir tilga tarjimasi yakunlanmadi, shuning uchun bu til koʻrsatilmaydi. Reja ingliz tilida va tekshirilgan boshqa tillarda toʻliq mavjud. Tasdiqlashdan oldin tarjimani qayta soʻrang yoki bu tildagi matnni oʻzingiz yozing.",
        "Режанинг бир тилга таржимаси якунланмади, шунинг учун бу тил кўрсатилмайди. Режа инглиз тилида ва текширилган бошқа тилларда тўлиқ мавжуд. Тасдиқлашдан олдин таржимани қайта сўранг ёки бу тилдаги матнни ўзингиз ёзинг.",
    ),
    "GENERATION_PRESENTATIONS_NOT_COMPLETED": (
        "The plan's translations into Russian and Uzbek were not produced in this run. The plan is complete in English; the other languages are not shown until they are translated and checked.",
        "Переводы плана на русский и узбекский языки в этом запуске не были выполнены. План полностью доступен на английском; другие языки не показываются, пока их перевод не будет выполнен и проверен.",
        "Ushbu ishga tushirishda rejaning rus va oʻzbek tillariga tarjimalari tayyorlanmadi. Reja ingliz tilida toʻliq mavjud; boshqa tillar tarjima qilinib, tekshirilmaguncha koʻrsatilmaydi.",
        "Ушбу ишга туширишда режанинг рус ва ўзбек тилларига таржималари тайёрланмади. Режа инглиз тилида тўлиқ мавжуд; бошқа тиллар таржима қилиниб, текширилмагунча кўрсатилмайди.",
    ),
    "DRAFT_REVIEW_NOT_PRESENTED": (
        "The safety review of this draft could not be translated in this run. Read it in English before deciding, or ask for the translation again; it is never shown in another language until it is checked.",
        "Обзор безопасности этого черновика не удалось перевести в этом запуске. Перед принятием решения прочитайте его на английском или запросите перевод повторно; на другом языке он показывается только после проверки.",
        "Ushbu qoralamaning xavfsizlik sharhini bu ishga tushirishda tarjima qilib boʻlmadi. Qaror qabul qilishdan oldin uni ingliz tilida oʻqing yoki tarjimani qayta soʻrang; u boshqa tilda faqat tekshirilgandan keyin koʻrsatiladi.",
        "Ушбу қораламанинг хавфсизлик шарҳини бу ишга туширишда таржима қилиб бўлмади. Қарор қабул қилишдан олдин уни инглиз тилида ўқинг ёки таржимани қайта сўранг; у бошқа тилда фақат текширилгандан кейин кўрсатилади.",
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
    "REVIEWED_TEXT_DISPUTED": (
        "The independent check did not confirm that the approved library wording of these items matches the English plan. The approved wording is shown as approved; the library owner has been asked to review the translation.",
        "Независимая проверка не подтвердила, что утверждённая формулировка библиотеки для этих пунктов соответствует английскому плану. Утверждённая формулировка показана как есть; владельцу библиотеки направлен запрос на проверку перевода.",
        "Mustaqil tekshiruv ushbu bandlar uchun kutubxonaning tasdiqlangan matni inglizcha rejaga mos kelishini tasdiqlamadi. Tasdiqlangan matn tasdiqlangan holda koʻrsatiladi; kutubxona egasidan tarjimani koʻrib chiqish soʻraldi.",
        "Мустақил текширув ушбу бандлар учун кутубхонанинг тасдиқланган матни инглизча режага мос келишини тасдиқламади. Тасдиқланган матн тасдиқланган ҳолда кўрсатилади; кутубхона эгасидан таржимани кўриб чиқиш сўралди.",
    ),
    "PRESENTATION_TEXT_NOT_PRESENTED": (
        "These sentences have no usable translation in this language: the translation is missing or failed an automatic check (numbers, script or an untranslated English copy). This language is not shown until they are corrected.",
        "Для этих предложений нет пригодного перевода на этот язык: перевод отсутствует или не прошёл автоматическую проверку (числа, алфавит или непереведённая английская копия). Этот язык не показывается, пока они не будут исправлены.",
        "Bu jumlalarning ushbu tildagi yaroqli tarjimasi yoʻq: tarjima mavjud emas yoki avtomatik tekshiruvdan oʻtmadi (raqamlar, yozuv yoki tarjima qilinmagan inglizcha nusxa). Ular tuzatilmaguncha bu til koʻrsatilmaydi.",
        "Бу жумлаларнинг ушбу тилдаги яроқли таржимаси йўқ: таржима мавжуд эмас ёки автоматик текширувдан ўтмади (рақамлар, ёзув ёки таржима қилинмаган инглизча нусха). Улар тузатилмагунча бу тил кўрсатилмайди.",
    ),
    "PRESENTATION_TEXT_NOT_EQUIVALENT": (
        "The independent check did not confirm these sentences as equivalent to the English master. Resolve the listed sentences before releasing the plan. Each language has its own review state.",
        "Независимая проверка не подтвердила равнозначность этих предложений английскому оригиналу. Перед выдачей плана устраните замечания к перечисленным предложениям. У каждого языка своё состояние проверки.",
        "Mustaqil tekshiruv bu jumlalar inglizcha asl matn bilan teng maʼnoli ekanini tasdiqlamadi. Rejani berishdan oldin sanab oʻtilgan jumlalar boʻyicha tekshiruvni yakunlang. Har bir tilning tekshiruv holati alohida.",
        "Мустақил текширув бу жумлалар инглизча асл матн билан тенг маъноли эканини тасдиқламади. Режани беришдан олдин санаб ўтилган жумлалар бўйича текширувни якунланг. Ҳар бир тилнинг текширув ҳолати алоҳида.",
    ),
    "EVIDENCE_NOT_RETRIEVED_SINGLE_REQUEST": (
        "No external literature was looked up to answer these questions in this experimental strategy. Review the supplied case and exercise-library support and the unresolved evidence questions before release.",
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
        "The exercise library records this exercise for other conditions than the ones this need arises from. Check that it suits this patient before approval.",
        "В библиотеке упражнений это упражнение указано для других состояний, чем те, из которых возникла эта потребность. Перед утверждением проверьте, подходит ли оно этому пациенту.",
        "Mashqlar kutubxonasida bu mashq ushbu ehtiyoj kelib chiqqan holatlardan boshqa holatlar uchun qayd etilgan. Tasdiqlashdan oldin uning ushbu bemorga mosligini tekshiring.",
        "Машқлар кутубхонасида бу машқ ушбу эҳтиёж келиб чиққан ҳолатлардан бошқа ҳолатлар учун қайд этилган. Тасдиқлашдан олдин унинг ушбу беморга мослигини текширинг.",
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
        "The record gives this restriction for all of the patient's activity, but the independent check did not confirm that a safety alert applying to every exercise states it. Check the safety alerts and, if it is missing, add it to the plan before approval.",
        "В записи это ограничение указано для всей активности пациента, но независимая проверка не подтвердила, что его содержит предупреждение о безопасности, относящееся ко всем упражнениям. Проверьте предупреждения о безопасности и, если его нет, добавьте его в план перед утверждением.",
        "Yozuvda bu cheklov bemorning barcha faolligi uchun berilgan, lekin mustaqil tekshiruv uni barcha mashqlarga tegishli xavfsizlik ogohlantirishi oʻz ichiga olishini tasdiqlamadi. Xavfsizlik ogohlantirishlarini tekshiring va agar u yoʻq boʻlsa, tasdiqlashdan oldin uni rejaga qoʻshing.",
        "Ёзувда бу чеклов беморнинг барча фаоллиги учун берилган, лекин мустақил текширув уни барча машқларга тегишли хавфсизлик огоҳлантириши ўз ичига олишини тасдиқламади. Хавфсизлик огоҳлантиришларини текширинг ва агар у йўқ бўлса, тасдиқлашдан олдин уни режага қўшинг.",
    ),
    # PH: an exercise need grounded in the record's CURRENT functional status, first scheduled
    # after phase 1 (application/phase_baseline). The record may document the task performed
    # or a limitation of it; the finding states only the grounding and names the facts.
    "CURRENT_FUNCTION_DEFERRED": (
        "The record's current functional status concerns this task, but the plan first schedules it in a later phase, not from day 1. Read the named facts and decide whether it should start on day 1.",
        "Текущий функциональный статус в записи касается этой задачи, но план впервые назначает её в одной из следующих фаз, а не с первого дня. Прочитайте указанные факты и решите, следует ли начинать её с первого дня.",
        "Yozuvdagi joriy funksional holat bu vazifaga taalluqli, lekin reja uni birinchi kundan emas, keyingi bosqichlardan birida tayinlaydi. Koʻrsatilgan faktlarni oʻqing va u birinchi kundan boshlanishi kerakmi, hal qiling.",
        "Ёзувдаги жорий функционал ҳолат бу вазифага тааллуқли, лекин режа уни биринчи кундан эмас, кейинги босқичлардан бирида тайинлайди. Кўрсатилган фактларни ўқинг ва у биринчи кундан бошланиши керакми, ҳал қилинг.",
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
        "This required evidence question was searched, but no source found was relevant enough to use. No plan content is presented as supported by evidence for this question. Decide on this gap before approval.",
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
        "This exercise was written by the AI, not taken from the exercise library. Decide whether to keep, edit or replace it before approval.",
        "Это упражнение составлено ИИ, а не взято из библиотеки упражнений. Перед утверждением решите, оставить, изменить или заменить его.",
        "Bu mashq mashqlar kutubxonasidan olinmagan, uni sunʼiy intellekt yozgan. Tasdiqlashdan oldin uni qoldirish, tahrirlash yoki almashtirishni hal qiling.",
        "Бу машқ машқлар кутубхонасидан олинмаган, уни сунъий интеллект ёзган. Тасдиқлашдан олдин уни қолдириш, таҳрирлаш ёки алмаштиришни ҳал қилинг.",
    ),
    "REGISTRY_GAP_REASON_MISSING": (
        "No reason was given why no exercise from the library fits.",
        "Не указано, почему ни одно упражнение из библиотеки не подходит.",
        "Kutubxonadagi birorta mashq nima uchun mos kelmasligi koʻrsatilmagan.",
        "Кутубхонадаги бирорта машқ нима учун мос келмаслиги кўрсатилмаган.",
    ),
    "OFFERED_REGISTRY_ROW_SIMILAR": (
        "Similar exercises from the library were offered for this patient:",
        "Для этого пациента были предложены похожие упражнения из библиотеки:",
        "Bu bemor uchun kutubxonadagi oʻxshash mashqlar taklif qilingan edi:",
        "Бу бемор учун кутубхонадаги ўхшаш машқлар таклиф қилинган эди:",
    ),
    "DOSE_MISSING": (
        "No dose (sets and repetitions, duration or hold) is prescribed.",
        "Дозировка (подходы и повторения, длительность или удержание) не указана.",
        "Miqdor (yondashuvlar va takrorlar, davomiylik yoki ushlab turish) belgilanmagan.",
        "Миқдор (ёндашувлар ва такрорлар, давомийлик ёки ушлаб туриш) белгиланмаган.",
    ),
    # A same-named library row, for the doctor to review: a name match establishes identity, never clinical fit.
    "ASSET_LIBRARY_ROW_MATCH": (
        "The library holds an exercise with this name; review whether it suits this patient:",
        "В библиотеке есть упражнение с таким названием; проверьте, подходит ли оно этому пациенту:",
        "Kutubxonada shu nomli mashq bor; uning ushbu bemorga mosligini tekshiring:",
        "Кутубхонада шу номли машқ бор; унинг ушбу беморга мослигини текширинг:",
    ),
    # R04: a reconsideration that selected one of the found rows and was not adopted.
    "REGISTRY_GAP_LIBRARY_ROWS_PROPOSAL_NOT_ADOPTED": (
        "A second search of the exercise library found exercises for this need after the plan was written. A reconsideration proposed one of them, but the proposal could not be adopted, so it is not in the plan. Review the proposed and the found exercises and add one if it suits this patient, or decide how the plan addresses this need before approval.",
        "Повторный поиск по библиотеке упражнений нашёл упражнения для этой потребности уже после составления плана. Повторное рассмотрение предложило одно из них, но это предложение не удалось принять, поэтому его нет в плане. Проверьте предложенное и найденные упражнения и добавьте подходящее этому пациенту либо решите, как план учитывает эту потребность, перед утверждением.",
        "Mashqlar kutubxonasidagi takroriy qidiruv reja tuzilgandan keyin bu ehtiyoj uchun mashqlar topdi. Qayta koʻrib chiqish ulardan birini taklif qildi, biroq bu taklifni qabul qilib boʻlmadi, shuning uchun u rejada yoʻq. Taklif qilingan va topilgan mashqlarni koʻrib chiqing va ushbu bemorga mosini qoʻshing yoki tasdiqlashdan oldin reja bu ehtiyojga qanday javob berishini hal qiling.",
        "Машқлар кутубхонасидаги такрорий қидирув режа тузилгандан кейин бу эҳтиёж учун машқлар топди. Қайта кўриб чиқиш улардан бирини таклиф қилди, бироқ бу таклифни қабул қилиб бўлмади, шунинг учун у режада йўқ. Таклиф қилинган ва топилган машқларни кўриб чиқинг ва ушбу беморга мосини қўшинг ёки тасдиқлашдан олдин режа бу эҳтиёжга қандай жавоб беришини ҳал қилинг.",
    ),
    "RECONSIDERATION_PROPOSED_ROWS": (
        "Proposed:",
        "Предложено:",
        "Taklif qilingan:",
        "Таклиф қилинган:",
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
        "The AI's answer at one generation step could not be used (it was incomplete, did not follow the required structure, or named items it was never given). No content from that step is shown, and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Ответ ИИ на одном из этапов генерации не удалось использовать (он был неполным, не соответствовал требуемой структуре или ссылался на данные, которые ему не передавались). Содержание этого этапа не показано, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Generatsiyaning bir bosqichida sunʼiy intellekt javobidan foydalanib boʻlmadi (u toʻliq emas edi, talab qilingan tuzilmaga mos kelmadi yoki unga berilmagan maʼlumotlarga havola qildi). Bu bosqich mazmuni koʻrsatilmaydi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Генерациянинг бир босқичида сунъий интеллект жавобидан фойдаланиб бўлмади (у тўлиқ эмас эди, талаб қилинган тузилмага мос келмади ёки унга берилмаган маълумотларга ҳавола қилди). Бу босқич мазмуни кўрсатилмайди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_VERIFICATION_INCOMPLETE": (
        "Independent verification could not confirm enough of the drafted plan to deliver a complete plan. Content that was not verified is withheld, and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Независимая проверка не смогла подтвердить достаточную часть подготовленного плана, чтобы передать его полностью. Неподтверждённое содержание исключено, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Mustaqil tekshiruv tayyorlangan rejaning toʻliq reja sifatida taqdim etish uchun yetarli qismini tasdiqlay olmadi. Tasdiqlanmagan mazmun chiqarib tashlandi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Мустақил текширув тайёрланган режанинг тўлиқ режа сифатида тақдим этиш учун етарли қисмини тасдиқлай олмади. Тасдиқланмаган мазмун чиқариб ташланди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_EVIDENCE_UNAVAILABLE": (
        "No published source found for this case's evidence questions was relevant enough to use, and the AI declined to write a plan without evidence. Nothing in this draft is presented as supported by evidence. Complete the plan yourself or start a new generation.",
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
        "For privacy, generation stopped where information that might identify the patient could not be kept out of what is sent to the AI; nothing further was sent and no plan content is shown. Check the case text for names or identifiers, then complete the plan yourself or start a new generation.",
        "В целях конфиденциальности генерация остановлена там, где сведения, по которым можно идентифицировать пациента, не удалось исключить из данных, передаваемых ИИ; ничего больше не передавалось, содержание плана не показано. Проверьте текст случая на наличие имён и идентификаторов, затем составьте план самостоятельно или запустите новую генерацию.",
        "Maxfiylik uchun bemorni tanitishi mumkin boʻlgan maʼlumotlarni sunʼiy intellektga yuboriladigan maʼlumotlardan chiqarib boʻlmagan joyda generatsiya toʻxtatildi; boshqa hech narsa yuborilmadi va reja mazmuni koʻrsatilmaydi. Holat matnida ismlar yoki identifikatorlar bor-yoʻqligini tekshiring, soʻng rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Махфийлик учун беморни танитиши мумкин бўлган маълумотларни сунъий интеллектга юбориладиган маълумотлардан чиқариб бўлмаган жойда генерация тўхтатилди; бошқа ҳеч нарса юборилмади ва режа мазмуни кўрсатилмайди. Ҳолат матнида исмлар ёки идентификаторлар бор-йўқлигини текширинг, сўнг режани ўзингиз тузинг ёки янги генерацияни бошланг.",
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
        "The case text and attached records together were too long for the AI to read at once. Nothing was removed silently and no plan content is shown. Shorten the case or attach fewer records, then start a new generation, or complete the plan yourself.",
        "Текст случая вместе с приложенными документами оказался слишком длинным, чтобы ИИ прочитал его целиком за один раз. Ничего не удалялось незаметно, содержание плана не показано. Сократите описание случая или приложите меньше документов и запустите новую генерацию либо составьте план самостоятельно.",
        "Holat matni ilova qilingan hujjatlar bilan birga sunʼiy intellekt bir martada oʻqishi uchun juda uzun boʻldi. Hech narsa sezdirmasdan olib tashlanmadi va reja mazmuni koʻrsatilmaydi. Holat matnini qisqartiring yoki kamroq hujjat ilova qilib, yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Ҳолат матни илова қилинган ҳужжатлар билан бирга сунъий интеллект бир мартада ўқиши учун жуда узун бўлди. Ҳеч нарса сездирмасдан олиб ташланмади ва режа мазмуни кўрсатилмайди. Ҳолат матнини қисқартиринг ёки камроқ ҳужжат илова қилиб, янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    "GENERATION_DRAFT_CONTEXT_CAPACITY_AUTHOR": (
        "The case facts, evidence sources and library exercises offered for writing the plan were too large for the AI to handle at once. Nothing was removed silently and no plan content is shown. Shorten the case or attach fewer records, then start a new generation, or complete the plan yourself.",
        "Факты случая, источники доказательств и упражнения библиотеки, переданные для составления плана, оказались слишком объёмными, чтобы ИИ обработал их за один раз. Ничего не удалялось незаметно, содержание плана не показано. Сократите описание случая или приложите меньше документов и запустите новую генерацию либо составьте план самостоятельно.",
        "Rejani tuzish uchun berilgan holat faktlari, dalil manbalari va kutubxona mashqlari sunʼiy intellekt bir martada ishlashi uchun juda katta boʻldi. Hech narsa sezdirmasdan olib tashlanmadi va reja mazmuni koʻrsatilmaydi. Holat matnini qisqartiring yoki kamroq hujjat ilova qilib, yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Режани тузиш учун берилган ҳолат фактлари, далил манбалари ва кутубхона машқлари сунъий интеллект бир мартада ишлаши учун жуда катта бўлди. Ҳеч нарса сездирмасдан олиб ташланмади ва режа мазмуни кўрсатилмайди. Ҳолат матнини қисқартиринг ёки камроқ ҳужжат илова қилиб, янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    "GENERATION_DRAFT_CONTEXT_CAPACITY_VERIFY": (
        "The drafted plan with its sources was too large to be checked independently at once, so it was not verified and is not shown. Nothing was removed silently. Shorten the case or attach fewer records, then start a new generation, or complete the plan yourself.",
        "Подготовленный план вместе с источниками оказался слишком объёмным для независимой проверки за один раз, поэтому он не проверен и не показан. Ничего не удалялось незаметно. Сократите описание случая или приложите меньше документов и запустите новую генерацию либо составьте план самостоятельно.",
        "Tayyorlangan reja manbalari bilan birga bir martada mustaqil tekshirish uchun juda katta boʻldi, shuning uchun u tekshirilmadi va koʻrsatilmaydi. Hech narsa sezdirmasdan olib tashlanmadi. Holat matnini qisqartiring yoki kamroq hujjat ilova qilib, yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Тайёрланган режа манбалари билан бирга бир мартада мустақил текшириш учун жуда катта бўлди, шунинг учун у текширилмади ва кўрсатилмайди. Ҳеч нарса сездирмасдан олиб ташланмади. Ҳолат матнини қисқартиринг ёки камроқ ҳужжат илова қилиб, янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    # No AI request was made: the exercise-library search refused the query under the configured
    # embedding model's input contract (registry_retrieval). Never told as an AI context overflow.
    "GENERATION_DRAFT_REGISTRY_CONTEXT_UNSUPPORTED": (
        "The exercise library could not be searched for this case, so no plan was drafted. The AI was not started and nothing was charged. Start a new generation or complete the plan yourself.",
        "Для этого случая не удалось выполнить поиск по библиотеке упражнений, поэтому план не составлен. ИИ не запускался, оплаты не было. Запустите новую генерацию или составьте план самостоятельно.",
        "Bu holat uchun mashqlar kutubxonasini qidirib boʻlmadi, shuning uchun reja tuzilmadi. Sunʼiy intellekt ishga tushirilmadi va hech qanday toʻlov olinmadi. Yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Бу ҳолат учун машқлар кутубхонасини қидириб бўлмади, шунинг учун режа тузилмади. Сунъий интеллект ишга туширилмади ва ҳеч қандай тўлов олинмади. Янги генерацияни бошланг ёки режани ўзингиз тузинг.",
    ),
    "GENERATION_DRAFT_OUTPUT_LIMIT": (
        "The AI's answer was too long and was cut off before it was complete, so that step produced no usable content and none is shown. This is a technical limit, not a clinical decision. Complete the plan yourself or start a new generation.",
        "Ответ ИИ оказался слишком длинным и был прерван до завершения, поэтому этот этап не дал пригодного содержания и оно не показано. Это техническое ограничение, а не клиническое решение. Составьте план самостоятельно или запустите новую генерацию.",
        "Sunʼiy intellekt javobi juda uzun boʻlib, tugallanmasdan uzildi, shuning uchun bu bosqich yaroqli mazmun bermadi va u koʻrsatilmaydi. Bu klinik qaror emas, texnik cheklov. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Сунъий интеллект жавоби жуда узун бўлиб, тугалланмасдан узилди, шунинг учун бу босқич яроқли мазмун бермади ва у кўрсатилмайди. Бу клиник қарор эмас, техник чеклов. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_SPEND_AUTHORIZATION": (
        "This step was not sent to the AI service: the shared AI spend authorization of this environment was not available at the moment of the request, so no AI answer was bought for it. What was not verified is withheld and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation later.",
        "Этот шаг не был отправлен в сервис ИИ: общая авторизация расходов на ИИ в этой среде была недоступна в момент запроса, поэтому ответ ИИ для него не покупался. Непроверенное содержание исключено, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию позже.",
        "Bu bosqich sunʼiy intellekt xizmatiga yuborilmadi: ushbu muhitdagi sunʼiy intellekt xarajatlari uchun umumiy ruxsat soʻrov paytida mavjud emas edi, shuning uchun u uchun sunʼiy intellekt javobi sotib olinmadi. Tekshirilmagan mazmun chiqarib tashlandi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki keyinroq yangi generatsiyani boshlang.",
        "Бу босқич сунъий интеллект хизматига юборилмади: ушбу муҳитдаги сунъий интеллект харажатлари учун умумий рухсат сўров пайтида мавжуд эмас эди, шунинг учун у учун сунъий интеллект жавоби сотиб олинмади. Текширилмаган мазмун чиқариб ташланди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки кейинроқ янги генерацияни бошланг.",
    ),
    "GENERATION_DRAFT_JOB_LIMIT": (
        "This generation reached its processing limit (the time, the AI work or the cost reserved for one plan) before a verified plan was ready. What was not verified is withheld and nothing in this draft is presented as verified. Complete the plan yourself or start a new generation.",
        "Генерация достигла своего предела обработки (времени, объёма работы ИИ или стоимости, отведённых на один план) до того, как проверенный план был готов. Непроверенное содержание исключено, и ничто в этом черновике не представлено как проверенное. Составьте план самостоятельно или запустите новую генерацию.",
        "Generatsiya tekshirilgan reja tayyor boʻlishidan oldin oʻz ishlov berish chegarasiga (vaqt, sunʼiy intellekt ishi hajmi yoki bitta reja uchun ajratilgan xarajat) yetdi. Tekshirilmagan mazmun chiqarib tashlandi va ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Генерация текширилган режа тайёр бўлишидан олдин ўз ишлов бериш чегарасига (вақт, сунъий интеллект иши ҳажми ёки битта режа учун ажратилган харажат) етди. Текширилмаган мазмун чиқариб ташланди ва ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Режани ўзингиз тузинг ёки янги генерацияни бошланг.",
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
        "Generation was held because a service it depends on (the AI service or a required data source) did not respond; the time reserved for this plan ran out while it waited. This is a technical interruption, not a finding about the patient or the case. Nothing unverified is shown. Start a new generation when the service is available again, or complete the plan yourself.",
        "Генерация была приостановлена, потому что сервис, от которого она зависит (сервис ИИ или необходимый источник данных), не отвечал; время, отведённое на план, истекло во время ожидания. Это технический сбой, а не вывод о пациенте или о случае. Непроверенное содержание не показано. Запустите новую генерацию, когда сервис снова станет доступен, либо составьте план самостоятельно.",
        "Generatsiya toʻxtatib turildi, chunki u bogʻliq boʻlgan xizmat (sunʼiy intellekt xizmati yoki zarur maʼlumot manbasi) javob bermadi; reja uchun ajratilgan vaqt kutish davomida tugadi. Bu bemor yoki holat haqidagi xulosa emas, balki texnik uzilish. Tekshirilmagan hech narsa koʻrsatilmaydi. Xizmat yana ishlay boshlaganda yangi generatsiyani boshlang yoki rejani oʻzingiz tuzing.",
        "Генерация тўхтатиб турилди, чунки у боғлиқ бўлган хизмат (сунъий интеллект хизмати ёки зарур маълумот манбаси) жавоб бермади; режа учун ажратилган вақт кутиш давомида тугади. Бу бемор ёки ҳолат ҳақидаги хулоса эмас, балки техник узилиш. Текширилмаган ҳеч нарса кўрсатилмайди. Хизмат яна ишлай бошлаганда янги генерацияни бошланг ёки режани ўзингиз тузинг.",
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
    "EVIDENCE_REVIEW_LIMITED": (
        "The evidence budget for this plan ended before every retrieved record was read; the sources left out or shortened are listed in the evidence review.",
        "Бюджет доказательств для этого плана закончился раньше, чем были прочитаны все найденные записи; пропущенные или сокращённые источники перечислены в обзоре доказательств.",
        "Ushbu reja uchun dalillar byudjeti barcha topilgan yozuvlar oʻqilishidan oldin tugadi; chiqarib qoldirilgan yoki qisqartirilgan manbalar dalillar sharhida keltirilgan.",
        "Ушбу режа учун далиллар бюджети барча топилган ёзувлар ўқилишидан олдин тугади; чиқариб қолдирилган ёки қисқартирилган манбалар далиллар шарҳида келтирилган.",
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
    "SAFETY_DOMAIN_LABEL_READ_ONLY": (
        "The assessment marked these safety domains as relevant to this case but asked no evidence question for them, so the literature was not searched. The regulatory labels of the record's current medicines were requested instead; decide these areas before approval.",
        "В оценке эти области безопасности отмечены как относящиеся к случаю, но вопрос для поиска доказательств по ним не задан, поэтому литература не искалась. Вместо этого запрошены официальные инструкции текущих препаратов пациента; решите эти вопросы перед утверждением.",
        "Baholashda bu xavfsizlik sohalari ushbu holatga tegishli deb belgilangan, lekin ular boʻyicha dalil soʻrovi berilmagan, shuning uchun adabiyot qidirilmadi. Buning oʻrniga bemorning hozirgi dorilari rasmiy yoʻriqnomalari soʻraldi; tasdiqlashdan oldin bu masalalarni hal qiling.",
        "Баҳолашда бу хавфсизлик соҳалари ушбу ҳолатга тегишли деб белгиланган, лекин улар бўйича далил сўрови берилмаган, шунинг учун адабиёт қидирилмади. Бунинг ўрнига беморнинг ҳозирги дорилари расмий йўриқномалари сўралди; тасдиқлашдан олдин бу масалаларни ҳал қилинг.",
    ),
    "SAFETY_DOMAIN_QUESTIONS_MERGED": (
        "One evidence question per relevant safety domain was searched; further questions for the same domain were not searched.",
        "По каждой относящейся к случаю области безопасности выполнен поиск по одному вопросу; дополнительные вопросы по той же области не искались.",
        "Har bir tegishli xavfsizlik sohasi boʻyicha bitta dalil soʻrovi qidirildi; shu soha boʻyicha qoʻshimcha soʻrovlar qidirilmadi.",
        "Ҳар бир тегишли хавфсизлик соҳаси бўйича битта далил сўрови қидирилди; шу соҳа бўйича қўшимча сўровлар қидирилмади.",
    ),
    # R28: a relevant, searched safety domain no delivered content addresses (safety_domains).
    "SAFETY_DOMAIN_NOT_ADDRESSED": (
        "The assessment marked these safety domains as relevant to this patient and evidence was searched for them, but no content of the plan addresses them. Nothing was added; decide what the plan should state for each before approval.",
        "В оценке эти области безопасности отмечены как относящиеся к этому пациенту, и по ним искались доказательства, но ни одна часть плана их не охватывает. Ничего не добавлено; перед утверждением решите, что план должен указать по каждой из них.",
        "Baholashda bu xavfsizlik sohalari ushbu bemorga tegishli deb belgilangan va ular boʻyicha dalillar qidirilgan, lekin rejaning hech bir qismi ularni qamrab olmaydi. Hech narsa qoʻshilmadi; tasdiqlashdan oldin reja ularning har biri boʻyicha nimani koʻrsatishi kerakligini hal qiling.",
        "Баҳолашда бу хавфсизлик соҳалари ушбу беморга тегишли деб белгиланган ва улар бўйича далиллар қидирилган, лекин режанинг ҳеч бир қисми уларни қамраб олмайди. Ҳеч нарса қўшилмади; тасдиқлашдан олдин режа уларнинг ҳар бири бўйича нимани кўрсатиши кераклигини ҳал қилинг.",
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
    # R5: a model string that may name a person the record does not hold, withheld whole; the answer is kept.
    "GENERATED_PERSON_TEXT_WITHHELD": (
        "Text the AI wrote may have named a person who is not in the patient's record; that text was removed before anything else read or sent it, and the rest of the plan was kept. Complete the affected field yourself if it is needed.",
        "Текст, написанный ИИ, мог содержать имя человека, которого нет в записи пациента; этот текст был удалён до любого дальнейшего чтения или передачи, остальная часть плана сохранена. При необходимости заполните соответствующее поле самостоятельно.",
        "Sunʼiy intellekt yozgan matnda bemor yozuvida boʻlmagan shaxsning ismi boʻlishi mumkin edi; bu matn keyingi har qanday oʻqish yoki yuborishdan oldin olib tashlandi, rejaning qolgan qismi saqlandi. Zarur boʻlsa, tegishli maydonni oʻzingiz toʻldiring.",
        "Сунъий интеллект ёзган матнда бемор ёзувида бўлмаган шахснинг исми бўлиши мумкин эди; бу матн кейинги ҳар қандай ўқиш ёки юборишдан олдин олиб ташланди, режанинг қолган қисми сақланди. Зарур бўлса, тегишли майдонни ўзингиз тўлдиринг.",
    ),
    # R5 (b): text the AI wrote in a safety-critical field, withheld as a possible person: one decision of the doctor.
    "GENERATED_SAFETY_TEXT_WITHHELD": (
        "Text the AI wrote in a safety field may name a person who is not in the patient's record, so it was withheld before anything else read or sent it. Its original wording is shown here to you only: restore it by editing the field, or keep it withheld, and record your decision before approval.",
        "Текст, написанный ИИ в поле безопасности, может содержать имя человека, которого нет в записи пациента, поэтому он был скрыт до любого дальнейшего чтения или передачи. Исходная формулировка показана здесь только вам: восстановите её, отредактировав поле, или оставьте скрытой и зафиксируйте своё решение до утверждения.",
        "Sunʼiy intellekt xavfsizlik maydoniga yozgan matnda bemor yozuvida boʻlmagan shaxsning ismi boʻlishi mumkin, shuning uchun u keyingi har qanday oʻqish yoki yuborishdan oldin yashirildi. Asl matn bu yerda faqat sizga koʻrsatiladi: maydonni tahrirlab uni tiklang yoki yashirin qoldiring va tasdiqlashdan oldin qaroringizni qayd eting.",
        "Сунъий интеллект хавфсизлик майдонига ёзган матнда бемор ёзувида бўлмаган шахснинг исми бўлиши мумкин, шунинг учун у кейинги ҳар қандай ўқиш ёки юборишдан олдин яширилди. Асл матн бу ерда фақат сизга кўрсатилади: майдонни таҳрирлаб уни тикланг ёки яширин қолдиринг ва тасдиқлашдан олдин қарорингизни қайд этинг.",
    ),
    # R5 (b), (c): the label before the withheld wording itself, in the clinic's own read of the finding.
    "GENERATED_TEXT_WITHHELD_QUOTED": (
        "Withheld wording, shown to you only:",
        "Скрытая формулировка, видна только вам:",
        "Yashirilgan matn, faqat sizga koʻrinadi:",
        "Яширилган матн, фақат сизга кўринади:",
    ),
    # R6, Fable Q4: a medication row identified by the record's reading of the case's written name (no decision).
    "MEDICATION_IDENTIFIED_BY_READING": (
        "Identified from the record's reading: «{literal}» → «{read_name}» (the same medicine name in another script or spelling).",
        "Определено по прочтению записи: «{literal}» → «{read_name}» (то же название лекарства в другой графике или написании).",
        "Yozuvning oʻqilishi boʻyicha aniqlandi: «{literal}» → «{read_name}» (dori nomining boshqa yozuv yoki imlodagi shakli).",
        "Ёзувнинг ўқилиши бўйича аниқланди: «{literal}» → «{read_name}» (дори номининг бошқа ёзув ёки имлодаги шакли).",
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
        "An AI step of this generation failed or ran out of time before a verified plan was ready. Nothing in this draft is presented as verified. Retry the generation, complete the plan yourself or start a new generation.",
        "Один из этапов работы ИИ в этой генерации завершился ошибкой или не уложился во время до того, как проверенный план был готов. Ничто в этом черновике не представлено как проверенное. Повторите генерацию, составьте план самостоятельно или запустите новую генерацию.",
        "Ushbu generatsiyadagi sunʼiy intellekt bosqichlaridan biri tekshirilgan reja tayyor boʻlishidan oldin xato bilan tugadi yoki vaqti tugadi. Ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi. Generatsiyani takrorlang, rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.",
        "Ушбу генерациядаги сунъий интеллект босқичларидан бири текширилган режа тайёр бўлишидан олдин хато билан тугади ёки вақти тугади. Ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди. Генерацияни такрорланг, режани ўзингиз тузинг ёки янги генерацияни бошланг.",
    ),
    # Fable Q2 (2026-11-13): the same cause on a draft that keeps the phases a degenerate AUTHOR stream completed
    # (receipt "partial_draft", doctor_draft.salvaged_draft_findings names the phases and the missing sections).
    "AI_REQUEST_FAILED_REASON_PARTIAL_DRAFT": (
        "An AI step of this generation failed or ran out of time before a verified plan was ready. The plan phases it had completed were kept in this draft as unverified proposals; the sections it did not complete are named in the review. Nothing in this draft is presented as verified, and it cannot be approved as it is. Retry the generation, start a new generation, or discard the unverified proposals and write the plan yourself.",
        "Один из этапов работы ИИ в этой генерации завершился ошибкой или не уложился во время до того, как проверенный план был готов. Завершённые им фазы плана были сохранены в этом черновике как непроверенные предложения; незавершённые разделы перечислены в обзоре. Ничто в этом черновике не представлено как проверенное, и утвердить его в таком виде нельзя. Повторите генерацию, запустите новую генерацию или удалите непроверенные предложения и составьте план самостоятельно.",
        "Ushbu generatsiyadagi sunʼiy intellekt bosqichlaridan biri tekshirilgan reja tayyor boʻlishidan oldin xato bilan tugadi yoki vaqti tugadi. U yakunlagan reja bosqichlari ushbu qoralamada tekshirilmagan takliflar sifatida saqlangan; yakunlanmagan boʻlimlar koʻrib chiqishda sanab oʻtilgan. Ushbu qoralamadagi hech narsa tekshirilgan deb koʻrsatilmaydi va uni bu holatda tasdiqlab boʻlmaydi. Generatsiyani takrorlang, yangi generatsiyani boshlang yoki tekshirilmagan takliflarni oʻchirib, rejani oʻzingiz tuzing.",
        "Ушбу генерациядаги сунъий интеллект босқичларидан бири текширилган режа тайёр бўлишидан олдин хато билан тугади ёки вақти тугади. У якунлаган режа босқичлари ушбу қораламада текширилмаган таклифлар сифатида сақланган; якунланмаган бўлимлар кўриб чиқишда санаб ўтилган. Ушбу қораламадаги ҳеч нарса текширилган деб кўрсатилмайди ва уни бу ҳолатда тасдиқлаб бўлмайди. Генерацияни такрорланг, янги генерацияни бошланг ёки текширилмаган таклифларни ўчириб, режани ўзингиз тузинг.",
    ),
    "PARTIAL_DRAFT_PHASE_KEPT": (
        "The AI completed this phase before it stopped. It was kept in this draft as an unverified proposal and cannot be approved as it is.",
        "ИИ завершил эту фазу до остановки. Она была сохранена в черновике как непроверенное предложение, и утвердить её в таком виде нельзя.",
        "Sunʼiy intellekt bu bosqichni toʻxtashidan oldin yakunlagan. U qoralamada tekshirilmagan taklif sifatida saqlangan va uni bu holatda tasdiqlab boʻlmaydi.",
        "Сунъий интеллект бу босқични тўхташидан олдин якунлаган. У қораламада текширилмаган таклиф сифатида сақланган ва уни бу ҳолатда тасдиқлаб бўлмайди.",
    ),
    "PARTIAL_DRAFT_SECTION_NOT_WRITTEN": (
        "This draft does not contain this section: the AI stopped before the plan was complete, and nothing was filled in for it.",
        "В этом черновике нет этого раздела: ИИ остановился до того, как план был готов, и раздел ничем не заполнен.",
        "Ushbu qoralamada bu boʻlim yoʻq: sunʼiy intellekt reja tayyor boʻlishidan oldin toʻxtadi va boʻlim hech narsa bilan toʻldirilmagan.",
        "Ушбу қораламада бу бўлим йўқ: сунъий интеллект режа тайёр бўлишидан олдин тўхтади ва бўлим ҳеч нарса билан тўлдирилмаган.",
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
        "External evidence for «{domain}» was not obtained: this service is not authorized to use the source {source} (permission required). The plan was generated without it; content in this area is limited to the case, the exercise library and the other sources. Clinician must verify this area before release.",
        "Внешние доказательные данные по разделу «{domain}» не получены: у сервиса нет разрешения на использование источника {source} (требуется разрешение). План составлен без них; содержание этого раздела ограничено данными случая, библиотекой упражнений и другими источниками. Перед выдачей плана врач должен проверить этот раздел.",
        "«{domain}» boʻyicha tashqi dalillar olinmadi: xizmatga {source} manbasidan foydalanishga ruxsat berilmagan (ruxsat talab qilinadi). Reja ularsiz tuzildi; bu boʻlimdagi mazmun holat ma’lumotlari, mashqlar kutubxonasi va boshqa manbalar bilan cheklangan. Rejani berishdan oldin shifokor bu boʻlimni tekshirishi shart.",
        "«{domain}» бўйича ташқи далиллар олинмади: хизматга {source} манбасидан фойдаланишга рухсат берилмаган (рухсат талаб қилинади). Режа уларсиз тузилди; бу бўлимдаги мазмун ҳолат маълумотлари, машқлар кутубхонаси ва бошқа манбалар билан чекланган. Режани беришдан олдин шифокор бу бўлимни текшириши шарт.",
    ),
    "source_unavailable": (
        "External evidence for «{domain}» was not obtained: the source {source} was unavailable. The plan was generated without it; content in this area is limited to the case, the exercise library and the other sources. Clinician must verify this area before release.",
        "Внешние доказательные данные по разделу «{domain}» не получены: источник {source} был недоступен. План составлен без них; содержание этого раздела ограничено данными случая, библиотекой упражнений и другими источниками. Перед выдачей плана врач должен проверить этот раздел.",
        "«{domain}» boʻyicha tashqi dalillar olinmadi: {source} manbasiga ulanib boʻlmadi. Reja ularsiz tuzildi; bu boʻlimdagi mazmun holat ma’lumotlari, mashqlar kutubxonasi va boshqa manbalar bilan cheklangan. Rejani berishdan oldin shifokor bu boʻlimni tekshirishi shart.",
        "«{domain}» бўйича ташқи далиллар олинмади: {source} манбасига уланиб бўлмади. Режа уларсиз тузилди; бу бўлимдаги мазмун ҳолат маълумотлари, машқлар кутубхонаси ва бошқа манбалар билан чекланган. Режани беришдан олдин шифокор бу бўлимни текшириши шарт.",
    ),
    "timeout": (
        "External evidence for «{domain}» was not obtained: the source {source} did not answer within the evidence time limit. The plan was generated without it; content in this area is limited to the case, the exercise library and the other sources. Clinician must verify this area before release.",
        "Внешние доказательные данные по разделу «{domain}» не получены: источник {source} не ответил в отведённое для поиска доказательств время. План составлен без них; содержание этого раздела ограничено данными случая, библиотекой упражнений и другими источниками. Перед выдачей плана врач должен проверить этот раздел.",
        "«{domain}» boʻyicha tashqi dalillar olinmadi: {source} manbasi dalillarni izlash uchun ajratilgan vaqt ichida javob bermadi. Reja ularsiz tuzildi; bu boʻlimdagi mazmun holat ma’lumotlari, mashqlar kutubxonasi va boshqa manbalar bilan cheklangan. Rejani berishdan oldin shifokor bu boʻlimni tekshirishi shart.",
        "«{domain}» бўйича ташқи далиллар олинмади: {source} манбаси далилларни излаш учун ажратилган вақт ичида жавоб бермади. Режа уларсиз тузилди; бу бўлимдаги мазмун ҳолат маълумотлари, машқлар кутубхонаси ва бошқа манбалар билан чекланган. Режани беришдан олдин шифокор бу бўлимни текшириши шарт.",
    ),
}
_GAP_TEXT["label_read_partial"] = (
    "The regulatory label for «{domain}» was read in part: {source} holds more records than were read, and none of those read was usable. The plan was generated without it, and this is not a finding that no label exists. Clinician must verify this area before release.",
    "Инструкция по разделу «{domain}» прочитана не полностью: {source} содержит больше записей, чем было прочитано, и среди прочитанных нет подходящей. План составлен без неё; это не означает, что инструкции не существует. Перед выдачей плана врач должен проверить этот раздел.",
    "«{domain}» boʻyicha dori yoʻriqnomasi qisman oʻqildi: {source} manbasida oʻqilganidan koʻproq yozuv bor, oʻqilganlar orasida mosi yoʻq. Reja usiz tuzildi; bu yoʻriqnoma mavjud emas degani emas. Rejani berishdan oldin shifokor bu boʻlimni tekshirishi shart.",
    "«{domain}» бўйича дори йўриқномаси қисман ўқилди: {source} манбасида ўқилганидан кўпроқ ёзув бор, ўқилганлар орасида моси йўқ. Режа усиз тузилди; бу йўриқнома мавжуд эмас дегани эмас. Режани беришдан олдин шифокор бу бўлимни текшириши шарт.",
)
# The evidence domains a gap can name (safety_domains.SAFETY_DOMAINS, the
# retraction check, and any other question as "evidence question").
_GAP_DOMAIN = {
    "interactions": ("drug interactions", "лекарственные взаимодействия", "dorilarning oʻzaro ta’siri", "дориларнинг ўзаро таъсири"),
    "medication_precautions": ("medication precautions", "меры предосторожности при приёме лекарств", "dorilar bilan bogʻliq ehtiyot choralari", "дорилар билан боғлиқ эҳтиёт чоралари"),
    "diet": ("diet", "питание", "ovqatlanish", "овқатланиш"),
    "supplements": ("supplements", "добавки", "qoʻshimchalar", "қўшимчалар"),
    "contraindications": ("contraindications", "противопоказания", "qarshi koʻrsatmalar", "қарши кўрсатмалар"),
    "adverse_events": ("adverse events", "нежелательные явления", "nojoʻya hodisalar", "ножўя ҳодисалар"),
    "red_flags_escalation": ("red flags and escalation", "тревожные признаки и эскалация", "xavfli belgilar va yuqori bosqichga yoʻnaltirish", "хавфли белгилар ва юқори босқичга йўналтириш"),
    "stop_criteria": ("stopping signs", "критерии прекращения", "toʻxtatish mezonlari", "тўхтатиш мезонлари"),
    "monitoring": ("monitoring", "мониторинг", "kuzatuv", "кузатув"),
    "progression_limits": ("progression limits", "ограничения прогрессии", "bosqichma-bosqich oshirish chegaralari", "босқичма-босқич ошириш чегаралари"),
    "return_to_activity": ("return to activity", "возвращение к активности", "faollikka qaytish", "фаолликка қайтиш"),
    "programme_dose": ("programme dose and duration", "дозировка и продолжительность программы", "dastur dozasi va davomiyligi", "дастур дозаси ва давомийлиги"),
    "retraction_status": ("source retraction status", "статус отзыва источников", "manbalarning qaytarib olinganlik holati", "манбаларнинг қайтариб олинганлик ҳолати"),
    "": ("evidence question", "вопрос доказательной базы", "dalil savoli", "далил саволи"),
}
_GAP_SOURCE = {
    "openfda_drug_label": ("openFDA (drug labels)", "openFDA (инструкции к препаратам)", "openFDA (dori yoʻriqnomalari)", "openFDA (дори йўриқномалари)"),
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


def _confirmed_review_translation(artifact: object, english: str, language: str) -> str | None:
    """The review presentation's CONFIRMED translation of exactly this English sentence, or None.

    Matched by the sentence's own identity (disclosure / requirement id whose English row text is
    `english`); a held or unconfirmed sentence is never used."""
    if not isinstance(artifact, dict):
        return None
    review = ((artifact.get("plan_presentations") or {}).get("review") or {})
    languages = review.get("languages") if isinstance(review, dict) else None
    if not isinstance(languages, dict):
        return None
    target = languages.get(language) or languages.get(str(language).lower()) or {}
    if not isinstance(target, dict) or target.get("state") != "READY":
        return None
    held = set((target.get("held_paths") or {}).keys()) if isinstance(target.get("held_paths"), dict) else set()
    translated = target.get("text_by_disclosure")
    if not isinstance(translated, dict):
        return None
    # The English source of a review sentence is its disclosure's own record (disclosure_provenance).
    for item in artifact.get("disclosure_provenance") or ():
        if not isinstance(item, dict) or str(item.get("text") or "").strip() != english:
            continue
        if (item.get("grounding") or {}).get("state") not in (None, "SUPPORTED"):
            continue  # language attestation cannot establish source truth
        key = item.get("disclosure_id")
        value = translated.get(key)
        if key not in held and isinstance(value, str) and value.strip():
            return value.strip()
    return None


def untyped_finding_detail(english: str, language: str | None, artifact: object) -> str:
    """A finding's text when its kind has no typed sentence: the CONFIRMED translation of the same
    sentence, else a labelled English quote in the reader's language - never silent English."""
    if not language or language == "en" or not english:
        return english
    confirmed = _confirmed_review_translation(artifact, english, language)
    if confirmed:
        return confirmed
    lead = review_detail("FINDING_DETAIL_IN_ENGLISH", language)
    return f"{lead} «{english}»" if lead else english


def quoted_sentences(sentences: Any, language: str | None, artifact: object) -> str:
    """Stored English sentences a typed finding quotes to the doctor, each marked as a quotation in the reader's
    language (`untyped_finding_detail`): never presented as a translation, never dropped."""
    return " ".join(untyped_finding_detail(text, language, artifact) for text in sentences or [] if text)




# RC-36 (live preview 2026-11-13, job 6d22f184): a draft that KEEPS the AI's authored plan as unverified
# proposals is told why the step stopped (the cause's reviewed first sentence, its holding claim trimmed) and
# what the draft holds - never the empty draft's sentence. Read by finding_detail for the receipt
# doctor_draft.KEPT_DRAFT; the empty-draft sentences above are unchanged.
# RC-46: the ways forward are the fence's own (RC-40: discard, or a new generation), as in the partial-draft sentence;
# never "review and edit the proposals" - no edit makes them approvable, and the discard resets their sections.
_KEPT_DRAFT_TEXT: dict[str, tuple[str, str, str, str]] = {
    "GENERATION_DRAFT_KEPT_PROPOSALS": ('The plan the AI drafted is kept in this draft as unverified proposals, each marked where it is; nothing in it is presented as verified and it cannot be approved as it is. Discard the proposals and write the plan yourself, or start a new generation.', 'Подготовленный ИИ план сохранён в этом черновике как непроверенные предложения, каждое отмечено на своём месте; ничто в нём не представлено как проверенное, и утвердить его в таком виде нельзя. Удалите предложения и составьте план самостоятельно или запустите новую генерацию.', 'Sunʼiy intellekt tayyorlagan reja ushbu qoralamada tekshirilmagan takliflar sifatida saqlangan, har biri oʻz joyida belgilangan; undagi hech narsa tekshirilgan deb koʻrsatilmaydi va uni bu holatda tasdiqlab boʻlmaydi. Takliflarni oʻchirib, rejani oʻzingiz tuzing yoki yangi generatsiyani boshlang.', 'Сунъий интеллект тайёрлаган режа ушбу қораламада текширилмаган таклифлар сифатида сақланган, ҳар бири ўз жойида белгиланган; ундаги ҳеч нарса текширилган деб кўрсатилмайди ва уни бу ҳолатда тасдиқлаб бўлмайди. Таклифларни ўчириб, режани ўзингиз тузинг ёки янги генерацияни бошланг.'),
    "GENERATION_DRAFT_AI_REQUEST_FAILED_WHY": ('An AI step of this generation failed or ran out of time before a verified plan was ready.', 'Один из этапов работы ИИ в этой генерации завершился ошибкой или не уложился во время до того, как проверенный план был готов.', 'Ushbu generatsiyadagi sunʼiy intellekt bosqichlaridan biri tekshirilgan reja tayyor boʻlishidan oldin xato bilan tugadi yoki vaqti tugadi.', 'Ушбу генерациядаги сунъий интеллект босқичларидан бири текширилган режа тайёр бўлишидан олдин хато билан тугади ёки вақти тугади.'),
    "GENERATION_DRAFT_CLINICAL_QUESTION_WHY": ('The AI raised a clinical question that needs your decision before the plan can be used; the question is listed with this draft.', 'ИИ поставил клинический вопрос, требующий вашего решения до использования плана; вопрос приведён в этом черновике.', 'Sunʼiy intellekt rejadan foydalanishdan oldin sizning qaroringizni talab qiladigan klinik savol qoʻydi; savol ushbu qoralamada keltirilgan.', 'Сунъий интеллект режадан фойдаланишдан олдин сизнинг қарорингизни талаб қиладиган клиник савол қўйди; савол ушбу қораламада келтирилган.'),
    "GENERATION_DRAFT_CONTEXT_CAPACITY_VERIFY_WHY": ('The drafted plan with its sources was too large to be checked independently at once, so it was not verified.', 'Подготовленный план вместе с источниками оказался слишком объёмным для независимой проверки за один раз, поэтому он не проверен.', 'Tayyorlangan reja manbalari bilan birga bir martada mustaqil tekshirish uchun juda katta boʻldi, shuning uchun u tekshirilmadi.', 'Тайёрланган режа манбалари билан бирга бир мартада мустақил текшириш учун жуда катта бўлди, шунинг учун у текширилмади.'),
    "GENERATION_DRAFT_JOB_LIMIT_WHY": ('This generation reached its processing limit (the time, the AI work or the cost reserved for one plan) before a verified plan was ready.', 'Генерация достигла своего предела обработки (времени, объёма работы ИИ или стоимости, отведённых на один план) до того, как проверенный план был готов.', 'Generatsiya tekshirilgan reja tayyor boʻlishidan oldin oʻz ishlov berish chegarasiga (vaqt, sunʼiy intellekt ishi hajmi yoki bitta reja uchun ajratilgan xarajat) yetdi.', 'Генерация текширилган режа тайёр бўлишидан олдин ўз ишлов бериш чегарасига (вақт, сунъий интеллект иши ҳажми ёки битта режа учун ажратилган харажат) етди.'),
    "GENERATION_DRAFT_MODEL_OUTPUT_UNUSABLE_WHY": ("The AI's answer at one generation step could not be used (it was incomplete, did not follow the required structure, or named items it was never given).", 'Ответ ИИ на одном из этапов генерации не удалось использовать (он был неполным, не соответствовал требуемой структуре или ссылался на данные, которые ему не передавались).', 'Generatsiyaning bir bosqichida sunʼiy intellekt javobidan foydalanib boʻlmadi (u toʻliq emas edi, talab qilingan tuzilmaga mos kelmadi yoki unga berilmagan maʼlumotlarga havola qildi).', 'Генерациянинг бир босқичида сунъий интеллект жавобидан фойдаланиб бўлмади (у тўлиқ эмас эди, талаб қилинган тузилмага мос келмади ёки унга берилмаган маълумотларга ҳавола қилди).'),
    "GENERATION_DRAFT_OUTPUT_LIMIT_WHY": ("The AI's answer was too long and was cut off before it was complete, so that step produced no usable content.", 'Ответ ИИ оказался слишком длинным и был прерван до завершения, поэтому этот этап не дал пригодного содержания.', 'Sunʼiy intellekt javobi juda uzun boʻlib, tugallanmasdan uzildi, shuning uchun bu bosqich yaroqli mazmun bermadi.', 'Сунъий интеллект жавоби жуда узун бўлиб, тугалланмасдан узилди, шунинг учун бу босқич яроқли мазмун бермади.'),
    "GENERATION_DRAFT_REGISTRY_BINDING_WHY": ("The plan could not be bound to the internal exercise library (an exercise had no reviewed library entry or translation for this plan's language).", 'План не удалось связать с внутренней библиотекой упражнений (для упражнения нет проверенной записи библиотеки или перевода на язык плана).', 'Rejani ichki mashqlar kutubxonasiga bogʻlab boʻlmadi (mashq uchun kutubxonada ushbu reja tilida tekshirilgan yozuv yoki tarjima yoʻq).', 'Режани ички машқлар кутубхонасига боғлаб бўлмади (машқ учун кутубхонада ушбу режа тилида текширилган ёзув ёки таржима йўқ).'),
    "GENERATION_DRAFT_SERVICE_FAULT_WHY": ('A technical fault in the generation service stopped this generation before a verified plan was ready; the operator has been alerted.', 'Техническая неисправность сервиса генерации остановила генерацию до того, как проверенный план был готов; оператор уведомлён.', 'Generatsiya xizmatidagi texnik nosozlik tekshirilgan reja tayyor boʻlishidan oldin generatsiyani toʻxtatdi; operatorga xabar berildi.', 'Генерация хизматидаги техник носозлик текширилган режа тайёр бўлишидан олдин генерацияни тўхтатди; операторга хабар берилди.'),
    "GENERATION_DRAFT_SERVICE_UNAVAILABLE_WHY": ('Generation was held because a service it depends on (the AI service or a required data source) did not respond; the time reserved for this plan ran out while it waited. This is a technical interruption, not a finding about the patient or the case.', 'Генерация была приостановлена, потому что сервис, от которого она зависит (сервис ИИ или необходимый источник данных), не отвечал; время, отведённое на план, истекло во время ожидания. Это технический сбой, а не вывод о пациенте или о случае.', 'Generatsiya toʻxtatib turildi, chunki u bogʻliq boʻlgan xizmat (sunʼiy intellekt xizmati yoki zarur maʼlumot manbasi) javob bermadi; reja uchun ajratilgan vaqt kutish davomida tugadi. Bu bemor yoki holat haqidagi xulosa emas, balki texnik uzilish.', 'Генерация тўхтатиб турилди, чунки у боғлиқ бўлган хизмат (сунъий интеллект хизмати ёки зарур маълумот манбаси) жавоб бермади; режа учун ажратилган вақт кутиш давомида тугади. Бу бемор ёки ҳолат ҳақидаги хулоса эмас, балки техник узилиш.'),
    "GENERATION_DRAFT_SPEND_AUTHORIZATION_WHY": ('This step was not sent to the AI service: the shared AI spend authorization of this environment was not available at the moment of the request, so no AI answer was bought for it.', 'Этот шаг не был отправлен в сервис ИИ: общая авторизация расходов на ИИ в этой среде была недоступна в момент запроса, поэтому ответ ИИ для него не покупался.', 'Bu bosqich sunʼiy intellekt xizmatiga yuborilmadi: ushbu muhitdagi sunʼiy intellekt xarajatlari uchun umumiy ruxsat soʻrov paytida mavjud emas edi, shuning uchun u uchun sunʼiy intellekt javobi sotib olinmadi.', 'Бу босқич сунъий интеллект хизматига юборилмади: ушбу муҳитдаги сунъий интеллект харажатлари учун умумий рухсат сўров пайтида мавжуд эмас эди, шунинг учун у учун сунъий интеллект жавоби сотиб олинмади.'),
    "GENERATION_DRAFT_VERIFICATION_INCOMPLETE_WHY": ('Independent verification could not confirm enough of the drafted plan to deliver a complete plan.', 'Независимая проверка не смогла подтвердить достаточную часть подготовленного плана, чтобы передать его полностью.', 'Mustaqil tekshiruv tayyorlangan rejaning toʻliq reja sifatida taqdim etish uchun yetarli qismini tasdiqlay olmadi.', 'Мустақил текширув тайёрланган режанинг тўлиқ режа сифатида тақдим этиш учун етарли қисмини тасдиқлай олмади.'),
}
_TEXT.update(_KEPT_DRAFT_TEXT)

def review_detail(code: str, language: str | None) -> str | None:
    key = _language_key(language)
    text = _TEXT.get(str(code).upper())
    return text[_LANGUAGES.index(key)] if text is not None and key in _LANGUAGES else None


# Codes whose sentence follows the row's closed-vocabulary `reason`.
_REASONED_DETAIL = {
    "REGISTRY_GAP_EXERCISE_WITHHELD": "REGISTRY_GAP_REASON_",
    "EXERCISE_DOSE_AWAITING_DOCTOR": "EXERCISE_DOSE_REASON_",
    "REGISTRY_ADAPTATION_NOT_ADMITTED": "REGISTRY_ADAPTATION_REASON_",
    "PHASE_EXERCISES_AWAITING_DOCTOR": "PHASE_EXERCISES_REASON_",
    "GENERATION_DRAFT_AI_REQUEST_FAILED": "AI_REQUEST_FAILED_REASON_",
}


_PRESENTATION_REFUSAL_DETAILS = {
    "PRESENTATION_REFRESH_SOURCE_EXCEEDS_BOUND": (
        "The text exceeds the supported translation size for this operation.",
        "Объём текста превышает допустимый размер перевода для этой операции.",
        "Matn hajmi ushbu amal uchun qoʻllab-quvvatlanadigan tarjima hajmidan oshadi.",
        "Матн ҳажми ушбу амал учун қўллаб-қувватланадиган таржима ҳажмидан ошади.",
    ),
    "GENERATION_SPEND_CAP_REACHED": (
        "The remaining generation budget could not fund the translation or its check.",
        "Оставшегося бюджета генерации недостаточно для перевода или его проверки.",
        "Reja yaratish uchun qolgan byudjet tarjima yoki uni tekshirish uchun yetmadi.",
        "Режа яратиш учун қолган бюджет таржима ёки уни текшириш учун етмади.",
    ),
}


_CHECK_NOTE_CODES = frozenset({"PRESENTATION_TEXT_NOT_EQUIVALENT", "REVIEWED_TEXT_DISPUTED"})


def presentation_check_note(finding: dict, path: str | None, reader: str | None) -> str:
    """The presentation check's own statement about one refused sentence, labelled in the reader's language and
    quoted exactly as the check wrote it (R35: the doctor never saw why a sentence was held). "" when none."""
    code = str(finding.get("code") or finding.get("kind") or "").upper()
    if code not in _CHECK_NOTE_CODES or path is None:
        return ""
    check = (finding.get("checks") or {}).get(path) if isinstance(finding.get("checks"), dict) else None
    if not isinstance(check, dict):
        return ""
    quotes: list[str] = []
    for key in ("difference", "issue"):
        text = str(check.get(key) or "").strip()
        if text and text not in quotes:
            quotes.append(text)
    label = review_detail("PRESENTATION_CHECK_STATED", reader)
    if not quotes or not label:
        return ""
    language = str(finding.get("language") or "").strip()
    return f"{label} {language + ': ' if language else ''}" + "; ".join(f"«{text}»" for text in quotes)


def presentation_refusal_reason(finding: dict) -> str:
    """Recognized machine receipts only; unknown exception prose stays private."""
    from .candidate_runner import finding_reason_codes

    if str(finding.get("code") or finding.get("kind") or "").upper() != "GENERATION_PRESENTATIONS_NOT_COMPLETED":
        return ""
    # On a serialized PlanFinding `code` names the finding kind, whereas the
    # producer's subcause lives in cause_code and the DTO's in reason.
    receipt = {key: value for key, value in finding.items() if key != "code"}
    reasons = finding_reason_codes(receipt)
    return reasons[0] if len(reasons) == 1 and reasons[0] in _PRESENTATION_REFUSAL_DETAILS else ""


# A need that ended without an exercise: the library rows found for it and the author's reason (U09, FIT-2).
# REGISTRY_GAP_EXERCISE_WITHHELD keeps its typed receipt sentence; its reason travels on the row (need_gap_reason).
_GAP_CONTEXT_FINDINGS = frozenset({"REGISTRY_GAP_LIBRARY_ROWS_FOUND", "REGISTRY_ASSET_REVIEW_REQUIRED"})


def _with_gap_context(text: str, finding: dict, language: str | None) -> str:
    """The typed sentence, the reviewed row names in the reader's language, then the author's reason.

    A name is the registry's reviewed name, else the row's stable id (never English in another language's line, and
    never a row the doctor is told about but cannot find). The reason is
    English master text with no presented translation: outside English it is a labelled quote, never silent English."""
    parts = [text]
    proposed = finding.get("reconsideration_proposed_ids") or []
    if proposed:
        # R04: the reconsideration's unadopted choice, named in the reader's language (never "none was chosen").
        parts = [review_detail("REGISTRY_GAP_LIBRARY_ROWS_PROPOSAL_NOT_ADOPTED", language) or text]
        proposed_names = ((finding.get("reconsideration_proposed_names_by_language") or {}).get(_language_key(language))
                          or proposed)
        parts.append(f"{review_detail('RECONSIDERATION_PROPOSED_ROWS', language)} "
                     + "; ".join(dict.fromkeys(str(n) for n in proposed_names)) + ".")
    names = (finding.get("registry_names_by_language") or {}).get(_language_key(language)) or finding.get("registry_ids") or []
    if names:
        if str(finding.get("code") or finding.get("kind") or "").upper() == "REGISTRY_ASSET_REVIEW_REQUIRED":
            parts.append(review_detail("ASSET_LIBRARY_ROW_MATCH", language))
        parts.append("; ".join(dict.fromkeys(str(n) for n in names)) + ".")
    reason = str(finding.get("need_gap_reason") or "").strip()
    if reason:
        parts.append(f"{review_detail('AUTHOR_GAP_REASON', language)} {untyped_finding_detail(reason, language, None)}")
    return " ".join(parts)


# The deepest exercise or medicine row an address lies in: a structural address pattern, never path segments looked up
# in a word list (tests/independence lexicon guard).
def proposal_key_for(row: Mapping[str, Any], proposals: Any) -> str | None:
    """The delivered key of a finding's doctor-review proposal.

    Proposals are keyed by DELIVERED address, and so is everything the producer gives a finding (Codex QA
    2026-11-11, executed producer trace: candidate_runner.c4_findings assigns the delivered claim_path;
    domain.findings._placed clears the current path of an unavailable view and keeps that same delivered value as
    original_claim_path). So the current address is used when the store has it, else original_claim_path as the
    delivered key it is. Never the proposals' authored original_path: comparing a delivered address with authored
    ones picked a sibling's proposal after re-indexing (reverse collision A7->D5 / A5->D3)."""
    if not isinstance(proposals, Mapping):
        return None
    for key in (row.get("claim_path"), row.get("original_claim_path")):
        if key and str(key) in proposals:
            return str(key)
    return None


_ROW_ADDRESS = re.compile(r"^(.*(?:^|\.)(?:exercises|medication_schedule)\.\d+)(?=\.|$)")


def item_row(path: str) -> str:
    """The row an address belongs to: the exercise or medicine row that contains it (the doctor confirms that row,
    second clinical challenge 2026-11-10: a leaf read "supported" beside a CONTRADICTED `sets` of its row). An address
    inside no such row (a phase goal, a section, a scalar field) is its own item: it never climbs to a phase or a
    section, which would take every other row's verdict (independent challenge round three)."""
    match = _ROW_ADDRESS.match(str(path))
    return match.group(1) if match else str(path)


def verdicts_on_item(rows: Any, path: str) -> list[str]:
    """The distinct verifier verdicts on an item AND on every field below it (RC-21, Fable challenge 2026-11-10).

    Job 216f1be6: a row's own verdict was SUPPORTED while its `sets` field was CONTRADICTED; the row is not
    "supported as written". `rows` are verdict rows ({claim_path, verdict}); a sibling such as `...exercises.01`
    is not below `...exercises.0`."""
    below = str(path) + "."
    return sorted({str(row.get("verdict")) for row in rows or [] if isinstance(row, Mapping) and row.get("verdict")
                   and (str(row.get("claim_path")) == str(path) or str(row.get("claim_path") or "").startswith(below))})


def supported_by_every_check(verdicts: Any) -> bool:
    """True only when the item has at least one stored verifier verdict and every one is SUPPORTED (RC-21)."""
    rows = [str(v) for v in verdicts] if isinstance(verdicts, (list, tuple)) else []
    return bool(rows) and set(rows) == {"SUPPORTED"}


AUTHOR_QUESTION_MESSAGE_KEY = "finding.CLINICAL_PROPOSAL_AUTHOR_QUESTION"


def proposal_message_key(code: str, verdicts: Any) -> str:
    """The message key of a finding: two meanings never share one (RC-21, Astra challenge 2026-11-10).

    The web prints its locale headline for the key above the engine's sentence; with one key the headline
    "These proposals lack verified evidence" stood over "verification supported the item as written"."""
    if str(code) == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and supported_by_every_check(verdicts):
        return AUTHOR_QUESTION_MESSAGE_KEY
    return f"finding.{code}"


# A typed sentence that states the row's quoted words itself (never appended again after it).
SENTENCE_CARRIES_QUOTED = frozenset({"MEDICATION_IDENTIFIED_BY_READING"})
# A withheld generated string (R5): the quoted words are the AI's original wording, shown to the clinic's doctor only.
WITHHELD_TEXT_QUOTED = frozenset({"GENERATED_SAFETY_TEXT_WITHHELD", "GENERATED_PERSON_TEXT_WITHHELD"})


def finding_detail(finding: dict, language: str | None) -> str | None:
    from .content_authority import is_statement_withholding

    code = str(finding.get("code") or finding.get("kind") or "").upper()
    if code in ("VERIFIER_CONCERN", "VERIFIER_ACUTE_CONCERN"):
        # The verifier's own sentence is the finding (untyped_finding_detail quotes it in the reader's language);
        # only a concern whose words an older engine did not transmit is told in the server's sentence.
        return None if str(finding.get("detail") or "").strip() else review_detail(
            "VERIFIER_CONCERN_WORDS_NOT_TRANSMITTED", language)
    if code.endswith("_WITHHELD") and finding.get("_claim_retained") is True:
        return review_detail("CHECK_REFUSAL_ITEM_RETAINED", language)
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
            "Tashqi dalillar toʻliq emas. Rejani berishdan oldin shifokor tegishli boʻlimni tekshirishi shart.",
            "Ташқи далиллар тўлиқ эмас. Режани беришдан олдин шифокор тегишли бўлимни текшириши шарт.",
        )
        return generic[_LANGUAGES.index(key)] if key in _LANGUAGES else None
    if code.startswith("GENERATION_DRAFT_") and str(finding.get("reason") or "") == "kept_draft":
        # RC-36: a draft that keeps the AI's authored plan (receipt doctor_draft.KEPT_DRAFT) is told why the step
        # stopped and what the draft holds, for every cause - never the empty draft's sentence.
        kept = review_detail("GENERATION_DRAFT_KEPT_PROPOSALS", language)
        if kept:
            why = review_detail(f"{code}_WHY", language)
            return f"{why} {kept}" if why else kept
    if code in _REASONED_DETAIL and finding.get("reason"):
        # The sentence states the row's own receipt: an exercise need's external
        # search (EXT) or what an exercise's dose is missing (CAD). A reason
        # with no sentence of its own reads the code's sentence.
        reasoned = review_detail(f"{_REASONED_DETAIL[code]}{str(finding['reason']).upper()}", language)
        if reasoned:
            return reasoned
    text = review_detail(code, language)
    if code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and supported_by_every_check(finding.get("verifier_verdicts")):
        # RC-21: the verifier supported this item; what is open is the author's question, listed below.
        text = review_detail("CLINICAL_PROPOSAL_AUTHOR_QUESTION", language) or text
    if text and code in _GAP_CONTEXT_FINDINGS:
        return _with_gap_context(text, finding, language)
    cause = presentation_refusal_reason(finding)
    if text and cause:
        key = _language_key(language)
        if key in _LANGUAGES:
            text = _PRESENTATION_REFUSAL_DETAILS[cause][_LANGUAGES.index(key)] + " " + text
    if text and code.startswith("GENERATION_DRAFT_CONTEXT_CAPACITY"):
        return text.format(
            input_tokens=int(finding.get("input_tokens") or 0),
            limit_tokens=int(finding.get("limit_tokens") or 0),
        )
    if text and code in SENTENCE_CARRIES_QUOTED:
        # The row's own two names (the case's written literal, the record's read name), stored in `quoted`.
        names = [str(name) for name in finding.get("quoted") or () if str(name or "").strip()]
        return text.format(literal=names[0], read_name=names[1]) if len(names) == 2 else None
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


def verifier_requests(artifact: Any, path: str) -> list[str]:
    """The stored verifier's repair instructions for the item at `path` (authored address), once each.

    A refusal's instruction is what the doctor can act on; the doctor's read carried only the generic sentence of
    the finding's code (SR-13). Refusals of the row or beneath it count; SUPPORTED rows state no request."""
    verdicts = artifact.get("verdicts") if isinstance(artifact, Mapping) else None
    if not path or not isinstance(verdicts, list):
        return []
    out: list[str] = []
    for row in verdicts:
        if not isinstance(row, Mapping) or str(row.get("verdict") or "") in {"", "SUPPORTED"}:
            continue
        claim = str(row.get("claim_path") or "")
        text = str(row.get("repair_instruction") or "").strip()
        if text and text not in out and (claim == path or claim.startswith(path + ".")):
            out.append(text)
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
    # RC-36 READ TRUTH: a stored stop draft is told what it holds NOW, decided from server-owned stored evidence
    # (doctor_draft.draft_holding) - whatever code stored it, and after a discard - in the reader's language.
    from .doctor_draft import HOLDING_RECEIPTS, draft_holding, stop_cause_row, stop_sentence

    stored = source_result if source_result is not None else result
    stop_cause, _ = stop_cause_row(stored)
    stop_receipt = HOLDING_RECEIPTS.get(draft_holding(stored)) if stop_cause else None
    if stop_cause and str(stored.get("abstention_reason") or "").strip():
        # An undecided draft's abstention_reason is the server's (approval_use_case keeps it, and empties it once
        # the doctor writes the plan): derived from the typed cause, never copied from a stored sentence.
        projected["abstention_reason"] = stop_sentence(stored, language) or projected.get("abstention_reason")
    if isinstance(result.get("findings"), list):
        from .content_authority import STATEMENT_MESSAGE_KEY, stored_statement_withholding_paths
        if language and language != "en":
            from .presentation_authority import present_review_finding_subjects

            present_review_finding_subjects(projected, source_result if source_result is not None else result, language,
                                            stored_source=source_result)

        localized = []
        statement_paths = stored_statement_withholding_paths(source_result if source_result is not None else result)
        source_meta = (source_result if source_result is not None else result).get("__meta")
        source_artifact = source_meta.get("artifact") if isinstance(source_meta, dict) else None
        case_words = _question_case_words(source_result if source_result is not None else result) \
            if language and language != "en" else {}
        for row in projected["findings"]:
            if not isinstance(row, dict):
                localized.append(row)
                continue
            audit_path = row.get("original_claim_path", row.get("claim_path"))
            if row.get("code") == "UNVERIFIED_CLAIMS_WITHHELD" and audit_path in statement_paths:
                row = {**row, "message_key": STATEMENT_MESSAGE_KEY}
            context = dict(row)
            if (row.get("row") or {}).get("delivered") is True and row.get("claim_path"):
                from .plan_presentations import value_at_path

                # A retained row can still have a withheld leaf. Only the
                # exact addressed content, not its parent, proves retention.
                value = value_at_path(result, str(row["claim_path"]))
                context["_claim_retained"] = value not in (None, "", [], {})
            if row.get("code") == "DOMAIN_POSSIBLY_MISSING":
                # The schema accepts arbitrary verifier prose, not a canonical
                # domain ID or a translated label. Never guess its language.
                row = {**row, "subject": "", "subject_source": "verification",
                       "subject_verification": "UNVERIFIED"}
                row.pop("subject_language", None)
            if (language and language != "en" and row.get("subject_source") in ENGLISH_MASTER_SUBJECT_SOURCES
                    and row.get("subject_language") != language):
                # A-04 (Astra, live ru/uz jobs): an ASSESS reason, a fact value or an evidence label is the
                # English master's or the source's text, never the reader's; the typed `detail` carries the
                # finding in the reader's language, and no English words are shown as Russian or Uzbek.
                # R13: a subject presentation_authority._verified_reader_subject took from a verified owner in
                # this language (reviewed registry name, delivered leaf, reviewed domain label) states it.
                row = {**row, "subject": ""}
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
            # RC-33: the proposal by the finding's current delivered address, else by its original delivered address
            # (proposal_key_for; 61 of 63 stale ru / uz-cyrl proposal rows had lost their review requirements).
            proposal_key = proposal_key_for(row, proposals)
            proposal = proposals.get(proposal_key) if proposal_key is not None else None
            if row.get("code") == "EXTERNAL_EVIDENCE_GAP" and isinstance(artifact, dict):
                context["gap"] = next((g for g in artifact.get("evidence_gaps") or []
                                       if isinstance(g, dict) and g.get("gap_id") == row.get("claim_path")), {})
            if row.get("code") == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and isinstance(proposal, dict):
                # The stored proposal holds the verifier's verdicts on this item (RC-21); plans stored
                # before the correction are read with the true sentence without being regenerated.
                item = str(proposal_key)
                # A refused field below the item may be WITHHELD and then has no proposal of its own: the
                # stored verifier rows are read as well, on the item's authored path (independent challenge
                # 2026-11-10: 3 of 309 stored findings).
                # Proposals are keyed by the DELIVERED address, the stored verifier rows by the AUTHORED one
                # (pruning re-indexes lists): each is read only at its own address, on the item's whole row.
                authored = item_row(str(proposal.get("original_path") or item))
                delivered = item_row(item)
                stored_rows = artifact.get("verdicts") if isinstance(artifact, dict) else None
                context["verifier_verdicts"] = sorted({
                    str(verdict) for key, other in proposals.items() if isinstance(other, dict)
                    and (str(key) == delivered or str(key).startswith(delivered + "."))
                    for verdict in [*(other.get("verdicts") or []), other.get("verdict")] if verdict}
                    | set(verdicts_on_item(stored_rows, authored)))
                context["review_requirements"] = [str(value) for constraint in proposal.get("authored_constraints", [])
                    if isinstance(constraint, dict) for value in [*(constraint.get("missing_support") or []), constraint.get("clarification_request")]
                    if str(value or "").strip()]
            if stop_cause and str(row.get("code") or "").upper() == stop_cause:
                context.pop("reason", None)
                if stop_receipt:
                    context["reason"] = stop_receipt
            detail = finding_detail(context, language)
            if (row.get("code") == "CLINICAL_PROPOSAL_AWAITING_DOCTOR"
                    and isinstance(proposal, dict)
                    and "UNREVIEWED_PLACEHOLDER_DOSE" in (proposal.get("reason_codes") or [])):
                prefix = review_detail("UNREVIEWED_PLACEHOLDER_DOSE", language)
                if prefix:
                    detail = " ".join(part for part in (prefix, detail) if part)
            if row.get("subject_verification") == "UNVERIFIED":
                # The verifier's words have no certified language, so they are not a subject. They are the
                # finding, so they are quoted, marked as what they are, rather than dropped (SR-07).
                words = " ".join(str(text) for text in row.get("quoted") or [] if text)
                diagnostic = review_detail("VERIFICATION_WORDS_QUOTED" if words else "VERIFICATION_SUBJECT_UNVERIFIED",
                                           language)
                if diagnostic:
                    detail = " ".join(part for part in (detail, diagnostic, f"«{words}»" if words else "") if part)
            elif row.get("code") in SENTENCE_CARRIES_QUOTED:
                pass  # the typed sentence above already states the row's quoted names
            elif row.get("quoted") and row.get("code") in WITHHELD_TEXT_QUOTED:
                # R5: the AI's original wording, labelled, never presented as a translation (the doctor restores it).
                label = review_detail("GENERATED_TEXT_WITHHELD_QUOTED", language)
                words = " ".join(f"«{text}»" for text in row["quoted"] if text)
                detail = " ".join(part for part in (detail, label, words) if part)
            elif row.get("quoted") and row.get("quoted_from_case"):
                # The case's own words (a medicine name as the case writes it): quoted and labelled as the case's, in
                # every reader language - not an English-only note, never appended bare (Astra round four N1).
                label = review_detail("CASE_WORDS_QUOTED", language)
                words = " ".join(f"«{text}»" for text in row["quoted"] if text)
                detail = " ".join(part for part in (detail, label, words) if part)
            elif row.get("quoted"):
                detail = " ".join(part for part in (detail, quoted_sentences(row["quoted"], language, artifact)) if part)
            # What the check asked of this item (SR-13), from its own verdicts, for every reader of the row.
            requests = verifier_requests(source_artifact, str(audit_path or ""))
            if requests:
                detail = " ".join(part for part in (detail, quoted_sentences(requests, language, artifact)) if part)
                row = {**row, "verifier_requests": requests}
            if row.get("code") == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and "verifier_verdicts" in context                     and str(row.get("message_key") or "").startswith("finding.CLINICAL_PROPOSAL_"):
                row = {**row, "message_key": proposal_message_key("CLINICAL_PROPOSAL_AWAITING_DOCTOR", context["verifier_verdicts"])}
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
