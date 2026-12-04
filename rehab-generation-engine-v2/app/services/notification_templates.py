"""Notification template registry — trilingual title/body per event_type.

Patients and doctors receive notifications in their preferred language.
Each template key maps to a triplet of (en, ru, uz) strings with named
`{placeholder}` slots that the call site fills via `template_params`.

Render is fail-safe:
- Unknown template_key → falls back to the literal `title`/`body` already
  stored on the notification (legacy emitters that have not yet migrated
  still surface correctly).
- Missing language → falls back to UZ (clinic default), then EN.
- Missing placeholder → renders the raw `{name}` token rather than raising;
  notifications must never crash a read.

The registry is intentionally a static Python dict — it is consulted
inside synchronous endpoint loops and the cost of file/JSON I/O per row
would dwarf the render itself.
"""

from __future__ import annotations

import re

import logging
from collections import Counter
from typing import Any, Dict, Mapping, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.user import User


_DEFAULT_LANG = "uz"
_SUPPORTED_LANGS = ("en", "ru", "uz")

# uz-Cyrl is a supported interface language. Every block of this registry
# (template titles and bodies, action / status / escalation / event labels)
# carries an authored "uz-Cyrl" entry: the Uzbek text in correct Cyrillic
# orthography (brands and symbols kept as written, loanwords in their Cyrillic
# spelling), checked against the Latin by the repository's own orthography
# rules (tests/services/test_every_notification_is_authored_in_four_locales.py,
# v2-api-contract gap 4). The letter conversion below remains only as the floor
# for a block added without one, which that test refuses.
_CYRILLIC_LANG = "uz-cyrl"
# The registry key under which each block stores its written Cyrillic.
_CYRILLIC_KEY = "uz-Cyrl"

logger = logging.getLogger(__name__)

# U21 (requirements gap audit 2026-10-09; W4, I12): no silent locale fallback. The reader's locale is
# decided ONCE (resolve_user_lang / _pick_lang); a substitution -- an absent or unsupported language,
# an unreadable preference -- is logged as `locale_substituted` with the requested and served
# locale and counted here; a registry block without the served locale is logged as `locale_missing`
# and counted, and the caller's stored fallback text is served instead of another language. The
# registry carries every reader locale in every block (tests/unit/
# test_fixed_copy_is_written_in_uzbek_cyrillic.py), so the second can only follow a regression.
LOCALE_SUBSTITUTIONS: Counter = Counter()
LOCALE_GAPS: Counter = Counter()


def _record_substitution(requested: Optional[str], served: str, reason: str) -> None:
    LOCALE_SUBSTITUTIONS[(str(requested or ""), served, reason)] += 1
    logger.warning("locale_substituted requested=%r served=%s reason=%s", requested, served, reason)


def _record_gap(where: str, locale: str) -> None:
    LOCALE_GAPS[(where, locale)] += 1
    logger.error("locale_missing where=%s locale=%s", where, locale)


# `{patient_name}`, `{days_left}`, etc. are interpolated via str.format_map.
# Every body is short — one or two sentences — and avoids medical jargon for
# patient-facing rows. Doctor rows may include clinical shorthand.
TEMPLATES: Dict[str, Dict[str, Dict[str, str]]] = {
    # A generation stopped (DC-6). Structural: the job screen states why.
    "plan_generation_failed": {
        "title": {
            "en": "Plan generation stopped",
            "ru": "Создание плана остановлено",
            "uz": "Reja yaratish toʻxtadi",
            "uz-Cyrl": "Режа яратиш тўхтади",
        },
        "body": {
            "en": "A rehabilitation plan could not be generated. Open the job to see why and what you can do.",
            "ru": "Не удалось создать план реабилитации. Откройте задачу, чтобы узнать причину и что можно сделать.",
            "uz": "Reabilitatsiya rejasini yaratib boʻlmadi. Sababini va nima qilish mumkinligini koʻrish uchun vazifani oching.",
            "uz-Cyrl": "Реабилитация режасини яратиб бўлмади. Сабабини ва нима қилиш мумкинлигини кўриш учун вазифани очинг.",
        },
    },
    # A clinic's 24-hour plan-generation spend reached its daily budget (RC-5,
    # owner NEVER-FAIL): the administrators' alert. Generation is not refused.
    # Structural: the clinic's own budget figure, no patient, no case.
    "generation_daily_budget_reached": {
        "title": {
            "en": "Daily plan-generation budget reached",
            "ru": "Достигнут дневной бюджет на создание планов",
            "uz": "Rejalar yaratish uchun kunlik byudjetga yetildi",
            "uz-Cyrl": "Режалар яратиш учун кунлик бюджетга етилди",
        },
        "body": {
            "en": "The clinic's plan-generation spend in the last 24 hours has reached its daily budget of {budget_usd} USD. Plans continue to be generated; review the clinic's usage.",
            "ru": "Расходы клиники на создание планов за последние 24 часа достигли дневного бюджета {budget_usd} USD. Планы продолжают создаваться; проверьте использование клиники.",
            "uz": "Klinikaning soʻnggi 24 soatdagi rejalar yaratish xarajati {budget_usd} USD kunlik byudjetga yetdi. Rejalar yaratilishda davom etadi; klinikadan foydalanishni koʻrib chiqing.",
            "uz-Cyrl": "Клиниканинг сўнгги 24 соатдаги режалар яратиш харажати {budget_usd} USD кунлик бюджетга етди. Режалар яратилишда давом этади; клиникадан фойдаланишни кўриб чиқинг.",
        },
    },
    # The care team's signal that a comprehension check was answered wrongly
    # (teach_back._signal_care_team, DPB-11). Structural: no patient name.
    "teach_back_misunderstood": {
        "title": {
            "en": "A patient did not understand an instruction",
            "ru": "Пациент не понял инструкцию",
            "uz": "Bemor koʻrsatmani tushunmadi",
            "uz-Cyrl": "Бемор кўрсатмани тушунмади",
        },
        "body": {
            "en": "Incorrect answers to a comprehension check: {attempts}. Review this instruction with the patient.",
            "ru": "Неверных ответов на проверку понимания: {attempts}. Разберите эту инструкцию с пациентом.",
            "uz": "Tushunishni tekshirish savoliga notoʻgʻri javoblar: {attempts}. Bu koʻrsatmani bemor bilan qayta koʻrib chiqing.",
            "uz-Cyrl": "Тушунишни текшириш саволига нотўғри жавоблар: {attempts}. Бу кўрсатмани бемор билан қайта кўриб чиқинг.",
        },
    },
    # Shown on a locked screen in place of any preview that would carry a name,
    # a medicine, a measurement or free text. Deliberately says nothing except
    # that there is something to look at.
    "_private_preview": {
        "title": {
            "en": "MyRehab",
            "ru": "MyRehab",
            "uz": "MyRehab",
            "uz-Cyrl": "MyRehab",
        },
        "body": {
            "en": "You have a new update. Open the app to view it.",
            "ru": "У вас новое уведомление. Откройте приложение.",
            "uz": "Sizda yangi xabar bor. Ilovani oching.",
            "uz-Cyrl": "Сизда янги хабар бор. Иловани очинг.",
        },
    },
    # A colleague asks the owning clinician for access to a remote patient.
    # It had NO template key at all, so `render()` fell back to the stored
    # literal and the row read in English in every locale, including uz-Cyrl.
    # `reference` is a PHI placeholder, so a locked screen shows the private
    # preview instead of an identifier that links back to a person.
    "mdt_access_request": {
        "title": {
            "en": "Patient access request",
            "ru": "Запрос доступа к пациенту",
            "uz": "Bemorga kirish soʻrovi",
            "uz-Cyrl": "Беморга кириш сўрови",
        },
        "body": {
            "en": "A colleague requested access for remote patient id {reference}.",
            "ru": "Коллега запросил доступ к удалённому пациенту {reference}.",
            "uz": "Hamkasb {reference} masofaviy bemorga kirish soʻradi.",
            "uz-Cyrl": "Ҳамкасб {reference} масофавий беморга кириш сўради.",
        },
    },
    # ── Patient ────────────────────────────────────────────────────────────
    "task_reminder": {
        "title": {
            "en": "Time for your exercises",
            "ru": "Время для упражнений",
            "uz": "Mashqlar vaqti keldi",
            "uz-Cyrl": "Машқлар вақти келди",
        },
        "body": {
            "en": "Open the app to start today's session.",
            "ru": "Откройте приложение, чтобы начать сегодняшнюю сессию.",
            "uz": "Bugungi mashqlarni boshlash uchun ilovani oching.",
            "uz-Cyrl": "Бугунги машқларни бошлаш учун иловани очинг.",
        },
    },
    "task_reminder_with_count": {
        "title": {
            "en": "Today's plan is ready",
            "ru": "План на сегодня готов",
            "uz": "Bugungi reja tayyor",
            "uz-Cyrl": "Бугунги режа тайёр",
        },
        "body": {
            "en": "You have {count} exercises today. Open the app to start.",
            "ru": "Сегодня у вас {count} упражнений. Откройте приложение.",
            "uz": "Bugun {count} ta mashq bor. Ilovani oching.",
            "uz-Cyrl": "Бугун {count} та машқ бор. Иловани очинг.",
        },
    },
    "resume_reminder": {
        "title": {
            "en": "Pick up where you left off",
            "ru": "Продолжите с того, где остановились",
            "uz": "Davom etish vaqti keldi",
            "uz-Cyrl": "Давом этиш вақти келди",
        },
        "body": {
            "en": "You missed yesterday's session. Resume today to stay on track.",
            "ru": "Вчера вы пропустили занятие. Продолжите сегодня.",
            "uz": "Kecha mashqlar oʻtkazib yuborildi. Bugun davom eting.",
            "uz-Cyrl": "Кеча машқлар ўтказиб юборилди. Бугун давом этинг.",
        },
    },
    "plan_expiring_patient": {
        "title": {
            "en": "Plan review coming up",
            "ru": "Скоро пересмотр плана",
            "uz": "Reja yaqinda yangilanadi",
            "uz-Cyrl": "Режа яқинда янгиланади",
        },
        "body": {
            "en": "Your plan expires in {days_left} days. Your doctor will review it.",
            "ru": "Ваш план заканчивается через {days_left} дн. Доктор пересмотрит его.",
            "uz": "Rejangiz {days_left} kundan keyin tugaydi. Shifokor yangilaydi.",
            "uz-Cyrl": "Режангиз {days_left} кундан кейин тугайди. Шифокор янгилайди.",
        },
    },
    "medication_reminder": {
        "title": {
            "en": "Time to take {drug_name}",
            "ru": "Время принять {drug_name}",
            "uz": "{drug_name} qabul qilish vaqti",
            "uz-Cyrl": "{drug_name} қабул қилиш вақти",
        },
        "body": {
            "en": "{dose} now ({slot}).",
            "ru": "{dose} сейчас ({slot}).",
            "uz": "Hozir {dose} ({slot}).",
            "uz-Cyrl": "Ҳозир {dose} ({slot}).",
        },
    },
    "medication_reminder_grouped": {
        "title": {
            "en": "Time to take your medications",
            "ru": "Время принять лекарства",
            "uz": "Dorilarni qabul qilish vaqti",
            "uz-Cyrl": "Дориларни қабул қилиш вақти",
        },
        "body": {
            "en": "You have {count} medications due now ({slot}).",
            "ru": "Сейчас нужно принять {count} препаратов ({slot}).",
            "uz": "Hozir {count} ta dori qabul qilish vaqti ({slot}).",
            "uz-Cyrl": "Ҳозир {count} та дори қабул қилиш вақти ({slot}).",
        },
    },
    "medication_reminder_soon": {
        "title": {
            "en": "Medication coming up",
            "ru": "Скоро приём лекарства",
            "uz": "Dori vaqti yaqinlashdi",
            "uz-Cyrl": "Дори вақти яқинлашди",
        },
        "body": {
            "en": "{drug_name} is due soon at {slot}. Get ready.",
            "ru": "{drug_name} скоро — в {slot}. Приготовьтесь.",
            "uz": "{drug_name} ({slot}) qabuli yaqinlashdi. Tayyorlaning.",
            "uz-Cyrl": "{drug_name} ({slot}) қабули яқинлашди. Тайёрланинг.",
        },
    },
    "medication_reminder_soon_grouped": {
        "title": {
            "en": "Medications coming up",
            "ru": "Скоро приём лекарств",
            "uz": "Dorilar vaqti yaqinlashdi",
            "uz-Cyrl": "Дорилар вақти яқинлашди",
        },
        "body": {
            "en": "You have {count} medications due soon at {slot}. Get ready.",
            "ru": "Скоро, в {slot}, нужно принять {count} препаратов. Приготовьтесь.",
            "uz": "Soat {slot} da {count} ta dori bor. Tayyorlaning.",
            "uz-Cyrl": "Соат {slot} да {count} та дори бор. Тайёрланинг.",
        },
    },
    "exercise_reminder": {
        "title": {
            "en": "Time for your exercises",
            "ru": "Время для упражнений",
            "uz": "Mashqlar vaqti",
            "uz-Cyrl": "Машқлар вақти",
        },
        "body": {
            "en": "You have {count} exercises waiting today.",
            "ru": "Сегодня вас ждут {count} упражнений.",
            "uz": "Bugun {count} ta mashq sizni kutmoqda.",
            "uz-Cyrl": "Бугун {count} та машқ сизни кутмоқда.",
        },
    },
    "exercise_reminder_remaining": {
        "title": {
            "en": "Exercises still left",
            "ru": "Остались упражнения",
            "uz": "Mashqlar hali qoldi",
            "uz-Cyrl": "Машқлар ҳали қолди",
        },
        "body": {
            "en": "You still have {count} exercises to finish today.",
            "ru": "Сегодня осталось выполнить {count} упражнений.",
            "uz": "Bugun yana {count} ta mashq bajarilmagan.",
            "uz-Cyrl": "Бугун яна {count} та машқ бажарилмаган.",
        },
    },
    # Asks for the daily self-report (pain / fatigue / mood), NOT for exercises.
    # Carries no count: the job fires only when nothing is logged for today, so
    # there is never a number to state.
    "checkin_reminder": {
        "title": {
            "en": "How are you today?",
            "ru": "Как вы себя чувствуете?",
            "uz": "Bugun oʻzingizni qanday his qilyapsiz?",
            "uz-Cyrl": "Бугун ўзингизни қандай ҳис қиляпсиз?",
        },
        "body": {
            "en": "Take a moment to log your pain and how you slept.",
            "ru": "Отметьте уровень боли и как вы спали.",
            "uz": "Ogʻriq darajangiz va uyqungizni qayd eting.",
            "uz-Cyrl": "Оғриқ даражангиз ва уйқунгизни қайд этинг.",
        },
    },
    "teleconsult_booking_accepted": {
        "title": {
            "en": "Teleconsult confirmed",
            "ru": "Телеконсультация подтверждена",
            "uz": "Onlayn qabul tasdiqlandi",
            "uz-Cyrl": "Онлайн қабул тасдиқланди",
        },
        "body": {
            "en": "Your appointment on {appointment_time} was accepted.",
            "ru": "Ваша запись на {appointment_time} принята.",
            "uz": "{appointment_time} dagi qabul qabul qilindi.",
            "uz-Cyrl": "{appointment_time} даги қабул қабул қилинди.",
        },
    },
    "teleconsult_booking_declined": {
        "title": {
            "en": "Teleconsult declined",
            "ru": "Телеконсультация отклонена",
            "uz": "Onlayn qabul rad etildi",
            "uz-Cyrl": "Онлайн қабул рад этилди",
        },
        "body": {
            "en": "Your appointment on {appointment_time} could not be confirmed. Please pick another time.",
            "ru": "Запись на {appointment_time} не подтверждена. Выберите другое время.",
            "uz": "{appointment_time} dagi qabul tasdiqlanmadi. Boshqa vaqt tanlang.",
            "uz-Cyrl": "{appointment_time} даги қабул тасдиқланмади. Бошқа вақт танланг.",
        },
    },
    "teleconsult_reminder_patient": {
        "title": {
            "en": "Your teleconsult starts in {lead_label}",
            "ru": "Телеконсультация начнётся через {lead_label}",
            "uz": "Onlayn qabulingiz {lead_label} ichida boshlanadi",
            "uz-Cyrl": "Онлайн қабулингиз {lead_label} ичида бошланади",
        },
        "body": {
            "en": "Join your session with {doctor_name} at {appointment_time}.",
            "ru": "Присоединитесь к сеансу с {doctor_name} в {appointment_time}.",
            "uz": "{doctor_name} bilan qabul {appointment_time} da boshlanadi.",
            "uz-Cyrl": "{doctor_name} билан қабул {appointment_time} да бошланади.",
        },
    },
    "teleconsult_reminder_doctor": {
        "title": {
            "en": "Teleconsult with {patient_name} in {lead_label}",
            "ru": "Телеконсультация с {patient_name} через {lead_label}",
            "uz": "{patient_name} bilan qabul {lead_label} ichida",
            "uz-Cyrl": "{patient_name} билан қабул {lead_label} ичида",
        },
        "body": {
            "en": "Session starts at {appointment_time}. Code: {session_code}",
            "ru": "Сеанс в {appointment_time}. Код: {session_code}",
            "uz": "Qabul {appointment_time} da. Kod: {session_code}",
            "uz-Cyrl": "Қабул {appointment_time} да. Код: {session_code}",
        },
    },
    "plan_updated_patient": {
        "title": {
            "en": "Your plan was updated",
            "ru": "Ваш план обновлён",
            "uz": "Rejangiz yangilandi",
            "uz-Cyrl": "Режангиз янгиланди",
        },
        "body": {
            "en": "Your doctor updated your rehabilitation plan. Open the app to review.",
            "ru": "Доктор обновил план реабилитации. Откройте приложение.",
            "uz": "Shifokor rejangizni yangiladi. Ilovani ochib koʻring.",
            "uz-Cyrl": "Шифокор режангизни янгилади. Иловани очиб кўринг.",
        },
    },
    "adherence_nudge_patient": {
        "title": {
            "en": "Stay consistent",
            "ru": "Сохраняйте регулярность",
            "uz": "Mashqlarni davom ettiring",
            "uz-Cyrl": "Машқларни давом эттиринг",
        },
        "body": {
            "en": "A few short sessions this week will keep your recovery on track.",
            "ru": "Несколько коротких занятий помогут восстановлению.",
            "uz": "Qisqa mashqlar tiklanishingizga yordam beradi.",
            "uz-Cyrl": "Қисқа машқлар тикланишингизга ёрдам беради.",
        },
    },
    "motivation_fact": {
        "title": {
            "en": "Did you know?",
            "ru": "А вы знали?",
            "uz": "Bilasizmi?",
            "uz-Cyrl": "Биласизми?",
        },
        "body": {
            "en": "{fact}",
            "ru": "{fact}",
            "uz": "{fact}",
            "uz-Cyrl": "{fact}",
        },
    },
    "nutrition_tip": {
        "title": {
            "en": "Nutrition tip",
            "ru": "Совет по питанию",
            "uz": "Ovqatlanish maslahati",
            "uz-Cyrl": "Овқатланиш маслаҳати",
        },
        "body": {
            "en": "{tip}",
            "ru": "{tip}",
            "uz": "{tip}",
            "uz-Cyrl": "{tip}",
        },
    },
    "education_micro": {
        "title": {
            "en": "New article for you",
            "ru": "Новая статья для вас",
            "uz": "Siz uchun yangi maqola",
            "uz-Cyrl": "Сиз учун янги мақола",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
            "uz-Cyrl": "{snippet}",
        },
    },
    "mdt_meeting_cancelled_patient": {
        "title": {
            "en": "Consult cancelled",
            "ru": "Консультация отменена",
            "uz": "Qabul bekor qilindi",
            "uz-Cyrl": "Қабул бекор қилинди",
        },
        "body": {
            "en": "Your team consult on {appointment_time} was cancelled. Your doctor will reach out.",
            "ru": "Консультация {appointment_time} отменена. Доктор свяжется с вами.",
            "uz": "{appointment_time} dagi qabul bekor qilindi. Shifokor bogʻlanadi.",
            "uz-Cyrl": "{appointment_time} даги қабул бекор қилинди. Шифокор боғланади.",
        },
    },
    "adverse_event_acknowledged": {
        # No live emitter; legacy rows render with it. Only what every emitter
        # knew when it wrote the row: the report was recorded (no "notified").
        "title": {
            "en": "Your report was received",
            "ru": "Ваше сообщение получено",
            "uz": "Xabaringiz qabul qilindi",
            "uz-Cyrl": "Хабарингиз қабул қилинди",
        },
        "body": {
            "en": "Your report was recorded.",
            "ru": "Ваше сообщение записано.",
            "uz": "Xabaringiz qayd etildi.",
            "uz-Cyrl": "Хабарингиз қайд этилди.",
        },
    },
    "plan_delivered": {
        "title": {
            "en": "Your new plan is ready",
            "ru": "Ваш новый план готов",
            "uz": "Yangi rejangiz tayyor",
            "uz-Cyrl": "Янги режангиз тайёр",
        },
        "body": {
            "en": "Your doctor approved and delivered your rehabilitation plan. Open the app to start.",
            "ru": "Доктор утвердил и отправил ваш план реабилитации. Откройте приложение, чтобы начать.",
            "uz": "Shifokor reabilitatsiya rejangizni tasdiqladi va yubordi. Boshlash uchun ilovani oching.",
            "uz-Cyrl": "Шифокор реабилитация режангизни тасдиқлади ва юборди. Бошлаш учун иловани очинг.",
        },
    },
    "plan_revised": {
        "title": {
            "en": "Your plan was updated",
            "ru": "Ваш план обновлён",
            "uz": "Rejangiz yangilandi",
            "uz-Cyrl": "Режангиз янгиланди",
        },
        "body": {
            "en": "Your doctor revised your rehabilitation plan. Open the app to review the changes.",
            "ru": "Доктор пересмотрел ваш план реабилитации. Откройте приложение, чтобы посмотреть изменения.",
            "uz": "Shifokor reabilitatsiya rejangizni qayta koʻrib chiqdi. Oʻzgarishlarni koʻrish uchun ilovani oching.",
            "uz-Cyrl": "Шифокор реабилитация режангизни қайта кўриб чиқди. Ўзгаришларни кўриш учун иловани очинг.",
        },
    },
    # Medication safety warning shown to a patient when delivered plan flags
    # block-severity drug interactions. {drugs} is filled from template_params
    # so the patient reads it in their own language (was hardcoded Uzbek — C-7).
    "drug_interaction_warning": {
        "title": {
            "en": "Be careful with your medications",
            "ru": "Будьте осторожны с лекарствами",
            "uz": "Dorilaringiz boʻyicha ehtiyot boʻling",
            "uz-Cyrl": "Дориларингиз бўйича эҳтиёт бўлинг",
        },
        "body": {
            "en": "Possible drug interactions detected: {drugs}. Do not change your medications on your own — consult your doctor.",
            "ru": "Обнаружены возможные лекарственные взаимодействия: {drugs}. Не меняйте лекарства самостоятельно — проконсультируйтесь с врачом.",
            "uz": "Mumkin boʻlgan dori oʻzaro taʼsirlari aniqlandi: {drugs}. Dorilaringizni oʻzboshimchalik bilan oʻzgartirmang — shifokoringiz bilan maslahatlashing.",
            "uz-Cyrl": "Мумкин бўлган дори ўзаро таъсирлари аниқланди: {drugs}. Дориларингизни ўзбошимчалик билан ўзгартирманг — шифокорингиз билан маслаҳатлашинг.",
        },
    },
    "plan_paused": {
        "title": {
            "en": "Your plan was paused",
            "ru": "Ваш план приостановлен",
            "uz": "Rejangiz toʻxtatildi",
            "uz-Cyrl": "Режангиз тўхтатилди",
        },
        "body": {
            "en": "Your doctor paused your plan. You can rest — it will resume after review.",
            "ru": "Доктор приостановил ваш план. Отдохните — он возобновится после пересмотра.",
            "uz": "Shifokor rejangizni toʻxtatdi. Dam oling — koʻrikdan keyin davom etadi.",
            "uz-Cyrl": "Шифокор режангизни тўхтатди. Дам олинг — кўрикдан кейин давом этади.",
        },
    },
    "plan_resumed": {
        "title": {
            "en": "Your plan is active again",
            "ru": "Ваш план снова активен",
            "uz": "Rejangiz yana faol",
            "uz-Cyrl": "Режангиз яна фаол",
        },
        "body": {
            "en": "Your plan has resumed. Open the app to continue today's session.",
            "ru": "Ваш план возобновлён. Откройте приложение, чтобы продолжить.",
            "uz": "Rejangiz davom etmoqda. Bugungi mashqni boshlash uchun ilovani oching.",
            "uz-Cyrl": "Режангиз давом этмоқда. Бугунги машқни бошлаш учун иловани очинг.",
        },
    },
    "teleconsult_scheduled": {
        "title": {
            "en": "Online appointment scheduled",
            "ru": "Назначена онлайн-консультация",
            "uz": "Onlayn qabul belgilandi",
            "uz-Cyrl": "Онлайн қабул белгиланди",
        },
        "body": {
            "en": "{doctor_name} scheduled a teleconsult on {appointment_time}.",
            "ru": "{doctor_name} назначил(а) онлайн-консультацию на {appointment_time}.",
            "uz": "{doctor_name} {appointment_time} ga onlayn qabul belgiladi.",
            "uz-Cyrl": "{doctor_name} {appointment_time} га онлайн қабул белгилади.",
        },
    },
    "teleconsult_rescheduled": {
        "title": {
            "en": "Appointment time changed",
            "ru": "Время приёма изменено",
            "uz": "Qabul vaqti oʻzgardi",
            "uz-Cyrl": "Қабул вақти ўзгарди",
        },
        "body": {
            "en": "Your teleconsult was moved to {appointment_time}.",
            "ru": "Ваша онлайн-консультация перенесена на {appointment_time}.",
            "uz": "Onlayn qabulingiz {appointment_time} ga koʻchirildi.",
            "uz-Cyrl": "Онлайн қабулингиз {appointment_time} га кўчирилди.",
        },
    },
    "teleconsult_cancelled": {
        "title": {
            "en": "Appointment cancelled",
            "ru": "Приём отменён",
            "uz": "Qabul bekor qilindi",
            "uz-Cyrl": "Қабул бекор қилинди",
        },
        "body": {
            "en": "Your teleconsult was cancelled. Your doctor will reach out to reschedule.",
            "ru": "Онлайн-консультация отменена. Доктор свяжется с вами для переноса.",
            "uz": "Onlayn qabul bekor qilindi. Shifokor yangi vaqt uchun bogʻlanadi.",
            "uz-Cyrl": "Онлайн қабул бекор қилинди. Шифокор янги вақт учун боғланади.",
        },
    },
    "medication_missed": {
        "title": {
            "en": "Missed dose?",
            "ru": "Пропустили приём?",
            "uz": "Dori oʻtkazib yuborildimi?",
            "uz-Cyrl": "Дори ўтказиб юборилдими?",
        },
        "body": {
            "en": "You haven't logged {drug_name} ({slot}) yet today. Take it if you still can, or mark it as done.",
            "ru": "Вы ещё не отметили приём {drug_name} ({slot}) сегодня. Примите, если ещё можно, или отметьте как выполненный.",
            "uz": "Bugun {drug_name} ({slot}) qabulini hali belgilamadingiz. Iloji boʻlsa qabul qiling yoki bajarildi deb belgilang.",
            "uz-Cyrl": "Бугун {drug_name} ({slot}) қабулини ҳали белгиламадингиз. Иложи бўлса қабул қилинг ёки бажарилди деб белгиланг.",
        },
    },
    "medication_missed_grouped": {
        "title": {
            "en": "Missed doses?",
            "ru": "Пропустили приём?",
            "uz": "Dorilar oʻtkazib yuborildimi?",
            "uz-Cyrl": "Дорилар ўтказиб юборилдими?",
        },
        "body": {
            "en": "You haven't logged {count} medications due at {slot} today. Take them if you still can, or mark them as done.",
            "ru": "Вы ещё не отметили приём {count} препаратов на {slot} сегодня. Примите, если ещё можно, или отметьте как выполненные.",
            "uz": "Bugun soat {slot} dagi {count} ta dori qabulini hali belgilamadingiz. Iloji boʻlsa qabul qiling yoki bajarildi deb belgilang.",
            "uz-Cyrl": "Бугун соат {slot} даги {count} та дори қабулини ҳали белгиламадингиз. Иложи бўлса қабул қилинг ёки бажарилди деб белгиланг.",
        },
    },
    # ── Caregiver-audience variants ──────────────────────────────────────
    #
    # medication_missed and adherence_nudge route to the patient AND fan out to
    # the patient's caregivers (see the router's rules table). The event carries
    # the patient-addressed template — "You haven't logged {drug_name}... Take
    # it if you still can" — which is the wrong reader for a caregiver's card.
    # The registry already keeps per-audience keys (adherence_nudge_patient,
    # patient_doses_missed), so these follow that convention and the router
    # prefers "<key>_caregiver" whenever one exists.
    #
    # Parameters deliberately match what the emitters already send
    # (missed_dose_notifier_job passes drug_name/dose/slot, or count/slot), so
    # nothing can render as a literal {token}. The ru/uz strings are adapted
    # from the adjacent patient_doses_missed and adherence_nudge_patient
    # entries rather than newly translated, and the adherence body is reused
    # from adherence_nudge_patient unchanged.
    "medication_missed_caregiver": {
        "title": {
            "en": "Missed dose",
            "ru": "Пропущен приём",
            "uz": "Dori qabuli oʻtkazib yuborildi",
            "uz-Cyrl": "Дори қабули ўтказиб юборилди",
        },
        "body": {
            "en": "{drug_name} ({slot}) has not been logged today.",
            "ru": "{drug_name} ({slot}) сегодня не отмечен.",
            "uz": "Bugun {drug_name} ({slot}) qabuli belgilanmadi.",
            "uz-Cyrl": "Бугун {drug_name} ({slot}) қабули белгиланмади.",
        },
    },
    "medication_missed_grouped_caregiver": {
        "title": {
            "en": "Missed doses",
            "ru": "Пропущены приёмы",
            "uz": "Dori qabullari oʻtkazib yuborildi",
            "uz-Cyrl": "Дори қабуллари ўтказиб юборилди",
        },
        "body": {
            "en": "{count} medications due at {slot} have not been logged today.",
            "ru": "{count} препаратов на {slot} сегодня не отмечены.",
            "uz": "Bugun soat {slot} dagi {count} ta dori belgilanmadi.",
            "uz-Cyrl": "Бугун соат {slot} даги {count} та дори белгиланмади.",
        },
    },
    "adherence_nudge_caregiver": {
        "title": {
            "en": "Exercises missed",
            "ru": "Упражнения пропущены",
            "uz": "Mashqlar bajarilmadi",
            "uz-Cyrl": "Машқлар бажарилмади",
        },
        "body": {
            "en": "A few short sessions this week will keep recovery on track.",
            "ru": "Несколько коротких занятий помогут восстановлению.",
            "uz": "Qisqa mashqlar tiklanishingizga yordam beradi.",
            "uz-Cyrl": "Қисқа машқлар тикланишингизга ёрдам беради.",
        },
    },
    # Written when the patient changes or withdraws what a family member can
    # see. Their key is "<alert_type>_caregiver" because `caregivers._title_for`
    # re-renders the TITLE from this registry on read — so it must stay
    # parameter-free, or a Russian reader gets a literal {token}. The BODY is
    # stored as rendered and may name the patient, since nothing re-renders it.
    "access_changed_caregiver": {
        "title": {
            "en": "Your access was updated",
            "ru": "Ваш доступ обновлён",
            "uz": "Sizning ruxsatingiz yangilandi",
            "uz-Cyrl": "Сизнинг рухсатингиз янгиланди",
        },
        "body": {
            "en": "{patient} changed what you can see in the app.",
            "ru": "{patient} изменил(а) то, что вам доступно в приложении.",
            "uz": "{patient} ilovada siz koʻra oladigan maʼlumotlarni oʻzgartirdi.",
            "uz-Cyrl": "{patient} иловада сиз кўра оладиган маълумотларни ўзгартирди.",
        },
    },
    "access_revoked_caregiver": {
        "title": {
            "en": "Your access was removed",
            "ru": "Ваш доступ отозван",
            "uz": "Sizning ruxsatingiz bekor qilindi",
            "uz-Cyrl": "Сизнинг рухсатингиз бекор қилинди",
        },
        "body": {
            "en": "{patient} removed your access. You can no longer see their information.",
            "ru": "{patient} отозвал(а) ваш доступ. Их данные больше не видны вам.",
            "uz": "{patient} ruxsatingizni bekor qildi. Endi ularning maʼlumotlari koʻrinmaydi.",
            "uz-Cyrl": "{patient} рухсатингизни бекор қилди. Энди уларнинг маълумотлари кўринмайди.",
        },
    },
    "patient_doses_missed": {
        "title": {
            "en": "Patient missed doses",
            "ru": "Пациент пропустил приём",
            "uz": "Bemor dori oʻtkazib yubordi",
            "uz-Cyrl": "Бемор дори ўтказиб юборди",
        },
        "body": {
            "en": "{patient_name} did not log {count} medications due at {slot} today.",
            "ru": "{patient_name} не отметил(а) приём {count} препаратов на {slot} сегодня.",
            "uz": "{patient_name}: bugun soat {slot} dagi {count} ta dori belgilanmadi.",
            "uz-Cyrl": "{patient_name}: бугун соат {slot} даги {count} та дори белгиланмади.",
        },
    },
    "patient_exercises_missed": {
        "title": {
            "en": "Patient missed exercises",
            "ru": "Пациент не выполнил упражнения",
            "uz": "Bemor mashqlarni bajarmadi",
            "uz-Cyrl": "Бемор машқларни бажармади",
        },
        "body": {
            "en": "{patient_name} did not finish {count} exercises today.",
            "ru": "{patient_name} не выполнил(а) {count} упражнений сегодня.",
            "uz": "{patient_name}: bugun {count} ta mashq bajarilmadi.",
            "uz-Cyrl": "{patient_name}: бугун {count} та машқ бажарилмади.",
        },
    },
    "medication_schedule_changed": {
        "title": {
            "en": "Medication schedule updated",
            "ru": "Расписание приёма обновлено",
            "uz": "Dori jadvali yangilandi",
            "uz-Cyrl": "Дори жадвали янгиланди",
        },
        "body": {
            "en": "Your doctor updated the schedule for {drug_name}. Check the new times in the app.",
            "ru": "Доктор обновил расписание для {drug_name}. Проверьте новое время в приложении.",
            "uz": "Shifokor {drug_name} jadvalini yangiladi. Ilovada yangi vaqtlarni koʻring.",
            "uz-Cyrl": "Шифокор {drug_name} жадвалини янгилади. Иловада янги вақтларни кўринг.",
        },
    },
    "abnormal_vital_alert": {
        "title": {
            "en": "Please check your reading",
            "ru": "Проверьте ваш показатель",
            "uz": "Koʻrsatkichingizni tekshiring",
            "uz-Cyrl": "Кўрсаткичингизни текширинг",
        },
        "body": {
            "en": "A recent reading was outside the usual range and was shared with your doctor. Recheck it, and contact your doctor if you feel unwell.",
            "ru": "Недавний показатель вышел за обычные пределы и передан доктору. Перепроверьте его и свяжитесь с доктором, если плохо себя чувствуете.",
            "uz": "Soʻnggi koʻrsatkich odatdagidan chetga chiqdi va shifokorga yuborildi. Qayta oʻlchang, oʻzingizni yomon his qilsangiz shifokorga murojaat qiling.",
            "uz-Cyrl": "Сўнгги кўрсаткич одатдагидан четга чиқди ва шифокорга юборилди. Қайта ўлчанг, ўзингизни ёмон ҳис қилсангиз шифокорга мурожаат қилинг.",
        },
    },
    "severe_symptom_alert": {
        "title": {
            "en": "Your report was received",
            "ru": "Ваше сообщение получено",
            "uz": "Xabaringiz qabul qilindi",
            "uz-Cyrl": "Хабарингиз қабул қилинди",
        },
        "body": {
            "en": "Your report was recorded.",
            "ru": "Ваше сообщение записано.",
            "uz": "Xabaringiz qayd etildi.",
            "uz-Cyrl": "Хабарингиз қайд этилди.",
        },
    },
    # The outcome of a notice to the patient's care team, as the router reported
    # it (host app/services/care_team_notice.py). Only what happened; no
    # clinical content, no emergency instruction.
    "care_team_notice_delivered": {
        "title": {
            "en": "Your report was received",
            "ru": "Ваше сообщение получено",
            "uz": "Xabaringiz qabul qilindi",
            "uz-Cyrl": "Хабарингиз қабул қилинди",
        },
        "body": {
            "en": "Your care team was notified about your report.",
            "ru": "Ваша команда по уходу уведомлена о вашем сообщении.",
            "uz": "Davolovchi jamoangiz xabaringizdan xabardor qilindi.",
            "uz-Cyrl": "Даволовчи жамоангиз хабарингиздан хабардор қилинди.",
        },
    },
    "care_team_notice_inbox": {
        "title": {
            "en": "Your report was received",
            "ru": "Ваше сообщение получено",
            "uz": "Xabaringiz qabul qilindi",
            "uz-Cyrl": "Хабарингиз қабул қилинди",
        },
        "body": {
            "en": "Your report was sent to your care team's inbox.",
            "ru": "Ваше сообщение отправлено во входящие вашей команды по уходу.",
            "uz": "Xabaringiz davolovchi jamoangizning kiruvchi xabarlariga yuborildi.",
            "uz-Cyrl": "Хабарингиз даволовчи жамоангизнинг кирувчи хабарларига юборилди.",
        },
    },
    "care_team_notice_failed": {
        "title": {
            "en": "Your report was saved",
            "ru": "Ваше сообщение сохранено",
            "uz": "Xabaringiz saqlandi",
            "uz-Cyrl": "Хабарингиз сақланди",
        },
        "body": {
            "en": "Your report was saved, but we could not reach your care team.",
            "ru": "Ваше сообщение сохранено, но связаться с вашей командой по уходу не удалось.",
            "uz": "Xabaringiz saqlandi, lekin davolovchi jamoangiz bilan bogʻlanib boʻlmadi.",
            "uz-Cyrl": "Хабарингиз сақланди, лекин даволовчи жамоангиз билан боғланиб бўлмади.",
        },
    },
    "care_team_notice_unconfirmed": {
        "title": {
            "en": "Your report was saved",
            "ru": "Ваше сообщение сохранено",
            "uz": "Xabaringiz saqlandi",
            "uz-Cyrl": "Хабарингиз сақланди",
        },
        "body": {
            "en": "Your report was saved. We could not confirm that it reached your care team.",
            "ru": "Ваше сообщение сохранено. Подтвердить, что оно дошло до вашей команды по уходу, не удалось.",
            "uz": "Xabaringiz saqlandi. U davolovchi jamoangizga yetib borganini tasdiqlab boʻlmadi.",
            "uz-Cyrl": "Хабарингиз сақланди. У даволовчи жамоангизга етиб борганини тасдиқлаб бўлмади.",
        },
    },
    "doctor_unassigned": {
        "title": {
            "en": "Your care team changed",
            "ru": "Ваша команда по уходу изменилась",
            "uz": "Davolovchi jamoangiz oʻzgardi",
            "uz-Cyrl": "Даволовчи жамоангиз ўзгарди",
        },
        "body": {
            "en": "Your doctor assignment has changed. Your clinic will connect you with your care team.",
            "ru": "Назначение вашего доктора изменилось. Клиника свяжет вас с командой по уходу.",
            "uz": "Shifokor biriktiruvi oʻzgardi. Klinika sizni davolovchi jamoa bilan bogʻlaydi.",
            "uz-Cyrl": "Шифокор бириктируви ўзгарди. Клиника сизни даволовчи жамоа билан боғлайди.",
        },
    },
    # ── Doctor ─────────────────────────────────────────────────────────────
    "plan_expiring_doctor": {
        "title": {
            "en": "Plan expiring: patient #{patient_id}",
            "ru": "План истекает: пациент #{patient_id}",
            "uz": "Reja tugayapti: bemor #{patient_id}",
            "uz-Cyrl": "Режа тугаяпти: бемор #{patient_id}",
        },
        "body": {
            "en": "Plan expires in {days_left} days. Review and renew or adjust.",
            "ru": "План заканчивается через {days_left} дн. Пересмотрите или продлите.",
            "uz": "Reja {days_left} kunda tugaydi. Yangilang yoki oʻzgartiring.",
            "uz-Cyrl": "Режа {days_left} кунда тугайди. Янгиланг ёки ўзгартиринг.",
        },
    },
    "plan_expired_doctor": {
        "title": {
            "en": "Plan expired: patient #{patient_id}",
            "ru": "План истёк: пациент #{patient_id}",
            "uz": "Reja tugadi: bemor #{patient_id}",
            "uz-Cyrl": "Режа тугади: бемор #{patient_id}",
        },
        "body": {
            "en": "Patient plan has expired. Schedule a follow-up and create a new plan.",
            "ru": "План пациента истёк. Назначьте повторный визит и создайте новый план.",
            "uz": "Bemor rejasi tugadi. Qayta qabul tayinlang va yangi reja tuzing.",
            "uz-Cyrl": "Бемор режаси тугади. Қайта қабул тайинланг ва янги режа тузинг.",
        },
    },
    "outcome_no_improvement": {
        "title": {
            "en": "No improvement: {patient_name}",
            "ru": "Нет улучшения: {patient_name}",
            "uz": "Yaxshilanish yoʻq: {patient_name}",
            "uz-Cyrl": "Яхшиланиш йўқ: {patient_name}",
        },
        "body": {
            "en": "Pain avg {avg_first} → {avg_second} over 14 days. Consider plan adjustment.",
            "ru": "Боль ср. {avg_first} → {avg_second} за 14 дней. Обновите план.",
            "uz": "Ogʻriq oʻrt. {avg_first} → {avg_second} 14 kun ichida. Rejani oʻzgartiring.",
            "uz-Cyrl": "Оғриқ ўрт. {avg_first} → {avg_second} 14 кун ичида. Режани ўзгартиринг.",
        },
    },
    "documentation_incomplete": {
        "title": {
            "en": "Documentation incomplete: plan #{plan_id}",
            "ru": "Документация неполная: план #{plan_id}",
            "uz": "Hujjat toʻliq emas: reja #{plan_id}",
            "uz-Cyrl": "Ҳужжат тўлиқ эмас: режа #{plan_id}",
        },
        "body": {
            "en": "Issues: {issues}. Review for compliance.",
            "ru": "Проблемы: {issues}. Проверьте для соответствия.",
            "uz": "Muammolar: {issues}. Tekshiring.",
            "uz-Cyrl": "Муаммолар: {issues}. Текширинг.",
        },
    },
    "adherence_alert_doctor": {
        "title": {
            "en": "Adherence alert: {patient_name}",
            "ru": "Снижение приверженности: {patient_name}",
            "uz": "Rejaga rioya ogohlantirishi: {patient_name}",
            "uz-Cyrl": "Режага риоя огоҳлантириши: {patient_name}",
        },
        "body": {
            "en": "{patient_name} missed 3+ sessions in the last week.",
            "ru": "{patient_name} пропустил(а) 3+ занятий за неделю.",
            "uz": "{patient_name} soʻnggi haftada 3+ sessiya oʻtkazib yuborgan.",
            "uz-Cyrl": "{patient_name} сўнгги ҳафтада 3+ сессия ўтказиб юборган.",
        },
    },
    "patient_alert_doctor": {
        "title": {
            "en": "Patient alert: {patient_name}",
            "ru": "Тревога пациента: {patient_name}",
            "uz": "Bemor ogohlantirishi: {patient_name}",
            "uz-Cyrl": "Бемор огоҳлантириши: {patient_name}",
        },
        "body": {
            "en": "Alert type: {alert_type}. Please review.",
            "ru": "Тип: {alert_type}. Пожалуйста, проверьте.",
            "uz": "Turi: {alert_type}. Tekshiring.",
            "uz-Cyrl": "Тури: {alert_type}. Текширинг.",
        },
    },
    "adverse_event_doctor": {
        "title": {
            "en": "Adverse event — {patient_name}",
            "ru": "Нежелательное явление — {patient_name}",
            "uz": "Yon taʼsir — {patient_name}",
            "uz-Cyrl": "Ён таъсир — {patient_name}",
        },
        "body": {
            "en": "Type: {event_type}, severity: {severity}.",
            "ru": "Тип: {event_type}, тяжесть: {severity}.",
            "uz": "Turi: {event_type}, ogʻirlik: {severity}.",
            "uz-Cyrl": "Тури: {event_type}, оғирлик: {severity}.",
        },
    },
    "safety_gate_blocked": {
        "title": {
            "en": "Safety gate blocked plan",
            "ru": "План заблокирован проверкой безопасности",
            "uz": "Reja xavfsizlik tekshiruvida bloklandi",
            "uz-Cyrl": "Режа хавфсизлик текширувида блокланди",
        },
        "body": {
            "en": "Plan for {patient_name} was held: {reason}. Manual approval required.",
            "ru": "План для {patient_name} приостановлен: {reason}. Требуется ручное одобрение.",
            "uz": "{patient_name} uchun reja toʻxtatildi: {reason}. Qoʻlda tasdiqlash talab qilinadi.",
            "uz-Cyrl": "{patient_name} учун режа тўхтатилди: {reason}. Қўлда тасдиқлаш талаб қилинади.",
        },
    },
    # ── Patient (extended set) ─────────────────────────────────────────────
    "emergency_alert": {
        "title": {
            "en": "Emergency alert recorded",
            "ru": "Экстренное обращение записано",
            "uz": "Shoshilinch murojaat qayd etildi",
            "uz-Cyrl": "Шошилинч мурожаат қайд этилди",
        },
        "body": {
            "en": "Your emergency alert was recorded.",
            "ru": "Ваше экстренное обращение записано.",
            "uz": "Shoshilinch murojaatingiz qayd etildi.",
            "uz-Cyrl": "Шошилинч мурожаатингиз қайд этилди.",
        },
    },
    "escalation_needed": {
        "title": {
            "en": "Please contact your doctor",
            "ru": "Свяжитесь с доктором",
            "uz": "Shifokor bilan bogʻlaning",
            "uz-Cyrl": "Шифокор билан боғланинг",
        },
        "body": {
            "en": "Your report was recorded.",
            "ru": "Ваше сообщение записано.",
            "uz": "Xabaringiz qayd etildi.",
            "uz-Cyrl": "Хабарингиз қайд этилди.",
        },
    },
    "plan_reviewed": {
        "title": {
            "en": "Your plan was reviewed",
            "ru": "Ваш план просмотрен",
            "uz": "Rejangiz koʻrib chiqildi",
            "uz-Cyrl": "Режангиз кўриб чиқилди",
        },
        "body": {
            "en": "Your doctor reviewed your plan. It continues as is.",
            "ru": "Доктор просмотрел ваш план. План продолжается.",
            "uz": "Shifokor rejangizni koʻrib chiqdi. Reja davom etadi.",
            "uz-Cyrl": "Шифокор режангизни кўриб чиқди. Режа давом этади.",
        },
    },
    "teleconsult_booking_request": {
        "title": {
            "en": "Teleconsult requested",
            "ru": "Запрос на телеконсультацию",
            "uz": "Onlayn qabul soʻraldi",
            "uz-Cyrl": "Онлайн қабул сўралди",
        },
        "body": {
            "en": "{patient_name} requested a session on {appointment_time}.",
            "ru": "{patient_name} запросил(а) сеанс на {appointment_time}.",
            "uz": "{patient_name} {appointment_time} ga qabul soʻradi.",
            "uz-Cyrl": "{patient_name} {appointment_time} га қабул сўради.",
        },
    },
    "teleconsult_cancelled_by_patient": {
        "title": {
            "en": "Teleconsult cancelled",
            "ru": "Телеконсультация отменена",
            "uz": "Onlayn qabul bekor qilindi",
            "uz-Cyrl": "Онлайн қабул бекор қилинди",
        },
        "body": {
            "en": "Patient cancelled the {appointment_time} session.",
            "ru": "Пациент отменил сеанс {appointment_time}.",
            "uz": "Bemor {appointment_time} dagi qabulni bekor qildi.",
            "uz-Cyrl": "Бемор {appointment_time} даги қабулни бекор қилди.",
        },
    },
    # ── Doctor (extended set) ──────────────────────────────────────────────
    # A clinician review raised from a check-in (RC-029). `review` is the review
    # code, localized through ACTION_LABELS; `pain_score` is the value reported.
    "checkin_review": {
        "title": {
            "en": "Check-in needs review — {patient_name}",
            "ru": "Отметка самочувствия требует проверки — {patient_name}",
            "uz": "Kunlik qayd koʻrib chiqilishi kerak — {patient_name}",
            "uz-Cyrl": "Кунлик қайд кўриб чиқилиши керак — {patient_name}",
        },
        "body": {
            "en": "{review}. Pain reported: {pain_score}. Review the check-in.",
            "ru": "{review}. Указанная боль: {pain_score}. Проверьте отметку.",
            "uz": "{review}. Bildirilgan ogʻriq: {pain_score}. Qaydni koʻrib chiqing.",
            "uz-Cyrl": "{review}. Билдирилган оғриқ: {pain_score}. Қайдни кўриб чиқинг.",
        },
    },
    "symptom_submitted": {
        "title": {
            "en": "New symptom report — {patient_name}",
            "ru": "Новое сообщение о симптоме — {patient_name}",
            "uz": "Yangi belgi xabari — {patient_name}",
            "uz-Cyrl": "Янги белги хабари — {patient_name}",
        },
        "body": {
            "en": "Severity: {severity}. Type: {symptom_type}. Pain: {pain_score}.",
            "ru": "Тяжесть: {severity}. Тип: {symptom_type}. Боль: {pain_score}.",
            "uz": "Ogʻirlik: {severity}. Turi: {symptom_type}. Ogʻriq: {pain_score}.",
            "uz-Cyrl": "Оғирлик: {severity}. Тури: {symptom_type}. Оғриқ: {pain_score}.",
        },
    },
    "vitals_submitted": {
        "title": {
            "en": "New vitals — {patient_name}",
            "ru": "Новые показатели — {patient_name}",
            "uz": "Yangi koʻrsatkichlar — {patient_name}",
            "uz-Cyrl": "Янги кўрсаткичлар — {patient_name}",
        },
        "body": {
            "en": "HR {hr}, BP {sbp}/{dbp}, SpO2 {spo2}%, Temp {temp}°C.",
            "ru": "ЧСС {hr}, АД {sbp}/{dbp}, SpO2 {spo2}%, Темп {temp}°C.",
            "uz": "Puls {hr}, qon bosimi {sbp}/{dbp}, SpO2 {spo2}%, harorat {temp}°C.",
            "uz-Cyrl": "Пульс {hr}, қон босими {sbp}/{dbp}, SpO2 {spo2}%, ҳарорат {temp}°C.",
        },
    },
    "critical_vitals_alert": {
        "title": {
            "en": "Critical vitals — patient #{patient_id}",
            "ru": "Критические показатели — пациент #{patient_id}",
            "uz": "Kritik koʻrsatkichlar — bemor #{patient_id}",
            "uz-Cyrl": "Критик кўрсаткичлар — бемор #{patient_id}",
        },
        "body": {
            "en": "Abnormal: {alerts}. Review immediately.",
            "ru": "Отклонения: {alerts}. Немедленно проверьте.",
            "uz": "Anormallik: {alerts}. Zudlik bilan tekshiring.",
            "uz-Cyrl": "Анормаллик: {alerts}. Зудлик билан текширинг.",
        },
    },
    "critical_lab_alert": {
        "title": {
            "en": "CRITICAL lab: {test_name} {direction}",
            "ru": "КРИТИЧЕСКИЙ анализ: {test_name} {direction}",
            "uz": "KRITIK tahlil: {test_name} {direction}",
            "uz-Cyrl": "КРИТИК таҳлил: {test_name} {direction}",
        },
        "body": {
            "en": "{patient_name}: {test_name} = {value} {unit} ({direction}). Immediate review.",
            "ru": "{patient_name}: {test_name} = {value} {unit} ({direction}). Срочный осмотр.",
            "uz": "{patient_name}: {test_name} = {value} {unit} ({direction}). Zudlik bilan tekshiring.",
            "uz-Cyrl": "{patient_name}: {test_name} = {value} {unit} ({direction}). Зудлик билан текширинг.",
        },
    },
    "abnormal_lab_result": {
        "title": {
            "en": "Abnormal lab: {test_name}",
            "ru": "Аномальный анализ: {test_name}",
            "uz": "Anormal tahlil: {test_name}",
            "uz-Cyrl": "Анормал таҳлил: {test_name}",
        },
        "body": {
            "en": "{patient_name}: {test_name} = {value} {unit} ({direction}). Review at next visit.",
            "ru": "{patient_name}: {test_name} = {value} {unit} ({direction}). Проверьте на следующем визите.",
            "uz": "{patient_name}: {test_name} = {value} {unit} ({direction}). Keyingi qabulda koʻring.",
            "uz-Cyrl": "{patient_name}: {test_name} = {value} {unit} ({direction}). Кейинги қабулда кўринг.",
        },
    },
    # Structural: no patient name (DC-2). The notice is stored and pushed; the
    # name is encrypted at rest and is shown only by the reader's patient view.
    "plan_pending_ai_approval": {
        "title": {
            "en": "Rehabilitation plan ready for review",
            "ru": "План реабилитации готов к проверке",
            "uz": "Reabilitatsiya rejasi koʻrib chiqishga tayyor",
            "uz-Cyrl": "Реабилитация режаси кўриб чиқишга тайёр",
        },
        "body": {
            "en": "A rehabilitation plan is ready. Review its evidence, safety checks, and prescription before approval.",
            "ru": "План реабилитации готов. Перед утверждением проверьте доказательства, безопасность и назначения.",
            "uz": "Reabilitatsiya rejasi tayyor. Tasdiqlashdan oldin dalillar, xavfsizlik tekshiruvlari va koʻrsatmalarni koʻrib chiqing.",
            "uz-Cyrl": "Реабилитация режаси тайёр. Тасдиқлашдан олдин далиллар, хавфсизлик текширувлари ва кўрсатмаларни кўриб чиқинг.",
        },
    },
    # A saved draft that is not a completed four-language plan (ROOT-LEDGER S2):
    # never announced as "ready". Structural, as plan_pending_ai_approval (DC-2).
    "plan_draft_incomplete": {
        "title": {
            "en": "Rehabilitation draft needs completion",
            "ru": "Черновик плана реабилитации требует доработки",
            "uz": "Reabilitatsiya rejasi qoralamasini toʻldirish kerak",
            "uz-Cyrl": "Реабилитация режаси қораламасини тўлдириш керак",
        },
        "body": {
            "en": "The generated draft is incomplete. Open it to see what is missing and complete it before approval.",
            "ru": "Созданный черновик неполный. Откройте его, чтобы увидеть, чего не хватает, и дополните перед утверждением.",
            "uz": "Yaratilgan qoralama toʻliq emas. Nima yetishmayotganini koʻrish uchun uni oching va tasdiqlashdan oldin toʻldiring.",
            "uz-Cyrl": "Яратилган қоралама тўлиқ эмас. Нима етишмаётганини кўриш учун уни очинг ва тасдиқлашдан олдин тўлдиринг.",
        },
    },
    "tier2_digest_summary": {
        "title": {
            "en": "{count} new alerts",
            "ru": "{count} новых уведомлений",
            "uz": "{count} ta yangi xabar",
            "uz-Cyrl": "{count} та янги хабар",
        },
        "body": {
            "en": "You have {count} important alerts{events_summary}.",
            "ru": "У вас {count} важных уведомлений{events_summary}.",
            "uz": "Sizda {count} ta muhim xabar bor{events_summary}.",
            "uz-Cyrl": "Сизда {count} та муҳим хабар бор{events_summary}.",
        },
    },
    "digest_morning_summary": {
        "title": {
            "en": "Morning digest — {count} updates",
            "ru": "Утренний дайджест — {count} обновлений",
            "uz": "Ertalabki sharh — {count} yangilanish",
            "uz-Cyrl": "Эрталабки шарҳ — {count} янгиланиш",
        },
        "body": {
            "en": "Your overnight summary: {count} items to review.",
            "ru": "Сводка за ночь: {count} элементов.",
            "uz": "Tungi sharh: {count} ta element.",
            "uz-Cyrl": "Тунги шарҳ: {count} та элемент.",
        },
    },
    "digest_evening_summary": {
        "title": {
            "en": "Evening digest — {count} updates",
            "ru": "Вечерний дайджест — {count} обновлений",
            "uz": "Kechki sharh — {count} yangilanish",
            "uz-Cyrl": "Кечки шарҳ — {count} янгиланиш",
        },
        "body": {
            "en": "Your end-of-day summary: {count} items to review.",
            "ru": "Сводка дня: {count} элементов.",
            "uz": "Kun yakuni: {count} ta element.",
            "uz-Cyrl": "Кун якуни: {count} та элемент.",
        },
    },
    # ── MDT (doctor) ───────────────────────────────────────────────────────
    "mdt_meeting_starting_reminder": {
        "title": {
            "en": "MDT meeting in {lead_label}",
            "ru": "Совещание МДК через {lead_label}",
            "uz": "MDT yigʻilish {lead_label} ichida",
            "uz-Cyrl": "MDT йиғилиш {lead_label} ичида",
        },
        "body": {
            "en": "Meeting starts at {start_time}.",
            "ru": "Начало в {start_time}.",
            "uz": "Boshlanadi: {start_time}.",
            "uz-Cyrl": "Бошланади: {start_time}.",
        },
    },
    "mdt_team_invitation": {
        "title": {
            "en": "MDT team invite",
            "ru": "Приглашение в команду МДК",
            "uz": "MDT jamoasiga taklif",
            "uz-Cyrl": "MDT жамоасига таклиф",
        },
        "body": {
            "en": 'You were added to team "{team_name}".',
            "ru": "Вас добавили в команду «{team_name}».",
            "uz": "Siz \"{team_name}\" jamoasiga qoʻshildingiz.",
            "uz-Cyrl": "Сиз \"{team_name}\" жамоасига қўшилдингиз.",
        },
    },
    "mdt_meeting_created": {
        "title": {
            "en": "New MDT meeting scheduled",
            "ru": "Запланировано совещание МДК",
            "uz": "Yangi MDT yigʻilish rejalashtirildi",
            "uz-Cyrl": "Янги MDT йиғилиш режалаштирилди",
        },
        "body": {
            "en": "Team {team_name}: meeting on {meeting_time}.",
            "ru": "Команда {team_name}: совещание {meeting_time}.",
            "uz": "Jamoa {team_name}: yigʻilish {meeting_time}.",
            "uz-Cyrl": "Жамоа {team_name}: йиғилиш {meeting_time}.",
        },
    },
    "mdt_meeting_updated": {
        "title": {
            "en": "MDT meeting updated",
            "ru": "Совещание МДК обновлено",
            "uz": "MDT yigʻilish yangilandi",
            "uz-Cyrl": "MDT йиғилиш янгиланди",
        },
        "body": {
            "en": "Team {team_name}: new time {meeting_time}.",
            "ru": "Команда {team_name}: новое время {meeting_time}.",
            "uz": "Jamoa {team_name}: yangi vaqt {meeting_time}.",
            "uz-Cyrl": "Жамоа {team_name}: янги вақт {meeting_time}.",
        },
    },
    "mdt_meeting_cancelled": {
        "title": {
            "en": "MDT meeting cancelled",
            "ru": "Совещание МДК отменено",
            "uz": "MDT yigʻilish bekor qilindi",
            "uz-Cyrl": "MDT йиғилиш бекор қилинди",
        },
        "body": {
            "en": "Team {team_name}: cancelled.",
            "ru": "Команда {team_name}: отменено.",
            "uz": "Jamoa {team_name}: bekor qilindi.",
            "uz-Cyrl": "Жамоа {team_name}: бекор қилинди.",
        },
    },
    "mdt_note_added": {
        "title": {
            "en": "MDT note added",
            "ru": "Новая заметка МДК",
            "uz": "MDT yangi yozuv",
            "uz-Cyrl": "MDT янги ёзув",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
            "uz-Cyrl": "{snippet}",
        },
    },
    "mdt_chat_new_message": {
        "title": {
            "en": "MDT chat: new message",
            "ru": "Чат МДК: новое сообщение",
            "uz": "MDT chat: yangi xabar",
            "uz-Cyrl": "MDT чат: янги хабар",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
            "uz-Cyrl": "{snippet}",
        },
    },
    # ── Consolidated doctor events (v2) ────────────────────────────────────
    # Replaces the per-action templates above. Caller sites pass an `action`
    # or `kind` param so a single template renders any sub-event variant.
    "patient_emergency": {
        "title": {
            "en": "Emergency: {patient_name}",
            "ru": "Экстренный случай: {patient_name}",
            "uz": "Shoshilinch holat: {patient_name}",
            "uz-Cyrl": "Шошилинч ҳолат: {patient_name}",
        },
        "body": {
            "en": "Patient triggered an emergency alert. Open the chart now.",
            "ru": "Пациент вызвал экстренную помощь. Откройте карту немедленно.",
            "uz": "Bemor shoshilinch yordam chaqirdi. Kartani zudlik bilan oching.",
            "uz-Cyrl": "Бемор шошилинч ёрдам чақирди. Картани зудлик билан очинг.",
        },
    },
    "patient_alert": {
        "title": {
            "en": "Patient alert: {patient_name}",
            "ru": "Тревога пациента: {patient_name}",
            "uz": "Bemor ogohlantirishi: {patient_name}",
            "uz-Cyrl": "Бемор огоҳлантириши: {patient_name}",
        },
        "body": {
            "en": "{kind}: {detail}. Review the chart.",
            "ru": "{kind}: {detail}. Откройте карту.",
            "uz": "{kind}: {detail}. Kartani tekshiring.",
            "uz-Cyrl": "{kind}: {detail}. Картани текширинг.",
        },
    },
    "plan_requires_review": {
        "title": {
            "en": "Plan needs your review",
            "ru": "План требует вашего пересмотра",
            "uz": "Reja koʻrigingizni talab qiladi",
            "uz-Cyrl": "Режа кўригингизни талаб қилади",
        },
        # Structural: no patient name (DC-2), as plan_pending_ai_approval.
        "body": {
            "en": "A plan is ready for review: {reason}. Approve before delivery.",
            "ru": "План готов к пересмотру: {reason}. Утвердите перед отправкой.",
            "uz": "Reja koʻrikka tayyor: {reason}. Yetkazishdan oldin tasdiqlang.",
            "uz-Cyrl": "Режа кўрикка тайёр: {reason}. Етказишдан олдин тасдиқланг.",
        },
    },
    "teleconsult_change": {
        "title": {
            "en": "Teleconsult {action}: {patient_name}",
            "ru": "Телеконсультация {action}: {patient_name}",
            "uz": "Onlayn qabul {action}: {patient_name}",
            "uz-Cyrl": "Онлайн қабул {action}: {patient_name}",
        },
        "body": {
            "en": "{appointment_time}. Tap to open the booking.",
            "ru": "{appointment_time}. Откройте запись.",
            "uz": "{appointment_time}. Qabulni oching.",
            "uz-Cyrl": "{appointment_time}. Қабулни очинг.",
        },
    },
    "mdt_meeting_change": {
        "title": {
            "en": "MDT meeting {action}: {team_name}",
            "ru": "Совещание МДК {action}: {team_name}",
            "uz": "MDT yigʻilish {action}: {team_name}",
            "uz-Cyrl": "MDT йиғилиш {action}: {team_name}",
        },
        "body": {
            "en": "{meeting_time}. Open the meeting details.",
            "ru": "{meeting_time}. Откройте детали совещания.",
            "uz": "{meeting_time}. Yigʻilish tafsilotlarini koʻring.",
            "uz-Cyrl": "{meeting_time}. Йиғилиш тафсилотларини кўринг.",
        },
    },
    "mdt_activity": {
        "title": {
            "en": "{kind}: {team_name}",
            "ru": "{kind}: {team_name}",
            "uz": "{kind}: {team_name}",
            "uz-Cyrl": "{kind}: {team_name}",
        },
        "body": {
            "en": "{author}: {snippet}",
            "ru": "{author}: {snippet}",
            "uz": "{author}: {snippet}",
            "uz-Cyrl": "{author}: {snippet}",
        },
    },
    "medication_interaction": {
        "title": {
            "en": "Drug interaction: {patient_name}",
            "ru": "Взаимодействие препаратов: {patient_name}",
            "uz": "Dori oʻzaro taʼsiri: {patient_name}",
            "uz-Cyrl": "Дори ўзаро таъсири: {patient_name}",
        },
        "body": {
            "en": "{drug_a} ↔ {drug_b}: {severity}. Review medications.",
            "ru": "{drug_a} ↔ {drug_b}: {severity}. Проверьте препараты.",
            "uz": "{drug_a} ↔ {drug_b}: {severity}. Dorilarni tekshiring.",
            "uz-Cyrl": "{drug_a} ↔ {drug_b}: {severity}. Дориларни текширинг.",
        },
    },
    "doctor_message": {
        "title": {
            "en": "Message from {sender_name}",
            "ru": "Сообщение от {sender_name}",
            "uz": "{sender_name} dan xabar",
            "uz-Cyrl": "{sender_name} дан хабар",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
            "uz-Cyrl": "{snippet}",
        },
    },
    "eb_digest": {
        "title": {
            "en": "Evidence update: {topic}",
            "ru": "Обновление доказательной базы: {topic}",
            "uz": "Dalillar yangilandi: {topic}",
            "uz-Cyrl": "Далиллар янгиланди: {topic}",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
            "uz-Cyrl": "{snippet}",
        },
    },
    "adherence_summary": {
        "title": {
            "en": "Adherence drop: {patient_name}",
            "ru": "Снижение приверженности: {patient_name}",
            "uz": "Rejaga rioya pasaydi: {patient_name}",
            "uz-Cyrl": "Режага риоя пасайди: {patient_name}",
        },
        "body": {
            "en": "{missed_count} missed sessions in the last {window_days} days. Consider outreach.",
            "ru": "{missed_count} пропущенных занятий за {window_days} дн. Свяжитесь с пациентом.",
            "uz": "Soʻnggi {window_days} kun ichida {missed_count} ta sessiya oʻtkazib yuborilgan. Bemor bilan bogʻlaning.",
            "uz-Cyrl": "Сўнгги {window_days} кун ичида {missed_count} та сессия ўтказиб юборилган. Бемор билан боғланинг.",
        },
    },
    "follow_up_reminder": {
        "title": {
            "en": "Follow-up needed: {patient_name}",
            "ru": "Требуется повторный визит: {patient_name}",
            "uz": "Qayta qabul kerak: {patient_name}",
            "uz-Cyrl": "Қайта қабул керак: {patient_name}",
        },
        "body": {
            "en": "Plan {status} in {days_left} days. Schedule the next review.",
            "ru": "План {status} через {days_left} дн. Назначьте следующий осмотр.",
            "uz": "Reja {days_left} kunda {status}. Keyingi qabulni rejalashtiring.",
            "uz-Cyrl": "Режа {days_left} кунда {status}. Кейинги қабулни режалаштиринг.",
        },
    },
    "patient_plan_start_delayed": {
        "title": {
            "en": "Patient delayed plan start: {patient_name}",
            "ru": "Пациент отложил начало плана: {patient_name}",
            "uz": "Bemor reja boshlanishini kechiktirdi: {patient_name}",
            "uz-Cyrl": "Бемор режа бошланишини кечиктирди: {patient_name}",
        },
        "body": {
            "en": "Reason: {reason}. The plan was delivered {days} days ago and has not started.",
            "ru": "Причина: {reason}. План доставлен {days} дн. назад и ещё не начат.",
            "uz": "Sabab: {reason}. Reja {days} kun oldin yuborilgan va hali boshlanmagan.",
            "uz-Cyrl": "Сабаб: {reason}. Режа {days} кун олдин юборилган ва ҳали бошланмаган.",
        },
    },
    "patient_self_paused": {
        "title": {
            "en": "Patient paused their plan: {patient_name}",
            "ru": "Пациент приостановил план: {patient_name}",
            "uz": "Bemor rejasini toʻxtatdi: {patient_name}",
            "uz-Cyrl": "Бемор режасини тўхтатди: {patient_name}",
        },
        "body": {
            "en": "Reason: {reason}. Review the chart if follow-up is needed.",
            "ru": "Причина: {reason}. Откройте карту, если нужен контроль.",
            "uz": "Sabab: {reason}. Kuzatuv kerak boʻlsa, kartani koʻring.",
            "uz-Cyrl": "Сабаб: {reason}. Кузатув керак бўлса, картани кўринг.",
        },
    },
    "patient_self_resumed": {
        "title": {
            "en": "Patient resumed their plan: {patient_name}",
            "ru": "Пациент возобновил план: {patient_name}",
            "uz": "Bemor rejasini davom ettirdi: {patient_name}",
            "uz-Cyrl": "Бемор режасини давом эттирди: {patient_name}",
        },
        "body": {
            "en": "{patient_name} resumed their rehabilitation plan after {pause_days} days paused.",
            "ru": "{patient_name} возобновил(а) план после {pause_days} дн. паузы.",
            "uz": "{patient_name} {pause_days} kun toʻxtagandan soʻng rejani davom ettirdi.",
            "uz-Cyrl": "{patient_name} {pause_days} кун тўхтагандан сўнг режани давом эттирди.",
        },
    },
    # ── Patient — §6 tomorrow preview ──────────────────────────────────────
    # Deliberately a COUNT and a time, not a task list. §18.5 asks for a
    # "concise preview"; a lock-screen wall of exercise names the evening
    # before is the anti-fatigue failure §8 exists to prevent.
    "tomorrow_preview": {
        "title": {
            "en": "Tomorrow's plan",
            "ru": "План на завтра",
            "uz": "Ertangi reja",
            "uz-Cyrl": "Эртанги режа",
        },
        "body": {
            "en": "{task_count} tasks scheduled for tomorrow. {note}",
            "ru": "Завтра запланировано {task_count} заданий. {note}",
            "uz": "Ertaga {task_count} ta vazifa rejalashtirilgan. {note}",
            "uz-Cyrl": "Эртага {task_count} та вазифа режалаштирилган. {note}",
        },
    },
    # ── Doctor — §18.9 escalation ──────────────────────────────────────────
    # Names the ORIGINAL recipient and how long it waited. A second clinician
    # being paged needs to know this is a hand-off, not a new event — without
    # that they may duplicate a call the first doctor already made.
    "escalation_unacknowledged": {
        "title": {
            "en": "Escalated: unacknowledged alert for {patient_name}",
            "ru": "Эскалация: неподтверждённая тревога, {patient_name}",
            "uz": "Eskalatsiya: tasdiqlanmagan ogohlantirish, {patient_name}",
            "uz-Cyrl": "Эскалация: тасдиқланмаган огоҳлантириш, {patient_name}",
        },
        "body": {
            "en": "A critical alert has gone unacknowledged for {waited_minutes} min. Please review {patient_name} now.",
            "ru": "Критическая тревога не подтверждена {waited_minutes} мин. Проверьте пациента {patient_name} сейчас.",
            "uz": "Kritik ogohlantirish {waited_minutes} daqiqa tasdiqlanmadi. {patient_name} ni hozir tekshiring.",
            "uz-Cyrl": "Критик огоҳлантириш {waited_minutes} дақиқа тасдиқланмади. {patient_name} ни ҳозир текширинг.",
        },
    },
    # ── Doctor — §16 financial ─────────────────────────────────────────────
    # Every body states the amount AND its currency, because §16 requires the
    # backend to be the financial truth: a number without its unit invites the
    # frontend to supply one.
    "finance_subscription_attributed": {
        "title": {
            "en": "New subscription attributed",
            "ru": "Новая подписка закреплена",
            "uz": "Yangi obuna biriktirildi",
            "uz-Cyrl": "Янги обуна бириктирилди",
        },
        "body": {
            "en": "A patient subscription was attributed to you. Your 33% share is {amount} {currency}.",
            "ru": "Подписка пациента закреплена за вами. Ваша доля 33% — {amount} {currency}.",
            "uz": "Bemor obunasi sizga biriktirildi. 33% ulushingiz — {amount} {currency}.",
            "uz-Cyrl": "Бемор обунаси сизга бириктирилди. 33% улушингиз — {amount} {currency}.",
        },
    },
    "finance_share_earned": {
        "title": {
            "en": "Share earned",
            "ru": "Доля начислена",
            "uz": "Ulush hisoblandi",
            "uz-Cyrl": "Улуш ҳисобланди",
        },
        "body": {
            "en": "{amount} {currency} moved to earned.",
            "ru": "{amount} {currency} переведено в начисленные.",
            "uz": "{amount} {currency} hisoblangan holatga oʻtdi.",
            "uz-Cyrl": "{amount} {currency} ҳисобланган ҳолатга ўтди.",
        },
    },
    "finance_share_payable": {
        "title": {
            "en": "Share now payable",
            "ru": "Доля готова к выплате",
            "uz": "Ulush toʻlovga tayyor",
            "uz-Cyrl": "Улуш тўловга тайёр",
        },
        "body": {
            "en": "{amount} {currency} is payable and queued for the next payout run.",
            "ru": "{amount} {currency} готово к выплате в следующем цикле.",
            "uz": "{amount} {currency} keyingi toʻlov siklida toʻlanadi.",
            "uz-Cyrl": "{amount} {currency} кейинги тўлов циклида тўланади.",
        },
    },
    "finance_payment_completed": {
        "title": {
            "en": "Payment completed",
            "ru": "Выплата завершена",
            "uz": "Toʻlov yakunlandi",
            "uz-Cyrl": "Тўлов якунланди",
        },
        "body": {
            "en": "{amount} {currency} has been paid. Reference {reference}.",
            "ru": "{amount} {currency} выплачено. Референс {reference}.",
            "uz": "{amount} {currency} toʻlandi. Havola {reference}.",
            "uz-Cyrl": "{amount} {currency} тўланди. Ҳавола {reference}.",
        },
    },
    "finance_adjustment_reversal": {
        "title": {
            "en": "Earnings adjusted",
            "ru": "Начисления скорректированы",
            "uz": "Hisob-kitob tuzatildi",
            "uz-Cyrl": "Ҳисоб-китоб тузатилди",
        },
        "body": {
            "en": "{amount} {currency} was reversed or adjusted: {reason}.",
            "ru": "{amount} {currency} возвращено или скорректировано: {reason}.",
            "uz": "{amount} {currency} qaytarildi yoki tuzatildi: {reason}.",
            "uz-Cyrl": "{amount} {currency} қайтарилди ёки тузатилди: {reason}.",
        },
    },
    "finance_reconciliation_required": {
        "title": {
            "en": "Reconciliation needs your input",
            "ru": "Требуется сверка",
            "uz": "Solishtirish talab qilinadi",
            "uz-Cyrl": "Солиштириш талаб қилинади",
        },
        "body": {
            "en": "{count} ledger entries need review before payout. Open Earnings to resolve.",
            "ru": "{count} записей требуют проверки до выплаты. Откройте «Доходы».",
            "uz": "{count} ta yozuv toʻlovdan oldin koʻrikni talab qiladi. «Daromad» boʻlimini oching.",
            "uz-Cyrl": "{count} та ёзув тўловдан олдин кўрикни талаб қилади. «Даромад» бўлимини очинг.",
        },
    },
    "finance_subscription_expiring": {
        "title": {
            "en": "Subscription expiring",
            "ru": "Подписка истекает",
            "uz": "Obuna tugayapti",
            "uz-Cyrl": "Обуна тугаяпти",
        },
        "body": {
            "en": "An attributed subscription expires in {days_left} days.",
            "ru": "Закреплённая подписка истекает через {days_left} дн.",
            "uz": "Biriktirilgan obuna {days_left} kundan keyin tugaydi.",
            "uz-Cyrl": "Бириктирилган обуна {days_left} кундан кейин тугайди.",
        },
    },
    # ── The patient, when the reader cannot name them (W6-3) ──────────────
    # Notices are stored without the patient's name; a reader resolves it from
    # the row's patient_id (notification_identity.PatientNames). This label is
    # rendered instead when it cannot, and is the durable English fallback.
    "patient_name_fallback": {
        "title": {
            "en": "Patient",
            "ru": "Пациент",
            "uz": "Bemor",
            "uz-Cyrl": "Бемор",
        },
        "body": {
            "en": "Patient",
            "ru": "Пациент",
            "uz": "Bemor",
            "uz-Cyrl": "Бемор",
        },
    },
    # ── Patient bundle (shared) ────────────────────────────────────────────
    "per_patient_bundle": {
        "title": {
            "en": "{patient_name}: {count} updates",
            "ru": "{patient_name}: {count} обновлений",
            "uz": "{patient_name}: {count} ta yangilik",
            "uz-Cyrl": "{patient_name}: {count} та янгилик",
        },
        "body": {
            "en": "{summary}",
            "ru": "{summary}",
            "uz": "{summary}",
            "uz-Cyrl": "{summary}",
        },
    },
}


# ── Lock-screen privacy ────────────────────────────────────────────────────
#
# A push notification's title and body go into the provider's "notification"
# block, which is the LOCK SCREEN PREVIEW: it is rendered by the OS on a locked
# device, to whoever is holding it. There was no redaction between the rendered
# body and FCM/APNS, so every template that interpolates a name or a clinical
# value put it there -- "{patient_name} reported no improvement", a blood
# pressure, a drug name, a message snippet.
#
# Safety is DERIVED from the template text rather than hand-labelled, because a
# list of 95 template keys maintained by hand is the same failure mode as the
# erasure cascade: correct on the day it is written and wrong by the next commit.
# A template is unsafe if any of its strings, in any language, interpolates a
# placeholder naming a person, a medicine, a measurement, or free text.
#
# An unsafe template still sends -- it sends a GENERIC preview. The real content
# is unchanged in the app, which fetches it by the notification_id already in the
# push data payload, so this needs no mobile change: the lock screen says
# something happened, and the device owner unlocks to find out what.
PHI_PLACEHOLDERS = frozenset({
    # People
    "patient_name", "patient", "patient_id", "doctor_name", "sender_name",
    "author", "name", "lead_label", "team_name",
    # Medicines and doses
    "drug_name", "drugs", "drug_a", "drug_b", "dose",
    # Measurements and findings
    "test_name", "value", "unit", "pain_score", "hr", "sbp", "dbp", "spo2",
    "temp", "severity", "symptom_type", "alert_type", "event_type", "direction",
    "avg_first", "avg_second",
    # Free text and clinical summaries -- unbounded, so never previewable
    "snippet", "summary", "note", "detail", "fact", "issues", "reason",
    "events_summary", "alerts", "topic", "tip",
    # Identifiers that link back to a person
    "plan_id", "session_code", "reference",
})

# Shown in place of an unsafe preview. A key rather than a literal so it
# localizes like everything else.
PRIVATE_PREVIEW_KEY = "_private_preview"


def _template_placeholders(template_key: str) -> set:
    """Every placeholder this template interpolates, across all languages."""
    import re

    entry = TEMPLATES.get(template_key) or {}
    found = set()
    for field in ("title", "body"):
        for text_value in (entry.get(field) or {}).values():
            found.update(re.findall(r"\{(\w+)\}", text_value or ""))
    return found


def preview_is_safe(template_key: Optional[str]) -> bool:
    """True when this template's rendered text may appear on a locked screen.

    Fails CLOSED: an unknown key, or no key at all, is not safe. A caller that
    cannot say which template it is cannot promise the text carries no PHI.
    """
    if not template_key or template_key not in TEMPLATES:
        return False
    return not (_template_placeholders(template_key) & PHI_PLACEHOLDERS)


def lock_screen_preview(
    template_key: Optional[str], lang: Optional[str], title: str, body: str
) -> Tuple[str, str]:
    """The (title, body) safe to hand the push provider for its preview.

    Safe templates pass through unchanged. Unsafe ones -- and anything whose
    template cannot be identified -- get the generic notice.
    """
    if preview_is_safe(template_key):
        return title, body
    return render(PRIVATE_PREVIEW_KEY, lang, None, fallback_title="MyRehab", fallback_body="")


def _canonical_lang(lang: Optional[str]) -> Optional[str]:
    """The reader locale `lang` names, or None. Spelling only, never a substitution:
    "uz_Cyrl"/"UZ-CYRL" are uz-cyrl, "uz-Latn" is uz, "ru-RU" is ru."""
    lowered = (lang or "").strip().lower().replace("_", "-")
    if lowered in (_CYRILLIC_LANG, "uz-cyrillic"):
        return _CYRILLIC_LANG
    if lowered in _SUPPORTED_LANGS:
        return lowered
    if lowered in ("uz-latn", "uz-latin"):
        return "uz"
    primary = lowered.split("-", 1)[0]
    if primary in _SUPPORTED_LANGS and primary != "uz":
        return primary
    return None


def _pick_lang(lang: Optional[str]) -> str:
    served = _canonical_lang(lang)
    if served is not None:
        return served
    # An absent or unsupported language is served in the default, and that is said, not hidden.
    _record_substitution(lang, _DEFAULT_LANG, "unsupported" if (lang or "").strip() else "absent")
    return _DEFAULT_LANG


def _block_text(block: Mapping[str, str], target: str) -> Optional[str]:
    """The written text of `block` in `target` (a resolved reader locale), or None."""
    if target == _CYRILLIC_LANG:
        return block.get(_CYRILLIC_KEY) or block.get(_CYRILLIC_LANG)
    return block.get(target)


_ISO_PARAM_RE = __import__("re").compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:?\d{2}|Z)?$"
)


def _pretty_param(value: Any) -> Any:
    """Trim ugly ISO timestamps that leak into rendered text.

    Date params arrive as raw `datetime.isoformat()` strings (e.g.
    "2026-05-25T11:40:00+05:00"). Patients see the literal — drop the
    seconds, timezone, and T-separator so the rendered notification reads
    like "2026-05-25 11:40" instead.
    """
    if isinstance(value, str) and _ISO_PARAM_RE.match(value):
        head = value.replace("T", " ", 1)
        # Drop timezone suffix if present
        for sep in ("+", "Z"):
            idx = head.rfind(sep)
            if sep == "+" and idx > 10:  # skip dash inside date
                head = head[:idx]
                break
            if sep == "Z" and head.endswith("Z"):
                head = head[:-1]
        # Keep YYYY-MM-DD HH:MM only
        date_part, _, rest = head.partition(" ")
        if rest:
            hhmm = ":".join(rest.split(":")[:2])
            return f"{date_part} {hhmm}"
        return head
    return value


# Sub-token vocabulary used inside consolidated templates. Caller passes the
# canonical English token (e.g. `action="cancelled"`); render() swaps it for
# the recipient-language label so the final string reads naturally.
ACTION_LABELS: Dict[str, Dict[str, Dict[str, str]]] = {
    # Check-in review codes (RC-029). Functional statements of what was reported
    # or what is missing -- no clinical judgement is added.
    "checkin_review": {
        "PLAN_STOP_THRESHOLD_UNAVAILABLE": {
            "en": "The plan records no pain stop threshold to judge the reported pain",
            "ru": "В плане не указан порог боли для оценки сообщённой боли",
            "uz": "Rejada bildirilgan ogʻriqni baholash uchun ogʻriq chegarasi koʻrsatilmagan",
            "uz-Cyrl": "Режада билдирилган оғриқни баҳолаш учун оғриқ чегараси кўрсатилмаган",
        },
        "PAIN_ABOVE_PLAN_STOP_THRESHOLD": {
            "en": "Reported pain is above the plan's stop threshold",
            "ru": "Сообщённая боль выше порога остановки в плане",
            "uz": "Bildirilgan ogʻriq rejadagi toʻxtatish chegarasidan yuqori",
            "uz-Cyrl": "Билдирилган оғриқ режадаги тўхтатиш чегарасидан юқори",
        },
    },
    # RU adjective endings agree with the subject noun of the title (feminine
    # "телеконсультация", neuter "совещание"). UZ uses past-passive verbs.
    "teleconsult_change": {
        "booked": {"en": "booked", "ru": "забронирована", "uz": "bronlandi", "uz-Cyrl": "бронланди"},
        "cancelled": {"en": "cancelled", "ru": "отменена", "uz": "bekor qilindi", "uz-Cyrl": "бекор қилинди"},
    },
    "mdt_meeting_change": {
        "created": {"en": "scheduled", "ru": "запланировано", "uz": "rejalashtirildi", "uz-Cyrl": "режалаштирилди"},
        "updated": {"en": "updated", "ru": "обновлено", "uz": "yangilandi", "uz-Cyrl": "янгиланди"},
        "cancelled": {"en": "cancelled", "ru": "отменено", "uz": "bekor qilindi", "uz-Cyrl": "бекор қилинди"},
    },
    "mdt_activity": {
        "chat": {"en": "MDT chat", "ru": "Чат МДК", "uz": "MDT chat", "uz-Cyrl": "MDT чат"},
        "note": {"en": "MDT note", "ru": "Заметка МДК", "uz": "MDT yozuv", "uz-Cyrl": "MDT ёзув"},
    },
    "follow_up_reminder": {
        "expiring": {"en": "expires", "ru": "истекает", "uz": "tugaydi", "uz-Cyrl": "тугайди"},
        "expired": {"en": "expired", "ru": "истёк", "uz": "tugagan", "uz-Cyrl": "тугаган"},
    },
    "patient_alert": {
        "vital": {"en": "Vital sign", "ru": "Витал", "uz": "Vital koʻrsatkich", "uz-Cyrl": "Витал кўрсаткич"},
        "lab": {"en": "Lab result", "ru": "Лаб. результат", "uz": "Tahlil natijasi", "uz-Cyrl": "Таҳлил натижаси"},
        "deterioration": {"en": "Deterioration", "ru": "Ухудшение", "uz": "Yomonlashish", "uz-Cyrl": "Ёмонлашиш"},
    },
    # Lead-time labels shared by every reminder template ({lead_label}).
    # Caller passes the canonical token ("10min" / "60min"); render swaps
    # for the language-appropriate phrasing so MDT + teleconsult reminders
    # speak the doctor's locale.
    "_lead_label": {
        "10min": {"en": "10 minutes", "ru": "10 минут", "uz": "10 daqiqa", "uz-Cyrl": "10 дақиқа"},
        "60min": {"en": "1 hour", "ru": "1 час", "uz": "1 soat", "uz-Cyrl": "1 соат"},
    },
}

# Params that ACTION_LABELS lookup applies to, per template_key.
_LOCALIZED_PARAM_KEYS: Dict[str, Tuple[str, ...]] = {
    "teleconsult_change": ("action",),
    "mdt_meeting_change": ("action",),
    "mdt_activity": ("kind",),
    "follow_up_reminder": ("status",),
    "patient_alert": ("kind",),
    "checkin_review": ("review",),
}


# Param-keyed shared vocabulary — applies regardless of template_key.
# Used by every reminder template that takes `{lead_label}` so a 10-min
# vs 1-hour cron-driven reminder reads naturally in the doctor's locale
# without per-template duplication.
_SHARED_LOCALIZED_PARAMS: Dict[str, str] = {
    "lead_label": "_lead_label",
}

# Escalation code → trilingual label used to compose {reason} in plan_requires_review
# at render time from structured escalation_codes in template_params.
_ESCALATION_CODE_LABELS: Dict[str, Dict[str, str]] = {
    # Ported from the running production image (32188c53, never merged).
    # main still EMITS these codes (generation_notifications.py,
    # candidate_runner.py) but had no labels for them, so a Russian or
    # Uzbek doctor read the raw code in English via the
    # `code.replace("_", " ")` fallback -- on the alert that explains why a
    # generated plan needs review.
    "unverifiable_claim_withheld": {
        "en": "unverifiable clinical claims withheld",
        "ru": "непроверяемых клинических утверждений скрыто",
        "uz": "tasdiqlab boʻlmaydigan klinik xulosalar ushlab turildi",
        "uz-Cyrl": "тасдиқлаб бўлмайдиган клиник хулосалар ушлаб турилди",
    },
    "clinical_gaps_disclosed": {
        "en": "clinical gaps disclosed",
        "ru": "выявленных клинических пробелов",
        "uz": "aniqlangan klinik boʻshliqlar",
        "uz-Cyrl": "аниқланган клиник бўшлиқлар",
    },
    "case_obligation_uncovered": {
        "en": "case obligations not covered",
        "ru": "неохваченных требований случая",
        "uz": "qamrab olinmagan klinik talablar",
        "uz-Cyrl": "қамраб олинмаган клиник талаблар",
    },
    "case_claim_not_independently_entailed": {
        "en": "case claims lacking independent support",
        "ru": "утверждений по случаю без независимого подтверждения",
        "uz": "mustaqil dalil bilan tasdiqlanmagan holat xulosalari",
        "uz-Cyrl": "мустақил далил билан тасдиқланмаган ҳолат хулосалари",
    },
    "record_case_conflict": {
        "en": "record and case conflicts",
        "ru": "противоречий между записью и случаем",
        "uz": "tibbiy yozuv va holat oʻrtasidagi ziddiyatlar",
        "uz-Cyrl": "тиббий ёзув ва ҳолат ўртасидаги зиддиятлар",
    },
    "clinical_context_requires_clinician_input": {
        "en": "clinical context needing clinician input",
        "ru": "клинических обстоятельств, требующих участия врача",
        "uz": "shifokor izohini talab qiluvchi klinik holatlar",
        "uz-Cyrl": "шифокор изоҳини талаб қилувчи клиник ҳолатлар",
    },
    "fabricated_patient_data": {
        "en": "patient details not supported by the record",
        "ru": "данных пациента без подтверждения в записи",
        "uz": "yozuv bilan tasdiqlanmagan bemor maʼlumotlari",
        "uz-Cyrl": "ёзув билан тасдиқланмаган бемор маълумотлари",
    },
    "ungrounded_invention_withheld": {
        "en": "unsupported generated exercises withheld",
        "ru": "созданных упражнений без обоснования скрыто",
        "uz": "dalilsiz yaratilgan mashqlar ushlab turildi",
        "uz-Cyrl": "далилсиз яратилган машқлар ушлаб турилди",
    },
    "red_flag": {
        "en": "red flags",
        "ru": "красные флаги",
        "uz": "qizil bayroqlar",
        "uz-Cyrl": "қизил байроқлар",
    },
    "allergy_hit": {
        "en": "allergy cross-check hits",
        "ru": "аллергия обнаружена",
        "uz": "allergiya aniqlandi",
        "uz-Cyrl": "аллергия аниқланди",
    },
    "pregnant": {
        "en": "pregnancy review required",
        "ru": "необходима проверка беременности",
        "uz": "homiladorlik koʻrigi kerak",
        "uz-Cyrl": "ҳомиладорлик кўриги керак",
    },
    "caution_verdict": {
        "en": "caution verdict",
        "ru": "вердикт осторожности",
        "uz": "ehtiyotkorlik verdikti",
        "uz-Cyrl": "эҳтиёткорлик вердикти",
    },
    "block_ddi": {
        "en": "block-severity drug interactions",
        "ru": "блокирующие взаимодействия препаратов",
        "uz": "bloklangan dori oʻzaro taʼsiri",
        "uz-Cyrl": "блокланган дори ўзаро таъсири",
    },
    "deterministic_ddi": {
        "en": "drug interactions",
        "ru": "взаимодействия препаратов",
        "uz": "dori oʻzaro taʼsiri",
        "uz-Cyrl": "дори ўзаро таъсири",
    },
    "coverage_gap": {
        "en": "drug-safety facts to review",
        "ru": "факты безопасности лекарств требуют проверки",
        "uz": "tekshirilishi lozim dori xavfsizligi faktlari",
        "uz-Cyrl": "текширилиши лозим дори хавфсизлиги фактлари",
    },
    "unrecognized_drug": {
        "en": "unrecognized drugs",
        "ru": "неизвестные препараты",
        "uz": "nomaʼlum dorilar",
        "uz-Cyrl": "номаълум дорилар",
    },
    "exercise_contraindication": {
        "en": "exercise contraindications",
        "ru": "противопоказания к упражнениям",
        "uz": "mashq kontrendikatsiyalari",
        "uz-Cyrl": "машқ контрендикациялари",
    },
    "invented_fraction_exceeded": {
        "en": "AI-suggested exercises over the safe limit",
        "ru": "упражнений ИИ сверх нормы",
        "uz": "ruxsat darajasidan ortiq SI mashqlari",
        "uz-Cyrl": "рухсат даражасидан ортиқ СИ машқлари",
    },
    "invented_without_video": {
        "en": "AI-suggested exercises without a video",
        "ru": "упражнения ИИ без видео",
        "uz": "videosiz SI mashqlari",
        "uz-Cyrl": "видеосиз СИ машқлари",
    },
    # The codes the three-layer engine emits on a succeeded plan (DC-1):
    # candidate_runner (safety sections emptied for the doctor, a possible
    # current acute condition awaiting the activation decision) and the
    # worker's self-check. Without labels the doctor read the raw code, in
    # English, in every language ("1 acute activation review").
    "safety_section_awaiting_doctor": {
        "en": "safety sections awaiting your text",
        "ru": "разделов безопасности ждут вашего текста",
        "uz": "xavfsizlik boʻlimi sizning matningizni kutmoqda",
        "uz-Cyrl": "хавфсизлик бўлими сизнинг матнингизни кутмоқда",
    },
    "acute_activation_review": {
        "en": "possible acute conditions awaiting your activation decision",
        "ru": "возможных острых состояний ждут вашего решения об активации",
        "uz": "ehtimoliy oʻtkir holat faollashtirish qaroringizni kutmoqda",
        "uz-Cyrl": "эҳтимолий ўткир ҳолат фаоллаштириш қарорингизни кутмоқда",
    },
    "plan_self_check_failed": {
        "en": "plan self-check findings",
        "ru": "замечаний самопроверки плана",
        "uz": "rejaning oʻzini tekshirishda topilgan kamchilik",
        "uz-Cyrl": "режанинг ўзини текширишда топилган камчилик",
    },
}

# A code with no label is never shown raw (DC-1): the doctor reads that items
# need review, in their language, and the review screen names them.
_UNLABELLED_ESCALATION: Dict[str, str] = {
    "en": "items needing review",
    "ru": "пунктов требуют проверки",
    "uz": "koʻrib chiqilishi kerak boʻlgan band",
    "uz-Cyrl": "кўриб чиқилиши керак бўлган банд",
}

def _event_label_from_template(event_type: str, lang: str) -> str:
    """A digest label for an event type with no entry in _EVENT_TYPE_LABELS: the
    type's own localized template title, lower-cased, placeholders removed. Only a
    type with no template at all falls back to its raw name, and that is logged.
    Staging 2026-10-17 (Astra F-4): 118 of 131 template types had no label, so the
    digest said "4 plan generation failed" inside Russian and Uzbek sentences."""
    block = (TEMPLATES.get(event_type) or {}).get("title") if isinstance(TEMPLATES.get(event_type), dict) else None
    # The reader locale is resolved (`uz-cyrl`); the authored key is `uz-Cyrl` (_block_text).
    # Staging 2026-10-17 (Astra F5): `.get(lang)` missed it and the uz-Cyrl digest read
    # "4 plan generation stopped" in English.
    title = (_block_text(block, lang) or block.get("en")) if isinstance(block, dict) else None
    if not title:
        logger.warning("notification_digest_label_missing event_type=%s lang=%s", event_type, lang)
        return event_type.replace("_", " ")
    text = re.sub(r"\{[a-z_]+\}", "", str(title))
    text = re.sub(r"\s+", " ", text).strip(" :—–-·.,")
    return text[:1].lower() + text[1:] if text else event_type.replace("_", " ")


# Event type → trilingual label used to compose {events_summary} in tier2_digest_summary.
_EVENT_TYPE_LABELS: Dict[str, Dict[str, str]] = {
    "mdt_activity": {"en": "MDT activity", "ru": "активность MDT", "uz": "MDT faoliyati", "uz-Cyrl": "MDT фаолияти"},
    "plan_pending_approval": {
        "en": "plan approval",
        "ru": "утверждение плана",
        "uz": "reja tasdiq",
        "uz-Cyrl": "режа тасдиқ",
    },
    "plan_requires_review": {
        "en": "urgent plan review",
        "ru": "срочный пересмотр плана",
        "uz": "shoshilinch reja koʻrigi",
        "uz-Cyrl": "шошилинч режа кўриги",
    },
    "doctor_message": {"en": "message", "ru": "сообщение", "uz": "xabar", "uz-Cyrl": "хабар"},
    "adverse_event": {"en": "adverse event", "ru": "нежелательное явление", "uz": "salbiy holat", "uz-Cyrl": "салбий ҳолат"},
    "patient_doses_missed": {
        "en": "missed doses",
        "ru": "пропущенные дозы",
        "uz": "oʻtkazib yuborilgan dorilar",
        "uz-Cyrl": "ўтказиб юборилган дорилар",
    },
    "patient_exercises_missed": {
        "en": "missed exercises",
        "ru": "пропущенные упражнения",
        "uz": "oʻtkazib yuborilgan mashqlar",
        "uz-Cyrl": "ўтказиб юборилган машқлар",
    },
    "checkin_review": {
        "en": "check-in review",
        "ru": "проверка отметки",
        "uz": "qaydni koʻrib chiqish",
        "uz-Cyrl": "қайдни кўриб чиқиш",
    },
    "vitals_submitted": {
        "en": "vitals update",
        "ru": "показатели здоровья",
        "uz": "sogʻliq koʻrsatkichlari",
        "uz-Cyrl": "соғлиқ кўрсаткичлари",
    },
    "symptom_submitted": {"en": "symptom report", "ru": "жалоба", "uz": "belgi xabari", "uz-Cyrl": "белги хабари"},
    "teleconsult_invitation": {"en": "new booking", "ru": "новая запись", "uz": "yangi qabul", "uz-Cyrl": "янги қабул"},
    "teleconsult_patient_cancelled": {
        "en": "cancelled appointment",
        "ru": "отменённый приём",
        "uz": "bekor qilingan qabul",
        "uz-Cyrl": "бекор қилинган қабул",
    },
    "teleconsult_change": {
        "en": "teleconsult change",
        "ru": "изменение телеконсультации",
        "uz": "onlayn qabul oʻzgardi",
        "uz-Cyrl": "онлайн қабул ўзгарди",
    },
    "adherence_critical": {
        "en": "adherence alert",
        "ru": "приверженность",
        "uz": "davolanish ogohlantirishlari",
        "uz-Cyrl": "даволаниш огоҳлантиришлари",
    },
}



def _localized_param_label(block, lang: str, fallback: str) -> str:
    """Localize a vocabulary value BEFORE it is inserted into a template.

    Parameters are filled in after the template is chosen. Picking a label with
    `block.get(lang) or block.get("uz")` returned Latin Uzbek for uz-Cyrl and
    dropped it into a Cyrillic sentence. Every block now carries written Cyrillic. Measured on plan_requires_review before
    this existed: body cyrillic=45, latin=43, one notification in two alphabets.

    Ported from the running production image (32188c5), where it was hot-fixed
    and never made it back to a branch.
    """
    if not block:
        return fallback
    text = _block_text(block, lang)
    if text:
        return text
    # No other language stands in for the reader's: the raw value is served and the gap recorded.
    _record_gap("param_label", lang)
    return fallback


def _localize_params(
    template_key: str,
    params: Dict[str, Any],
    lang: str,
) -> Dict[str, Any]:
    # plan_requires_review: compose localized {reason} from structured escalation_codes.
    if template_key == "plan_requires_review":
        codes = params.get("escalation_codes")
        if isinstance(codes, list) and codes:
            parts: list[str] = []
            for item in codes:
                if not isinstance(item, dict):
                    continue
                code = item.get("code", "")
                count = item.get("count")
                label_block = _ESCALATION_CODE_LABELS.get(code) or _UNLABELLED_ESCALATION
                label = _localized_param_label(label_block, lang, "")
                parts.append(f"{count} {label}" if count else label)
            if parts:
                params["reason"] = "; ".join(parts)

    # tier2_digest_summary: compose localized {events_summary} from structured events dict.
    if template_key == "tier2_digest_summary":
        events = params.get("events")
        if isinstance(events, dict) and events:
            parts = []
            for event_type, count in events.items():
                label_block = _EVENT_TYPE_LABELS.get(event_type)
                label = (
                    _localized_param_label(label_block, lang, event_type)
                    if label_block
                    else _event_label_from_template(event_type, lang)
                )
                parts.append(f"{count} {label}" if count > 1 else label)
            params["events_summary"] = ": " + " · ".join(parts)
        else:
            params.setdefault("events_summary", "")

    # Shared (template-agnostic) vocabulary first — e.g. `lead_label` for
    # reminder cadence labels reused across teleconsult + MDT templates.
    for param_key, vocab_key in _SHARED_LOCALIZED_PARAMS.items():
        raw = params.get(param_key)
        if not isinstance(raw, str):
            continue
        block = ACTION_LABELS.get(vocab_key, {}).get(raw)
        if not block:
            continue
        params[param_key] = _localized_param_label(block, lang, raw)
    # Per-template vocabulary (action/kind/status).
    vocab = ACTION_LABELS.get(template_key)
    if not vocab:
        return params
    for key in _LOCALIZED_PARAM_KEYS.get(template_key, ()):
        raw = params.get(key)
        if not isinstance(raw, str):
            continue
        label_block = vocab.get(raw)
        if not label_block:
            continue
        # The same lookup as every other label: `lang` is "uz-cyrl" for a
        # Cyrillic reader and the block keys it "uz-Cyrl", so a plain
        # .get(lang) put the Latin label into the Cyrillic sentence
        # (v2-api-contract gap 4).
        params[key] = _localized_param_label(label_block, lang, raw)
    return params


def render(
    template_key: Optional[str],
    lang: Optional[str],
    params: Optional[Mapping[str, Any]],
    fallback_title: str = "",
    fallback_body: str = "",
) -> Tuple[str, str]:
    """Return (title, body) localized for `lang`.

    `template_key` resolves through the registry. The locale is decided once (_pick_lang;
    a substitution is recorded). A block without that locale is recorded as `locale_missing`
    and the stored fallback strings are served -- never another language (U21). Render is
    exception-safe so a stray template_key never crashes the notifications view.
    """
    if not template_key:
        return fallback_title, fallback_body

    entry = TEMPLATES.get(template_key)
    if not entry:
        return fallback_title or template_key, fallback_body

    target = _pick_lang(lang)

    def _pick(field: str) -> str:
        text = _block_text(entry.get(field) or {}, target)
        if text:
            return text
        _record_gap(f"{template_key}.{field}", target)
        return ""

    title_tpl = _pick("title")
    body_tpl = _pick("body")
    safe_params: Dict[str, Any] = {k: _pretty_param(v) for k, v in (params or {}).items()}
    safe_params = _localize_params(template_key, safe_params, target)

    try:
        title = title_tpl.format_map(_DefaultDict(safe_params))
    except Exception:
        title = title_tpl
    try:
        body = body_tpl.format_map(_DefaultDict(safe_params))
    except Exception:
        body = body_tpl
    return title or fallback_title, body or fallback_body


class _DefaultDict(dict):
    """Render `{missing}` as the raw token instead of raising KeyError."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def resolve_user_lang(db: Session, user_id: Optional[int], *, requested_lang: Optional[str] = None) -> str:
    """Look up the user's `preferred_language`, default to UZ.

    Read-only — never raises. Falls back to UZ when the column is NULL or
    the user row is gone (notifications may outlive their target user).
    """
    # A supported interface override retains its script; an absent/unknown one
    # uses the stored preference. Keep this separate from base-locale content
    # lookup normalization, which intentionally folds legacy card storage.
    requested = _canonical_lang(requested_lang)
    if requested is not None:
        return requested
    if not user_id:
        _record_substitution(requested_lang, _DEFAULT_LANG, "no_user")
        return _DEFAULT_LANG
    try:
        lang = db.query(User.preferred_language).filter(User.id == user_id).scalar()
    except Exception:
        logger.exception("locale preference unreadable user_id=%s", user_id)
        _record_substitution(requested_lang, _DEFAULT_LANG, "preference_unreadable")
        return _DEFAULT_LANG
    if not lang:
        _record_substitution(requested_lang, _DEFAULT_LANG, "no_preference")
        return _DEFAULT_LANG
    return _pick_lang(lang)
