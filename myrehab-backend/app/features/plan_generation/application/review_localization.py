"""Deterministic localization of server-owned review states, never source quotes.

The typed kind selects the sentence. Original forensic detail, clinical subject,
source quotation and stable decision identity are not translated or rewritten.
"""
from copy import deepcopy


_LANGUAGES = ("en", "ru", "uz", "uz-cyrl")
_TEXT = {
    "MEDICATION_IDENTITY_WITHHELD": (
        "The entire medication record, including its dose and schedule, was removed because its identity was not verified. Review the original record before adding a replacement.",
        "Вся запись о лекарстве, включая дозу и схему приёма, исключена, поскольку его наименование не подтверждено. Перед добавлением новой записи проверьте исходный документ.",
        "Dori nomi tasdiqlanmagani sababli uning dozasi va qabul tartibi bilan birga butun yozuv chiqarib tashlandi. Yangi yozuv qo‘shishdan oldin asl hujjatni tekshiring.",
        "Дори номи тасдиқланмагани сабабли унинг дозаси ва қабул тартиби билан бирга бутун ёзув чиқариб ташланди. Янги ёзув қўшишдан олдин асл ҳужжатни текширинг.",
    ),
    "EVIDENCE_RETRACTION_STATUS_LIMITED": (
        "Source retraction checks are limited to supplied publication metadata and the local registry. Current worldwide retraction status is not independently certified; Doctor review is required.",
        "Проверка отзыва публикаций ограничена предоставленными метаданными и локальным реестром. Текущий статус отзыва во всех мировых источниках независимо не подтверждён; требуется проверка врачом.",
        "Maqolalarning qaytarib olinganini tekshirish taqdim etilgan nashr metama’lumotlari va mahalliy reyestr bilan cheklangan. Dunyo bo‘yicha joriy qaytarib olish holati mustaqil tasdiqlanmagan; shifokor tekshiruvi talab qilinadi.",
        "Мақолаларнинг қайтариб олинганини текшириш тақдим этилган нашр метамаълумотлари ва маҳаллий реестр билан чекланган. Дунё бўйича жорий қайтариб олиш ҳолати мустақил тасдиқланмаган; шифокор текшируви талаб қилинади.",
    ),
    "SOURCE_PREPARATION_REDACTION": (
        "For privacy, words after a patient label that might identify the patient were withheld from AI processing, and the plan was prepared without them. Check the original case text, add any clinical information the plan lacks, then record your review before approval.",
        "Для защиты конфиденциальности слова после метки пациента, которые могли бы его идентифицировать, не передавались ИИ, и план подготовлен без них. Проверьте исходный текст случая, добавьте недостающие клинические сведения и отметьте проверку перед утверждением.",
        "Maxfiylikni himoyalash uchun bemor belgisidan keyingi, uni tanitishi mumkin bo‘lgan so‘zlar sun’iy intellektga yuborilmadi va reja ularsiz tayyorlandi. Asl holat matnini tekshiring, rejada yetishmayotgan klinik ma’lumotlarni qo‘shing va tasdiqlashdan oldin tekshiruvingizni qayd eting.",
        "Махфийликни ҳимоялаш учун бемор белгисидан кейинги, уни танитиши мумкин бўлган сўзлар сунъий интеллектга юборилмади ва режа уларсиз тайёрланди. Асл ҳолат матнини текширинг, режада етишмаётган клиник маълумотларни қўшинг ва тасдиқлашдан олдин текширувингизни қайд этинг.",
    ),
    "DRAFT_REGISTRY_BINDING_DROPPED": (
        "The correction did not preserve the internal registry association and was rejected.",
        "Исправление не сохранило связь с внутренним реестром и было отклонено.",
        "Tuzatish ichki reyestr bilan bog‘lanishni saqlamadi va rad etildi.",
        "Тузатиш ички реестр билан боғланишни сақламади ва рад этилди.",
    ),
    "CLINICAL_PROPOSAL_AWAITING_DOCTOR": (
        "This proposal has unresolved verification or authored requirements. Explicit Doctor review is required before Patient delivery.",
        "Для этого предложения остаются нерешённые вопросы проверки или требования автора. Перед передачей пациенту необходима явная проверка врачом.",
        "Bu taklif bo‘yicha tekshiruv masalalari yoki muallif talablari hal etilmagan. Bemorga yuborishdan oldin shifokorning aniq tekshiruvi talab qilinadi.",
        "Бу таклиф бўйича текширув масалалари ёки муаллиф талаблари ҳал этилмаган. Беморга юборишдан олдин шифокорнинг аниқ текшируви талаб қилинади.",
    ),
    "TIMELINE_AWAITING_DOCTOR": (
        "The programme duration was not independently verified. Review and confirm or edit it before approval.",
        "Продолжительность программы не подтверждена независимой проверкой. Проверьте и подтвердите или измените её перед утверждением.",
        "Davomiylik mustaqil tekshiruvda tasdiqlanmagan. Rejani tasdiqlashdan oldin uni tekshiring va tasdiqlang yoki o‘zgartiring.",
        "Давомийлик мустақил текширувда тасдиқланмаган. Режани тасдиқлашдан олдин уни текширинг ва тасдиқланг ёки ўзгартиринг.",
    ),
    "UNREPAIRED_CLAIMS_WITHHELD": (
        "Unverified content could not be corrected using the supplied support and was withheld. Review the affected item and complete any retained draft before approval.",
        "Неподтверждённый текст не удалось исправить на основании предоставленных источников, поэтому он исключён. Проверьте указанный пункт и дополните сохранённый черновик перед утверждением.",
        "Tasdiqlanmagan matnni berilgan manbalar asosida tuzatib bo‘lmadi va u chiqarib tashlandi. Tegishli bandni tekshiring va saqlangan qoralamani tasdiqlashdan oldin to‘ldiring.",
        "Тасдиқланмаган матнни берилган манбалар асосида тузатиб бўлмади ва у чиқариб ташланди. Тегишли бандни текширинг ва сақланган қораламани тасдиқлашдан олдин тўлдиринг.",
    ),
    "FACT_SOURCE_QUOTE_ALIGNED": (
        "The quotation was aligned with the original source without another model request. No numeric value was changed.",
        "Цитата приведена в соответствие с исходным источником без дополнительного запроса к модели. Числовые значения не изменены.",
        "Iqtibos modelga qo‘shimcha so‘rovsiz asl manbaga moslashtirildi. Sonli qiymatlar o‘zgartirilmadi.",
        "Иқтибос моделга қўшимча сўровсиз асл манбага мослаштирилди. Сонли қийматлар ўзгартирилмади.",
    ),
    "UNDISCLOSED_EMPTY_SECTIONS": (
        "This section is empty and no reason for its omission was recorded. Review whether it needs to be completed before approval.",
        "Раздел пуст, причина его отсутствия не указана. Перед утверждением проверьте, требуется ли его заполнить.",
        "Bu bo‘lim bo‘sh va uni qoldirish sababi qayd etilmagan. Tasdiqlashdan oldin uni to‘ldirish zarurligini tekshiring.",
        "Бу бўлим бўш ва уни қолдириш сабаби қайд этилмаган. Тасдиқлашдан олдин уни тўлдириш зарурлигини текширинг.",
    ),
    "EXERCISE_AWAITING_DOCTOR": (
        "This exercise was not independently supported as written. Review its applicability, dose and instructions; confirm, edit or remove it before approval.",
        "Упражнение в предложенном виде не получило независимого подтверждения. Проверьте применимость, дозировку и инструкции; подтвердите, измените или удалите его перед утверждением.",
        "Mashq taklif qilingan ko‘rinishda mustaqil tasdiqlanmagan. Mosligi, miqdori va ko‘rsatmalarini tekshiring; tasdiqlashdan oldin uni tasdiqlang, tahrirlang yoki olib tashlang.",
        "Машқ таклиф қилинган кўринишда мустақил тасдиқланмаган. Мослиги, миқдори ва кўрсатмаларини текширинг; тасдиқлашдан олдин уни тасдиқланг, таҳрирланг ёки олиб ташланг.",
    ),
    "SAFETY_SECTION_AWAITING_DOCTOR": (
        "Required safety content needs Doctor review. Complete or confirm the named section before approval.",
        "Обязательные сведения о безопасности требуют проверки врача. Заполните или подтвердите указанный раздел перед утверждением.",
        "Majburiy xavfsizlik ma’lumotlari shifokor tekshiruvini talab qiladi. Tasdiqlashdan oldin ko‘rsatilgan bo‘limni to‘ldiring yoki tasdiqlang.",
        "Мажбурий хавфсизлик маълумотлари шифокор текширувини талаб қилади. Тасдиқлашдан олдин кўрсатилган бўлимни тўлдиринг ёки тасдиқланг.",
    ),
    "DISCLOSURE_AWAITING_DOCTOR": (
        "The localized disclosure was not independently verified. Review the original source statement and confirm the disclosure before approval.",
        "Перевод сообщения о недостающих данных не подтверждён независимой проверкой. Проверьте исходное сообщение и подтвердите его перед утверждением.",
        "Yetishmayotgan ma’lumotlar haqidagi xabarning tarjimasi mustaqil tasdiqlanmagan. Asl xabarni tekshiring va tasdiqlashdan oldin uni tasdiqlang.",
        "Етишмаётган маълумотлар ҳақидаги хабарнинг таржимаси мустақил тасдиқланмаган. Асл хабарни текширинг ва тасдиқлашдан олдин уни тасдиқланг.",
    ),
    "WRONG_OUTPUT_SCRIPT_WITHHELD": (
        "Text in the wrong language or script was withheld. Write the missing content in the plan language before approval.",
        "Текст на другом языке или в другой письменности исключён. Перед утверждением заполните пропуски на языке плана.",
        "Boshqa til yoki yozuvdagi matn chiqarib tashlandi. Tasdiqlashdan oldin yetishmayotgan matnni reja tilida yozing.",
        "Бошқа тил ёки ёзувдаги матн чиқариб ташланди. Тасдиқлашдан олдин етишмаётган матнни режа тилида ёзинг.",
    ),
}


def review_detail(code: str, language: str | None) -> str | None:
    key = str(language or "").lower().replace("_", "-")
    key = {"uz-latn": "uz", "uz-latin": "uz", "uz-cyrillic": "uz-cyrl"}.get(key, key)
    text = _TEXT.get(str(code).upper())
    return text[_LANGUAGES.index(key)] if text is not None and key in _LANGUAGES else None


def finding_detail(finding: dict, language: str | None) -> str | None:
    code = str(finding.get("code") or finding.get("kind") or "").upper()
    if code == "CLINICAL_PROPOSAL_AWAITING_DOCTOR" and "review_requirements" not in finding:
        return None  # Do not discard unstructured authored restrictions in older records.
    text = review_detail(code, language)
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


def localized_review_result(result: dict) -> dict:
    """Project typed system messages for existing persisted jobs as well as new ones."""
    language = result.get("output_language")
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
    artifact = meta.get("artifact") if isinstance(meta, dict) else None
    proposals = artifact.get("doctor_review_proposals") if isinstance(artifact, dict) else None
    if isinstance(result.get("findings"), list):
        localized = []
        for row in result["findings"]:
            if not isinstance(row, dict):
                localized.append(row)
                continue
            context = dict(row)
            proposal = proposals.get(row.get("claim_path")) if isinstance(proposals, dict) else None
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
