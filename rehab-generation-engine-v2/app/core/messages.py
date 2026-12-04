"""
UzCure Localized Error Messages
================================
All user-facing API messages with translations for EN, RU, UZ.

Usage:
    # M-02 FIX: Removed self-import — available in module scope

    raise HTTPException(
        status_code=401,
        detail=get_message(MessageKey.INVALID_TOKEN, lang="ru")
    )
"""

from enum import Enum
from typing import Dict, Optional


class MessageKey(str, Enum):
    """All message keys for the application."""

    # Authentication
    INVALID_TOKEN = "invalid_token"
    INVALID_CREDENTIALS = "invalid_credentials"
    ACCOUNT_DEACTIVATED = "account_deactivated"
    SESSION_EXPIRED = "session_expired"
    REFRESH_TOKEN_REUSE = "refresh_token_reuse"
    MISSING_REFRESH_TOKEN = "missing_refresh_token"
    INVALID_REFRESH_TOKEN = "invalid_refresh_token"
    INVALID_REFRESH_TOKEN_TYPE = "invalid_refresh_token_type"
    INVALID_ACCESS_TOKEN = "invalid_access_token"
    INVALID_TOKEN_PAYLOAD = "invalid_token_payload"
    INVALID_TOKEN_MISSING_USER_ID = "invalid_token_missing_user_id"
    INVALID_TOKEN_MALFORMED_USER_ID = "invalid_token_malformed_user_id"

    # Validation
    PASSWORD_REQUIRED = "password_required"
    PHONE_OTP_REQUIRED = "phone_otp_required"
    PASSWORD_TOO_SHORT = "password_too_short"
    INVALID_ROLE = "invalid_role"
    PHONE_NOT_VERIFIED = "phone_not_verified"

    # Access Control
    PATIENT_ACCESS_REQUIRED = "patient_access_required"
    DOCTOR_ACCESS_REQUIRED = "doctor_access_required"
    ADMIN_ACCESS_REQUIRED = "admin_access_required"
    ACCESS_DENIED_ROLE = "access_denied_role"
    ACCESS_DENIED_ROLES = "access_denied_roles"
    DOCTOR_VERIFICATION_REQUIRED = "doctor_verification_required"
    DOCTOR_VERIFICATION_PENDING = "doctor_verification_pending"
    DOCTOR_MUST_BE_VERIFIED = "doctor_must_be_verified"
    NOT_ASSIGNED_TO_PATIENT = "not_assigned_to_patient"
    CANNOT_ASSIGN_UNVERIFIED = "cannot_assign_unverified"
    ONLY_PATIENTS_CAN_ACCESS = "only_patients_can_access"
    ONLY_DOCTORS_CAN_ACCESS = "only_doctors_can_access"
    ONLY_DOCTORS_CAN_MANAGE_EXERCISES = "only_doctors_can_manage_exercises"
    ONLY_DOCTORS_CAN_GENERATE_PLANS = "only_doctors_can_generate_plans"

    # Not Found
    USER_NOT_FOUND = "user_not_found"
    PATIENT_NOT_FOUND = "patient_not_found"
    DOCTOR_NOT_FOUND = "doctor_not_found"
    PLAN_NOT_FOUND = "plan_not_found"
    PLAN_SUPERSEDED = "plan_superseded"
    EXERCISE_NOT_FOUND = "exercise_not_found"
    TASK_NOT_FOUND = "task_not_found"
    ASSIGNMENT_NOT_FOUND = "assignment_not_found"
    PROFILE_NOT_FOUND = "profile_not_found"
    PROFILE_INCOMPLETE = "profile_incomplete"

    # Operations
    PATIENT_ALREADY_ASSIGNED = "patient_already_assigned"
    PLAN_GENERATION_FAILED = "plan_generation_failed"
    CLINICAL_POLICY_NOT_APPROVED = "clinical_policy_not_approved"
    GENERATION_QUEUE_FULL = "generation_queue_full"
    GENERATION_CAPACITY_NOT_CONFIGURED = "generation_capacity_not_configured"
    GENERATION_DAILY_BUDGET_REACHED = "generation_daily_budget_reached"
    PATIENT_GENERATION_IN_PROGRESS = "patient_generation_in_progress"
    JOB_NOT_RETRYABLE = "job_not_retryable"
    RETRY_LIMIT_REACHED = "retry_limit_reached"
    JOB_SUPERSEDED = "job_superseded"
    SAVE_FAILED = "save_failed"
    NOT_IMPLEMENTED = "not_implemented"

    # Admin
    ONLY_ADMIN_CAN_ASSIGN = "only_admin_can_assign"
    ONLY_ADMIN_CAN_UNASSIGN = "only_admin_can_unassign"
    MUST_SPECIFY_DOCTOR_ID = "must_specify_doctor_id"

    # Extended keys (auto-generated)
    ALERT_NOT_FOUND = "alert_not_found"
    ADVERSE_EVENT_NOT_FOUND = "adverse_event_not_found"
    AUDIT_LOG_NOT_FOUND = "audit_log_not_found"
    BASELINE_NOT_FOUND = "baseline_not_found"
    CAREGIVER_NOT_FOUND = "caregiver_not_found"
    CERTIFICATION_NOT_FOUND = "certification_not_found"
    INVITE_NOT_FOUND = "invite_not_found"
    MDT_NOT_FOUND = "mdt_not_found"
    MDT_TEAM_NOT_FOUND = "mdt_team_not_found"
    MDT_MEMBER_NOT_FOUND = "mdt_member_not_found"
    MDT_MEETING_NOT_FOUND = "mdt_meeting_not_found"
    ONLY_TEAM_LEAD_CAN_REMOVE = "only_team_lead_can_remove"
    NOTIFICATION_NOT_FOUND = "notification_not_found"
    SESSION_NOT_FOUND = "session_not_found"
    OLD_PASSWORD_INCORRECT = "old_password_incorrect"
    NEW_PASSWORD_SAME = "new_password_same"
    CANNOT_REVOKE_OTHER_SESSION = "cannot_revoke_other_session"
    VISIT_NOT_FOUND = "visit_not_found"
    PHASE_NOT_FOUND = "phase_not_found"
    NO_PHASES_FOUND = "no_phases_found"
    PROGRESS_NOT_FOUND = "progress_not_found"
    VISIBILITY_NOT_FOUND = "visibility_not_found"
    NO_ASSIGNED_DOCTOR = "no_assigned_doctor"
    PREVIOUS_PHASE_NOT_FOUND = "previous_phase_not_found"
    PHONE_REQUIRED = "phone_required"
    PHONE_ALREADY_REGISTERED = "phone_already_registered"
    INVALID_CHAT_ID = "invalid_chat_id"
    INVALID_DATE_FORMAT = "invalid_date_format"
    INVALID_DATE_FORMAT_YMD = "invalid_date_format_ymd"
    INVALID_PHASE = "invalid_phase"
    INVALID_METHOD = "invalid_method"
    BASELINE_EXISTS = "baseline_exists"
    ONLY_PATIENTS_CAN_MANAGE_CAREGIVERS = "only_patients_can_manage_caregivers"
    ONLY_PATIENTS_CAN_ACCESS_GAMIFICATION = "only_patients_can_access_gamification"
    ONLY_PATIENTS_CAN_EARN_POINTS = "only_patients_can_earn_points"
    ONLY_PATIENTS_CAN_VIEW_BADGES = "only_patients_can_view_badges"
    ONLY_PATIENTS_CAN_SUBMIT_FEEDBACK = "only_patients_can_submit_feedback"
    ONLY_PATIENTS_CAN_RATE = "only_patients_can_rate"
    ONLY_DOCTORS_CAN_CREATE_MDT = "only_doctors_can_create_mdt"
    ONLY_DOCTORS_CAN_CREATE_SESSIONS = "only_doctors_can_create_sessions"
    ONLY_DOCTORS_CAN_UPDATE_SESSIONS = "only_doctors_can_update_sessions"
    ONLY_DOCTORS_CAN_CREATE_DPI = "only_doctors_can_create_dpi"
    ONLY_DOCTORS_CAN_ACCESS_DPI = "only_doctors_can_access_dpi"
    ONLY_DOCTORS_CAN_APPROVE = "only_doctors_can_approve"
    ONLY_DOCTORS_CAN_REJECT = "only_doctors_can_reject"
    ONLY_DOCTORS_CAN_VALIDATE = "only_doctors_can_validate"
    ONLY_DOCTORS_CAN_CREATE_VERSIONS = "only_doctors_can_create_versions"
    ONLY_DOCTORS_CAN_ACTIVATE = "only_doctors_can_activate"
    ONLY_DOCTORS_CAN_RECORD = "only_doctors_can_record"
    ONLY_DOCTORS_CAN_SNAPSHOT = "only_doctors_can_snapshot"
    ONLY_DOCTORS_CAN_AVAILABILITY = "only_doctors_can_availability"
    ONLY_DOCTORS_CAN_SET_AVAILABILITY = "only_doctors_can_set_availability"
    NOT_AUTHORIZED_PATIENT_VIEW = "not_authorized_patient_view"
    NOT_AUTHORIZED_PLAN = "not_authorized_plan"
    PROGRESS_NOT_PERMITTED = "progress_not_permitted"
    SPECIALTY_REQUIRED = "specialty_required"
    SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN = "specialty_confirmed_by_system_admin"
    ACCESS_DENIED = "access_denied"
    PLAN_ALREADY_APPROVED = "plan_already_approved"
    PLAN_NOT_APPROVED = "plan_not_approved"
    CANNOT_REJECT_APPROVED = "cannot_reject_approved"
    CANNOT_MODIFY_APPROVED = "cannot_modify_approved"
    PLAN_VERSION_REVIEW_REQUIRED = "plan_version_review_required"
    VIDEO_PREVIEW_CONFIRM_REQUIRED = "video_preview_confirm_required"
    CANNOT_APPROVE_NO_VIDEO = "cannot_approve_no_video"
    VIDEO_REVIEW_NOT_FOUND = "video_review_not_found"
    VIDEO_REVIEW_HASH_MISSING = "video_review_hash_missing"
    VIDEO_REVIEW_CHANGED = "video_review_changed"
    CANNOT_APPROVE_NO_PHASES = "cannot_approve_no_phases"
    CANNOT_APPROVE_CONTRAINDICATIONS = "cannot_approve_contraindications"
    CANNOT_APPROVE_NO_EXERCISES = "cannot_approve_no_exercises"
    SAFETY_VALIDATION_FAILED = "safety_validation_failed"
    EXERCISE_CRITICAL_CONTRAINDICATION = "exercise_critical_contraindication"
    CANNOT_APPROVE_TERMINAL_STATE = "cannot_approve_terminal_state"
    CANNOT_APPROVE_INVALID_TRANSITION = "cannot_approve_invalid_transition"
    CANNOT_REJECT_TERMINAL_STATE = "cannot_reject_terminal_state"
    CANNOT_REJECT_INVALID_TRANSITION = "cannot_reject_invalid_transition"
    PLAN_HIGH_RISK_REVIEW_REQUIRED = "plan_high_risk_review_required"
    PLAN_CRITICAL_ACK_REQUIRED = "plan_critical_ack_required"
    MEDICATION_SCHEDULE_REQUIRES_CONFIGURATION = "medication_schedule_requires_configuration"
    CAN_ONLY_PAUSE_ACTIVE = "can_only_pause_active"
    PLAN_NOT_PAUSED = "plan_not_paused"
    ALREADY_FINAL_PHASE = "already_final_phase"
    NO_NEXT_PHASE = "no_next_phase"
    CANNOT_REGRESS_PHASE1 = "cannot_regress_phase1"
    PLAN_PAUSED_CONTACT_DOCTOR = "plan_paused_contact_doctor"
    DELAY_EXCEEDED = "delay_exceeded"
    INVITE_EXPIRED = "invite_expired"
    INVITE_ALREADY_ACCEPTED = "invite_already_accepted"
    INVITE_INVALID_TOKEN = "invite_invalid_token"
    CAN_ONLY_CANCEL_PENDING = "can_only_cancel_pending"
    PHONE_REQUIRED_SMS = "phone_required_sms"
    PHONE_REQUIRED_TELEGRAM = "phone_required_telegram"
    NO_PHONE_AVAILABLE = "no_phone_available"
    MDT_ALREADY_EXISTS = "mdt_already_exists"
    AI_NOT_CONFIGURED = "ai_not_configured"
    AI_UNAVAILABLE = "ai_unavailable"
    EXTRACTION_FAILED = "extraction_failed"
    DRUG_CHECK_FAILED = "drug_check_failed"
    FILE_READ_ERROR = "file_read_error"
    MAX_FILES_EXCEEDED = "max_files_exceeded"
    CRON_SECRET_NOT_SET = "cron_secret_not_set"
    INVALID_SECRET = "invalid_secret"
    PATIENT_NOT_FOUND_OR_NOT_ASSIGNED = "patient_not_found_or_not_assigned"
    DPI_NOT_FOUND = "dpi_not_found"
    PLAN_NOT_FOUND_OR_NOT_YOURS = "plan_not_found_or_not_yours"
    PLAN_NOT_FOUND_OR_NOT_ASSIGNED = "plan_not_found_or_not_assigned"
    TASK_NOT_FOUND_OR_NOT_YOURS = "task_not_found_or_not_yours"
    NOT_ASSIGNED_PATIENT_REQ_FIRST = "not_assigned_patient_req_first"
    INVALID_AUTH_TOKEN = "invalid_auth_token"
    ACTIVE_PLAN_NOT_FOUND = "active_plan_not_found"
    ONLY_PATIENTS_ENDPOINT = "only_patients_endpoint"

    # Admin (Sprint 2C-1b)
    INVALID_PHONE_NUMBER = "invalid_phone_number"
    INVALID_PHONE_FORMAT_UZ = "invalid_phone_format_uz"
    FIRST_NAME_REQUIRED = "first_name_required"
    TEMPORARY_PASSWORD_TOO_SHORT = "temporary_password_too_short"
    PHONE_HAS_PENDING_REGISTRATION = "phone_has_pending_registration"
    CLINIC_ADMIN_NOT_FOUND = "clinic_admin_not_found"
    CLINIC_NOT_FOUND = "clinic_not_found"
    DOCTOR_PROFILE_NOT_FOUND = "doctor_profile_not_found"
    DOCTOR_USER_NOT_FOUND = "doctor_user_not_found"

    # Doctor clinic membership
    DOCTOR_NOT_ACTIVE_MEMBER = "doctor_not_active_member"
    DOCTOR_PROFILE_NOT_PUBLIC = "doctor_profile_not_public"
    CLINIC_NOT_ACCEPTING_DOCTORS = "clinic_not_accepting_doctors"
    CLINIC_INVITATION_PENDING = "clinic_invitation_pending"
    CLINIC_REQUEST_PENDING = "clinic_request_pending"
    CLINIC_ALREADY_MEMBER = "clinic_already_member"
    CLINIC_MEMBERSHIP_SUSPENDED = "clinic_membership_suspended"
    CLINIC_MEMBERSHIP_EXISTS = "clinic_membership_exists"
    CLINIC_INVITATION_INVALID_SCOPE = "clinic_invitation_invalid_scope"
    CLINIC_INVITATION_CANNOT_ACCEPT = "clinic_invitation_cannot_accept"
    NOTIFICATION_MEMBERS_REQUIRED = "notification_members_required"
    PATIENT_FULL_NAME_REQUIRED = "patient_full_name_required"
    PHONE_LINKED_NON_PATIENT = "phone_linked_non_patient"
    UNKNOWN_SPECIALTY = "unknown_specialty"

    # Password setup via one-time link
    SETUP_TOKEN_INVALID = "setup_token_invalid"
    SETUP_TOKEN_EXPIRED = "setup_token_expired"
    SETUP_TOKEN_USED = "setup_token_used"
    PASSWORD_SET_SUCCESS = "password_set_success"

    # Administrator-issued temporary passwords (admin-hierarchy)
    TEMP_PASSWORD_EXPIRED = "temp_password_expired"
    PASSWORD_CHANGE_REQUIRED = "password_change_required"
    PASSWORD_RESET_NOT_ALLOWED = "password_reset_not_allowed"
    SPECIALTY_REVIEW_NOT_FOUND = "specialty_review_not_found"
    DOCTOR_INVITATION_NOT_ACCEPTED = "doctor_invitation_not_accepted"
    DOCTOR_JOIN_REQUEST_NOT_APPROVED = "doctor_join_request_not_approved"
    DOCTOR_ACCOUNT_CHANGE_NOT_ALLOWED = "doctor_account_change_not_allowed"

    # Chat attachments
    CHAT_ATTACHMENT_TYPE_NOT_ALLOWED = "chat_attachment_type_not_allowed"
    CHAT_ATTACHMENT_TOO_LARGE = "chat_attachment_too_large"
    CHAT_ATTACHMENT_STORAGE_UNAVAILABLE = "chat_attachment_storage_unavailable"


MESSAGES: Dict[str, Dict[str, str]] = {
    # ==================== AUTHENTICATION ====================
    MessageKey.INVALID_TOKEN: {
        "en": "Invalid token",
        "ru": "Неверный токен",
        "uz": "Notoʻgʻri token",
        "uz-cyrl": "Нотўғри токен",
    },
    MessageKey.INVALID_CREDENTIALS: {
        "en": "Invalid credentials",
        "ru": "Неверные учётные данные",
        "uz": "Notoʻgʻri hisob maʼlumotlari",
        "uz-cyrl": "Нотўғри ҳисоб маълумотлари",
    },
    MessageKey.ACCOUNT_DEACTIVATED: {
        "en": "Account is deactivated",
        "ru": "Аккаунт деактивирован",
        "uz": "Hisob oʻchirilgan",
        "uz-cyrl": "Ҳисоб ўчирилган",
    },
    MessageKey.SESSION_EXPIRED: {
        "en": "Session expired",
        "ru": "Сессия истекла",
        "uz": "Sessiya muddati tugadi",
        "uz-cyrl": "Сессия муддати тугади",
    },
    MessageKey.REFRESH_TOKEN_REUSE: {
        "en": "Refresh token reuse detected",
        "ru": "Обнаружено повторное использование токена",
        "uz": "Token qayta ishlatilishi aniqlandi",
        "uz-cyrl": "Токен қайта ишлатилиши аниқланди",
    },
    MessageKey.MISSING_REFRESH_TOKEN: {
        "en": "Missing refresh token",
        "ru": "Отсутствует токен обновления",
        "uz": "Yangilash tokeni topilmadi",
        "uz-cyrl": "Янгилаш токени топилмади",
    },
    MessageKey.INVALID_REFRESH_TOKEN: {
        "en": "Invalid refresh token",
        "ru": "Неверный токен обновления",
        "uz": "Notoʻgʻri yangilash tokeni",
        "uz-cyrl": "Нотўғри янгилаш токени",
    },
    MessageKey.INVALID_REFRESH_TOKEN_TYPE: {
        "en": "Invalid refresh token type",
        "ru": "Неверный тип токена обновления",
        "uz": "Notoʻgʻri yangilash tokeni turi",
        "uz-cyrl": "Нотўғри янгилаш токени тури",
    },
    MessageKey.INVALID_ACCESS_TOKEN: {
        "en": "Invalid access token",
        "ru": "Неверный токен доступа",
        "uz": "Notoʻgʻri kirish tokeni",
        "uz-cyrl": "Нотўғри кириш токени",
    },
    MessageKey.INVALID_TOKEN_PAYLOAD: {
        "en": "Invalid token payload",
        "ru": "Неверное содержимое токена",
        "uz": "Notoʻgʻri token maʼlumotlari",
        "uz-cyrl": "Нотўғри токен маълумотлари",
    },
    MessageKey.INVALID_TOKEN_MISSING_USER_ID: {
        "en": "Invalid token: missing user id",
        "ru": "Неверный токен: отсутствует ID пользователя",
        "uz": "Notoʻgʻri token: foydalanuvchi ID topilmadi",
        "uz-cyrl": "Нотўғри токен: фойдаланувчи ID топилмади",
    },
    MessageKey.INVALID_TOKEN_MALFORMED_USER_ID: {
        "en": "Invalid token: malformed user id",
        "ru": "Неверный токен: некорректный ID пользователя",
        "uz": "Notoʻgʻri token: notoʻgʻri foydalanuvchi ID",
        "uz-cyrl": "Нотўғри токен: нотўғри фойдаланувчи ID",
    },
    # ==================== VALIDATION ====================
    MessageKey.PASSWORD_REQUIRED: {
        "en": "Password is required",
        "ru": "Требуется пароль",
        "uz": "Parol talab qilinadi",
        "uz-cyrl": "Парол талаб қилинади",
    },
    MessageKey.PHONE_OTP_REQUIRED: {
        "en": "Phone and OTP required",
        "ru": "Требуется телефон и код подтверждения",
        "uz": "Telefon va tasdiqlash kodi talab qilinadi",
        "uz-cyrl": "Телефон ва тасдиқлаш коди талаб қилинади",
    },
    MessageKey.PASSWORD_TOO_SHORT: {
        "en": "Password must be at least 8 characters",
        "ru": "Пароль должен содержать минимум 8 символов",
        "uz": "Parol kamida 8 ta belgidan iborat boʻlishi kerak",
        "uz-cyrl": "Парол камида 8 та белгидан иборат бўлиши керак",
    },
    MessageKey.INVALID_ROLE: {
        "en": "Role must be 'patient' or 'doctor'",
        "ru": "Роль должна быть 'пациент' или 'врач'",
        "uz": "Rol 'bemor' yoki 'shifokor' boʻlishi kerak",
        "uz-cyrl": "Рол «бемор» ёки «шифокор» бўлиши керак",
    },
    MessageKey.PHONE_NOT_VERIFIED: {
        "en": "Phone number must be verified",
        "ru": "Номер телефона должен быть подтверждён",
        "uz": "Telefon raqami tasdiqlanishi kerak",
        "uz-cyrl": "Телефон рақами тасдиқланиши керак",
    },
    # ==================== ACCESS CONTROL ====================
    MessageKey.PATIENT_ACCESS_REQUIRED: {
        "en": "Patient access required",
        "ru": "Требуется доступ пациента",
        "uz": "Bemor ruxsati talab qilinadi",
        "uz-cyrl": "Бемор рухсати талаб қилинади",
    },
    MessageKey.DOCTOR_ACCESS_REQUIRED: {
        "en": "Doctor access required",
        "ru": "Требуется доступ врача",
        "uz": "Shifokor ruxsati talab qilinadi",
        "uz-cyrl": "Шифокор рухсати талаб қилинади",
    },
    MessageKey.ADMIN_ACCESS_REQUIRED: {
        "en": "Admin access required",
        "ru": "Требуется доступ администратора",
        "uz": "Administrator ruxsati talab qilinadi",
        "uz-cyrl": "Администратор рухсати талаб қилинади",
    },
    MessageKey.ACCESS_DENIED_ROLE: {
        "en": "Access denied. Required role: {role}",
        "ru": "Доступ запрещён. Требуемая роль: {role}",
        "uz": "Kirish rad etildi. Talab qilinadigan rol: {role}",
        "uz-cyrl": "Кириш рад этилди. Талаб қилинадиган рол: {role}",
    },
    MessageKey.ACCESS_DENIED_ROLES: {
        "en": "Access denied. Required roles: {roles}",
        "ru": "Доступ запрещён. Требуемые роли: {roles}",
        "uz": "Kirish rad etildi. Talab qilinadigan rollar: {roles}",
        "uz-cyrl": "Кириш рад этилди. Талаб қилинадиган роллар: {roles}",
    },
    MessageKey.DOCTOR_VERIFICATION_REQUIRED: {
        "en": "Doctor verification required to assign patients",
        "ru": "Для назначения пациентов требуется верификация врача",
        "uz": "Bemorlarni tayinlash uchun shifokor tasdigʻi talab qilinadi",
        "uz-cyrl": "Беморларни тайинлаш учун шифокор тасдиғи талаб қилинади",
    },
    MessageKey.DOCTOR_VERIFICATION_PENDING: {
        "en": "Doctor verification pending. Contact clinic admin.",
        "ru": "Верификация врача ожидается. Свяжитесь с администратором клиники.",
        "uz": "Shifokor tasdigʻi kutilmoqda. Klinika administratoriga murojaat qiling.",
        "uz-cyrl": "Шифокор тасдиғи кутилмоқда. Клиника администраторига мурожаат қилинг.",
    },
    MessageKey.DOCTOR_MUST_BE_VERIFIED: {
        "en": "Doctor must be verified to manage plans",
        "ru": "Врач должен быть верифицирован для управления планами",
        "uz": "Rejalarni boshqarish uchun shifokor tasdiqlangan boʻlishi kerak",
        "uz-cyrl": "Режаларни бошқариш учун шифокор тасдиқланган бўлиши керак",
    },
    MessageKey.NOT_ASSIGNED_TO_PATIENT: {
        "en": "You are not assigned to this patient",
        "ru": "Вы не назначены этому пациенту",
        "uz": "Siz bu bemorga tayinlanmagansiz",
        "uz-cyrl": "Сиз бу беморга тайинланмагансиз",
    },
    MessageKey.CANNOT_ASSIGN_UNVERIFIED: {
        "en": "Cannot assign to unverified doctor",
        "ru": "Невозможно назначить неверифицированному врачу",
        "uz": "Tasdiqlanmagan shifokorga tayinlab boʻlmaydi",
        "uz-cyrl": "Тасдиқланмаган шифокорга тайинлаб бўлмайди",
    },
    MessageKey.ONLY_PATIENTS_CAN_ACCESS: {
        "en": "Only patients can access this endpoint",
        "ru": "Доступ только для пациентов",
        "uz": "Faqat bemorlar kira oladi",
        "uz-cyrl": "Фақат беморлар кира олади",
    },
    MessageKey.ONLY_DOCTORS_CAN_ACCESS: {
        "en": "Only doctors can access this endpoint",
        "ru": "Доступ только для врачей",
        "uz": "Faqat shifokorlar kira oladi",
        "uz-cyrl": "Фақат шифокорлар кира олади",
    },
    MessageKey.ONLY_DOCTORS_CAN_MANAGE_EXERCISES: {
        "en": "Only doctors can manage plan exercises",
        "ru": "Только врачи могут управлять упражнениями плана",
        "uz": "Faqat shifokorlar reja mashqlarini boshqara oladi",
        "uz-cyrl": "Фақат шифокорлар режа машқларини бошқара олади",
    },
    MessageKey.ONLY_DOCTORS_CAN_GENERATE_PLANS: {
        "en": "Only doctors can generate rehabilitation plans",
        "ru": "Только врачи могут создавать планы реабилитации",
        "uz": "Faqat shifokorlar reabilitatsiya rejalarini yarata oladi",
        "uz-cyrl": "Фақат шифокорлар реабилитация режаларини ярата олади",
    },
    # ==================== NOT FOUND ====================
    MessageKey.USER_NOT_FOUND: {
        "en": "User not found",
        "ru": "Пользователь не найден",
        "uz": "Foydalanuvchi topilmadi",
        "uz-cyrl": "Фойдаланувчи топилмади",
    },
    MessageKey.PATIENT_NOT_FOUND: {
        "en": "Patient not found",
        "ru": "Пациент не найден",
        "uz": "Bemor topilmadi",
        "uz-cyrl": "Бемор топилмади",
    },
    MessageKey.DOCTOR_NOT_FOUND: {
        "en": "Doctor not found",
        "ru": "Врач не найден",
        "uz": "Shifokor topilmadi",
        "uz-cyrl": "Шифокор топилмади",
    },
    MessageKey.PLAN_NOT_FOUND: {
        "en": "Plan not found",
        "ru": "План не найден",
        "uz": "Reja topilmadi",
        "uz-cyrl": "Режа топилмади",
    },
    # Returned with `details: [{"current_plan_id": N}]` so the client can move
    # the action to the plan that replaced this one, instead of the patient
    # being told their own readable plan does not exist.
    MessageKey.PLAN_SUPERSEDED: {
        "en": "This plan version was replaced by a newer one. Use the current plan.",
        "ru": "Эта версия плана заменена более новой. Используйте текущий план.",
        "uz": "Rejaning bu versiyasi yangisi bilan almashtirilgan. Joriy rejadan foydalaning.",
        "uz-cyrl": "Режанинг бу версияси янгиси билан алмаштирилган. Жорий режадан фойдаланинг.",
    },
    MessageKey.EXERCISE_NOT_FOUND: {
        "en": "Exercise not found",
        "ru": "Упражнение не найдено",
        "uz": "Mashq topilmadi",
        "uz-cyrl": "Машқ топилмади",
    },
    MessageKey.TASK_NOT_FOUND: {
        "en": "Task not found or not assigned to you",
        "ru": "Задача не найдена или не назначена вам",
        "uz": "Vazifa topilmadi yoki sizga tayinlanmagan",
        "uz-cyrl": "Вазифа топилмади ёки сизга тайинланмаган",
    },
    MessageKey.ASSIGNMENT_NOT_FOUND: {
        "en": "Assignment not found",
        "ru": "Назначение не найдено",
        "uz": "Tayinlov topilmadi",
        "uz-cyrl": "Тайинлов топилмади",
    },
    MessageKey.PROFILE_NOT_FOUND: {
        "en": "Patient profile not found. Please complete your profile first.",
        "ru": "Профиль пациента не найден. Пожалуйста, сначала заполните профиль.",
        "uz": "Bemor profili topilmadi. Iltimos, avval profilingizni toʻldiring.",
        "uz-cyrl": "Бемор профили топилмади. Илтимос, аввал профилингизни тўлдиринг.",
    },
    MessageKey.PROFILE_INCOMPLETE: {
        "en": "Patient profile incomplete",
        "ru": "Профиль пациента не завершён",
        "uz": "Bemor profili toʻliq emas",
        "uz-cyrl": "Бемор профили тўлиқ эмас",
    },
    # ==================== OPERATIONS ====================
    MessageKey.PATIENT_ALREADY_ASSIGNED: {
        "en": "Patient already assigned to this doctor",
        "ru": "Пациент уже назначен этому врачу",
        "uz": "Bemor allaqachon bu shifokorga tayinlangan",
        "uz-cyrl": "Бемор аллақачон бу шифокорга тайинланган",
    },
    MessageKey.CLINICAL_POLICY_NOT_APPROVED: {
        "en": "Clinical policy approval is required before generation",
        "ru": "Для генерации требуется утверждение клинических правил",
        "uz": "Reja yaratishdan oldin klinik qoidalar tasdiqlanishi kerak",
        "uz-cyrl": "Режа яратишдан олдин клиник қоидалар тасдиқланиши керак",
    },
    MessageKey.GENERATION_QUEUE_FULL: {
        "en": "Generation capacity is temporarily full. Retry this submission later.",
        "ru": "Очередь генерации временно заполнена. Повторите этот запрос позже.",
        "uz": "Reja yaratish navbati vaqtincha toʻlgan. Shu soʻrovni keyinroq qayta yuboring.",
        "uz-cyrl": "Режа яратиш навбати вақтинча тўлган. Шу сўровни кейинроқ қайта юборинг.",
    },
    MessageKey.GENERATION_CAPACITY_NOT_CONFIGURED: {
        "en": "Generation capacity has not been configured. Contact the administrator.",
        "ru": "Пределы генерации не настроены. Обратитесь к администратору.",
        "uz": "Reja yaratish sigʻimi sozlanmagan. Administratorga murojaat qiling.",
        "uz-cyrl": "Режа яратиш сиғими созланмаган. Администраторга мурожаат қилинг.",
    },
    MessageKey.GENERATION_DAILY_BUDGET_REACHED: {
        "en": "The clinic's plan-generation spend in the last 24 hours has reached its daily budget. Plans continue to be generated; review the clinic's usage.",
        "ru": "Расходы клиники на создание планов за последние 24 часа достигли дневного бюджета. Планы продолжают создаваться; проверьте использование клиники.",
        "uz": "Klinikaning soʻnggi 24 soatdagi rejalar yaratish xarajati kunlik byudjetga yetdi. Rejalar yaratilishda davom etadi; klinikadan foydalanishni koʻrib chiqing.",
        "uz-cyrl": "Клиниканинг сўнгги 24 соатдаги режалар яратиш харажати кунлик бюджетга етди. Режалар яратилишда давом этади; клиникадан фойдаланишни кўриб чиқинг.",
    },
    MessageKey.PATIENT_GENERATION_IN_PROGRESS: {
        "en": "A plan is already being generated for this patient.",
        "ru": "Для этого пациента уже создаётся план.",
        "uz": "Bu bemor uchun reja allaqachon yaratilmoqda.",
        "uz-cyrl": "Бу бемор учун режа аллақачон яратилмоқда.",
    },
    MessageKey.JOB_SUPERSEDED: {
        "en": "A newer plan generation exists for this patient.",
        "ru": "Для этого пациента уже есть более новая генерация плана.",
        "uz": "Bu bemor uchun yangiroq reja generatsiyasi mavjud.",
        "uz-cyrl": "Бу бемор учун янгироқ режа генерацияси мавжуд.",
    },
    MessageKey.JOB_NOT_RETRYABLE: {
        "en": "Only a technically failed generation marked retryable can be retried.",
        "ru": "Повторить можно только генерацию, остановленную технической ошибкой и помеченную как повторяемая.",
        "uz": "Faqat texnik xato bilan yakunlangan va qayta urinish mumkin deb belgilangan generatsiyani qayta boshlash mumkin.",
        "uz-cyrl": "Фақат техник хато билан якунланган ва қайта уриниш мумкин деб белгиланган генерацияни қайта бошлаш мумкин.",
    },
    MessageKey.RETRY_LIMIT_REACHED: {
        "en": "This generation has used its retries; start a new generation.",
        "ru": "Для этой генерации исчерпаны повторные попытки; начните новую генерацию.",
        "uz": "Bu generatsiya uchun qayta urinishlar tugadi; yangi generatsiyani boshlang.",
        "uz-cyrl": "Бу генерация учун қайта уринишлар тугади; янги генерацияни бошланг.",
    },
    MessageKey.PLAN_GENERATION_FAILED: {
        "en": "Plan generation failed: {error}",
        "ru": "Не удалось создать план: {error}",
        "uz": "Reja yaratish muvaffaqiyatsiz: {error}",
        "uz-cyrl": "Режа яратиш муваффақиятсиз: {error}",
    },
    MessageKey.SAVE_FAILED: {
        "en": "Failed to save plan: {error}",
        "ru": "Не удалось сохранить план: {error}",
        "uz": "Rejani saqlash muvaffaqiyatsiz: {error}",
        "uz-cyrl": "Режани сақлаш муваффақиятсиз: {error}",
    },
    MessageKey.NOT_IMPLEMENTED: {
        "en": "This feature is not implemented yet",
        "ru": "Эта функция ещё не реализована",
        "uz": "Bu funksiya hali amalga oshirilmagan",
        "uz-cyrl": "Бу функция ҳали амалга оширилмаган",
    },
    # ==================== ADMIN ====================
    MessageKey.ONLY_ADMIN_CAN_ASSIGN: {
        "en": "Only admin can assign to other doctors",
        "ru": "Только администратор может назначить другим врачам",
        "uz": "Faqat administrator boshqa shifokorlarga tayinlashi mumkin",
        "uz-cyrl": "Фақат администратор бошқа шифокорларга тайинлаши мумкин",
    },
    MessageKey.ONLY_ADMIN_CAN_UNASSIGN: {
        "en": "Only admin can unassign other doctors",
        "ru": "Только администратор может отменить назначение других врачей",
        "uz": "Faqat administrator boshqa shifokorlarni tayinlovdan chiqarishi mumkin",
        "uz-cyrl": "Фақат администратор бошқа шифокорларни тайинловдан чиқариши мумкин",
    },
    MessageKey.MUST_SPECIFY_DOCTOR_ID: {
        "en": "Must specify doctor_id for admin assignment",
        "ru": "Необходимо указать doctor_id для назначения администратором",
        "uz": "Administrator tayinlovi uchun doctor_id koʻrsatilishi kerak",
        "uz-cyrl": "Администратор тайинлови учун doctor_id кўрсатилиши керак",
    },
    # ==================== EXTENDED (auto-generated) ====================
    MessageKey.ALERT_NOT_FOUND: {
        "en": "Alert not found",
        "ru": "Оповещение не найдено",
        "uz": "Ogohlantirish topilmadi",
        "uz-cyrl": "Огоҳлантириш топилмади",
    },
    MessageKey.ADVERSE_EVENT_NOT_FOUND: {
        "en": "Adverse event not found",
        "ru": "Нежелательное событие не найдено",
        "uz": "Nojoʻya hodisa topilmadi",
        "uz-cyrl": "Ножўя ҳодиса топилмади",
    },
    MessageKey.AUDIT_LOG_NOT_FOUND: {
        "en": "Audit log not found",
        "ru": "Журнал аудита не найден",
        "uz": "Audit jurnali topilmadi",
        "uz-cyrl": "Аудит журнали топилмади",
    },
    MessageKey.BASELINE_NOT_FOUND: {
        "en": "No baseline found",
        "ru": "Базовая оценка не найдена",
        "uz": "Boshlangʻich baho topilmadi",
        "uz-cyrl": "Бошланғич баҳо топилмади",
    },
    MessageKey.CAREGIVER_NOT_FOUND: {
        "en": "Caregiver not found",
        "ru": "Опекун не найден",
        "uz": "Parvarishchi topilmadi",
        "uz-cyrl": "Парваришчи топилмади",
    },
    MessageKey.CERTIFICATION_NOT_FOUND: {
        "en": "Certification not found",
        "ru": "Сертификат не найден",
        "uz": "Sertifikat topilmadi",
        "uz-cyrl": "Сертификат топилмади",
    },
    MessageKey.INVITE_NOT_FOUND: {
        "en": "Invite not found",
        "ru": "Приглашение не найдено",
        "uz": "Taklif topilmadi",
        "uz-cyrl": "Таклиф топилмади",
    },
    MessageKey.MDT_NOT_FOUND: {
        "en": "No MDT team found for this patient",
        "ru": "Команда МДК не найдена для этого пациента",
        "uz": "Bu bemor uchun MDK jamoasi topilmadi",
        "uz-cyrl": "Бу бемор учун МДК жамоаси топилмади",
    },
    MessageKey.MDT_TEAM_NOT_FOUND: {
        "en": "Team not found",
        "ru": "Команда не найдена",
        "uz": "Jamoa topilmadi",
        "uz-cyrl": "Жамоа топилмади",
    },
    MessageKey.MDT_MEMBER_NOT_FOUND: {
        "en": "Member not found",
        "ru": "Участник не найден",
        "uz": "Aʼzo topilmadi",
        "uz-cyrl": "Аъзо топилмади",
    },
    MessageKey.MDT_MEETING_NOT_FOUND: {
        "en": "Meeting not found",
        "ru": "Встреча не найдена",
        "uz": "Uchrashuv topilmadi",
        "uz-cyrl": "Учрашув топилмади",
    },
    MessageKey.ONLY_TEAM_LEAD_CAN_REMOVE: {
        "en": "Only team lead can remove members",
        "ru": "Только руководитель команды может удалять участников",
        "uz": "Faqat jamoa rahbari aʼzolarni oʻchira oladi",
        "uz-cyrl": "Фақат жамоа раҳбари аъзоларни ўчира олади",
    },
    MessageKey.NOTIFICATION_NOT_FOUND: {
        "en": "Notification not found",
        "ru": "Уведомление не найдено",
        "uz": "Bildirishnoma topilmadi",
        "uz-cyrl": "Билдиришнома топилмади",
    },
    MessageKey.SESSION_NOT_FOUND: {
        "en": "Session not found",
        "ru": "Сессия не найдена",
        "uz": "Sessiya topilmadi",
        "uz-cyrl": "Сессия топилмади",
    },
    MessageKey.OLD_PASSWORD_INCORRECT: {
        "en": "Old password is incorrect",
        "ru": "Старый пароль неверен",
        "uz": "Joriy parol notoʻgʻri",
        "uz-cyrl": "Жорий парол нотўғри",
    },
    MessageKey.NEW_PASSWORD_SAME: {
        "en": "New password must differ from old",
        "ru": "Новый пароль должен отличаться от старого",
        "uz": "Yangi parol eskisidan farq qilishi kerak",
        "uz-cyrl": "Янги парол эскисидан фарқ қилиши керак",
    },
    MessageKey.CANNOT_REVOKE_OTHER_SESSION: {
        "en": "Cannot revoke another user's session",
        "ru": "Нельзя отозвать чужую сессию",
        "uz": "Boshqa foydalanuvchining sessiyasini bekor qilib boʻlmaydi",
        "uz-cyrl": "Бошқа фойдаланувчининг сессиясини бекор қилиб бўлмайди",
    },
    MessageKey.VISIT_NOT_FOUND: {
        "en": "Visit not found",
        "ru": "Визит не найден",
        "uz": "Tashrif topilmadi",
        "uz-cyrl": "Ташриф топилмади",
    },
    MessageKey.PHASE_NOT_FOUND: {
        "en": "No current phase found",
        "ru": "Текущая фаза не найдена",
        "uz": "Joriy bosqich topilmadi",
        "uz-cyrl": "Жорий босқич топилмади",
    },
    MessageKey.NO_PHASES_FOUND: {
        "en": "No phases found for this plan",
        "ru": "Фазы не найдены для этого плана",
        "uz": "Bu reja uchun bosqichlar topilmadi",
        "uz-cyrl": "Бу режа учун босқичлар топилмади",
    },
    MessageKey.PROGRESS_NOT_FOUND: {
        "en": "No progress record found",
        "ru": "Запись о прогрессе не найдена",
        "uz": "Taraqqiyot yozuvi topilmadi",
        "uz-cyrl": "Тараққиёт ёзуви топилмади",
    },
    MessageKey.VISIBILITY_NOT_FOUND: {
        "en": "Visibility rules not found",
        "ru": "Правила видимости не найдены",
        "uz": "Koʻrinuvchanlik qoidalari topilmadi",
        "uz-cyrl": "Кўринувчанлик қоидалари топилмади",
    },
    MessageKey.NO_ASSIGNED_DOCTOR: {
        "en": "No assigned doctor",
        "ru": "Нет назначенного врача",
        "uz": "Tayinlangan shifokor yoʻq",
        "uz-cyrl": "Тайинланган шифокор йўқ",
    },
    MessageKey.PREVIOUS_PHASE_NOT_FOUND: {
        "en": "Previous phase not found",
        "ru": "Предыдущая фаза не найдена",
        "uz": "Oldingi bosqich topilmadi",
        "uz-cyrl": "Олдинги босқич топилмади",
    },
    MessageKey.PHONE_REQUIRED: {
        "en": "Phone number required",
        "ru": "Требуется номер телефона",
        "uz": "Telefon raqami talab qilinadi",
        "uz-cyrl": "Телефон рақами талаб қилинади",
    },
    MessageKey.PHONE_ALREADY_REGISTERED: {
        "en": "Phone already registered. Please login instead.",
        "ru": "Телефон уже зарегистрирован. Войдите.",
        "uz": "Telefon allaqachon roʻyxatdan oʻtgan. Tizimga kiring.",
        "uz-cyrl": "Телефон аллақачон рўйхатдан ўтган. Тизимга киринг.",
    },
    MessageKey.INVALID_CHAT_ID: {
        "en": "Invalid chat_id format",
        "ru": "Неверный формат chat_id",
        "uz": "Notoʻgʻri chat_id formati",
        "uz-cyrl": "Нотўғри chat_id формати",
    },
    MessageKey.INVALID_DATE_FORMAT: {
        "en": "Invalid date format. Use ISO format.",
        "ru": "Неверный формат даты. Используйте ISO формат.",
        "uz": "Notoʻgʻri sana formati. ISO formatdan foydalaning.",
        "uz-cyrl": "Нотўғри сана формати. ISO форматдан фойдаланинг.",
    },
    MessageKey.INVALID_DATE_FORMAT_YMD: {
        "en": "Invalid date format. Use YYYY-MM-DD",
        "ru": "Неверный формат даты. Используйте ГГГГ-ММ-ДД",
        "uz": "Notoʻgʻri sana formati. YYYY-MM-DD foydalaning",
        "uz-cyrl": "Нотўғри сана формати. YYYY-MM-DD фойдаланинг",
    },
    MessageKey.INVALID_PHASE: {
        "en": "Phase must be acute, subacute, or chronic",
        "ru": "Фаза должна быть: острая, подострая или хроническая",
        "uz": "Bosqich oʻtkir, subakut yoki surunkali boʻlishi kerak",
        "uz-cyrl": "Босқич ўткир, субакут ёки сурункали бўлиши керак",
    },
    MessageKey.INVALID_METHOD: {
        "en": "Invalid method",
        "ru": "Неверный метод",
        "uz": "Notoʻgʻri usul",
        "uz-cyrl": "Нотўғри усул",
    },
    MessageKey.BASELINE_EXISTS: {
        "en": "Baseline exists. Use PUT to update.",
        "ru": "Базовая оценка существует. Используйте PUT для обновления.",
        "uz": "Boshlangʻich baho mavjud. Yangilash uchun PUT ishlating.",
        "uz-cyrl": "Бошланғич баҳо мавжуд. Янгилаш учун PUT ишлатинг.",
    },
    MessageKey.ONLY_PATIENTS_CAN_MANAGE_CAREGIVERS: {
        "en": "Only patients can manage caregivers",
        "ru": "Только пациенты могут управлять опекунами",
        "uz": "Faqat bemorlar parvarishchilarni boshqarishi mumkin",
        "uz-cyrl": "Фақат беморлар парваришчиларни бошқариши мумкин",
    },
    MessageKey.ONLY_PATIENTS_CAN_ACCESS_GAMIFICATION: {
        "en": "Only patients can access gamification stats",
        "ru": "Только пациенты могут видеть достижения",
        "uz": "Faqat bemorlar yutuqlarni koʻrishi mumkin",
        "uz-cyrl": "Фақат беморлар ютуқларни кўриши мумкин",
    },
    MessageKey.ONLY_PATIENTS_CAN_EARN_POINTS: {
        "en": "Only patients can earn points",
        "ru": "Только пациенты могут зарабатывать баллы",
        "uz": "Faqat bemorlar ball yigʻishi mumkin",
        "uz-cyrl": "Фақат беморлар балл йиғиши мумкин",
    },
    MessageKey.ONLY_PATIENTS_CAN_VIEW_BADGES: {
        "en": "Only patients can view badges",
        "ru": "Только пациенты могут видеть значки",
        "uz": "Faqat bemorlar nishonlarni koʻrishi mumkin",
        "uz-cyrl": "Фақат беморлар нишонларни кўриши мумкин",
    },
    MessageKey.ONLY_PATIENTS_CAN_SUBMIT_FEEDBACK: {
        "en": "Only patients can submit feedback",
        "ru": "Только пациенты могут оставлять отзывы",
        "uz": "Faqat bemorlar fikr bildirishi mumkin",
        "uz-cyrl": "Фақат беморлар фикр билдириши мумкин",
    },
    MessageKey.ONLY_PATIENTS_CAN_RATE: {
        "en": "Can only rate completed sessions",
        "ru": "Можно оценивать только завершённые сеансы",
        "uz": "Faqat tugallangan seanslarni baholash mumkin",
        "uz-cyrl": "Фақат тугалланган сеансларни баҳолаш мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_CREATE_MDT: {
        "en": "Only doctors can create MDT teams",
        "ru": "Только врачи могут создавать команды МДК",
        "uz": "Faqat shifokorlar MDK jamoasi yaratishi mumkin",
        "uz-cyrl": "Фақат шифокорлар МДК жамоаси яратиши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_CREATE_SESSIONS: {
        "en": "Only doctors can create sessions",
        "ru": "Только врачи могут создавать сеансы",
        "uz": "Faqat shifokorlar seanslar yaratishi mumkin",
        "uz-cyrl": "Фақат шифокорлар сеанслар яратиши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_UPDATE_SESSIONS: {
        "en": "Only doctors can update sessions",
        "ru": "Только врачи могут обновлять сеансы",
        "uz": "Faqat shifokorlar seanslarni yangilashi mumkin",
        "uz-cyrl": "Фақат шифокорлар сеансларни янгилаши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_CREATE_DPI: {
        "en": "Only doctors can create DPI assessments",
        "ru": "Только врачи могут создавать оценки DPI",
        "uz": "Faqat shifokorlar DPI baholash yaratishi mumkin",
        "uz-cyrl": "Фақат шифокорлар ДПИ баҳолаш яратиши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_ACCESS_DPI: {
        "en": "Only doctors can access DPI data",
        "ru": "Только врачи могут работать с DPI",
        "uz": "Faqat shifokorlar DPI maʼlumotlariga kirishi mumkin",
        "uz-cyrl": "Фақат шифокорлар ДПИ маълумотларига кириши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_APPROVE: {
        "en": "Only doctors can approve plans",
        "ru": "Только врачи могут одобрять планы",
        "uz": "Faqat shifokorlar rejalarni tasdiqlashi mumkin",
        "uz-cyrl": "Фақат шифокорлар режаларни тасдиқлаши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_REJECT: {
        "en": "Only doctors can reject plans",
        "ru": "Только врачи могут отклонять планы",
        "uz": "Faqat shifokorlar rejalarni rad etishi mumkin",
        "uz-cyrl": "Фақат шифокорлар режаларни рад этиши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_VALIDATE: {
        "en": "Only doctors can validate plans",
        "ru": "Только врачи могут проверять планы",
        "uz": "Faqat shifokorlar rejalarni tekshirishi mumkin",
        "uz-cyrl": "Фақат шифокорлар режаларни текшириши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_CREATE_VERSIONS: {
        "en": "Only doctors can create plan versions",
        "ru": "Только врачи могут создавать версии планов",
        "uz": "Faqat shifokorlar reja versiyalari yaratishi mumkin",
        "uz-cyrl": "Фақат шифокорлар режа версиялари яратиши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_ACTIVATE: {
        "en": "Only doctors can activate plans",
        "ru": "Только врачи могут активировать планы",
        "uz": "Faqat shifokorlar rejalarni faollashtirishi mumkin",
        "uz-cyrl": "Фақат шифокорлар режаларни фаоллаштириши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_RECORD: {
        "en": "Only doctors can record assessments",
        "ru": "Только врачи могут записывать оценки",
        "uz": "Faqat shifokorlar baholashlarni yozishi mumkin",
        "uz-cyrl": "Фақат шифокорлар баҳолашларни ёзиши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_SNAPSHOT: {
        "en": "Only doctors can create snapshots",
        "ru": "Только врачи могут создавать снимки",
        "uz": "Faqat shifokorlar suratga olishi mumkin",
        "uz-cyrl": "Фақат шифокорлар суратга олиши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_AVAILABILITY: {
        "en": "Only doctors can access availability",
        "ru": "Только врачи могут работать с расписанием",
        "uz": "Faqat shifokorlar mavjudlikka kirishi mumkin",
        "uz-cyrl": "Фақат шифокорлар мавжудликка кириши мумкин",
    },
    MessageKey.ONLY_DOCTORS_CAN_SET_AVAILABILITY: {
        "en": "Only doctors can set availability",
        "ru": "Только врачи могут устанавливать расписание",
        "uz": "Faqat shifokorlar mavjudlikni belgilashi mumkin",
        "uz-cyrl": "Фақат шифокорлар мавжудликни белгилаши мумкин",
    },
    MessageKey.NOT_AUTHORIZED_PATIENT_VIEW: {
        "en": "Not authorized to view this patient",
        "ru": "Нет доступа к данным этого пациента",
        "uz": "Bu bemorni koʻrish uchun ruxsat yoʻq",
        "uz-cyrl": "Бу беморни кўриш учун рухсат йўқ",
    },
    MessageKey.NOT_AUTHORIZED_PLAN: {
        "en": "Not authorized to access this plan",
        "ru": "Нет доступа к этому плану",
        "uz": "Bu rejaga kirish uchun ruxsat yoʻq",
        "uz-cyrl": "Бу режага кириш учун рухсат йўқ",
    },
    MessageKey.SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN: {
        "en": "A doctor's specialty is confirmed by the system administrator",
        "ru": "Специальность врача подтверждает системный администратор",
        "uz": "Shifokor mutaxassisligini tizim administratori tasdiqlaydi",
        "uz-cyrl": "Шифокор мутахассислигини тизим администратори тасдиқлайди",
    },
    MessageKey.SPECIALTY_REQUIRED: {
        "en": "Choose your specialty to continue",
        "ru": "Выберите свою специальность, чтобы продолжить",
        "uz": "Davom etish uchun mutaxassisligingizni tanlang",
        "uz-cyrl": "Давом этиш учун мутахассислигингизни танланг",
    },
    MessageKey.PROGRESS_NOT_PERMITTED: {
        "en": "Progress viewing not permitted",
        "ru": "Просмотр прогресса не разрешён",
        "uz": "Taraqqiyotni koʻrish ruxsat etilmagan",
        "uz-cyrl": "Тараққиётни кўриш рухсат этилмаган",
    },
    MessageKey.ACCESS_DENIED: {
        "en": "Access denied",
        "ru": "Доступ запрещён",
        "uz": "Kirish taqiqlangan",
        "uz-cyrl": "Кириш тақиқланган",
    },
    MessageKey.PLAN_ALREADY_APPROVED: {
        "en": "Plan is already approved. Create a new version to make changes.",
        "ru": "План уже одобрен. Создайте новую версию.",
        "uz": "Reja allaqachon tasdiqlangan. Yangi versiya yarating.",
        "uz-cyrl": "Режа аллақачон тасдиқланган. Янги версия яратинг.",
    },
    MessageKey.PLAN_NOT_APPROVED: {
        "en": "Plan must be approved before activation",
        "ru": "План должен быть одобрен перед активацией",
        "uz": "Reja faollashtirishdan oldin tasdiqlanishi kerak",
        "uz-cyrl": "Режа фаоллаштиришдан олдин тасдиқланиши керак",
    },
    MessageKey.CANNOT_REJECT_APPROVED: {
        "en": "Cannot reject an already approved plan",
        "ru": "Нельзя отклонить уже одобренный план",
        "uz": "Tasdiqlangan rejani rad etish mumkin emas",
        "uz-cyrl": "Тасдиқланган режани рад этиш мумкин эмас",
    },
    MessageKey.PLAN_VERSION_REVIEW_REQUIRED: {
        "en": "This plan version cannot be changed here. Open the plan composer, create or edit a reviewable draft, and approve the new version before Patient delivery.",
        "ru": "Эту версию плана нельзя изменить здесь. Откройте редактор плана, создайте или измените черновик и утвердите новую версию перед передачей пациенту.",
        "uz": "Rejaning bu versiyasini bu yerda oʻzgartirib boʻlmaydi. Reja muharririda qoralama yarating yoki tahrirlang va bemorga yuborishdan oldin yangi versiyani tasdiqlang.",
        "uz-cyrl": "Режанинг бу версиясини бу ерда ўзгартириб бўлмайди. Режа муҳарририда қоралама яратинг ёки таҳрирланг ва беморга юборишдан олдин янги версияни тасдиқланг.",
    },
    MessageKey.VIDEO_PREVIEW_CONFIRM_REQUIRED: {
        "en": "Open Add Video in the plan composer, preview the video, and confirm it for the exercise. Direct video attachment is unavailable; no changes were saved.",
        "ru": "Откройте «Добавить видео» в редакторе плана, просмотрите видео и подтвердите его для упражнения. Прямое прикрепление недоступно; изменения не сохранены.",
        "uz": "Reja muharririda Video qoʻshish boʻlimini oching, videoni koʻring va mashq uchun tasdiqlang. Videoni bevosita biriktirish mavjud emas; oʻzgarishlar saqlanmadi.",
        "uz-cyrl": "Режа муҳарририда Видео қўшиш бўлимини очинг, видеони кўринг ва машқ учун тасдиқланг. Видеони бевосита бириктириш мавжуд эмас; ўзгаришлар сақланмади.",
    },
    MessageKey.VIDEO_REVIEW_NOT_FOUND: {
        "en": "This exercise has no registry video to review.",
        "ru": "У этого упражнения нет видео реестра для проверки.",
        "uz": "Bu mashqning tekshiriladigan reestr videosi yoʻq.",
        "uz-cyrl": "Бу машқнинг текшириладиган реестр видеоси йўқ.",
    },
    MessageKey.VIDEO_REVIEW_HASH_MISSING: {
        "en": "The video file has not been measured yet, so a decision cannot name it. Run the content hash backfill first.",
        "ru": "Файл видео ещё не измерен, поэтому решение не может на него сослаться. Сначала запустите расчёт хешей содержимого.",
        "uz": "Video fayli hali oʻlchanmagan, shuning uchun qaror unga tayana olmaydi. Avval tarkib xeshlarini hisoblashni ishga tushiring.",
        "uz-cyrl": "Видео файли ҳали ўлчанмаган, шунинг учун қарор унга таяна олмайди. Аввал таркиб хешларини ҳисоблашни ишга туширинг.",
    },
    MessageKey.VIDEO_REVIEW_CHANGED: {
        "en": "The video, the exercise or its review changed after you opened it. Nothing was recorded; review what is shown now.",
        "ru": "Видео, упражнение или его проверка изменились после открытия. Ничего не записано; проверьте то, что показано сейчас.",
        "uz": "Siz ochganingizdan keyin video, mashq yoki uning tekshiruvi oʻzgardi. Hech narsa yozilmadi; hozir koʻrsatilganini tekshiring.",
        "uz-cyrl": "Сиз очганингиздан кейин видео, машқ ёки унинг текшируви ўзгарди. Ҳеч нарса ёзилмади; ҳозир кўрсатилганини текширинг.",
    },
    MessageKey.CANNOT_MODIFY_APPROVED: {
        "en": "Cannot modify approved plan. Create a new version first.",
        "ru": "Нельзя изменить одобренный план. Сначала создайте новую версию.",
        "uz": "Tasdiqlangan rejani oʻzgartirish mumkin emas. Avval yangi versiya yarating.",
        "uz-cyrl": "Тасдиқланган режани ўзгартириш мумкин эмас. Аввал янги версия яратинг.",
    },
    MessageKey.CANNOT_APPROVE_NO_VIDEO: {
        "en": "Cannot approve: Video verification not confirmed",
        "ru": "Нельзя одобрить: видео не подтверждено",
        "uz": "Tasdiqlab boʻlmaydi: video tasdiqlanmagan",
        "uz-cyrl": "Тасдиқлаб бўлмайди: видео тасдиқланмаган",
    },
    MessageKey.CANNOT_APPROVE_NO_PHASES: {
        "en": "Cannot approve: Phase progression not defined",
        "ru": "Нельзя одобрить: прогрессия фаз не определена",
        "uz": "Tasdiqlab boʻlmaydi: bosqich davomi belgilanmagan",
        "uz-cyrl": "Тасдиқлаб бўлмайди: босқич давоми белгиланмаган",
    },
    MessageKey.CANNOT_APPROVE_CONTRAINDICATIONS: {
        "en": "Cannot approve: Patient contraindications must be reviewed",
        "ru": "Нельзя одобрить: противопоказания должны быть проверены",
        "uz": "Tasdiqlab boʻlmaydi: qarshi koʻrsatmalar tekshirilishi kerak",
        "uz-cyrl": "Тасдиқлаб бўлмайди: қарши кўрсатмалар текширилиши керак",
    },
    MessageKey.CANNOT_APPROVE_NO_EXERCISES: {
        "en": "Plan has no exercises defined",
        "ru": "В плане не определены упражнения",
        "uz": "Rejada hech qanday mashq belgilanmagan",
        "uz-cyrl": "Режада ҳеч қандай машқ белгиланмаган",
    },
    MessageKey.SAFETY_VALIDATION_FAILED: {
        "en": "Safety validation failed: {errors}",
        "ru": "Проверка безопасности не пройдена: {errors}",
        "uz": "Xavfsizlik tekshiruvi oʻtmadi: {errors}",
        "uz-cyrl": "Хавфсизлик текшируви ўтмади: {errors}",
    },
    MessageKey.EXERCISE_CRITICAL_CONTRAINDICATION: {
        "en": "Exercise '{name}' has critical contraindication: {reason}. Add precautions or remove the exercise.",
        "ru": "Упражнение «{name}» имеет критическое противопоказание: {reason}. Добавьте меры предосторожности или удалите упражнение.",
        "uz": "«{name}» mashqida jiddiy qarshi koʻrsatma: {reason}. Ehtiyot choralarini qoʻshing yoki mashqni olib tashlang.",
        "uz-cyrl": "«{name}» машқида жиддий қарши кўрсатма: {reason}. Эҳтиёт чораларини қўшинг ёки машқни олиб ташланг.",
    },
    MessageKey.CANNOT_APPROVE_TERMINAL_STATE: {
        "en": "Cannot approve plan in state '{state}'. Terminal states cannot transition to approved. Create a new plan version instead.",
        "ru": "Нельзя одобрить план в состоянии «{state}». Из терминальных состояний переход в «approved» невозможен. Создайте новую версию плана.",
        "uz": "«{state}» holatidagi rejani tasdiqlab boʻlmaydi. Terminal holatlardan «approved»ga oʻtib boʻlmaydi. Yangi reja versiyasini yarating.",
        "uz-cyrl": "«{state}» ҳолатидаги режани тасдиқлаб бўлмайди. Терминал ҳолатлардан «approved»га ўтиб бўлмайди. Янги режа версиясини яратинг.",
    },
    MessageKey.CANNOT_APPROVE_INVALID_TRANSITION: {
        "en": "Cannot approve: invalid transition from '{state}' to 'approved'. Plan must be in 'validated' state.",
        "ru": "Нельзя одобрить: недопустимый переход из «{state}» в «approved». План должен быть в состоянии «validated».",
        "uz": "Tasdiqlab boʻlmaydi: «{state}» dan «approved»ga notoʻgʻri oʻtish. Reja «validated» holatida boʻlishi kerak.",
        "uz-cyrl": "Тасдиқлаб бўлмайди: «{state}» дан «approved»га нотўғри ўтиш. Режа «validated» ҳолатида бўлиши керак.",
    },
    MessageKey.CANNOT_REJECT_TERMINAL_STATE: {
        "en": "Cannot reject plan in state '{state}'.",
        "ru": "Нельзя отклонить план в состоянии «{state}».",
        "uz": "«{state}» holatidagi rejani rad etib boʻlmaydi.",
        "uz-cyrl": "«{state}» ҳолатидаги режани рад этиб бўлмайди.",
    },
    MessageKey.CANNOT_REJECT_INVALID_TRANSITION: {
        "en": "Cannot reject plan: invalid transition from '{state}' to 'rejected'.",
        "ru": "Нельзя отклонить план: недопустимый переход из «{state}» в «rejected».",
        "uz": "Rejani rad etib boʻlmaydi: «{state}» dan «rejected»ga notoʻgʻri oʻtish.",
        "uz-cyrl": "Режани рад этиб бўлмайди: «{state}» дан «rejected»га нотўғри ўтиш.",
    },
    MessageKey.PLAN_HIGH_RISK_REVIEW_REQUIRED: {
        "en": "[BLOCKED] Plan fortress score {score}/100, delivery={delivery}. You must check 'safety_warnings_reviewed' to approve. Required for plans below the safety threshold.",
        "ru": "[БЛОКИРОВАНО] Балл безопасности плана {score}/100, доставка={delivery}. Для одобрения отметьте «safety_warnings_reviewed». Обязательно для планов ниже порога безопасности.",
        "uz": "[BLOKLANGAN] Reja xavfsizlik bali {score}/100, yetkazib berish={delivery}. Tasdiqlash uchun «safety_warnings_reviewed»ni belgilang. Xavfsizlik chegarasidan past rejalar uchun shart.",
        "uz-cyrl": "[БЛОКЛАНГАН] Режа хавфсизлик бали {score}/100, етказиб бериш={delivery}. Тасдиқлаш учун «safety_warnings_reviewed»ни белгиланг. Хавфсизлик чегарасидан паст режалар учун шарт.",
    },
    MessageKey.PLAN_CRITICAL_ACK_REQUIRED: {
        "en": "This plan contains a CRITICAL safety condition (emergency-level drug interaction or contraindication for this patient). Review and acknowledge the critical safety warnings ('safety_warnings_reviewed') to approve. The plan is not blocked once acknowledged.",
        "ru": "Этот план содержит КРИТИЧЕСКОЕ состояние безопасности (опасное лекарственное взаимодействие или противопоказание для данного пациента). Просмотрите и подтвердите критические предупреждения безопасности («safety_warnings_reviewed») для одобрения. После подтверждения план не блокируется.",
        "uz": "Ushbu reja MUHIM xavfsizlik holatini oʻz ichiga oladi (ushbu bemor uchun favqulodda darajadagi dori oʻzaro taʼsiri yoki qarshi koʻrsatma). Tasdiqlash uchun muhim xavfsizlik ogohlantirishlarini koʻrib chiqing va tasdiqlang («safety_warnings_reviewed»). Tasdiqlangandan soʻng reja bloklanmaydi.",
        "uz-cyrl": "Ушбу режа МУҲИМ хавфсизлик ҳолатини ўз ичига олади (ушбу бемор учун фавқулодда даражадаги дори ўзаро таъсири ёки қарши кўрсатма). Тасдиқлаш учун муҳим хавфсизлик огоҳлантиришларини кўриб чиқинг ва тасдиқланг («safety_warnings_reviewed»). Тасдиқлангандан сўнг режа блокланмайди.",
    },
    MessageKey.MEDICATION_SCHEDULE_REQUIRES_CONFIGURATION: {
        "en": "Set the dose times, the daily cadence and the course length before confirming. Without them the medication sends no reminder and the patient cannot log a dose. The medications needing this are listed in 'details'.",
        "ru": "Перед подтверждением укажите время приёма, суточную кратность и длительность курса. Без них лекарство не отправит напоминание, и пациент не сможет отметить приём. Нужные лекарства перечислены в «details».",
        "uz": "Tasdiqlashdan oldin dori ichish vaqtlarini, kunlik takrorlanishini va kurs davomiyligini kiriting. Ularsiz dori eslatma yubormaydi va bemor ichganini belgilay olmaydi. Kerakli dorilar «details» roʻyxatida.",
        "uz-cyrl": "Тасдиқлашдан олдин дори ичиш вақтларини, кунлик такрорланишини ва курс давомийлигини киритинг. Уларсиз дори эслатма юбормайди ва бемор ичганини белгилай олмайди. Керакли дорилар «details» рўйхатида.",
    },
    MessageKey.CAN_ONLY_PAUSE_ACTIVE: {
        "en": "Can only pause an active plan",
        "ru": "Можно приостановить только активный план",
        "uz": "Faqat faol rejani toʻxtatish mumkin",
        "uz-cyrl": "Фақат фаол режани тўхтатиш мумкин",
    },
    MessageKey.PLAN_NOT_PAUSED: {
        "en": "Plan is not paused",
        "ru": "План не приостановлен",
        "uz": "Reja toʻxtatilmagan",
        "uz-cyrl": "Режа тўхтатилмаган",
    },
    MessageKey.ALREADY_FINAL_PHASE: {
        "en": "Already on final phase",
        "ru": "Уже на последней фазе",
        "uz": "Allaqachon oxirgi bosqichda",
        "uz-cyrl": "Аллақачон охирги босқичда",
    },
    MessageKey.NO_NEXT_PHASE: {
        "en": "No next phase - patient may have completed the plan",
        "ru": "Нет следующей фазы — план может быть завершён",
        "uz": "Keyingi bosqich yoʻq — reja tugagan boʻlishi mumkin",
        "uz-cyrl": "Кейинги босқич йўқ — режа тугаган бўлиши мумкин",
    },
    MessageKey.CANNOT_REGRESS_PHASE1: {
        "en": "Cannot regress from Phase 1",
        "ru": "Невозможно вернуться с фазы 1",
        "uz": "1-bosqichdan qaytish mumkin emas",
        "uz-cyrl": "1-босқичдан қайтиш мумкин эмас",
    },
    MessageKey.PLAN_PAUSED_CONTACT_DOCTOR: {
        "en": "Plan is paused. Contact your doctor.",
        "ru": "План приостановлен. Обратитесь к врачу.",
        "uz": "Reja toʻxtatilgan. Shifokoringizga murojaat qiling.",
        "uz-cyrl": "Режа тўхтатилган. Шифокорингизга мурожаат қилинг.",
    },
    MessageKey.DELAY_EXCEEDED: {
        "en": "Delay period exceeded. Please contact your doctor for approval.",
        "ru": "Период отсрочки превышен. Обратитесь к врачу.",
        "uz": "Kechiktirish muddati oʻtdi. Shifokoringizga murojaat qiling.",
        "uz-cyrl": "Кечиктириш муддати ўтди. Шифокорингизга мурожаат қилинг.",
    },
    MessageKey.INVITE_EXPIRED: {
        "en": "Invite expired or used",
        "ru": "Приглашение истекло или использовано",
        "uz": "Taklif muddati tugagan yoki ishlatilgan",
        "uz-cyrl": "Таклиф муддати тугаган ёки ишлатилган",
    },
    MessageKey.INVITE_ALREADY_ACCEPTED: {
        "en": "Invite already accepted",
        "ru": "Приглашение уже принято",
        "uz": "Taklif allaqachon qabul qilingan",
        "uz-cyrl": "Таклиф аллақачон қабул қилинган",
    },
    MessageKey.INVITE_INVALID_TOKEN: {
        "en": "Invalid or expired token",
        "ru": "Недействительный или истёкший токен",
        "uz": "Notoʻgʻri yoki muddati oʻtgan token",
        "uz-cyrl": "Нотўғри ёки муддати ўтган токен",
    },
    MessageKey.CAN_ONLY_CANCEL_PENDING: {
        "en": "Can only cancel pending invites",
        "ru": "Можно отменить только ожидающие приглашения",
        "uz": "Faqat kutilayotgan takliflarni bekor qilish mumkin",
        "uz-cyrl": "Фақат кутилаётган таклифларни бекор қилиш мумкин",
    },
    MessageKey.PHONE_REQUIRED_SMS: {
        "en": "Phone required for SMS",
        "ru": "Для SMS требуется номер телефона",
        "uz": "SMS uchun telefon raqami talab qilinadi",
        "uz-cyrl": "СМС учун телефон рақами талаб қилинади",
    },
    MessageKey.PHONE_REQUIRED_TELEGRAM: {
        "en": "Phone required for Telegram",
        "ru": "Для Telegram требуется номер телефона",
        "uz": "Telegram uchun telefon raqami talab qilinadi",
        "uz-cyrl": "Телеграм учун телефон рақами талаб қилинади",
    },
    MessageKey.NO_PHONE_AVAILABLE: {
        "en": "No phone available",
        "ru": "Телефон недоступен",
        "uz": "Telefon mavjud emas",
        "uz-cyrl": "Телефон мавжуд эмас",
    },
    MessageKey.MDT_ALREADY_EXISTS: {
        "en": "Active MDT team already exists for this patient",
        "ru": "Активная команда МДК уже существует",
        "uz": "Bu bemor uchun faol MDK jamoasi allaqachon mavjud",
        "uz-cyrl": "Бу бемор учун фаол МДК жамоаси аллақачон мавжуд",
    },
    MessageKey.AI_NOT_CONFIGURED: {
        "en": "The AI service is not configured. Contact the administrator.",
        "ru": "Сервис ИИ не настроен. Обратитесь к администратору.",
        "uz": "AI xizmati sozlanmagan. Administratorga murojaat qiling.",
        "uz-cyrl": "AI хизмати созланмаган. Администраторга мурожаат қилинг.",
    },
    MessageKey.AI_UNAVAILABLE: {
        "en": "AI service temporarily unavailable and fallback failed. Please try again.",
        "ru": "ИИ временно недоступен. Попробуйте ещё раз.",
        "uz": "AI vaqtincha mavjud emas. Qayta urinib koʻring.",
        "uz-cyrl": "AI вақтинча мавжуд эмас. Қайта уриниб кўринг.",
    },
    MessageKey.EXTRACTION_FAILED: {
        "en": "Extraction failed. Please try again.",
        "ru": "Извлечение не удалось. Попробуйте ещё раз.",
        "uz": "Ajratish amalga oshmadi. Qayta urinib koʻring.",
        "uz-cyrl": "Ажратиш амалга ошмади. Қайта уриниб кўринг.",
    },
    MessageKey.DRUG_CHECK_FAILED: {
        "en": "Drug compatibility check failed. Please try again.",
        "ru": "Проверка совместимости лекарств не удалась.",
        "uz": "Dori mosligi tekshiruvi amalga oshmadi.",
        "uz-cyrl": "Дори мослиги текшируви амалга ошмади.",
    },
    MessageKey.FILE_READ_ERROR: {
        "en": "Error reading file. Please ensure the file is valid.",
        "ru": "Ошибка чтения файла. Убедитесь, что файл корректен.",
        "uz": "Faylni oʻqishda xato. Fayl toʻgʻri ekanligiga ishonch hosil qiling.",
        "uz-cyrl": "Файлни ўқишда хато. Файл тўғри эканлигига ишонч ҳосил қилинг.",
    },
    MessageKey.MAX_FILES_EXCEEDED: {
        "en": "Maximum 10 files allowed per upload",
        "ru": "Максимум 10 файлов за одну загрузку",
        "uz": "Bitta yuklashda maksimum 10 ta fayl",
        "uz-cyrl": "Битта юклашда максимум 10 та файл",
    },
    MessageKey.CRON_SECRET_NOT_SET: {
        "en": "CRON_SECRET environment variable not configured",
        "ru": "Переменная CRON_SECRET не настроена",
        "uz": "CRON_SECRET muhit oʻzgaruvchisi sozlanmagan",
        "uz-cyrl": "CRON_SECRET муҳит ўзгарувчиси созланмаган",
    },
    MessageKey.INVALID_SECRET: {
        "en": "Invalid secret",
        "ru": "Неверный секрет",
        "uz": "Notoʻgʻri maxfiy kalit",
        "uz-cyrl": "Нотўғри махфий калит",
    },
    MessageKey.PATIENT_NOT_FOUND_OR_NOT_ASSIGNED: {
        "en": "Patient not found or not assigned to you",
        "ru": "Пациент не найден или не назначен вам",
        "uz": "Bemor topilmadi yoki sizga tayinlanmagan",
        "uz-cyrl": "Бемор топилмади ёки сизга тайинланмаган",
    },
    MessageKey.DPI_NOT_FOUND: {
        "en": "No DPI assessment found for this patient",
        "ru": "Оценка DPI не найдена для этого пациента",
        "uz": "Bu bemor uchun DPI baholash topilmadi",
        "uz-cyrl": "Бу бемор учун ДПИ баҳолаш топилмади",
    },
    MessageKey.PLAN_NOT_FOUND_OR_NOT_YOURS: {
        "en": "Plan not found or not yours",
        "ru": "План не найден или не ваш",
        "uz": "Reja topilmadi yoki sizniki emas",
        "uz-cyrl": "Режа топилмади ёки сизники эмас",
    },
    MessageKey.PLAN_NOT_FOUND_OR_NOT_ASSIGNED: {
        "en": "Plan not found or not assigned to you",
        "ru": "План не найден или не назначен вам",
        "uz": "Reja topilmadi yoki sizga tayinlanmagan",
        "uz-cyrl": "Режа топилмади ёки сизга тайинланмаган",
    },
    MessageKey.TASK_NOT_FOUND_OR_NOT_YOURS: {
        "en": "Task not found or not assigned to you",
        "ru": "Задание не найдено или не назначено вам",
        "uz": "Vazifa topilmadi yoki sizga tayinlanmagan",
        "uz-cyrl": "Вазифа топилмади ёки сизга тайинланмаган",
    },
    MessageKey.NOT_ASSIGNED_PATIENT_REQ_FIRST: {
        "en": "You are not assigned to this patient. Request assignment first.",
        "ru": "Вы не назначены к этому пациенту. Сначала запросите назначение.",
        "uz": "Siz bu bemorga tayinlanmagansiz. Avval tayinlashni soʻrang.",
        "uz-cyrl": "Сиз бу беморга тайинланмагансиз. Аввал тайинлашни сўранг.",
    },
    MessageKey.INVALID_AUTH_TOKEN: {
        "en": "Invalid authentication token",
        "ru": "Недействительный токен аутентификации",
        "uz": "Notoʻgʻri autentifikatsiya tokeni",
        "uz-cyrl": "Нотўғри аутентификация токени",
    },
    MessageKey.ACTIVE_PLAN_NOT_FOUND: {
        "en": "Active plan not found",
        "ru": "Активный план не найден",
        "uz": "Faol reja topilmadi",
        "uz-cyrl": "Фаол режа топилмади",
    },
    MessageKey.ONLY_PATIENTS_ENDPOINT: {
        "en": "Only patients can access this endpoint",
        "ru": "Только пациенты могут использовать эту функцию",
        "uz": "Faqat bemorlar bu funksiyaga kirishi mumkin",
        "uz-cyrl": "Фақат беморлар бу функцияга кириши мумкин",
    },
    # ==================== ADMIN (Sprint 2C-1b) ====================
    MessageKey.INVALID_PHONE_NUMBER: {
        "en": "Invalid phone number",
        "ru": "Неверный номер телефона",
        "uz": "Notoʻgʻri telefon raqami",
        "uz-cyrl": "Нотўғри телефон рақами",
    },
    MessageKey.INVALID_PHONE_FORMAT_UZ: {
        "en": "Phone must be Uzbekistan format",
        "ru": "Номер телефона должен быть в узбекском формате",
        "uz": "Telefon raqami Oʻzbekiston formatida boʻlishi kerak",
        "uz-cyrl": "Телефон рақами Ўзбекистон форматида бўлиши керак",
    },
    MessageKey.FIRST_NAME_REQUIRED: {
        "en": "first_name is required",
        "ru": "Требуется имя (first_name)",
        "uz": "Ism (first_name) talab qilinadi",
        "uz-cyrl": "Исм (first_name) талаб қилинади",
    },
    MessageKey.TEMPORARY_PASSWORD_TOO_SHORT: {
        "en": "temporary_password must be at least 8 characters",
        "ru": "Временный пароль должен содержать минимум 8 символов",
        "uz": "Vaqtinchalik parol kamida 8 ta belgidan iborat boʻlishi kerak",
        "uz-cyrl": "Вақтинчалик парол камида 8 та белгидан иборат бўлиши керак",
    },
    MessageKey.PHONE_HAS_PENDING_REGISTRATION: {
        "en": "Phone has pending registration",
        "ru": "Для этого номера есть ожидающая регистрация",
        "uz": "Bu raqam uchun kutilayotgan roʻyxatdan oʻtish mavjud",
        "uz-cyrl": "Бу рақам учун кутилаётган рўйхатдан ўтиш мавжуд",
    },
    MessageKey.CLINIC_ADMIN_NOT_FOUND: {
        "en": "Clinic admin not found",
        "ru": "Администратор клиники не найден",
        "uz": "Klinika administratori topilmadi",
        "uz-cyrl": "Клиника администратори топилмади",
    },
    MessageKey.CLINIC_NOT_FOUND: {
        "en": "Clinic not found",
        "ru": "Клиника не найдена",
        "uz": "Klinika topilmadi",
        "uz-cyrl": "Клиника топилмади",
    },
    MessageKey.DOCTOR_PROFILE_NOT_FOUND: {
        "en": "Doctor profile not found",
        "ru": "Профиль врача не найден",
        "uz": "Shifokor profili topilmadi",
        "uz-cyrl": "Шифокор профили топилмади",
    },
    MessageKey.DOCTOR_USER_NOT_FOUND: {
        "en": "Doctor user not found",
        "ru": "Пользователь-врач не найден",
        "uz": "Shifokor foydalanuvchisi topilmadi",
        "uz-cyrl": "Шифокор фойдаланувчиси топилмади",
    },
    # ==================== PASSWORD SETUP VIA ONE-TIME LINK ====================
    MessageKey.SETUP_TOKEN_INVALID: {
        "en": "Invalid or already used setup link",
        "ru": "Ссылка недействительна или уже использована",
        "uz": "Havola notoʻgʻri yoki allaqachon ishlatilgan",
        "uz-cyrl": "Ҳавола нотўғри ёки аллақачон ишлатилган",
    },
    MessageKey.SETUP_TOKEN_EXPIRED: {
        "en": "Setup link has expired. Please contact your doctor.",
        "ru": "Срок действия ссылки истёк. Обратитесь к врачу.",
        "uz": "Havolaning muddati oʻtgan. Shifokoringizga murojaat qiling.",
        "uz-cyrl": "Ҳаволанинг муддати ўтган. Шифокорингизга мурожаат қилинг.",
    },
    MessageKey.SETUP_TOKEN_USED: {
        "en": "This setup link has already been used",
        "ru": "Эта ссылка уже была использована",
        "uz": "Bu havola allaqachon ishlatilgan",
        "uz-cyrl": "Бу ҳавола аллақачон ишлатилган",
    },
    MessageKey.PASSWORD_SET_SUCCESS: {
        "en": "Password set successfully. You can now log in.",
        "ru": "Пароль успешно установлен. Теперь вы можете войти.",
        "uz": "Parol muvaffaqiyatli oʻrnatildi. Endi tizimga kirishingiz mumkin.",
        "uz-cyrl": "Парол муваффақиятли ўрнатилди. Энди тизимга киришингиз мумкин.",
    },
    # ==================== ADMINISTRATOR-ISSUED TEMPORARY PASSWORDS ====================
    MessageKey.TEMP_PASSWORD_EXPIRED: {
        "en": "The temporary password has expired. Ask your administrator for a new one.",
        "ru": "Срок действия временного пароля истёк. Попросите администратора выдать новый.",
        "uz": "Vaqtinchalik parolning muddati tugagan. Administratordan yangisini soʻrang.",
        "uz-cyrl": "Вақтинчалик паролнинг муддати тугаган. Администратордан янгисини сўранг.",
    },
    MessageKey.PASSWORD_CHANGE_REQUIRED: {
        "en": "Set a new password before continuing.",
        "ru": "Перед продолжением установите новый пароль.",
        "uz": "Davom etishdan oldin yangi parol oʻrnating.",
        "uz-cyrl": "Давом этишдан олдин янги пароль ўрнатинг.",
    },
    MessageKey.PASSWORD_RESET_NOT_ALLOWED: {
        "en": "This doctor also works at another clinic. Ask the system administrator to reset the password.",
        "ru": "Этот врач работает и в другой клинике. Сброс пароля выполняет системный администратор.",
        "uz": "Bu shifokor boshqa klinikada ham ishlaydi. Parolni tizim administratori tiklaydi.",
        "uz-cyrl": "Бу шифокор бошқа клиникада ҳам ишлайди. Паролни тизим администратори тиклайди.",
    },
    MessageKey.SPECIALTY_REVIEW_NOT_FOUND: {
        "en": "This doctor has no specialty change waiting for review.",
        "ru": "У этого врача нет изменения специальности, ожидающего проверки.",
        "uz": "Bu shifokorda koʻrib chiqilishi kerak boʻlgan mutaxassislik oʻzgarishi yoʻq.",
        "uz-cyrl": "Бу шифокорда кўриб чиқилиши керак бўлган мутахассислик ўзгариши йўқ.",
    },
    MessageKey.DOCTOR_INVITATION_NOT_ACCEPTED: {
        "en": "This doctor has not accepted your clinic's invitation yet.",
        "ru": "Этот врач ещё не принял приглашение вашей клиники.",
        "uz": "Bu shifokor hali klinikangiz taklifini qabul qilmagan.",
        "uz-cyrl": "Бу шифокор ҳали клиникангиз таклифини қабул қилмаган.",
    },
    MessageKey.DOCTOR_JOIN_REQUEST_NOT_APPROVED: {
        "en": "Approve this doctor's join request first.",
        "ru": "Сначала одобрите заявку этого врача на вступление в клинику.",
        "uz": "Avval bu shifokorning klinikaga qoʻshilish soʻrovini tasdiqlang.",
        "uz-cyrl": "Аввал бу шифокорнинг клиникага қўшилиш сўровини тасдиқланг.",
    },
    MessageKey.DOCTOR_ACCOUNT_CHANGE_NOT_ALLOWED: {
        "en": "This doctor also works at another clinic. Ask the system administrator to change their name, phone or status.",
        "ru": "Этот врач работает и в другой клинике. Имя, телефон или статус меняет системный администратор.",
        "uz": "Bu shifokor boshqa klinikada ham ishlaydi. Ism, telefon yoki holatni tizim administratori oʻzgartiradi.",
        "uz-cyrl": "Бу шифокор бошқа клиникада ҳам ишлайди. Исм, телефон ёки ҳолатни тизим администратори ўзгартиради.",
    },
    # ==================== DOCTOR CLINIC MEMBERSHIP ====================
    MessageKey.DOCTOR_NOT_ACTIVE_MEMBER: {
        "en": "Doctor is not an active member of this clinic",
        "ru": "Врач не является активным участником этой клиники",
        "uz": "Shifokor bu klinikaning faol aʼzosi emas",
        "uz-cyrl": "Шифокор бу клиниканинг фаол аъзоси эмас",
    },
    MessageKey.DOCTOR_PROFILE_NOT_PUBLIC: {
        "en": "Doctor profile is not public",
        "ru": "Профиль врача не является публичным",
        "uz": "Shifokor profili ochiq emas",
        "uz-cyrl": "Шифокор профили очиқ эмас",
    },
    MessageKey.CLINIC_NOT_ACCEPTING_DOCTORS: {
        "en": "Clinic is not accepting new doctors",
        "ru": "Клиника не принимает новых врачей",
        "uz": "Klinika yangi shifokorlarni qabul qilmayapti",
        "uz-cyrl": "Клиника янги шифокорларни қабул қилмаяпти",
    },
    MessageKey.CLINIC_INVITATION_PENDING: {
        "en": "You already have a pending clinic invitation. Please accept or reject it first.",
        "ru": "У вас уже есть ожидающее приглашение клиники. Сначала примите или отклоните его.",
        "uz": "Sizda kutilayotgan klinika taklifi mavjud. Avval qabul qiling yoki rad eting.",
        "uz-cyrl": "Сизда кутилаётган клиника таклифи мавжуд. Аввал қабул қилинг ёки рад этинг.",
    },
    MessageKey.CLINIC_REQUEST_PENDING: {
        "en": "You already have a pending request to this clinic",
        "ru": "У вас уже есть ожидающий запрос в эту клинику",
        "uz": "Sizda bu klinikaga kutilayotgan soʻrov mavjud",
        "uz-cyrl": "Сизда бу клиникага кутилаётган сўров мавжуд",
    },
    MessageKey.CLINIC_ALREADY_MEMBER: {
        "en": "You are already a member of this clinic",
        "ru": "Вы уже являетесь участником этой клиники",
        "uz": "Siz allaqachon bu klinikaning aʼzosisiz",
        "uz-cyrl": "Сиз аллақачон бу клиниканинг аъзосисиз",
    },
    MessageKey.CLINIC_MEMBERSHIP_SUSPENDED: {
        "en": "Your clinic membership is suspended. Please contact clinic administration.",
        "ru": "Ваше членство в клинике приостановлено. Обратитесь к администрации клиники.",
        "uz": "Klinikadagi aʼzoligingiz toʻxtatilgan. Klinika maʼmuriyatiga murojaat qiling.",
        "uz-cyrl": "Клиникадаги аъзолигингиз тўхтатилган. Клиника маъмуриятига мурожаат қилинг.",
    },
    MessageKey.CLINIC_MEMBERSHIP_EXISTS: {
        "en": "You already have a membership record with this clinic",
        "ru": "У вас уже есть запись о членстве в этой клинике",
        "uz": "Sizda bu klinika bilan aʼzolik yozuvi allaqachon mavjud",
        "uz-cyrl": "Сизда бу клиника билан аъзолик ёзуви аллақачон мавжуд",
    },
    MessageKey.CLINIC_INVITATION_INVALID_SCOPE: {
        "en": "Invalid scope. Use one of: all, outgoing, incoming",
        "ru": "Неверный диапазон. Используйте одно из: all, outgoing, incoming",
        "uz": "Notoʻgʻri qamrov. Quyidagilardan birini ishlating: all, outgoing, incoming",
        "uz-cyrl": "Нотўғри қамров. Қуйидагилардан бирини ишлатинг: all, outgoing, incoming",
    },
    MessageKey.CLINIC_INVITATION_CANNOT_ACCEPT: {
        "en": "This invitation can no longer be accepted",
        "ru": "Это приглашение больше нельзя принять",
        "uz": "Bu taklifni qabul qilib boʻlmaydi",
        "uz-cyrl": "Бу таклифни қабул қилиб бўлмайди",
    },
    MessageKey.NOTIFICATION_MEMBERS_REQUIRED: {
        "en": "members[] is required",
        "ru": "Поле members[] обязательно",
        "uz": "members[] maydoni talab qilinadi",
        "uz-cyrl": "members[] майдони талаб қилинади",
    },
    MessageKey.PATIENT_FULL_NAME_REQUIRED: {
        "en": "Patient full name is required",
        "ru": "Полное имя пациента обязательно",
        "uz": "Bemorning toʻliq ismi talab qilinadi",
        "uz-cyrl": "Беморнинг тўлиқ исми талаб қилинади",
    },
    MessageKey.PHONE_LINKED_NON_PATIENT: {
        "en": "Provided phone is linked to a non-patient account",
        "ru": "Указанный телефон привязан к аккаунту не пациента",
        "uz": "Koʻrsatilgan telefon bemor boʻlmagan hisobga bogʻliq",
        "uz-cyrl": "Кўрсатилган телефон бемор бўлмаган ҳисобга боғлиқ",
    },
    MessageKey.UNKNOWN_SPECIALTY: {
        "en": "Unknown specialty. Choose one from the supported list.",
        "ru": "Неизвестная специальность. Выберите из списка поддерживаемых.",
        "uz": "Nomaʼlum mutaxassislik. Roʻyxatdagilardan birini tanlang.",
        "uz-cyrl": "Номаълум мутахассислик. Рўйхатдагилардан бирини танланг.",
    },
    # ==================== CHAT ATTACHMENTS ====================
    MessageKey.CHAT_ATTACHMENT_TYPE_NOT_ALLOWED: {
        "en": "This file type cannot be sent. Allowed: JPG, PNG, WEBP, PDF, DOC, DOCX, MP4, MOV.",
        "ru": "Этот тип файла нельзя отправить. Разрешено: JPG, PNG, WEBP, PDF, DOC, DOCX, MP4, MOV.",
        "uz": "Bu turdagi faylni yuborib boʻlmaydi. Ruxsat etilgan: JPG, PNG, WEBP, PDF, DOC, DOCX, MP4, MOV.",
        "uz-cyrl": "Бу турдаги файлни юбориб бўлмайди. Рухсат этилган: JPG, PNG, WEBP, PDF, DOC, DOCX, MP4, MOV.",
    },
    MessageKey.CHAT_ATTACHMENT_TOO_LARGE: {
        "en": "The file is too large. Images up to 10 MB, documents 25 MB, videos 50 MB.",
        "ru": "Файл слишком большой. Изображения до 10 МБ, документы до 25 МБ, видео до 50 МБ.",
        "uz": "Fayl juda katta. Rasm 10 MB gacha, hujjat 25 MB gacha, video 50 MB gacha.",
        "uz-cyrl": "Файл жуда катта. Расм 10 МБ гача, ҳужжат 25 МБ гача, видео 50 МБ гача.",
    },
    MessageKey.CHAT_ATTACHMENT_STORAGE_UNAVAILABLE: {
        "en": "File storage is temporarily unavailable. Try again later.",
        "ru": "Хранилище файлов временно недоступно. Повторите позже.",
        "uz": "Fayl ombori vaqtincha ishlamayapti. Keyinroq urinib koʻring.",
        "uz-cyrl": "Файл омбори вақтинча ишламаяпти. Кейинроқ уриниб кўринг.",
    },
}


# Every spelling of Cyrillic Uzbek this product already accepts elsewhere:
# PlanLanguage resolves all of these to UZ_CYRILLIC, so the API must too.
_CYRILLIC_UZBEK_TAGS = frozenset({"uz-cyrl", "uzbek-cyrillic", "uz-cyrillic"})


def get_message(key: MessageKey, lang: Optional[str] = None) -> str:
    """
    Get localized message by key.

    Args:
        key: MessageKey enum value
        lang: Language code ('en', 'ru', 'uz'). If None, falls back to the
              per-request language set by the lang middleware.

    Returns:
        Localized message string. Falls back to English if translation not found.
    """
    if lang is None:
        try:
            from app.core.request_context import get_request_lang

            lang = get_request_lang()
        except Exception:
            lang = "en"
    raw = (lang or "en").lower().replace("_", "-")
    messages = MESSAGES.get(key, {})

    # uz-Cyrl is an interface language with WRITTEN entries: every key that carries Uzbek carries
    # its Cyrillic text ("uz-cyrl"), authored as source, never produced at runtime. Machine
    # transliteration of fixed copy was ruled a defect by the owner (it wrote "ts" as "ц" inside
    # Uzbek words, quotation marks as hard signs and code identifiers in Cyrillic letters);
    # tests/unit/test_fixed_copy_is_written_in_uzbek_cyrillic.py keeps every entry authored. A key
    # with no Uzbek at all answers in English, as for every other language.
    if raw in _CYRILLIC_UZBEK_TAGS:
        return messages.get("uz-cyrl") or messages.get("uz-Cyrl") or messages.get("en", str(key))

    lang = raw[:2]
    return messages.get(lang, messages.get("en", str(key)))


def get_error_detail(key: MessageKey, lang: str = "en", **kwargs) -> str:
    """
    Get formatted error message with optional parameters.
    """
    message = get_message(key, lang)
    if kwargs:
        try:
            return message.format(**kwargs)
        except KeyError:
            return message
    return message


def extract_lang_from_header(accept_language: Optional[str]) -> str:
    """
    Extract primary language code from Accept-Language header.
    """
    if not accept_language:
        return "en"
    primary = accept_language.split(",")[0].split(";")[0].strip().lower()

    # Check the FULL tag before splitting on "-". This function used to do
    # `primary.split("-")[0]` unconditionally, which discarded the script subtag,
    # so "uz-Cyrl" arrived at get_message() as plain "uz" and a Cyrillic reader was
    # answered in Latin. Fixing get_message alone does not fix a single real
    # request: the tag is already gone by the time it is called.
    if primary.replace("_", "-") in _CYRILLIC_UZBEK_TAGS:
        return "uz-Cyrl"

    lang = primary.split("-")[0]
    if lang in ("en", "ru", "uz"):
        return lang
    return "en"
