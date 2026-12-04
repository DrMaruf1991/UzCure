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

from typing import Any, Dict, Mapping, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.user import User


_DEFAULT_LANG = "uz"
_SUPPORTED_LANGS = ("en", "ru", "uz")

# uz-Cyrl is a supported interface language with no entries in this registry:
# 204 strings exist in en/ru/uz and none in Cyrillic, so a Cyrillic reader
# received every notification in Latin script. It is served by transliterating
# the Uzbek string rather than by a separate translation — a script change
# cannot alter what a clinical sentence says. An authored "uz-Cyrl" entry, if
# one is ever added to a template, wins over the transliteration.
_CYRILLIC_LANG = "uz-cyrl"


# `{patient_name}`, `{days_left}`, etc. are interpolated via str.format_map.
# Every body is short — one or two sentences — and avoids medical jargon for
# patient-facing rows. Doctor rows may include clinical shorthand.
TEMPLATES: Dict[str, Dict[str, Dict[str, str]]] = {
    # Shown on a locked screen in place of any preview that would carry a name,
    # a medicine, a measurement or free text. Deliberately says nothing except
    # that there is something to look at.
    "_private_preview": {
        "title": {
            "en": "MyRehab",
            "ru": "MyRehab",
            "uz": "MyRehab",
        },
        "body": {
            "en": "You have a new update. Open the app to view it.",
            "ru": "У вас новое уведомление. Откройте приложение.",
            "uz": "Sizda yangi xabar bor. Ilovani oching.",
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
        },
        "body": {
            "en": "A colleague requested access for remote patient id {reference}.",
            "ru": "Коллега запросил доступ к удалённому пациенту {reference}.",
            "uz": "Hamkasb {reference} masofaviy bemorga kirish soʻradi.",
        },
    },
    # ── Patient ────────────────────────────────────────────────────────────
    "task_reminder": {
        "title": {
            "en": "Time for your exercises",
            "ru": "Время для упражнений",
            "uz": "Mashqlar vaqti keldi",
        },
        "body": {
            "en": "Open the app to start today's session.",
            "ru": "Откройте приложение, чтобы начать сегодняшнюю сессию.",
            "uz": "Bugungi mashqlarni boshlash uchun ilovani oching.",
        },
    },
    "task_reminder_with_count": {
        "title": {
            "en": "Today's plan is ready",
            "ru": "План на сегодня готов",
            "uz": "Bugungi reja tayyor",
        },
        "body": {
            "en": "You have {count} exercises today. Open the app to start.",
            "ru": "Сегодня у вас {count} упражнений. Откройте приложение.",
            "uz": "Bugun {count} ta mashq bor. Ilovani oching.",
        },
    },
    "resume_reminder": {
        "title": {
            "en": "Pick up where you left off",
            "ru": "Продолжите с того, где остановились",
            "uz": "Davom etish vaqti keldi",
        },
        "body": {
            "en": "You missed yesterday's session. Resume today to stay on track.",
            "ru": "Вчера вы пропустили занятие. Продолжите сегодня.",
            "uz": "Kecha mashqlar o'tkazib yuborildi. Bugun davom eting.",
        },
    },
    "plan_expiring_patient": {
        "title": {
            "en": "Plan review coming up",
            "ru": "Скоро пересмотр плана",
            "uz": "Reja yaqinda yangilanadi",
        },
        "body": {
            "en": "Your plan expires in {days_left} days. Your doctor will review it.",
            "ru": "Ваш план заканчивается через {days_left} дн. Доктор пересмотрит его.",
            "uz": "Rejangiz {days_left} kundan keyin tugaydi. Shifokor yangilaydi.",
        },
    },
    "medication_reminder": {
        "title": {
            "en": "Time to take {drug_name}",
            "ru": "Время принять {drug_name}",
            "uz": "{drug_name} qabul qilish vaqti",
        },
        "body": {
            "en": "{dose} now ({slot}).",
            "ru": "{dose} сейчас ({slot}).",
            "uz": "Hozir {dose} ({slot}).",
        },
    },
    "medication_reminder_grouped": {
        "title": {
            "en": "Time to take your medications",
            "ru": "Время принять лекарства",
            "uz": "Dorilarni qabul qilish vaqti",
        },
        "body": {
            "en": "You have {count} medications due now ({slot}).",
            "ru": "Сейчас нужно принять {count} препаратов ({slot}).",
            "uz": "Hozir {count} ta dori qabul qilish vaqti ({slot}).",
        },
    },
    "medication_reminder_soon": {
        "title": {
            "en": "Medication coming up",
            "ru": "Скоро приём лекарства",
            "uz": "Dori vaqti yaqinlashdi",
        },
        "body": {
            "en": "{drug_name} is due soon at {slot}. Get ready.",
            "ru": "{drug_name} скоро — в {slot}. Приготовьтесь.",
            "uz": "{drug_name} ({slot}) qabuli yaqinlashdi. Tayyorlaning.",
        },
    },
    "medication_reminder_soon_grouped": {
        "title": {
            "en": "Medications coming up",
            "ru": "Скоро приём лекарств",
            "uz": "Dorilar vaqti yaqinlashdi",
        },
        "body": {
            "en": "You have {count} medications due soon at {slot}. Get ready.",
            "ru": "Скоро, в {slot}, нужно принять {count} препаратов. Приготовьтесь.",
            "uz": "Soat {slot} da {count} ta dori bor. Tayyorlaning.",
        },
    },
    "exercise_reminder": {
        "title": {
            "en": "Time for your exercises",
            "ru": "Время для упражнений",
            "uz": "Mashqlar vaqti",
        },
        "body": {
            "en": "You have {count} exercises waiting today.",
            "ru": "Сегодня вас ждут {count} упражнений.",
            "uz": "Bugun {count} ta mashq sizni kutmoqda.",
        },
    },
    "exercise_reminder_remaining": {
        "title": {
            "en": "Exercises still left",
            "ru": "Остались упражнения",
            "uz": "Mashqlar hali qoldi",
        },
        "body": {
            "en": "You still have {count} exercises to finish today.",
            "ru": "Сегодня осталось выполнить {count} упражнений.",
            "uz": "Bugun yana {count} ta mashq bajarilmagan.",
        },
    },
    # Asks for the daily self-report (pain / fatigue / mood), NOT for exercises.
    # Carries no count: the job fires only when nothing is logged for today, so
    # there is never a number to state.
    "checkin_reminder": {
        "title": {
            "en": "How are you today?",
            "ru": "Как вы себя чувствуете?",
            "uz": "Bugun o'zingizni qanday his qilyapsiz?",
        },
        "body": {
            "en": "Take a moment to log your pain and how you slept.",
            "ru": "Отметьте уровень боли и как вы спали.",
            "uz": "Og'riq darajangiz va uyqungizni qayd eting.",
        },
    },
    "teleconsult_booking_accepted": {
        "title": {
            "en": "Teleconsult confirmed",
            "ru": "Телеконсультация подтверждена",
            "uz": "Onlayn qabul tasdiqlandi",
        },
        "body": {
            "en": "Your appointment on {appointment_time} was accepted.",
            "ru": "Ваша запись на {appointment_time} принята.",
            "uz": "{appointment_time} dagi qabul qabul qilindi.",
        },
    },
    "teleconsult_booking_declined": {
        "title": {
            "en": "Teleconsult declined",
            "ru": "Телеконсультация отклонена",
            "uz": "Onlayn qabul rad etildi",
        },
        "body": {
            "en": "Your appointment on {appointment_time} could not be confirmed. Please pick another time.",
            "ru": "Запись на {appointment_time} не подтверждена. Выберите другое время.",
            "uz": "{appointment_time} dagi qabul tasdiqlanmadi. Boshqa vaqt tanlang.",
        },
    },
    "teleconsult_reminder_patient": {
        "title": {
            "en": "Your teleconsult starts in {lead_label}",
            "ru": "Телеконсультация начнётся через {lead_label}",
            "uz": "Onlayn qabulingiz {lead_label} ichida boshlanadi",
        },
        "body": {
            "en": "Join your session with {doctor_name} at {appointment_time}.",
            "ru": "Присоединитесь к сеансу с {doctor_name} в {appointment_time}.",
            "uz": "{doctor_name} bilan qabul {appointment_time} da boshlanadi.",
        },
    },
    "teleconsult_reminder_doctor": {
        "title": {
            "en": "Teleconsult with {patient_name} in {lead_label}",
            "ru": "Телеконсультация с {patient_name} через {lead_label}",
            "uz": "{patient_name} bilan qabul {lead_label} ichida",
        },
        "body": {
            "en": "Session starts at {appointment_time}. Code: {session_code}",
            "ru": "Сеанс в {appointment_time}. Код: {session_code}",
            "uz": "Qabul {appointment_time} da. Kod: {session_code}",
        },
    },
    "plan_updated_patient": {
        "title": {
            "en": "Your plan was updated",
            "ru": "Ваш план обновлён",
            "uz": "Rejangiz yangilandi",
        },
        "body": {
            "en": "Your doctor updated your rehabilitation plan. Open the app to review.",
            "ru": "Доктор обновил план реабилитации. Откройте приложение.",
            "uz": "Shifokor rejangizni yangiladi. Ilovani ochib ko'ring.",
        },
    },
    "adherence_nudge_patient": {
        "title": {
            "en": "Stay consistent",
            "ru": "Сохраняйте регулярность",
            "uz": "Mashqlarni davom ettiring",
        },
        "body": {
            "en": "A few short sessions this week will keep your recovery on track.",
            "ru": "Несколько коротких занятий помогут восстановлению.",
            "uz": "Qisqa mashqlar tiklanishingizga yordam beradi.",
        },
    },
    "motivation_fact": {
        "title": {
            "en": "Did you know?",
            "ru": "А вы знали?",
            "uz": "Bilasizmi?",
        },
        "body": {
            "en": "{fact}",
            "ru": "{fact}",
            "uz": "{fact}",
        },
    },
    "nutrition_tip": {
        "title": {
            "en": "Nutrition tip",
            "ru": "Совет по питанию",
            "uz": "Ovqatlanish maslahati",
        },
        "body": {
            "en": "{tip}",
            "ru": "{tip}",
            "uz": "{tip}",
        },
    },
    "education_micro": {
        "title": {
            "en": "New article for you",
            "ru": "Новая статья для вас",
            "uz": "Siz uchun yangi maqola",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
        },
    },
    "mdt_meeting_cancelled_patient": {
        "title": {
            "en": "Consult cancelled",
            "ru": "Консультация отменена",
            "uz": "Qabul bekor qilindi",
        },
        "body": {
            "en": "Your team consult on {appointment_time} was cancelled. Your doctor will reach out.",
            "ru": "Консультация {appointment_time} отменена. Доктор свяжется с вами.",
            "uz": "{appointment_time} dagi qabul bekor qilindi. Shifokor bog'lanadi.",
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
        },
        "body": {
            "en": "Your doctor approved and delivered your rehabilitation plan. Open the app to start.",
            "ru": "Доктор утвердил и отправил ваш план реабилитации. Откройте приложение, чтобы начать.",
            "uz": "Shifokor reabilitatsiya rejangizni tasdiqladi va yubordi. Boshlash uchun ilovani oching.",
        },
    },
    "plan_revised": {
        "title": {
            "en": "Your plan was updated",
            "ru": "Ваш план обновлён",
            "uz": "Rejangiz yangilandi",
        },
        "body": {
            "en": "Your doctor revised your rehabilitation plan. Open the app to review the changes.",
            "ru": "Доктор пересмотрел ваш план реабилитации. Откройте приложение, чтобы посмотреть изменения.",
            "uz": "Shifokor reabilitatsiya rejangizni qayta ko'rib chiqdi. O'zgarishlarni ko'rish uchun ilovani oching.",
        },
    },
    # Medication safety warning shown to a patient when delivered plan flags
    # block-severity drug interactions. {drugs} is filled from template_params
    # so the patient reads it in their own language (was hardcoded Uzbek — C-7).
    "drug_interaction_warning": {
        "title": {
            "en": "Be careful with your medications",
            "ru": "Будьте осторожны с лекарствами",
            "uz": "Dorilaringiz bo'yicha ehtiyot bo'ling",
        },
        "body": {
            "en": "Possible drug interactions detected: {drugs}. Do not change your medications on your own — consult your doctor.",
            "ru": "Обнаружены возможные лекарственные взаимодействия: {drugs}. Не меняйте лекарства самостоятельно — проконсультируйтесь с врачом.",
            "uz": "Mumkin bo'lgan dori o'zaro ta'sirlari aniqlandi: {drugs}. Dorilaringizni o'zboshimchalik bilan o'zgartirmang — shifokoringiz bilan maslahatlashing.",
        },
    },
    "plan_paused": {
        "title": {
            "en": "Your plan was paused",
            "ru": "Ваш план приостановлен",
            "uz": "Rejangiz to'xtatildi",
        },
        "body": {
            "en": "Your doctor paused your plan. You can rest — it will resume after review.",
            "ru": "Доктор приостановил ваш план. Отдохните — он возобновится после пересмотра.",
            "uz": "Shifokor rejangizni to'xtatdi. Dam oling — ko'rikdan keyin davom etadi.",
        },
    },
    "plan_resumed": {
        "title": {
            "en": "Your plan is active again",
            "ru": "Ваш план снова активен",
            "uz": "Rejangiz yana faol",
        },
        "body": {
            "en": "Your plan has resumed. Open the app to continue today's session.",
            "ru": "Ваш план возобновлён. Откройте приложение, чтобы продолжить.",
            "uz": "Rejangiz davom etmoqda. Bugungi mashqni boshlash uchun ilovani oching.",
        },
    },
    "teleconsult_scheduled": {
        "title": {
            "en": "Online appointment scheduled",
            "ru": "Назначена онлайн-консультация",
            "uz": "Onlayn qabul belgilandi",
        },
        "body": {
            "en": "{doctor_name} scheduled a teleconsult on {appointment_time}.",
            "ru": "{doctor_name} назначил(а) онлайн-консультацию на {appointment_time}.",
            "uz": "{doctor_name} {appointment_time} ga onlayn qabul belgiladi.",
        },
    },
    "teleconsult_rescheduled": {
        "title": {
            "en": "Appointment time changed",
            "ru": "Время приёма изменено",
            "uz": "Qabul vaqti o'zgardi",
        },
        "body": {
            "en": "Your teleconsult was moved to {appointment_time}.",
            "ru": "Ваша онлайн-консультация перенесена на {appointment_time}.",
            "uz": "Onlayn qabulingiz {appointment_time} ga ko'chirildi.",
        },
    },
    "teleconsult_cancelled": {
        "title": {
            "en": "Appointment cancelled",
            "ru": "Приём отменён",
            "uz": "Qabul bekor qilindi",
        },
        "body": {
            "en": "Your teleconsult was cancelled. Your doctor will reach out to reschedule.",
            "ru": "Онлайн-консультация отменена. Доктор свяжется с вами для переноса.",
            "uz": "Onlayn qabul bekor qilindi. Shifokor yangi vaqt uchun bog'lanadi.",
        },
    },
    "medication_missed": {
        "title": {
            "en": "Missed dose?",
            "ru": "Пропустили приём?",
            "uz": "Dori o'tkazib yuborildimi?",
        },
        "body": {
            "en": "You haven't logged {drug_name} ({slot}) yet today. Take it if you still can, or mark it as done.",
            "ru": "Вы ещё не отметили приём {drug_name} ({slot}) сегодня. Примите, если ещё можно, или отметьте как выполненный.",
            "uz": "Bugun {drug_name} ({slot}) qabulini hali belgilamadingiz. Iloji bo'lsa qabul qiling yoki bajarildi deb belgilang.",
        },
    },
    "medication_missed_grouped": {
        "title": {
            "en": "Missed doses?",
            "ru": "Пропустили приём?",
            "uz": "Dorilar o'tkazib yuborildimi?",
        },
        "body": {
            "en": "You haven't logged {count} medications due at {slot} today. Take them if you still can, or mark them as done.",
            "ru": "Вы ещё не отметили приём {count} препаратов на {slot} сегодня. Примите, если ещё можно, или отметьте как выполненные.",
            "uz": "Bugun soat {slot} dagi {count} ta dori qabulini hali belgilamadingiz. Iloji bo'lsa qabul qiling yoki bajarildi deb belgilang.",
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
            "uz": "Dori qabuli o'tkazib yuborildi",
        },
        "body": {
            "en": "{drug_name} ({slot}) has not been logged today.",
            "ru": "{drug_name} ({slot}) сегодня не отмечен.",
            "uz": "Bugun {drug_name} ({slot}) qabuli belgilanmadi.",
        },
    },
    "medication_missed_grouped_caregiver": {
        "title": {
            "en": "Missed doses",
            "ru": "Пропущены приёмы",
            "uz": "Dori qabullari o'tkazib yuborildi",
        },
        "body": {
            "en": "{count} medications due at {slot} have not been logged today.",
            "ru": "{count} препаратов на {slot} сегодня не отмечены.",
            "uz": "Bugun soat {slot} dagi {count} ta dori belgilanmadi.",
        },
    },
    "adherence_nudge_caregiver": {
        "title": {
            "en": "Exercises missed",
            "ru": "Упражнения пропущены",
            "uz": "Mashqlar bajarilmadi",
        },
        "body": {
            "en": "A few short sessions this week will keep recovery on track.",
            "ru": "Несколько коротких занятий помогут восстановлению.",
            "uz": "Qisqa mashqlar tiklanishingizga yordam beradi.",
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
        },
        "body": {
            "en": "{patient} changed what you can see in the app.",
            "ru": "{patient} изменил(а) то, что вам доступно в приложении.",
            "uz": "{patient} ilovada siz ko'ra oladigan ma'lumotlarni o'zgartirdi.",
        },
    },
    "access_revoked_caregiver": {
        "title": {
            "en": "Your access was removed",
            "ru": "Ваш доступ отозван",
            "uz": "Sizning ruxsatingiz bekor qilindi",
        },
        "body": {
            "en": "{patient} removed your access. You can no longer see their information.",
            "ru": "{patient} отозвал(а) ваш доступ. Их данные больше не видны вам.",
            "uz": "{patient} ruxsatingizni bekor qildi. Endi ularning ma'lumotlari ko'rinmaydi.",
        },
    },
    "patient_doses_missed": {
        "title": {
            "en": "Patient missed doses",
            "ru": "Пациент пропустил приём",
            "uz": "Bemor dori o'tkazib yubordi",
        },
        "body": {
            "en": "{patient_name} did not log {count} medications due at {slot} today.",
            "ru": "{patient_name} не отметил(а) приём {count} препаратов на {slot} сегодня.",
            "uz": "{patient_name}: bugun soat {slot} dagi {count} ta dori belgilanmadi.",
        },
    },
    "patient_exercises_missed": {
        "title": {
            "en": "Patient missed exercises",
            "ru": "Пациент не выполнил упражнения",
            "uz": "Bemor mashqlarni bajarmadi",
        },
        "body": {
            "en": "{patient_name} did not finish {count} exercises today.",
            "ru": "{patient_name} не выполнил(а) {count} упражнений сегодня.",
            "uz": "{patient_name}: bugun {count} ta mashq bajarilmadi.",
        },
    },
    "medication_schedule_changed": {
        "title": {
            "en": "Medication schedule updated",
            "ru": "Расписание приёма обновлено",
            "uz": "Dori jadvali yangilandi",
        },
        "body": {
            "en": "Your doctor updated the schedule for {drug_name}. Check the new times in the app.",
            "ru": "Доктор обновил расписание для {drug_name}. Проверьте новое время в приложении.",
            "uz": "Shifokor {drug_name} jadvalini yangiladi. Ilovada yangi vaqtlarni ko'ring.",
        },
    },
    "abnormal_vital_alert": {
        "title": {
            "en": "Please check your reading",
            "ru": "Проверьте ваш показатель",
            "uz": "Ko'rsatkichingizni tekshiring",
        },
        "body": {
            "en": "A recent reading was outside the usual range and was shared with your doctor. Recheck it, and contact your doctor if you feel unwell.",
            "ru": "Недавний показатель вышел за обычные пределы и передан доктору. Перепроверьте его и свяжитесь с доктором, если плохо себя чувствуете.",
            "uz": "So'nggi ko'rsatkich odatdagidan chetga chiqdi va shifokorga yuborildi. Qayta o'lchang, o'zingizni yomon his qilsangiz shifokorga murojaat qiling.",
        },
    },
    "severe_symptom_alert": {
        "title": {
            "en": "Your report was received",
            "ru": "Ваше сообщение получено",
            "uz": "Xabaringiz qabul qilindi",
        },
        "body": {
            "en": "Your doctor was notified about the symptom you reported. If it feels serious, call 103.",
            "ru": "Доктор уведомлён о симптоме, о котором вы сообщили. Если он серьёзный — звоните 103.",
            "uz": "Siz bildirgan belgi haqida shifokor xabardor qilindi. Agar jiddiy bo'lsa, 103 ga qo'ng'iroq qiling.",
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
            "uz": "Davolovchi jamoangiz o'zgardi",
        },
        "body": {
            "en": "Your doctor assignment has changed. Your clinic will connect you with your care team.",
            "ru": "Назначение вашего доктора изменилось. Клиника свяжет вас с командой по уходу.",
            "uz": "Shifokor biriktiruvi o'zgardi. Klinika sizni davolovchi jamoa bilan bog'laydi.",
        },
    },
    # ── Doctor ─────────────────────────────────────────────────────────────
    "plan_expiring_doctor": {
        "title": {
            "en": "Plan expiring: patient #{patient_id}",
            "ru": "План истекает: пациент #{patient_id}",
            "uz": "Reja tugayapti: bemor #{patient_id}",
        },
        "body": {
            "en": "Plan expires in {days_left} days. Review and renew or adjust.",
            "ru": "План заканчивается через {days_left} дн. Пересмотрите или продлите.",
            "uz": "Reja {days_left} kunda tugaydi. Yangilang yoki o'zgartiring.",
        },
    },
    "plan_expired_doctor": {
        "title": {
            "en": "Plan expired: patient #{patient_id}",
            "ru": "План истёк: пациент #{patient_id}",
            "uz": "Reja tugadi: bemor #{patient_id}",
        },
        "body": {
            "en": "Patient plan has expired. Schedule a follow-up and create a new plan.",
            "ru": "План пациента истёк. Назначьте повторный визит и создайте новый план.",
            "uz": "Bemor rejasi tugadi. Qayta qabul tayinlang va yangi reja tuzing.",
        },
    },
    "outcome_no_improvement": {
        "title": {
            "en": "No improvement: {patient_name}",
            "ru": "Нет улучшения: {patient_name}",
            "uz": "Yaxshilanish yo'q: {patient_name}",
        },
        "body": {
            "en": "Pain avg {avg_first} → {avg_second} over 14 days. Consider plan adjustment.",
            "ru": "Боль ср. {avg_first} → {avg_second} за 14 дней. Обновите план.",
            "uz": "Og'riq o'rt. {avg_first} → {avg_second} 14 kun ichida. Rejani o'zgartiring.",
        },
    },
    "documentation_incomplete": {
        "title": {
            "en": "Documentation incomplete: plan #{plan_id}",
            "ru": "Документация неполная: план #{plan_id}",
            "uz": "Hujjat to'liq emas: reja #{plan_id}",
        },
        "body": {
            "en": "Issues: {issues}. Review for compliance.",
            "ru": "Проблемы: {issues}. Проверьте для соответствия.",
            "uz": "Muammolar: {issues}. Tekshiring.",
        },
    },
    "adherence_alert_doctor": {
        "title": {
            "en": "Adherence alert: {patient_name}",
            "ru": "Снижение приверженности: {patient_name}",
            "uz": "Adherence ogohlantirish: {patient_name}",
        },
        "body": {
            "en": "{patient_name} missed 3+ sessions in the last week.",
            "ru": "{patient_name} пропустил(а) 3+ занятий за неделю.",
            "uz": "{patient_name} so'nggi haftada 3+ sessiya o'tkazib yuborgan.",
        },
    },
    "patient_alert_doctor": {
        "title": {
            "en": "Patient alert: {patient_name}",
            "ru": "Тревога пациента: {patient_name}",
            "uz": "Bemor ogohlantirishi: {patient_name}",
        },
        "body": {
            "en": "Alert type: {alert_type}. Please review.",
            "ru": "Тип: {alert_type}. Пожалуйста, проверьте.",
            "uz": "Turi: {alert_type}. Tekshiring.",
        },
    },
    "adverse_event_doctor": {
        "title": {
            "en": "Adverse event — {patient_name}",
            "ru": "Нежелательное явление — {patient_name}",
            "uz": "Yon ta'sir — {patient_name}",
        },
        "body": {
            "en": "Type: {event_type}, severity: {severity}.",
            "ru": "Тип: {event_type}, тяжесть: {severity}.",
            "uz": "Turi: {event_type}, og'irlik: {severity}.",
        },
    },
    "safety_gate_blocked": {
        "title": {
            "en": "Safety gate blocked plan",
            "ru": "План заблокирован проверкой безопасности",
            "uz": "Reja xavfsizlik tekshiruvida bloklandi",
        },
        "body": {
            "en": "Plan for {patient_name} was held: {reason}. Manual approval required.",
            "ru": "План для {patient_name} приостановлен: {reason}. Требуется ручное одобрение.",
            "uz": "{patient_name} uchun reja to'xtatildi: {reason}. Qo'lda tasdiqlash talab qilinadi.",
        },
    },
    # ── Patient (extended set) ─────────────────────────────────────────────
    "emergency_alert": {
        "title": {
            "en": "Get medical help now",
            "ru": "Срочно обратитесь за помощью",
            "uz": "Zudlik bilan yordam oling",
        },
        "body": {
            "en": "If symptoms feel serious, call 103. Your doctor was notified.",
            "ru": "Если симптомы серьёзные — звоните 103. Доктор уведомлён.",
            "uz": "Belgilar jiddiy bo'lsa, 103 ga qo'ng'iroq qiling. Shifokor xabardor.",
        },
    },
    "escalation_needed": {
        "title": {
            "en": "Please contact your doctor",
            "ru": "Свяжитесь с доктором",
            "uz": "Shifokor bilan bog'laning",
        },
        "body": {
            "en": "Your symptoms need medical attention. Call 103 if symptoms are severe.",
            "ru": "Вашим симптомам нужна помощь врача. Звоните 103, если они тяжёлые.",
            "uz": "Belgilaringizga shifokor yordami kerak. Og'ir bo'lsa, 103 ga qo'ng'iroq qiling.",
        },
    },
    "plan_reviewed": {
        "title": {
            "en": "Your plan was reviewed",
            "ru": "Ваш план просмотрен",
            "uz": "Rejangiz ko'rib chiqildi",
        },
        "body": {
            "en": "Your doctor reviewed your plan. It continues as is.",
            "ru": "Доктор просмотрел ваш план. План продолжается.",
            "uz": "Shifokor rejangizni ko'rib chiqdi. Reja davom etadi.",
        },
    },
    "teleconsult_booking_request": {
        "title": {
            "en": "Teleconsult requested",
            "ru": "Запрос на телеконсультацию",
            "uz": "Onlayn qabul so'raldi",
        },
        "body": {
            "en": "{patient_name} requested a session on {appointment_time}.",
            "ru": "{patient_name} запросил(а) сеанс на {appointment_time}.",
            "uz": "{patient_name} {appointment_time} ga qabul so'radi.",
        },
    },
    "teleconsult_cancelled_by_patient": {
        "title": {
            "en": "Teleconsult cancelled",
            "ru": "Телеконсультация отменена",
            "uz": "Onlayn qabul bekor qilindi",
        },
        "body": {
            "en": "Patient cancelled the {appointment_time} session.",
            "ru": "Пациент отменил сеанс {appointment_time}.",
            "uz": "Bemor {appointment_time} dagi qabulni bekor qildi.",
        },
    },
    # ── Doctor (extended set) ──────────────────────────────────────────────
    "symptom_submitted": {
        "title": {
            "en": "New symptom report — {patient_name}",
            "ru": "Новое сообщение о симптоме — {patient_name}",
            "uz": "Yangi belgi xabari — {patient_name}",
        },
        "body": {
            "en": "Severity: {severity}. Type: {symptom_type}. Pain: {pain_score}.",
            "ru": "Тяжесть: {severity}. Тип: {symptom_type}. Боль: {pain_score}.",
            "uz": "Og'irlik: {severity}. Turi: {symptom_type}. Og'riq: {pain_score}.",
        },
    },
    "vitals_submitted": {
        "title": {
            "en": "New vitals — {patient_name}",
            "ru": "Новые показатели — {patient_name}",
            "uz": "Yangi ko'rsatkichlar — {patient_name}",
        },
        "body": {
            "en": "HR {hr}, BP {sbp}/{dbp}, SpO2 {spo2}%, Temp {temp}°C.",
            "ru": "ЧСС {hr}, АД {sbp}/{dbp}, SpO2 {spo2}%, Темп {temp}°C.",
            "uz": "Puls {hr}, qon bosimi {sbp}/{dbp}, SpO2 {spo2}%, harorat {temp}°C.",
        },
    },
    "critical_vitals_alert": {
        "title": {
            "en": "Critical vitals — patient #{patient_id}",
            "ru": "Критические показатели — пациент #{patient_id}",
            "uz": "Kritik ko'rsatkichlar — bemor #{patient_id}",
        },
        "body": {
            "en": "Abnormal: {alerts}. Review immediately.",
            "ru": "Отклонения: {alerts}. Немедленно проверьте.",
            "uz": "Anormallik: {alerts}. Zudlik bilan tekshiring.",
        },
    },
    "critical_lab_alert": {
        "title": {
            "en": "CRITICAL lab: {test_name} {direction}",
            "ru": "КРИТИЧЕСКИЙ анализ: {test_name} {direction}",
            "uz": "KRITIK tahlil: {test_name} {direction}",
        },
        "body": {
            "en": "{patient_name}: {test_name} = {value} {unit} ({direction}). Immediate review.",
            "ru": "{patient_name}: {test_name} = {value} {unit} ({direction}). Срочный осмотр.",
            "uz": "{patient_name}: {test_name} = {value} {unit} ({direction}). Zudlik bilan tekshiring.",
        },
    },
    "abnormal_lab_result": {
        "title": {
            "en": "Abnormal lab: {test_name}",
            "ru": "Аномальный анализ: {test_name}",
            "uz": "Anormal tahlil: {test_name}",
        },
        "body": {
            "en": "{patient_name}: {test_name} = {value} {unit} ({direction}). Review at next visit.",
            "ru": "{patient_name}: {test_name} = {value} {unit} ({direction}). Проверьте на следующем визите.",
            "uz": "{patient_name}: {test_name} = {value} {unit} ({direction}). Keyingi qabulda ko'ring.",
        },
    },
    "plan_pending_ai_approval": {
        "title": {
            "en": "{patient_name} — rehabilitation plan ready",
            "ru": "{patient_name} — план реабилитации готов",
            "uz": "{patient_name} — reabilitatsiya rejasi tayyor",
        },
        "body": {
            "en": "The rehabilitation plan for {patient_name} is ready. Review its evidence, safety checks, and prescription before approval.",
            "ru": "План реабилитации для {patient_name} готов. Перед утверждением проверьте доказательства, безопасность и назначения.",
            "uz": "{patient_name} uchun reabilitatsiya rejasi tayyor. Tasdiqlashdan oldin dalillar, xavfsizlik tekshiruvlari va ko‘rsatmalarni ko‘rib chiqing.",
        },
    },
    "tier2_digest_summary": {
        "title": {
            "en": "{count} new alerts",
            "ru": "{count} новых уведомлений",
            "uz": "{count} ta yangi xabar",
        },
        "body": {
            "en": "You have {count} important alerts{events_summary}.",
            "ru": "У вас {count} важных уведомлений{events_summary}.",
            "uz": "Sizda {count} ta muhim xabar bor{events_summary}.",
        },
    },
    "digest_morning_summary": {
        "title": {
            "en": "Morning digest — {count} updates",
            "ru": "Утренний дайджест — {count} обновлений",
            "uz": "Ertalabki sharh — {count} yangilanish",
        },
        "body": {
            "en": "Your overnight summary: {count} items to review.",
            "ru": "Сводка за ночь: {count} элементов.",
            "uz": "Tungi sharh: {count} ta element.",
        },
    },
    "digest_evening_summary": {
        "title": {
            "en": "Evening digest — {count} updates",
            "ru": "Вечерний дайджест — {count} обновлений",
            "uz": "Kechki sharh — {count} yangilanish",
        },
        "body": {
            "en": "Your end-of-day summary: {count} items to review.",
            "ru": "Сводка дня: {count} элементов.",
            "uz": "Kun yakuni: {count} ta element.",
        },
    },
    # ── MDT (doctor) ───────────────────────────────────────────────────────
    "mdt_meeting_starting_reminder": {
        "title": {
            "en": "MDT meeting in {lead_label}",
            "ru": "Совещание МДК через {lead_label}",
            "uz": "MDT yig'ilish {lead_label} ichida",
        },
        "body": {
            "en": "Meeting starts at {start_time}.",
            "ru": "Начало в {start_time}.",
            "uz": "Boshlanadi: {start_time}.",
        },
    },
    "mdt_team_invitation": {
        "title": {
            "en": "MDT team invite",
            "ru": "Приглашение в команду МДК",
            "uz": "MDT jamoasiga taklif",
        },
        "body": {
            "en": 'You were added to team "{team_name}".',
            "ru": "Вас добавили в команду «{team_name}».",
            "uz": 'Siz "{team_name}" jamoasiga qo\'shildingiz.',
        },
    },
    "mdt_meeting_created": {
        "title": {
            "en": "New MDT meeting scheduled",
            "ru": "Запланировано совещание МДК",
            "uz": "Yangi MDT yig'ilish rejalashtirildi",
        },
        "body": {
            "en": "Team {team_name}: meeting on {meeting_time}.",
            "ru": "Команда {team_name}: совещание {meeting_time}.",
            "uz": "Jamoa {team_name}: yig'ilish {meeting_time}.",
        },
    },
    "mdt_meeting_updated": {
        "title": {
            "en": "MDT meeting updated",
            "ru": "Совещание МДК обновлено",
            "uz": "MDT yig'ilish yangilandi",
        },
        "body": {
            "en": "Team {team_name}: new time {meeting_time}.",
            "ru": "Команда {team_name}: новое время {meeting_time}.",
            "uz": "Jamoa {team_name}: yangi vaqt {meeting_time}.",
        },
    },
    "mdt_meeting_cancelled": {
        "title": {
            "en": "MDT meeting cancelled",
            "ru": "Совещание МДК отменено",
            "uz": "MDT yig'ilish bekor qilindi",
        },
        "body": {
            "en": "Team {team_name}: cancelled.",
            "ru": "Команда {team_name}: отменено.",
            "uz": "Jamoa {team_name}: bekor qilindi.",
        },
    },
    "mdt_note_added": {
        "title": {
            "en": "MDT note added",
            "ru": "Новая заметка МДК",
            "uz": "MDT yangi yozuv",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
        },
    },
    "mdt_chat_new_message": {
        "title": {
            "en": "MDT chat: new message",
            "ru": "Чат МДК: новое сообщение",
            "uz": "MDT chat: yangi xabar",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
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
        },
        "body": {
            "en": "Patient triggered an emergency alert. Open the chart now.",
            "ru": "Пациент вызвал экстренную помощь. Откройте карту немедленно.",
            "uz": "Bemor shoshilinch yordam chaqirdi. Kartani zudlik bilan oching.",
        },
    },
    "patient_alert": {
        "title": {
            "en": "Patient alert: {patient_name}",
            "ru": "Тревога пациента: {patient_name}",
            "uz": "Bemor ogohlantirishi: {patient_name}",
        },
        "body": {
            "en": "{kind}: {detail}. Review the chart.",
            "ru": "{kind}: {detail}. Откройте карту.",
            "uz": "{kind}: {detail}. Kartani tekshiring.",
        },
    },
    "plan_requires_review": {
        "title": {
            "en": "Plan needs your review",
            "ru": "План требует вашего пересмотра",
            "uz": "Reja ko'rigingizni talab qiladi",
        },
        "body": {
            "en": "Plan for {patient_name} is ready for review: {reason}. Approve before delivery.",
            "ru": "План для {patient_name} готов к пересмотру: {reason}. Утвердите перед отправкой.",
            "uz": "{patient_name} uchun reja ko'rikka tayyor: {reason}. Yetkazishdan oldin tasdiqlang.",
        },
    },
    "teleconsult_change": {
        "title": {
            "en": "Teleconsult {action}: {patient_name}",
            "ru": "Телеконсультация {action}: {patient_name}",
            "uz": "Onlayn qabul {action}: {patient_name}",
        },
        "body": {
            "en": "{appointment_time}. Tap to open the booking.",
            "ru": "{appointment_time}. Откройте запись.",
            "uz": "{appointment_time}. Qabulni oching.",
        },
    },
    "mdt_meeting_change": {
        "title": {
            "en": "MDT meeting {action}: {team_name}",
            "ru": "Совещание МДК {action}: {team_name}",
            "uz": "MDT yig'ilish {action}: {team_name}",
        },
        "body": {
            "en": "{meeting_time}. Open the meeting details.",
            "ru": "{meeting_time}. Откройте детали совещания.",
            "uz": "{meeting_time}. Yig'ilish tafsilotlarini ko'ring.",
        },
    },
    "mdt_activity": {
        "title": {
            "en": "{kind}: {team_name}",
            "ru": "{kind}: {team_name}",
            "uz": "{kind}: {team_name}",
        },
        "body": {
            "en": "{author}: {snippet}",
            "ru": "{author}: {snippet}",
            "uz": "{author}: {snippet}",
        },
    },
    "medication_interaction": {
        "title": {
            "en": "Drug interaction: {patient_name}",
            "ru": "Взаимодействие препаратов: {patient_name}",
            "uz": "Dori o'zaro ta'siri: {patient_name}",
        },
        "body": {
            "en": "{drug_a} ↔ {drug_b}: {severity}. Review medications.",
            "ru": "{drug_a} ↔ {drug_b}: {severity}. Проверьте препараты.",
            "uz": "{drug_a} ↔ {drug_b}: {severity}. Dorilarni tekshiring.",
        },
    },
    "doctor_message": {
        "title": {
            "en": "Message from {sender_name}",
            "ru": "Сообщение от {sender_name}",
            "uz": "{sender_name} dan xabar",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
        },
    },
    "eb_digest": {
        "title": {
            "en": "Evidence update: {topic}",
            "ru": "Обновление доказательной базы: {topic}",
            "uz": "Dalillar yangilandi: {topic}",
        },
        "body": {
            "en": "{snippet}",
            "ru": "{snippet}",
            "uz": "{snippet}",
        },
    },
    "adherence_summary": {
        "title": {
            "en": "Adherence drop: {patient_name}",
            "ru": "Снижение приверженности: {patient_name}",
            "uz": "Adherence pasaydi: {patient_name}",
        },
        "body": {
            "en": "{missed_count} missed sessions in the last {window_days} days. Consider outreach.",
            "ru": "{missed_count} пропущенных занятий за {window_days} дн. Свяжитесь с пациентом.",
            "uz": "So'nggi {window_days} kun ichida {missed_count} ta sessiya o'tkazib yuborilgan. Bemor bilan bog'laning.",
        },
    },
    "follow_up_reminder": {
        "title": {
            "en": "Follow-up needed: {patient_name}",
            "ru": "Требуется повторный визит: {patient_name}",
            "uz": "Qayta qabul kerak: {patient_name}",
        },
        "body": {
            "en": "Plan {status} in {days_left} days. Schedule the next review.",
            "ru": "План {status} через {days_left} дн. Назначьте следующий осмотр.",
            "uz": "Reja {days_left} kunda {status}. Keyingi qabulni rejalashtiring.",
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
            "uz": "Bemor rejasini to'xtatdi: {patient_name}",
        },
        "body": {
            "en": "Reason: {reason}. Review the chart if follow-up is needed.",
            "ru": "Причина: {reason}. Откройте карту, если нужен контроль.",
            "uz": "Sabab: {reason}. Kuzatuv kerak bo'lsa, kartani ko'ring.",
        },
    },
    "patient_self_resumed": {
        "title": {
            "en": "Patient resumed their plan: {patient_name}",
            "ru": "Пациент возобновил план: {patient_name}",
            "uz": "Bemor rejasini davom ettirdi: {patient_name}",
        },
        "body": {
            "en": "{patient_name} resumed their rehabilitation plan after {pause_days} days paused.",
            "ru": "{patient_name} возобновил(а) план после {pause_days} дн. паузы.",
            "uz": "{patient_name} {pause_days} kun to'xtagandan so'ng rejani davom ettirdi.",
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
        },
        "body": {
            "en": "{task_count} tasks scheduled for tomorrow. {note}",
            "ru": "Завтра запланировано {task_count} заданий. {note}",
            "uz": "Ertaga {task_count} ta vazifa rejalashtirilgan. {note}",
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
        },
        "body": {
            "en": "A critical alert has gone unacknowledged for {waited_minutes} min. Please review {patient_name} now.",
            "ru": "Критическая тревога не подтверждена {waited_minutes} мин. Проверьте пациента {patient_name} сейчас.",
            "uz": "Kritik ogohlantirish {waited_minutes} daqiqa tasdiqlanmadi. {patient_name} ni hozir tekshiring.",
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
        },
        "body": {
            "en": "A patient subscription was attributed to you. Your 33% share is {amount} {currency}.",
            "ru": "Подписка пациента закреплена за вами. Ваша доля 33% — {amount} {currency}.",
            "uz": "Bemor obunasi sizga biriktirildi. 33% ulushingiz — {amount} {currency}.",
        },
    },
    "finance_share_earned": {
        "title": {
            "en": "Share earned",
            "ru": "Доля начислена",
            "uz": "Ulush hisoblandi",
        },
        "body": {
            "en": "{amount} {currency} moved to earned.",
            "ru": "{amount} {currency} переведено в начисленные.",
            "uz": "{amount} {currency} hisoblangan holatga o'tdi.",
        },
    },
    "finance_share_payable": {
        "title": {
            "en": "Share now payable",
            "ru": "Доля готова к выплате",
            "uz": "Ulush to'lovga tayyor",
        },
        "body": {
            "en": "{amount} {currency} is payable and queued for the next payout run.",
            "ru": "{amount} {currency} готово к выплате в следующем цикле.",
            "uz": "{amount} {currency} keyingi to'lov siklida to'lanadi.",
        },
    },
    "finance_payment_completed": {
        "title": {
            "en": "Payment completed",
            "ru": "Выплата завершена",
            "uz": "To'lov yakunlandi",
        },
        "body": {
            "en": "{amount} {currency} has been paid. Reference {reference}.",
            "ru": "{amount} {currency} выплачено. Референс {reference}.",
            "uz": "{amount} {currency} to'landi. Havola {reference}.",
        },
    },
    "finance_adjustment_reversal": {
        "title": {
            "en": "Earnings adjusted",
            "ru": "Начисления скорректированы",
            "uz": "Hisob-kitob tuzatildi",
        },
        "body": {
            "en": "{amount} {currency} was reversed or adjusted: {reason}.",
            "ru": "{amount} {currency} возвращено или скорректировано: {reason}.",
            "uz": "{amount} {currency} qaytarildi yoki tuzatildi: {reason}.",
        },
    },
    "finance_reconciliation_required": {
        "title": {
            "en": "Reconciliation needs your input",
            "ru": "Требуется сверка",
            "uz": "Solishtirish talab qilinadi",
        },
        "body": {
            "en": "{count} ledger entries need review before payout. Open Earnings to resolve.",
            "ru": "{count} записей требуют проверки до выплаты. Откройте «Доходы».",
            "uz": "{count} ta yozuv to'lovdan oldin ko'rikni talab qiladi. «Daromad» bo'limini oching.",
        },
    },
    "finance_subscription_expiring": {
        "title": {
            "en": "Subscription expiring",
            "ru": "Подписка истекает",
            "uz": "Obuna tugayapti",
        },
        "body": {
            "en": "An attributed subscription expires in {days_left} days.",
            "ru": "Закреплённая подписка истекает через {days_left} дн.",
            "uz": "Biriktirilgan obuna {days_left} kundan keyin tugaydi.",
        },
    },
    # ── Patient bundle (shared) ────────────────────────────────────────────
    "per_patient_bundle": {
        "title": {
            "en": "{patient_name}: {count} updates",
            "ru": "{patient_name}: {count} обновлений",
            "uz": "{patient_name}: {count} ta yangilik",
        },
        "body": {
            "en": "{summary}",
            "ru": "{summary}",
            "uz": "{summary}",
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


def _pick_lang(lang: Optional[str]) -> str:
    lowered = (lang or "").lower()
    if lowered in _SUPPORTED_LANGS:
        return lowered
    if lowered == _CYRILLIC_LANG:
        return _CYRILLIC_LANG
    return _DEFAULT_LANG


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
    # RU adjective endings agree with the subject noun of the title (feminine
    # "телеконсультация", neuter "совещание"). UZ uses past-passive verbs.
    "teleconsult_change": {
        "booked": {"en": "booked", "ru": "забронирована", "uz": "bronlandi"},
        "cancelled": {"en": "cancelled", "ru": "отменена", "uz": "bekor qilindi"},
    },
    "mdt_meeting_change": {
        "created": {"en": "scheduled", "ru": "запланировано", "uz": "rejalashtirildi"},
        "updated": {"en": "updated", "ru": "обновлено", "uz": "yangilandi"},
        "cancelled": {"en": "cancelled", "ru": "отменено", "uz": "bekor qilindi"},
    },
    "mdt_activity": {
        "chat": {"en": "MDT chat", "ru": "Чат МДК", "uz": "MDT chat"},
        "note": {"en": "MDT note", "ru": "Заметка МДК", "uz": "MDT yozuv"},
    },
    "follow_up_reminder": {
        "expiring": {"en": "expires", "ru": "истекает", "uz": "tugaydi"},
        "expired": {"en": "expired", "ru": "истёк", "uz": "tugagan"},
    },
    "patient_alert": {
        "vital": {"en": "Vital sign", "ru": "Витал", "uz": "Vital ko'rsatkich"},
        "lab": {"en": "Lab result", "ru": "Лаб. результат", "uz": "Tahlil natijasi"},
        "deterioration": {"en": "Deterioration", "ru": "Ухудшение", "uz": "Yomonlashish"},
    },
    # Lead-time labels shared by every reminder template ({lead_label}).
    # Caller passes the canonical token ("10min" / "60min"); render swaps
    # for the language-appropriate phrasing so MDT + teleconsult reminders
    # speak the doctor's locale.
    "_lead_label": {
        "10min": {"en": "10 minutes", "ru": "10 минут", "uz": "10 daqiqa"},
        "60min": {"en": "1 hour", "ru": "1 час", "uz": "1 soat"},
    },
}

# Params that ACTION_LABELS lookup applies to, per template_key.
_LOCALIZED_PARAM_KEYS: Dict[str, Tuple[str, ...]] = {
    "teleconsult_change": ("action",),
    "mdt_meeting_change": ("action",),
    "mdt_activity": ("kind",),
    "follow_up_reminder": ("status",),
    "patient_alert": ("kind",),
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
        "uz": "tasdiqlab bo'lmaydigan klinik xulosalar ushlab turildi",
    },
    "clinical_gaps_disclosed": {
        "en": "clinical gaps disclosed",
        "ru": "выявленных клинических пробелов",
        "uz": "aniqlangan klinik bo'shliqlar",
    },
    "case_obligation_uncovered": {
        "en": "case obligations not covered",
        "ru": "неохваченных требований случая",
        "uz": "qamrab olinmagan klinik talablar",
    },
    "case_claim_not_independently_entailed": {
        "en": "case claims lacking independent support",
        "ru": "утверждений по случаю без независимого подтверждения",
        "uz": "mustaqil dalil bilan tasdiqlanmagan holat xulosalari",
    },
    "record_case_conflict": {
        "en": "record and case conflicts",
        "ru": "противоречий между записью и случаем",
        "uz": "tibbiy yozuv va holat o'rtasidagi ziddiyatlar",
    },
    "clinical_context_requires_clinician_input": {
        "en": "clinical context needing clinician input",
        "ru": "клинических обстоятельств, требующих участия врача",
        "uz": "shifokor izohini talab qiluvchi klinik holatlar",
    },
    "fabricated_patient_data": {
        "en": "patient details not supported by the record",
        "ru": "данных пациента без подтверждения в записи",
        "uz": "yozuv bilan tasdiqlanmagan bemor ma'lumotlari",
    },
    "ungrounded_invention_withheld": {
        "en": "unsupported generated exercises withheld",
        "ru": "созданных упражнений без обоснования скрыто",
        "uz": "dalilsiz yaratilgan mashqlar ushlab turildi",
    },
    "red_flag": {
        "en": "red flags",
        "ru": "красные флаги",
        "uz": "qizil bayroqlar",
    },
    "allergy_hit": {
        "en": "allergy cross-check hits",
        "ru": "аллергия обнаружена",
        "uz": "allergiya aniqlandi",
    },
    "pregnant": {
        "en": "pregnancy review required",
        "ru": "необходима проверка беременности",
        "uz": "homiladorlik ko'rigi kerak",
    },
    "caution_verdict": {
        "en": "caution verdict",
        "ru": "вердикт осторожности",
        "uz": "ehtiyotkorlik verdikti",
    },
    "block_ddi": {
        "en": "block-severity drug interactions",
        "ru": "блокирующие взаимодействия препаратов",
        "uz": "bloklangan dori o'zaro ta'siri",
    },
    "deterministic_ddi": {
        "en": "drug interactions",
        "ru": "взаимодействия препаратов",
        "uz": "dori o'zaro ta'siri",
    },
    "coverage_gap": {
        "en": "drug-safety facts to review",
        "ru": "факты безопасности лекарств требуют проверки",
        "uz": "tekshirilishi lozim dori xavfsizligi faktlari",
    },
    "unrecognized_drug": {
        "en": "unrecognized drugs",
        "ru": "неизвестные препараты",
        "uz": "noma'lum dorilar",
    },
    "exercise_contraindication": {
        "en": "exercise contraindications",
        "ru": "противопоказания к упражнениям",
        "uz": "mashq kontrendikatsiyalari",
    },
    "invented_fraction_exceeded": {
        "en": "AI-suggested exercises over the safe limit",
        "ru": "упражнений ИИ сверх нормы",
        "uz": "ruxsat darajasidan ortiq AI mashqlari",
    },
    "invented_without_video": {
        "en": "AI-suggested exercises without a video",
        "ru": "упражнения ИИ без видео",
        "uz": "videosiz AI mashqlari",
    },
}

# Event type → trilingual label used to compose {events_summary} in tier2_digest_summary.
_EVENT_TYPE_LABELS: Dict[str, Dict[str, str]] = {
    "plan_pending_approval": {
        "en": "plan approval",
        "ru": "утверждение плана",
        "uz": "reja tasdiq",
    },
    "plan_requires_review": {
        "en": "urgent plan review",
        "ru": "срочный пересмотр плана",
        "uz": "shoshilinch reja ko'rigi",
    },
    "doctor_message": {"en": "message", "ru": "сообщение", "uz": "xabar"},
    "adverse_event": {"en": "adverse event", "ru": "нежелательное явление", "uz": "salbiy holat"},
    "patient_doses_missed": {
        "en": "missed doses",
        "ru": "пропущенные дозы",
        "uz": "o'tkazilgan dorilar",
    },
    "patient_exercises_missed": {
        "en": "missed exercises",
        "ru": "пропущенные упражнения",
        "uz": "o'tkazilgan mashqlar",
    },
    "vitals_submitted": {
        "en": "vitals update",
        "ru": "показатели здоровья",
        "uz": "sog'liq ko'rsatkichlari",
    },
    "symptom_submitted": {"en": "symptom report", "ru": "жалоба", "uz": "belgi xabari"},
    "teleconsult_invitation": {"en": "new booking", "ru": "новая запись", "uz": "yangi qabul"},
    "teleconsult_patient_cancelled": {
        "en": "cancelled appointment",
        "ru": "отменённый приём",
        "uz": "bekor qilingan qabul",
    },
    "teleconsult_change": {
        "en": "teleconsult change",
        "ru": "изменение телеконсультации",
        "uz": "onlayn qabul o'zgardi",
    },
    "adherence_critical": {
        "en": "adherence alert",
        "ru": "приверженность",
        "uz": "davolanish ogohlantirishlari",
    },
}


_PATIENT_NAME_FALLBACK: Dict[str, str] = {
    "uz": "Bemor",
    # Without this the Cyrillic locale fell back to Latin "Bemor" inside an
    # otherwise-Cyrillic sentence.
    "uz-cyrl": "Бемор",
    "ru": "Пациент",
    "en": "Patient",
}



def _localized_param_label(block, lang: str, fallback: str) -> str:
    """Localize a vocabulary value BEFORE it is inserted into a template.

    render() transliterates the title and body templates for Uzbek Cyrillic,
    but parameters are filled in afterwards. Picking a label with
    `block.get(lang) or block.get("uz")` therefore returned Latin Uzbek for
    uz-Cyrl -- because these blocks are authored en/ru/uz only -- and dropped it
    into an already-Cyrillic sentence. Measured on plan_requires_review before
    this existed: body cyrillic=45, latin=43, one notification in two alphabets.

    Ported from the running production image (32188c5), where it was hot-fixed
    and never made it back to a branch.
    """
    if not block:
        return fallback
    if lang == _CYRILLIC_LANG:
        authored = block.get("uz-Cyrl") or block.get(_CYRILLIC_LANG)
        if authored:
            return authored
        latin = block.get("uz") or block.get(_DEFAULT_LANG)
        if latin:
            from app.core.uzbek_translit import latin_to_cyrillic

            return latin_to_cyrillic(latin)
    return block.get(lang) or block.get(_DEFAULT_LANG) or block.get("en") or fallback


def _localize_params(
    template_key: str,
    params: Dict[str, Any],
    lang: str,
) -> Dict[str, Any]:
    # Backward compat: old rows without patient_name in template_params render
    # a generic fallback so the template placeholder doesn't show literally.
    if template_key == "plan_pending_ai_approval" and not params.get("patient_name"):
        params["patient_name"] = _PATIENT_NAME_FALLBACK.get(lang, "Patient")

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
                label_block = _ESCALATION_CODE_LABELS.get(code)
                label = (
                    _localized_param_label(label_block, lang, code)
                    if label_block
                    else code.replace("_", " ")
                )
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
                    else event_type.replace("_", " ")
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
        params[key] = (
            label_block.get(lang) or label_block.get(_DEFAULT_LANG) or label_block.get("en") or raw
        )
    return params


def render(
    template_key: Optional[str],
    lang: Optional[str],
    params: Optional[Mapping[str, Any]],
    fallback_title: str = "",
    fallback_body: str = "",
) -> Tuple[str, str]:
    """Return (title, body) localized for `lang`.

    `template_key` resolves through the registry; missing keys or missing
    language entries cascade through UZ → EN → fallback strings. Render is
    intentionally exception-safe so a stray template_key never crashes the
    notifications view.
    """
    if not template_key:
        return fallback_title, fallback_body

    entry = TEMPLATES.get(template_key)
    if not entry:
        return fallback_title or template_key, fallback_body

    target = _pick_lang(lang)

    def _pick(field: str) -> str:
        block = entry.get(field) or {}
        if target == _CYRILLIC_LANG:
            # Authored Cyrillic wins if a template ever gains it; otherwise the
            # Uzbek string is rendered in Cyrillic script.
            authored = block.get("uz-Cyrl") or block.get(_CYRILLIC_LANG)
            if authored:
                return authored
            latin = block.get(_DEFAULT_LANG)
            if latin:
                from app.core.uzbek_translit import latin_to_cyrillic

                return latin_to_cyrillic(latin)
            return block.get("en") or ""
        return block.get(target) or block.get(_DEFAULT_LANG) or block.get("en") or ""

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


def resolve_user_lang(db: Session, user_id: Optional[int]) -> str:
    """Look up the user's `preferred_language`, default to UZ.

    Read-only — never raises. Falls back to UZ when the column is NULL or
    the user row is gone (notifications may outlive their target user).
    """
    if not user_id:
        return _DEFAULT_LANG
    try:
        lang = db.query(User.preferred_language).filter(User.id == user_id).scalar()
    except Exception:
        return _DEFAULT_LANG
    return _pick_lang(lang)
