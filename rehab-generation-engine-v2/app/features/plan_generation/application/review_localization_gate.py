"""The server's own sentences for the case-safety gate and the content it withheld (T3).

These codes reached the doctor as English f-strings written when the finding was
raised, with machine codes inside the prose ("the gate graded this case HOLD; the
plan is generated for the doctor with review state ACUTE_ACTIVATION_REVIEW",
"state PRESENT; policy requires HOLD", "2 acute finding(s) unresolved ... unresolved
acute signals: postoperative_wound_inflammation"), in every plan language (staging
hip 092c21f0, tka 8b29f360, stroke bdd24020, ards 100cedf4). The doctor's specifics
(each concern, its words, its evidence, each missing fact) are in the safety review
record, which carries them in the plan's languages; a finding states its kind once,
in the reader's language, from this deterministic catalogue. No model call and no
translation call writes or translates any of it.

Each entry is (en, ru, uz, uz-cyrl); review_localization merges them into its one
catalogue (_TEXT) and projects them on read for stored jobs as for new ones.
"""

from .content_authority import STATEMENT_DETAIL

GATE_TEXT: dict[str, tuple[str, str, str, str]] = {
    "UNVERIFIED_STATEMENTS_WITHHELD": (
        STATEMENT_DETAIL,
        "Эти обосновывающие утверждения не подтверждены проверкой и не включены. Проверьте их перед утверждением.",
        "Bu asoslovchi bayonotlar tekshiruvda tasdiqlanmadi va kiritilmadi. Tasdiqlashdan oldin ularni tekshiring.",
        "Бу асословчи баёнотлар текширувда тасдиқланмади ва киритилмади. Тасдиқлашдан олдин уларни текширинг.",
    ),
    "CLINICAL_SAFETY_REVIEW": (
        "The case's safety state needs your decision: the plan was generated for your review, and the patient is not activated until you record that activation is permitted. The concerns and their evidence are in the safety review.",
        "Состояние безопасности случая требует вашего решения: план сформирован для вашей проверки, и пациент не будет активирован, пока вы не отметите, что активация разрешена. Опасения и их обоснование приведены в разделе проверки безопасности.",
        "Holatning xavfsizlik holati sizning qaroringizni talab qiladi: reja sizning tekshiruvingiz uchun tuzildi va siz faollashtirishga ruxsat berilganini qayd etmaguningizcha bemor faollashtirilmaydi. Xavotirlar va ularning asoslari xavfsizlik tekshiruvi boʻlimida keltirilgan.",
        "Ҳолатнинг хавфсизлик ҳолати сизнинг қарорингизни талаб қилади: режа сизнинг текширувингиз учун тузилди ва сиз фаоллаштиришга рухсат берилганини қайд этмагунингизча бемор фаоллаштирилмайди. Хавотирлар ва уларнинг асослари хавфсизлик текшируви бўлимида келтирилган.",
    ),
    "ACUTE_SIGNAL_PRESENT": (
        "An acute signal recorded in the case requires your assessment before the patient starts exercising. Its words and evidence are in the safety review.",
        "Острый признак, отмеченный в случае, требует вашей оценки до того, как пациент начнёт упражнения. Его описание и обоснование приведены в разделе проверки безопасности.",
        "Holatda qayd etilgan oʻtkir belgi bemor mashqlarni boshlashidan oldin sizning baholashingizni talab qiladi. Uning tavsifi va asoslari xavfsizlik tekshiruvi boʻlimida keltirilgan.",
        "Ҳолатда қайд этилган ўткир белги бемор машқларни бошлашидан олдин сизнинг баҳолашингизни талаб қилади. Унинг тавсифи ва асослари хавфсизлик текшируви бўлимида келтирилган.",
    ),
    "ACUTE_RISK_UNRESOLVED": (
        "Acute findings in this case are unresolved. Resolve them with the treating clinician before the patient is activated; each one is listed in the safety review.",
        "Острые находки в этом случае не разрешены. Разрешите их с лечащим врачом до активации пациента; каждая из них указана в разделе проверки безопасности.",
        "Ushbu holatdagi oʻtkir topilmalar hal qilinmagan. Bemor faollashtirilishidan oldin ularni davolovchi shifokor bilan hal qiling; ularning har biri xavfsizlik tekshiruvi boʻlimida koʻrsatilgan.",
        "Ушбу ҳолатдаги ўткир топилмалар ҳал қилинмаган. Бемор фаоллаштирилишидан олдин уларни даволовчи шифокор билан ҳал қилинг; уларнинг ҳар бири хавфсизлик текшируви бўлимида кўрсатилган.",
    ),
    "REQUIRED_FACT_MISSING": (
        "A fact needed for a safety decision is missing from the case. Obtain it before approval; the missing facts are listed in the safety review.",
        "В материалах случая отсутствуют сведения, необходимые для решения о безопасности. Получите их перед утверждением; недостающие сведения перечислены в разделе проверки безопасности.",
        "Holat maʼlumotlarida xavfsizlik qarori uchun zarur maʼlumot yoʻq. Tasdiqlashdan oldin uni oling; yetishmayotgan maʼlumotlar xavfsizlik tekshiruvi boʻlimida sanab oʻtilgan.",
        "Ҳолат маълумотларида хавфсизлик қарори учун зарур маълумот йўқ. Тасдиқлашдан олдин уни олинг; етишмаётган маълумотлар хавфсизлик текшируви бўлимида санаб ўтилган.",
    ),
    "FACT_CONTRADICTION": (
        "Two statements in the case contradict each other on a point that matters for safety. Resolve which is correct before approval; both are shown in the safety review.",
        "Два утверждения в материалах случая противоречат друг другу в вопросе, важном для безопасности. Перед утверждением определите, какое из них верно; оба приведены в разделе проверки безопасности.",
        "Holat maʼlumotlaridagi ikki bayonot xavfsizlik uchun muhim masalada bir-biriga zid. Tasdiqlashdan oldin qaysi biri toʻgʻri ekanini aniqlang; ikkalasi ham xavfsizlik tekshiruvi boʻlimida koʻrsatilgan.",
        "Ҳолат маълумотларидаги икки баёнот хавфсизлик учун муҳим масалада бир-бирига зид. Тасдиқлашдан олдин қайси бири тўғри эканини аниқланг; иккаласи ҳам хавфсизлик текшируви бўлимида кўрсатилган.",
    ),
    "MODEL_PROPOSED_DISPOSITION": (
        "The case assessment proposed holding exercise for this patient. Its reason is stated in the safety review; your decision there governs activation.",
        "По результатам оценки случая предложено отложить упражнения для этого пациента. Причина указана в разделе проверки безопасности; активацию определяет ваше решение там.",
        "Holatni baholash natijasida ushbu bemor uchun mashqlarni toʻxtatib turish taklif qilindi. Sababi xavfsizlik tekshiruvi boʻlimida koʻrsatilgan; faollashtirishni u yerdagi qaroringiz belgilaydi.",
        "Ҳолатни баҳолаш натижасида ушбу бемор учун машқларни тўхтатиб туриш таклиф қилинди. Сабаби хавфсизлик текшируви бўлимида кўрсатилган; фаоллаштиришни у ердаги қарорингиз белгилайди.",
    ),
    "EVIDENCE_NOT_VERIFIED": (
        "A source cited for this plan could not be verified against the retrieved evidence. Review the affected item before approval.",
        "Источник, на который ссылается план, не удалось сверить с найденными доказательствами. Проверьте соответствующий пункт перед утверждением.",
        "Reja havola qilgan manbani topilgan dalillar bilan solishtirib tekshirib boʻlmadi. Tasdiqlashdan oldin tegishli bandni tekshiring.",
        "Режа ҳавола қилган манбани топилган далиллар билан солиштириб текшириб бўлмади. Тасдиқлашдан олдин тегишли бандни текширинг.",
    ),
    "REGISTRY_ID_INVALID": (
        "An exercise named an identifier the internal library does not hold. Review the affected exercise before approval.",
        "Упражнение ссылается на идентификатор, которого нет во внутренней библиотеке. Проверьте это упражнение перед утверждением.",
        "Mashq ichki kutubxonada mavjud boʻlmagan identifikatorga havola qildi. Tasdiqlashdan oldin ushbu mashqni tekshiring.",
        "Машқ ички кутубхонада мавжуд бўлмаган идентификаторга ҳавола қилди. Тасдиқлашдан олдин ушбу машқни текширинг.",
    ),
    "FACT_SUPERSEDED_BY_CLINICIAN": (
        "A fact in the case text differs from the clinician's structured record; the clinician's record was used. Check that it is current.",
        "Сведения в тексте случая отличаются от структурированной записи врача; использована запись врача. Убедитесь, что она актуальна.",
        "Holat matnidagi maʼlumot shifokorning tuzilgan yozuvidan farq qiladi; shifokor yozuvi ishlatildi. Uning dolzarbligini tekshiring.",
        "Ҳолат матнидаги маълумот шифокорнинг тузилган ёзувидан фарқ қилади; шифокор ёзуви ишлатилди. Унинг долзарблигини текширинг.",
    ),
    "FACT_INTERNALLY_INCONSISTENT_SOURCE": (
        "One source in the case contradicts itself on a recorded fact. Check the original record before approval.",
        "Один из источников случая противоречит сам себе в отношении записанного факта. Проверьте исходную запись перед утверждением.",
        "Holatdagi manbalardan biri qayd etilgan maʼlumot boʻyicha oʻziga zid. Tasdiqlashdan oldin asl yozuvni tekshiring.",
        "Ҳолатдаги манбалардан бири қайд этилган маълумот бўйича ўзига зид. Тасдиқлашдан олдин асл ёзувни текширинг.",
    ),
    "PRIVACY_FIELD_QUARANTINED": (
        "A value that could identify the patient was kept out of the AI request. Check the original case text for any clinical information it held.",
        "Значение, по которому можно установить личность пациента, не передавалось ИИ. Проверьте исходный текст случая на наличие клинических сведений в нём.",
        "Bemorni tanitishi mumkin boʻlgan qiymat sunʼiy intellektga yuborilmadi. Undagi klinik maʼlumotlar uchun asl holat matnini tekshiring.",
        "Беморни танитиши мумкин бўлган қиймат сунъий интеллектга юборилмади. Ундаги клиник маълумотлар учун асл ҳолат матнини текширинг.",
    ),
    "PRIVACY_FIELD_NOT_ALLOWED": (
        "A field that may not be sent for AI processing was present and was not sent. Check the original record.",
        "Поле, которое нельзя передавать на обработку ИИ, присутствовало и не было передано. Проверьте исходную запись.",
        "Sunʼiy intellekt ishloviga yuborilishi mumkin boʻlmagan maydon mavjud edi va yuborilmadi. Asl yozuvni tekshiring.",
        "Сунъий интеллект ишловига юборилиши мумкин бўлмаган майдон мавжуд эди ва юборилмади. Асл ёзувни текширинг.",
    ),
    "PRIVACY_RESIDUAL_IDENTIFIER": (
        "A value classified as identifying the patient remained in the assessment and was removed before anything was searched or sent. Check the original case text.",
        "Значение, отнесённое к идентифицирующим пациента, оставалось в оценке и было удалено до любого поиска или передачи. Проверьте исходный текст случая.",
        "Bemorni tanitadigan deb tasniflangan qiymat baholashda qolgan edi va har qanday qidiruv yoki yuborishdan oldin olib tashlandi. Asl holat matnini tekshiring.",
        "Беморни танитадиган деб таснифланган қиймат баҳолашда қолган эди ва ҳар қандай қидирув ёки юборишдан олдин олиб ташланди. Асл ҳолат матнини текширинг.",
    ),
    "UNVERIFIED_CLAIMS_WITHHELD": (
        "These items were not supported by verification and were withheld from the plan. Review them before approval.",
        "Эти пункты не подтверждены проверкой и исключены из плана. Проверьте их перед утверждением.",
        "Bu bandlar tekshiruvda tasdiqlanmadi va rejadan chiqarib tashlandi. Tasdiqlashdan oldin ularni tekshiring.",
        "Бу бандлар текширувда тасдиқланмади ва режадан чиқариб ташланди. Тасдиқлашдан олдин уларни текширинг.",
    ),
    "UNREPAIRABLE_CLAIMS_WITHHELD": (
        "These items were refused by verification, could not be corrected from the supplied sources and were withheld from the plan. Review them before approval.",
        "Эти пункты отклонены проверкой, не могли быть исправлены по предоставленным источникам и исключены из плана. Проверьте их перед утверждением.",
        "Bu bandlar tekshiruvda rad etildi, berilgan manbalar asosida tuzatib boʻlmadi va rejadan chiqarib tashlandi. Tasdiqlashdan oldin ularni tekshiring.",
        "Бу бандлар текширувда рад этилди, берилган манбалар асосида тузатиб бўлмади ва режадан чиқариб ташланди. Тасдиқлашдан олдин уларни текширинг.",
    ),
    "UNVERIFIABLE_FACTS_WITHHELD": (
        "Some facts could not be matched to the case text and were not used. Check the original case text.",
        "Некоторые сведения не удалось сопоставить с текстом случая, и они не использованы. Проверьте исходный текст случая.",
        "Ayrim maʼlumotlarni holat matni bilan solishtirib boʻlmadi va ular ishlatilmadi. Asl holat matnini tekshiring.",
        "Айрим маълумотларни ҳолат матни билан солиштириб бўлмади ва улар ишлатилмади. Асл ҳолат матнини текширинг.",
    ),
    "FACT_SOURCE_QUOTE_INVALID": (
        "A quotation did not match the case text, so the fact it supported was not used. Check the original case text.",
        "Цитата не совпала с текстом случая, поэтому подтверждаемые ею сведения не использованы. Проверьте исходный текст случая.",
        "Iqtibos holat matniga mos kelmadi, shuning uchun u asoslagan maʼlumot ishlatilmadi. Asl holat matnini tekshiring.",
        "Иқтибос ҳолат матнига мос келмади, шунинг учун у асослаган маълумот ишлатилмади. Асл ҳолат матнини текширинг.",
    ),
    "VERIFIER_OMITTED_CLAIM": (
        "Verification returned no verdict for these items, so they were withheld from the plan. Review them before approval.",
        "Проверка не вынесла заключения по этим пунктам, поэтому они исключены из плана. Проверьте их перед утверждением.",
        "Tekshiruv bu bandlar boʻyicha xulosa bermadi, shuning uchun ular rejadan chiqarib tashlandi. Tasdiqlashdan oldin ularni tekshiring.",
        "Текширув бу бандлар бўйича хулоса бермади, шунинг учун улар режадан чиқариб ташланди. Тасдиқлашдан олдин уларни текширинг.",
    ),
    "DECLARED_LANGUAGE_MISMATCH": (
        "The plan was authored with a language label different from the one requested; its content is shown as written. Check the plan's language.",
        "План составлен с пометкой языка, отличной от запрошенной; содержание показано в исходном виде. Проверьте язык плана.",
        "Reja soʻralganidan farqli til belgisi bilan tuzildi; mazmuni yozilganidek koʻrsatilgan. Reja tilini tekshiring.",
        "Режа сўралганидан фарқли тил белгиси билан тузилди; мазмуни ёзилганидек кўрсатилган. Режа тилини текширинг.",
    ),
    "MIXED_SCRIPT_WORDS_REPAIRED": (
        "Some words mixed look-alike letters from two alphabets; the letters were normalised without changing the words. No clinical value was changed.",
        "В некоторых словах смешивались похожие буквы двух алфавитов; буквы нормализованы без изменения слов. Клинические значения не изменены.",
        "Ayrim soʻzlarda ikki alifboning oʻxshash harflari aralashgan edi; soʻzlar oʻzgartirilmasdan harflar tartibga keltirildi. Klinik qiymatlar oʻzgartirilmadi.",
        "Айрим сўзларда икки алифбонинг ўхшаш ҳарфлари аралашган эди; сўзлар ўзгартирилмасдан ҳарфлар тартибга келтирилди. Клиник қийматлар ўзгартирилмади.",
    ),
    "PHASE_REPEAT_WITHOUT_PROGRESSION": (
        "This exercise repeats an earlier phase's prescription unchanged and states no progression or reason. State what changes in this phase, or remove the repeat, before approval.",
        "Это упражнение без изменений повторяет назначение предыдущей фазы и не указывает ни прогрессии, ни причины. Перед утверждением укажите, что меняется в этой фазе, или удалите повтор.",
        "Bu mashq oldingi bosqichdagi tayinlovni oʻzgarishsiz takrorlaydi va na rivojlanishni, na sababni koʻrsatadi. Tasdiqlashdan oldin ushbu bosqichda nima oʻzgarishini koʻrsating yoki takrorni olib tashlang.",
        "Бу машқ олдинги босқичдаги тайинловни ўзгаришсиз такрорлайди ва на ривожланишни, на сабабни кўрсатади. Тасдиқлашдан олдин ушбу босқичда нима ўзгаришини кўрсатинг ёки такрорни олиб ташланг.",
    ),
}
