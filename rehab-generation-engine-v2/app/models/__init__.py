"""UzCure Models"""

from app.models.user import User
from app.models.patient import Patient, PatientEnrollment
from app.models.patient_referral import PatientReferral
from app.models.doctor import Doctor, DoctorSpecialtyAudit
from app.models.specialty_evidence_source import SpecialtyEvidenceSource, ContentEvidenceLink
from app.models.doctor_patient import DoctorPatient
from app.models.rehab_plan import RehabPlan
from app.models.rehab_phase import RehabPhase
from app.models.rehab_session import RehabSession, RehabSessionLineageArchive
from app.models.plan_exercise import PlanExercise
from app.models.daily_task import DailyTask
from app.models.user_session import UserSession
from app.models.patient_medication import PatientMedication

# v0.5.0 models
from app.models.invite_token import InviteToken, InviteStatus
from app.models.message import Message, MessageTemplate, MessageType
from app.models.daily_log import DailyLog, DailyLogHistory, DailyLogReview, FatigueLevel
from app.models.baseline_assessment import BaselineAssessment
from app.models.doctor_action import DoctorAction, ActionType, DEFAULT_ACTION_TEMPLATES
from app.models.exercise_video import ExerciseVideo

# v0.5.3 models
from app.models.outcome_tracking import OutcomeAssessment, ComplianceLog, ProgressSnapshot
from app.models.gamification import PatientPoints, PointTransaction, Badge, PatientBadge
from app.models.caregiver import CaregiverLink, CaregiverAlert
from app.models.teleconsultation import (
    TeleconsultSession,
    TeleconsultReminder,
    TeleconsultAvailability,
)

# v0.7.0 NEW models
from app.models.notification import Notification, NotificationPreference
from app.models.scheduler_job_run import SchedulerJobRun
from app.models.eb_notification import (
    EBContent,
    EBEvidenceStore,
    DoctorEBPreferences,
    EBDoctorUpdate,
)
from app.models.cross_clinic_access import CrossClinicAccess

# v0.8.0 NEW models (Audit Recommendations)
from app.models.pilot_study import PilotStudy
from app.models.pilot_study_participant import (
    PilotStudyParticipant,
)  # P2-9: model for orphan table  # L-01: Has migration (pilot_studies) but no API consumer. Keep for DB schema consistency.
from app.models.adverse_event import AdverseEvent

# v0.8.1 FDA Compliance
from app.models.ai_audit_log import AIAuditLog

# v2.0 Extended Registry models
from app.models.exercise_condition import ExerciseCondition

from .nurse_visit import NurseVisit
from .territory import (
    CareOrganization,
    CareOrganizationMember,
    Territory,
    TerritoryLevel,
    TerritorialAssignment,
    TerritorialAssignmentEvent,
)
from app.models.rehab_progress import RehabProgress
from app.models.feature_flag import FeatureFlag
from app.models.llm_usage_log import LLMUsageLog
from app.models.llm_provider_config import LlmProviderConfig
from app.models.exercise_library import ExerciseLibrary
from app.models.otp_code import OTPCode
from app.models.pending_registration import PendingRegistration
from app.models.task_schedule import TaskSchedule
from app.models.patient_analytics import PatientAnalyticsDaily
from app.models.safety_rule import SafetyRule
from app.models.evidence_society import EvidenceSociety
from app.models.exercise_cache import ExerciseCache
from app.models.condition_society_map import ConditionSocietyMap
from app.models.sync_version import SyncVersion

# v2.1 Missing model registrations (P3-1 fix)
from app.models.certification import Certification, CertificationRequirement
from app.models.clinic import Clinic
from app.models.clinic_domain import ClinicDomain
from app.models.doctor_clinic_membership import DoctorClinicMembership
from app.models.dpi_assessment import DpiAssessment
from app.models.plan_visibility import PlanVisibilityRule
from app.models.universal_scales import UniversalAssessment
from app.models.password_setup_token import PasswordSetupToken
from app.models.password_reset_token import PasswordResetToken

# v6.1 Evidence-Based Architecture -- Drug & Safety Models

# v6.1 Guideline & Phase Models
from app.models.valid_indication import ValidIndication
from app.models.guideline_pack import GuidelinePack
from app.models.guideline_chunk import GuidelineChunk

# v6.1 Session, Stop, Education + Evidence Ledger
from app.models.education_entry import EducationEntry
from app.models.evidence_ledger import EvidenceLedger
from app.models.evidence_retraction_log import EvidenceRetractionLog
from app.models.exercise_form_rule import ExerciseFormRule
from app.models.plan_item_evidence import PlanItemEvidence
from app.models.doctor_signoff import DoctorSignoff
from app.models.plan_lineage import PlanLineage

# v6.1 Patient, Tracking & System Tables
from app.models.patient_allergy import PatientAllergy
from app.models.patient_goal import PatientGoal
from app.models.evidence_cache import EvidenceCache
from app.models.adverse_event_feedback import AdverseEventFeedback
from app.models.patient_consent_record import PatientConsentRecord
from app.models.diagnosis_local_alias import DiagnosisLocalAlias
from app.models.active_plan_mutex import ActivePlanMutex
from app.models.plan_expiration import PlanExpiration
from app.models.system_health_log import SystemHealthLog

# v6.1 NEW tables (missing from v6.0 - critical fixes)
# 2026-04-22: SafeFallbackLibrary deleted — canned per-condition library violated per-patient directive.
# from app.models.safe_fallback_library import SafeFallbackLibrary
from app.models.plan_delivery_confirmation import PlanDeliveryConfirmation
from app.models.safe_fallback_used_log import SafeFallbackUsedLog


from app.models.mdt import MdtTeam, MdtMember, MdtMeeting, MdtNote
from app.models.audit_log import AuditLog
from app.models.exercise_session_result import ExerciseSessionResult
from app.models.patient_enrollment_event import PatientEnrollmentEvent
from app.models.doctor_patient_assignment_event import DoctorPatientAssignmentEvent
from app.models.doctor_review import DoctorReview

# v3.0 Evidence Layer -- New tables
from app.models.mesh_mapping_cache import MeshMappingCache
from app.models.patient_vital_sign import PatientVitalSign
from app.models.patient_lab_result import PatientLabResult
from app.models.support import SupportConversation, SupportMessage
from app.models.condition_system_map import ConditionSystemMap
from app.models.icd10_keyword_map import ICD10KeywordMap

# 2026-04-22: SafeFallbackShell deleted with the canned library.
# from app.models.safe_fallback_shell import SafeFallbackShell
from app.models.sms_job import SMSJob

# Education Module Models
from app.models.retraction_watch import RetractionWatch
from app.models.doctor_journal_feed import DoctorJournalFeed
from app.models.doctor_board_question import DoctorBoardQuestion
from app.models.doctor_study_stat import DoctorStudyStat
from app.models.patient_education_card import PatientEducationCard
from app.models.patient_education_review import PatientEducationReview
from app.models.patient_learning_stat import PatientLearningStat
from app.models.patient_education_progress import PatientEducationProgress
from app.models.doctor_clinical_case import DoctorClinicalCase, DoctorClinicalCaseCompletion
from app.models.cme_event import CMEEvent

# v4 Evidence Pipeline — Formulary & Availability Tables
from app.models.country_formulary import (
    CountryFormulary,
    WHOEssentialMedicine,
    DeviceAvailability,
)

# 2026-06 monorepo merge — features re-ported from NewMyRehab May branch (alembic v995-v998)
from app.models.doctor_reward_ledger import DoctorRewardLedger
from app.models.mdt_coordination import (
    MdtCaseConference,
    MdtCaseParticipant,
    MdtCaseInvitation,
    MdtCaseAccessRequest,
    MdtCaseDecision,
    MdtCaseRecommendation,
    MdtDecisionParticipant,
    MdtActionItem,
    MdtPlanChangeProposal,
    MdtCaseMessage,
    MdtCaseAuditEvent,
)
from app.models.quarantined_upload import QuarantinedUpload
from app.models.clinical_document import ClinicalDocument

# Models that already exist and are used (services, endpoints, RLS) but were never
# exported here, so `import app.models` did not register them on Base.metadata. That
# made them look "migration-only" to the schema drift gate and to create_missing_tables.
# Registering them keeps the ORM surface complete (every real model is on Base.metadata).
from app.models.plan_generation_job import PlanGenerationJob, AiSuggestedExercise
from app.models.plan_generation_event import PlanGenerationEvent
from app.models.plan_generation_call import PlanGenerationCall
from app.models.plan_generation_checkpoint_entry import PlanGenerationCheckpointEntry
from app.models.plan_generation_media import PlanGenerationMedia
from app.models.plan_media_import import PlanMediaImport
from app.models.plan_media_url_submission import PlanMediaUrlSubmission
from app.models.plan_monitoring_rule import PlanMonitoringRule
from app.models.caregiver_observation import CaregiverObservation
from app.models.medication_intake_log import MedicationIntakeLog
from app.models.provider_credit_topup import ProviderCreditTopup
from app.models.assignment_guard_stat import AssignmentGuardStat
from app.models.rate_limit_counter import RateLimitCounter
from app.models.patient_teach_back import PatientTeachBack
from app.models.terminology import (
    TerminologyConcept,
    TerminologyConceptMap,
    TerminologyDesignation,
    TerminologySystem,
    TerminologyValueSet,
    TerminologyValueSetMember,
)
from app.models.care_transition import CareTransitionPacket
from app.models.plan_generation_episode import PlanGenerationEpisode
from app.models.patient_device import DeviceLifecycleEvent, PatientDevice
from app.models.billing_rule import BillingRule
from app.models.exchange_governance import (
    DisclosureAccessLog,
    DisclosureGrant,
    OrganizationTrust,
)
from app.models.patient_identity import (
    PatientAlias,
    PatientIdentifier,
    PatientMatchCandidate,
    PatientMergeLog,
)

from app.models.plan_activation_receipt import PlanActivationReceipt
from app.models.plan_generation_request_receipt import PlanGenerationRequestReceipt
from app.models.exercise_registry_embedding import ExerciseRegistryEmbedding
from app.models.retrieval_embedding_call import RetrievalEmbeddingCall

from app.models.plan_presentation_refresh import PlanPresentationRefresh

from app.models.source_permission import (
    SourcePermissionResource, SourcePermissionGrant, SourcePermissionRevision,
    SourcePermissionEvent, SourcePermissionUsage, SourcePermissionDependency,
)
from app.models.managed_media_object import ManagedMediaObject
from app.models.exercise_media_registration import ExerciseMediaRegistration
from app.models.media_asset import ExerciseMediaAssociation, MediaAsset
from app.models.patient_clinical_entry import PatientClinicalEntry
