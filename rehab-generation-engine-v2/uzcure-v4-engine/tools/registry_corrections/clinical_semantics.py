"""v4 Production-Integrable Root Clinical, Dose, AST-Frequency & Withholding Invariants.

Resolves ALL v3 independent clinical audit blockers (task/astra-v1261-independent/v3-consumer-blockers.md):
  1. Full Rest Authority Reconciliation (1,141 rest_sec/rest_seconds alias conflicts + 2,254 rest
     default-vs-range conflicts, e.g. NEURO_BRAIN_BALANCE_SITTING_001 75s vs 30-60s):
     NEVER prefers fabricated rest_seconds or widens bounds. Suppresses ALL conflicting rest
     channels (rest_sec, rest_seconds, rest_seconds_min, rest_seconds_max, fitt_vp.rest_between_sets_s)
     and records ALL original source paths & values in clinical_profile.withheld_numeric_authority["rest"].
  2. Duration-vs-Repetition Scope Preservation (17 rows, e.g. VEST_VOR_X1_HOR_001 default_reps='30-90 seconds'
     vs reps_min=5, reps_max=15): NEVER widens reps_min/max; preserves duration scope and withholds
     inapplicable reps_min/reps_max in clinical_profile.withheld_numeric_authority["reps_vs_duration_scope"].
  3. Pediatric-Applicable SCI AD Upgrade (all 25 active rows with adult-only >=20 mmHg AD text,
     e.g. WHEESEAT_002) + Patient-vs-Caregiver Age Disambiguation (V1259_W14_OT_022 is adult parents
     practicing infant care, NOT a pediatric patient): upgrades existing adult-only AD guards on
     pediatric/mixed-age SCI patient rows to PVA 2021 Recs 2.1-2.7 (>15 mmHg child, >15-20 adolescent,
     >20 adult, INCLUDING silent/asymptomatic AD; unknown age/level routed to review) across all 4 languages.
  4. True AST 4-Language Frequency Composer (fixes MSK_ECCENTRIC_001 Alfredson/HSR alternative,
     PULM_ACT_ACBT_001 PRN/as-needed, PULM_ICU_MOBILITY_001 daily or 2x daily, V1259_W11_CARD_148
     daily workdays, hourly while awake, and compound alternatives): NEVER discards remainders and
     NEVER substitutes raw English as complete 4-lang.
  5. Complete Channel Clearing on Behavioral Non-Resistance Rows (PAINV3_025, PAINV3_006):
     clears fitt_vp.volume AND every context_profiles[*].{sets, reps} in addition to defaults & ranges.
  6. Preserves ALL 15 independently confirmed maneuver-specific breath-hold cues untouched.
  7. Preserves exact v3 withheld_numeric_authority marker contract for Main's engine consumer wiring.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

from .source_revision_ledger import (
    AUTHORIZED_RETIREMENT_STATUS,
    EXPECTED_UNIFIED_LEDGER_SHA256,
    PinnedRevisionLedgerSource,
    SourceRevisionInputError,
    VerifiedSourceRevisionLedger,
    apply_source_revision_ledger_to_row,
    load_verified_source_revision_ledger,
    walk_model_accessible_strings,
)

def canonical_row_sha256(row: dict[str, Any]) -> str:
    payload = json.dumps(row, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verified_video_fingerprint(row: dict[str, Any]) -> str:
    payload = {
        "exercise_id": row.get("exercise_id"),
        "canonical_name": row.get("canonical_name"),
        "display_name": row.get("display_name"),
        "instructions": row.get("instructions"),
    }
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _record_audit(row: dict[str, Any], rule: str, detail: dict[str, Any]) -> None:
    cp = row.setdefault("clinical_profile", {})
    if not isinstance(cp, dict):
        return
    audit = cp.setdefault("remediation_audit", [])
    if not isinstance(audit, list):
        audit = []
        cp["remediation_audit"] = audit
    entry = {"rule": rule, **detail}
    if entry not in audit:
        audit.append(entry)


def _withhold_authority(row: dict[str, Any], domain: str, payload: dict[str, Any]) -> None:
    """Record explicit machine-consumed withholding contract under clinical_profile.withheld_numeric_authority."""
    cp = row.setdefault("clinical_profile", {})
    if not isinstance(cp, dict):
        return
    wh = cp.setdefault("withheld_numeric_authority", {})
    if not isinstance(wh, dict):
        wh = {}
        cp["withheld_numeric_authority"] = wh
    wh[domain] = payload


# =============================================================================
# 1. Parameterized SCI Autonomic Dysreflexia Policy (PVA 2021 Recs 2.1-2.7)
# =============================================================================

def evaluate_sci_ad_trigger(
    *,
    sbp_rise_mmhg: float,
    age_cohort: str,
    lesion_level: str,
    has_symptoms: bool,
) -> dict[str, Any]:
    age_norm = str(age_cohort or "unknown").strip().lower()
    level_norm = str(lesion_level or "unknown").strip().lower()

    if age_norm not in ("child", "adolescent", "adult") or level_norm not in ("t6_or_above", "below_t6"):
        return {
            "triggered": sbp_rise_mmhg > 15,
            "route_for_clinical_review": True,
            "reason": "unknown_age_or_lesion_level_requires_clinical_review",
            "silent_presentation": not has_symptoms,
            "threshold_mmhg": None,
        }
    if level_norm == "below_t6":
        return {
            "triggered": False,
            "route_for_clinical_review": False,
            "reason": "lesion_below_t6_low_ad_risk",
            "silent_presentation": not has_symptoms,
            "threshold_mmhg": None,
        }
    threshold = 15.0 if age_norm in ("child", "adolescent") else 20.0
    triggered = sbp_rise_mmhg > threshold
    return {
        "triggered": triggered,
        "route_for_clinical_review": False,
        "reason": (
            "silent_ad_bp_threshold_exceeded" if (triggered and not has_symptoms)
            else "symptomatic_ad_bp_threshold_exceeded" if triggered
            else "below_age_specific_ad_threshold"
        ),
        "silent_presentation": not has_symptoms,
        "threshold_mmhg": threshold,
    }


PVA_2021_AGE_STRATIFIED_AD_GUARD_4L: dict[str, str] = {
    "en": (
        "Autonomic Dysreflexia (AD) emergency guard (PVA 2021 CPG, Recs 2.1–2.7; SCI at or above T6): "
        "stop immediately if systolic BP rises >15 mmHg above individual baseline in children (<13 y), "
        ">15–20 mmHg in adolescents, or >20 mmHg in adults — INCLUDING asymptomatic/silent BP spikes without "
        "headache or flushing. Sit upright, loosen restrictive straps/clothing, follow the approved individual "
        "emergency plan, and check bladder/catheter/bowel triggers. If patient age baseline or lesion level is "
        "undocumented, route for clinical review before initiating."
    ),
    "ru": (
        "Экстренный контроль автономной дисрефлексии (АД) (PVA 2021, рек. 2.1–2.7; травма спинного мозга T6 и выше): "
        "немедленно прекратите при повышении систолического АД >15 мм рт. ст. от индивидуальной нормы у детей (<13 лет), "
        ">15–20 мм рт. ст. у подростков или >20 мм рт. ст. у взрослых — ВКЛЮЧАЯ бессимптомное («немое») повышение АД без "
        "головной боли и покраснения. Усадите пациента, ослабьте стесняющую одежду, следуйте индивидуальному экстренному "
        "плану и проверьте мочевой пузырь/катетер/кишечник. При неизвестном уровне поражения или базовом АД направьте "
        "на клинический пересмотр."
    ),
    "uz-Latn": (
        "Avtonom disrefleksiya (AD) shoshilinch nazorati (PVA 2021, 2.1–2.7-tavsiyalar; T6 va undan yuqori orqa miya jarohati): "
        "bolalarda (<13 yosh) sistolik qon bosimi individual meʼyordan >15 mm sim. ust., oʻsmirlarda >15–20 mm, kattalarda "
        ">20 mm oshsa — hatto bosh ogʻrigʻi yoki qizarishsiz kechadigan alomatsiz («jim») koʻtarilishda ham — mashqni darhol "
        "toʻxtating. Bemorni oʻtqazing, siquvchi kiyimlarni boʻshating, tasdiqlangan individual shoshilinch rejaga amal qiling "
        "va siydik pufagi/kateter/ichak sabablarini tekshiring. Yosh meʼyori yoki jarohat darajasi nomaʼlum boʻlsa, klinik "
        "koʻrikka yoʻnaltiring."
    ),
    "uz-Cyrl": (
        "Автоном дисрефлексия (АД) шошилинч назорати (PVA 2021, 2.1–2.7-тавсиялар; T6 ва ундан юқори орқа мия жароҳати): "
        "болаларда (<13 ёш) систолик қон босими индивидуал меъёрдан >15 мм сим. уст., ўсмирларда >15–20 мм, катталарда "
        ">20 мм ошса — ҳатто бош оғриғи ёки қизаришсиз кечадиган аломатсиз («жим») кўтарилишда ҳам — машқни дарҳол "
        "тўхтатинг. Беморни ўтқазинг, сиқувчи кийимларни бўшатинг, тасдиқланган индивидуал шошилинч режага амал қилинг "
        "ва сийдик пуфаги/катетер/ичак сабабларини текширинг. Ёш меъёри ёки жароҳат даражаси номаълум бўлса, клиник "
        "кўрикка йўналтиринг."
    ),
}


def is_adult_caregiver_practicing_row(row: dict[str, Any]) -> bool:
    """Identify rows where the exercising person is an ADULT parent/caregiver (e.g. V1259_W14_OT_022), NOT a child patient."""
    name = str(row.get("canonical_name") or "").lower()
    ins = str((row.get("instructions") or {}).get("en") or "").lower()
    sp = str(row.get("specialty") or "").lower()
    if sp in ("pediatric", "neonatal_infant"):
        return False
    return bool(
        re.search(r"\bfor\s+parents\b|\bparents\s+with\s+mobility\s+loss\b|adapted\s+childcare|infant[- ]lifting\s+ergonomics", name)
        or re.search(r"rehearse\s+safe\s+adapted\s+infant\s+care\s+using\s+a\s+realistic\s+weighted\s+doll", ins)
    )


# =============================================================================
# 2. Safe Inverted RPE & Scale-Aware Reconciliation (NO Invented Floors / NO Sorting)
# =============================================================================

def reconcile_rpe_bounds(dr: dict[str, Any], *, scale: str = "borg_6_20") -> dict[str, Any]:
    out = dict(dr)
    rmin = out.get("rpe_min")
    rmax = out.get("rpe_max")
    meta: dict[str, Any] = {"action": "unchanged", "scale": scale}

    if scale == "ambiguous":
        if isinstance(rmin, (int, float)) or isinstance(rmax, (int, float)):
            meta = {"action": "suppressed_ambiguous_scale", "scale": scale, "original_rpe_min": rmin, "original_rpe_max": rmax}
            out.pop("rpe_min", None)
            out["rpe_max"] = None
        return {"dosage_ranges": out, "audit": meta}

    scale_lo, scale_hi = (0, 10) if scale == "borg_0_10" else (6, 20)
    if isinstance(rmin, (int, float)) and isinstance(rmax, (int, float)):
        if rmin > rmax:
            out.pop("rpe_min", None)
            meta = {
                "action": "suppressed_conflicting_rpe_min_preserved_ceiling",
                "scale": scale,
                "original_rpe_min": rmin,
                "preserved_rpe_max": rmax,
            }
        elif rmin < scale_lo or rmax > scale_hi:
            meta = {"action": "out_of_scale_bounds_flagged", "scale": scale, "original_rpe_min": rmin, "original_rpe_max": rmax}
            if rmin < scale_lo:
                out.pop("rpe_min", None)
            if rmax > scale_hi:
                out["rpe_max"] = None
    return {"dosage_ranges": out, "audit": meta}


# =============================================================================
# 3. ME/CFS vs. Nonspecific RA Fatigue Cohort Separation (NICE NG206 §§1.11.13-14)
# =============================================================================

MECFS_PACING_4L: dict[str, str] = {
    "en": (
        "Symptom-contingent energy management (pacing) ONLY (NICE NG206 §§1.11.6–1.11.8, 1.11.13–1.11.14; CDC ME/CFS): "
        "stay within your individual energy envelope and do NOT use fixed incremental quotas or GET. "
        "Monitor for delayed post-exertional malaise (PEM; commonly emerging 12–48 h after exertion, though onset and "
        "recovery vary); any activity adjustment must be individually agreed with your ME/CFS clinician within stable "
        "symptom limits, and reduced immediately if delayed symptoms worsen."
    ),
    "ru": (
        "ТОЛЬКО симптом-зависимое управление энергией (пейсинг) (NICE NG206 §§1.11.6–1.11.8, 1.11.13–1.11.14; CDC ME/CFS): "
        "оставайтесь в пределах индивидуального запаса энергии и НЕ применяйте фиксированные ступенчатые квоты (GET). "
        "Отслеживайте отсроченное постнагрузочное ухудшение (PEM; обычно проявляется через 12–48 ч, но сроки варьируются); "
        "любые корректировки согласуются индивидуально с врачом и немедленно снижаются при ухудшении симптомов."
    ),
    "uz-Latn": (
        "FAQAT simptomga asoslangan energiya boshqaruvi (peysing) (NICE NG206 §§1.11.6–1.11.8, 1.11.13–1.11.14; CDC ME/CFS): "
        "individual energiya chegarasida qoling va qatʼiy bosqichma-bosqich kvotalardan (GET) foydalanmang. "
        "Kechikkan post-nagruzka zoʻrayishini (PEM; odatda 12–48 soatda namoyon boʻladi, ammo muddatlar farqlanadi) kuzating; "
        "har qanday oʻzgarish mutaxassis bilan individual kelishiladi va simptomlar kuchaysa darhol kamaytiriladi."
    ),
    "uz-Cyrl": (
        "ФАҚАТ симптомга асосланган энергия бошқаруви (пейсинг) (NICE NG206 §§1.11.6–1.11.8, 1.11.13–1.11.14; CDC ME/CFS): "
        "индивидуал энергия чегарасида қолинг ва қатъий босқичма-босқич квоталардан (GET) фойдаланманг. "
        "Кечиккан пост-нагрузка зўрайишини (PEM; одатда 12–48 соатда намоён бўлади, аммо муддатлар фарқланади) кузатинг; "
        "ҳар қандай ўзгариш мутахассис билан индивидуал келишилади ва симптомлар кучайса дарҳол камайтирилади."
    ),
}

RA_FATIGUE_PACING_4L: dict[str, str] = {
    "en": (
        "Inflammatory-arthritis symptom-guided pacing (distinct from ME/CFS): balance activity and rest periods around "
        "joint flare and fatigue status; adjust duration only through individually agreed clinician-guided steps without "
        "fixed weekly percentage quotas. If coexisting post-exertional malaise (PEM) is present, avoid fixed increases "
        "and reduce activity on delayed symptom worsening."
    ),
    "ru": (
        "Симптом-ориентированное дозирование при утомляемости на фоне воспалительного артрита (отлично от МЭ/СХУ): "
        "чередуйте активность и отдых с учетом обострения суставов и уровня усталости; корректируйте длительность только "
        "индивидуально с врачом без фиксированных еженедельных процентных квот. При сопутствующем постнагрузочном "
        "ухудшении (PEM) избегайте фиксированных повышений и снижайте активность при отсроченном ухудшении."
    ),
    "uz-Latn": (
        "Yalligʻlanishli artrit charchoqida simptomga yoʻnaltirilgan peysing (ME/CFS dan farqli): boʻgʻim qoʻzishi va "
        "charchoq darajasiga qarab faollik va dam olishni muvozanatlang; davomiylikni qatʼiy haftalik foiz kvotalarisiz, "
        "faqat shifokor bilan individual kelishilgan holda oʻzgartiring. Agar hamroh PEM boʻlsa, qatʼiy oshirishdan "
        "saqlaning va kechikkan yomonlashuvda faollikni kamaytiring."
    ),
    "uz-Cyrl": (
        "Яллиғланишли артрит чарчоғида симптомга йўналтирилган пейсинг (ME/CFS дан фарқли): бўғим қўзиши ва "
        "чарчоқ даражасига қараб фаоллик ва дам олишни мувозанатланг; давомийликни қатъий ҳафталик фоиз квоталарисиз, "
        "фақат шифокор билан индивидуал келишилган ҳолда ўзгартиринг. Агар ҳамроҳ PEM бўлса, қатъий оширишдан "
        "сақланинг ва кечиккан ёмонлашувда фаолликни камайтиринг."
    ),
}


# =============================================================================
# 4. Strict Infant Cohort Classifier (NO Adult Torticollis False Positives)
# =============================================================================

_INFANT_MARKER_RE = re.compile(
    r"neonat|\binfant\b|\binfants\b|\bbaby\b|\bbabies\b|congenital_muscular_torticollis|_nicu_|preterm_infant|tummy_time|plagiocephaly",
    re.I,
)


def is_confirmed_infant_row(row: dict[str, Any]) -> bool:
    sp = str(row.get("specialty") or "").strip().lower()
    if sp == "neonatal_infant":
        return True
    if sp != "pediatric":
        return False
    iid = " ".join([
        str(row.get("exercise_id") or ""),
        str(row.get("canonical_name") or ""),
        str(row.get("applicable_conditions") or ""),
        str((row.get("instructions") or {}).get("en") or ""),
    ]).lower()
    return bool(_INFANT_MARKER_RE.search(iid))


def suppress_infant_self_rating_everywhere(row: dict[str, Any]) -> None:
    dr = row.get("dosage_ranges")
    if isinstance(dr, dict):
        removed = {}
        for k in list(dr.keys()):
            if re.search(r"rpe|borg", k, re.I) and dr[k] is not None:
                removed[k] = dr[k]
                if k == "rpe_max":
                    dr[k] = None
                else:
                    dr.pop(k, None)
        if removed:
            _withhold_authority(row, "infant_rpe", {
                "status": "withheld_inapplicable_infant_self_rating",
                "source_paths": [f"dosage_ranges.{k}" for k in sorted(removed)],
                "original_dosage_ranges_rpe": removed,
            })

    cp = row.get("clinical_profile")
    if not isinstance(cp, dict):
        return
    fitt = cp.get("fitt_vp")
    if not isinstance(fitt, dict):
        return
    fitt["intensity"] = {
        "perceived_exertion": (
            "Caregiver/clinician behavioral and physiological observation (calm awake state, feeding/respiratory comfort; "
            "no self-reported adult exertion scale; individual vital-sign limits per pediatric clinician)"
        ),
        "heart_rate_target": "Age-appropriate resting physiological stability per pediatric care team (no adult HRR target)",
        "rpe_max": None,
    }
    ctx_list = fitt.get("context_profiles")
    if isinstance(ctx_list, list):
        for ctx in ctx_list:
            if isinstance(ctx, dict):
                for k in list(ctx.keys()):
                    if re.search(r"rpe|borg", k, re.I):
                        ctx[k] = None
                ctx["supervision"] = "parent_or_clinician_awake_supervision"


# =============================================================================
# 5. DMD Active-Concentric vs. Passive / Positional / Respiratory Equipment
# =============================================================================

def classify_dmd_and_passive(row: dict[str, Any]) -> dict[str, bool]:
    iid = " ".join([
        str(row.get("exercise_id") or ""),
        str(row.get("canonical_name") or ""),
        str(row.get("applicable_conditions") or ""),
    ]).lower()
    ins_en = str((row.get("instructions") or {}).get("en") or "").lower()
    iid_no_erb = iid.replace("erb_duchenne_palsy", "erb_palsy").replace("erb-duchenne", "erb")
    is_dmd = bool(re.search(r"\bdmd\b|duchenne|_dmd_", iid_no_erb))
    is_passive = bool(
        re.search(r"\bpassive\b|\bprom\b", iid)
        or re.search(r"caregiver.{0,60}(?:guides?|rotates?|grasps?|stretches?)|guide the relaxed arm", ins_en)
    )
    is_standing_frame = bool(re.search(r"standing[-_ ]frame|supported standing|stander", iid))
    is_respiratory_bag_lvr = bool(re.search(r"lung[- ]volume[- ]recruitment|\blvr\b|resuscitator[- ]bag|breath stacking", iid))
    is_aquatic_float = bool(re.search(r"buoyant floating|neck[- ]ring|floating relaxation", iid + " " + ins_en))
    return {
        "is_dmd": is_dmd,
        "is_passive": is_passive,
        "is_standing_frame": is_standing_frame,
        "is_respiratory_bag_lvr": is_respiratory_bag_lvr,
        "is_aquatic_float": is_aquatic_float,
        "is_non_resistance_dmd": is_dmd and (is_passive or is_standing_frame or is_respiratory_bag_lvr or is_aquatic_float),
    }


PASSIVE_DMD_PROG_4L: dict[str, str] = {
    "en": (
        "Maintain comfortable pain-free passive range of motion or supported standing tolerance as prescribed by the "
        "neuromuscular rehabilitation team (Birnkrant et al., Lancet Neurol 2018); NEVER apply active resistance, "
        "eccentric loading, or forced end-range stretching."
    ),
    "ru": (
        "Поддерживайте комфортную безболезненную пассивную амплитуду движений или переносимость вертикализации по "
        "назначению нейромышечной реабилитационной команды (Birnkrant et al., Lancet Neurol 2018); НИКОГДА не применяйте "
        "активное сопротивление, эксцентрическую нагрузку или форсированное растяжение."
    ),
    "uz-Latn": (
        "Neyromuskulyar reabilitatsiya jamoasi tavsiyasiga koʻra ogʻriqsiz passiv harakat hajmi yoki tayanchli tik turish "
        "bardoshliligini saqlang (Birnkrant et al., Lancet Neurol 2018); HECH QACHON faol qarshilik, ekssentrik yuklama "
        "yoki majburiy choʻzishni qoʻllamang."
    ),
    "uz-Cyrl": (
        "Нейромускуляр реабилитация жамоаси тавсиясига кўра оғриқсиз пассив ҳаракат ҳажми ёки таянчли тик туриш "
        "бардошлилигини сақланг (Birnkrant et al., Lancet Neurol 2018); ҲЕЧ ҚАЧОН фаол қаршилик, эксцентрик юклама "
        "ёки мажбурий чўзишни қўлламанг."
    ),
}

PASSIVE_BREATH_TEMPO_4L: dict[str, str] = {
    "en": "Breathe calmly and comfortably while clinician or caregiver guides slow, gentle passive motion within pain-free range (no active resistance or forced stretch).",
    "ru": "Дышите спокойно и ровно, пока клиницист или ухаживающий выполняет плавное пассивное движение в безболезненной амплитуде (без активного сопротивления и рывков).",
    "uz-Latn": "Klinitsist yoki parvarishlovchi ogʻriqsiz diapazonda sekin va yumshoq passiv harakatni bajarar ekan, tinch va bir tekis nafas oling (faol qarshilik va majburiy choʻzishsiz).",
    "uz-Cyrl": "Клиницист ёки парваришловчи оғриқсиз диапазонда секин ва юмшоқ пассив ҳаракатни бажарар экан, тинч ва бир текис нафас олинг (фаол қаршилик ва мажбурий чўзишсиз).",
}


# =============================================================================
# 6. Preserved 15 Independently Confirmed Maneuver-Specific Breath-Hold Cues
# =============================================================================

def _make_smi_cue_4l(hold_en: str, hold_ru: str, hold_ul: str, hold_uc: str) -> dict[str, str]:
    return {
        "en": (
            f"Incentive spirometry sustained maximal inspiration: inhale slowly keeping the flow indicator in the optimal "
            f"slow zone, pause {hold_en} at peak inspiration as prescribed, then remove mouthpiece and exhale calmly without "
            f"forceful straining. Stop for dizziness or chest pain; do not use with untreated pneumothorax."
        ),
        "ru": (
            f"Стимулирующая спирометрия с удержанием максимального вдоха: медленно вдыхайте, удерживая индикатор потока в "
            f"оптимальной зоне, сделайте предписанную паузу {hold_ru} на пике вдоха, затем уберите мундштук и спокойно выдохните "
            f"без натуживания. Прекратите при головокружении или боли в груди; противопоказано при нелеченом пневмотораксе."
        ),
        "uz-Latn": (
            f"Ragʻbatlantiruvchi spirometriya maksimal nafas olish pauzasi: oqim koʻrsatkichini optimal sekin zonada ushlab "
            f"sekin nafas oling, nafas choʻqqisida belgilangan {hold_ul} pauzani saqlang, soʻng mundshtukni olib kuchanishsiz "
            f"tinch nafas chiqaring. Bosh aylanishi yoki koʻkrak ogʻrigʻida toʻxtating; davolanmagan pnevmotoraksda qoʻllamang."
        ),
        "uz-Cyrl": (
            f"Рағбатлантирувчи спирометрия максимал нафас олиш паузаси: оқим кўрсаткичини оптимал секин зонада ушлаб "
            f"секин нафас олинг, нафас чўққисида белгиланган {hold_uc} паузани сақланг, сўнг мундштукни олиб кучанишсиз "
            f"тинч нафас чиқаринг. Бош айланиши ёки кўкрак оғриғида тўхтатинг; даволанмаган пневмотораксда қўлламанг."
        ),
    }


def _make_costal_pause_cue_4l(hold_en: str, hold_ru: str, hold_ul: str, hold_uc: str) -> dict[str, str]:
    return {
        "en": (
            f"Lateral costal expansion breathing: inhale slowly through the nose expanding the lower ribs, hold gently for "
            f"{hold_en} at peak inspiration without forceful Valsalva straining, then exhale smoothly and gently. "
            f"Stop immediately for dizziness, lightheadedness, or incisional/chest pain."
        ),
        "ru": (
            f"Боковое реберное расширение: медленно вдохните через нос, расширяя нижние ребра, мягко задержите вдох на "
            f"{hold_ru} без натуживания (без пробы Вальсальвы), затем плавно и спокойно выдохните. "
            f"Немедленно прекратите при головокружении или боли в области шва/груди."
        ),
        "uz-Latn": (
            f"Yon qovurgʻa kengayish nafasi: burun orqali sekin nafas olib pastki qovurgʻalarni kengaytiring, nafas choʻqqisida "
            f"kuchanishsiz (Valsalva sinovisiz) {hold_ul} yumshoq ushlab turing, soʻng ohista nafas chiqaring. "
            f"Bosh aylanishi yoki koʻkrak/chok sohasida ogʻriq boʻlsa darhol toʻxtating."
        ),
        "uz-Cyrl": (
            f"Ён қовурға кенгайиш нафаси: бурун орқали секин нафас олиб пастки қовурғаларни кенгайтиринг, нафас чўққисида "
            f"кучанишсиз (Вальсальва синовисиз) {hold_uc} юмшоқ ушлаб туринг, сўнг оҳиста нафас чиқаринг. "
            f"Бош айланиши ёки кўкрак/чок соҳасида оғриқ бўлса дарҳол тўхтатинг."
        ),
    }


EXACT_BREATH_HOLD_CUES_4L: dict[str, dict[str, str]] = {
    "V1259_W11_DYSP_040": {
        "en": (
            "Isolated volitional glottic-closure prep (pre-swallow vocal-fold adduction exercise, distinct from multi-step "
            "supraglottic/Mendelsohn swallow): take a calm breath, close the vocal folds cleanly for 3 seconds WITHOUT puffing "
            "cheeks or straining the neck, then release with a crisp un-breathy 'ah!' under SLP guidance. Stop for dizziness or throat strain."
        ),
        "ru": (
            "Изолированная произвольная тренировка смыкания голосовых складок (подготовительное упражнение до обучения глотательным "
            "маневрам): сделайте спокойный вдох, чисто сомкните голосовые складки на 3 секунды БЕЗ надувания щек и напряжения шеи, "
            "затем выполните четкий выпуск звука «а!» под контролем логопеда. Прекратите при головокружении или напряжении в горле."
        ),
        "uz-Latn": (
            "Yutish mashqlaridan oldingi izolyatsiyalangan ixtiyoriy tovush boylamlarini yopish mashqi: tinch nafas oling, "
            "yonoqlarni shishirmasdan va boʻyinni taranglashtirmasdan tovush boylamlarini 3 soniya toza yoping, soʻng logoped "
            "nazoratida aniq «a!» tovushi bilan qoʻyib yuboring. Bosh aylanishi yoki tomoq zoʻriqishida toʻxtating."
        ),
        "uz-Cyrl": (
            "Ютиш машқларидан олдинги изоляцияланган ихтиёрий товуш бойламларини ёпиш машқи: тинч нафас олинг, "
            "ёноқларни шиширмасдан ва бўйинни таранглаштирмасдан товуш бойламларини 3 сония тоза ёпинг, сўнг логопед "
            "назоратида аниқ «а!» товуши билан қўйиб юборинг. Бош айланиши ёки томоқ зўриқишида тўхтатинг."
        ),
    },
    "NEURO_SCI_RESP_INCENT_001": _make_smi_cue_4l("briefly as instructed", "короткую паузу по инструкции", "koʻrsatilgan qisqa", "кўрсатилган қисқа"),
    "V1259_ICU_060": _make_smi_cue_4l("3–5 seconds", "3–5 секунд", "3–5 soniya", "3–5 сония"),
    "V1259_PULM_115": _make_smi_cue_4l("3–5 seconds", "3–5 секунд", "3–5 soniya", "3–5 сония"),
    "V1259_SCI_019": _make_smi_cue_4l("3–5 seconds", "3–5 секунд", "3–5 soniya", "3–5 сония"),
    "V1259_W11_PULM_098": _make_smi_cue_4l("3–5 seconds", "3–5 секунд", "3–5 soniya", "3–5 сония"),
    "V1259_W13_ONC_044": _make_smi_cue_4l("3–5 seconds", "3–5 секунд", "3–5 soniya", "3–5 сония"),
    "V1259_W13_METAB_104": _make_smi_cue_4l("3 seconds", "3 секунды", "3 soniya", "3 сония"),
    "V1259_CARD_074": _make_costal_pause_cue_4l("2 seconds", "2 секунды", "2 soniya", "2 сония"),
    "V1259_CARD_143": _make_costal_pause_cue_4l("2 seconds", "2 секунды", "2 soniya", "2 сония"),
    "V1259_W11_PULM_099": _make_costal_pause_cue_4l("2 seconds", "2 секунды", "2 soniya", "2 сония"),
    "V1259_W12_GERI_216": _make_costal_pause_cue_4l("2 seconds", "2 секунды", "2 soniya", "2 сония"),
    "V1259_W13_LYMPH_043": _make_costal_pause_cue_4l("2 seconds", "2 секунды", "2 soniya", "2 сония"),
    "V1259_W13_ONC_043": _make_costal_pause_cue_4l("3 seconds", "3 секунды", "3 soniya", "3 сония"),
    "V1259_W13_RHEUM_066": _make_costal_pause_cue_4l("3 seconds", "3 секунды", "3 soniya", "3 сония"),
}


# =============================================================================
# 7. Source-Aware 4-Language Frequency AST Composer (Zero Qualifier Dropping!)
# =============================================================================

_QUALIFIER_MAP_4L: dict[str, tuple[str, str, str]] = {
    "alfredson": ("протокол Альфредсона", "Alfredson protokoli", "Альфредсон протоколи"),
    "hsr": ("HSR", "HSR", "HSR"),
    "non-consecutive days": ("не подряд", "ketma-ket boʻlmagan kunlarda", "кетма-кет бўлмаган кунларда"),
    "non consecutive days": ("не подряд", "ketma-ket boʻlmagan kunlarda", "кетма-кет бўлмаган кунларда"),
    "supervised": ("под наблюдением", "nazorat ostida", "назорат остида"),
    "home": ("дома", "uyda", "уйда"),
    "aerobic": ("аэробная", "aerob", "аэроб"),
    "resistance": ("силовая", "kuch", "куч"),
    "as tolerated": ("по переносимости", "bardoshlilikka qarab", "бардошлиликка қараб"),
    "while awake": ("в период бодрствования", "uygʻoq paytda", "уйғоқ пайтда"),
    "waking hours": ("в период бодрствования", "uygʻoq paytda", "уйғоқ пайтда"),
}


def _split_top_level(text: str, sep_re: re.Pattern[str]) -> list[str]:
    """Split text by regex ONLY outside parentheses."""
    parts: list[str] = []
    depth = 0
    buf: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "(":
            depth += 1
            buf.append(ch)
            i += 1
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
        elif depth == 0:
            m = sep_re.match(text, i)
            if m:
                parts.append("".join(buf).strip())
                buf = []
                i = m.end()
                continue
            buf.append(ch)
            i += 1
        else:
            buf.append(ch)
            i += 1
    if buf:
        parts.append("".join(buf).strip())
    return [p for p in parts if p]


def _translate_paren_qualifier(inner: str) -> tuple[str, str, str] | None:
    s = inner.strip()
    sl = s.lower()
    if sl in _QUALIFIER_MAP_4L:
        return _QUALIFIER_MAP_4L[sl]
    # e.g. "5-7d/wk" or "7 days/week"
    m_wk = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s*(?:d|days|x)\s*/\s*(?:wk|week)", sl)
    if m_wk:
        n = m_wk.group(1).replace(" ", "")
        return (f"{n} дн/нед", f"haftasiga {n} kun", f"ҳафтасига {n} кун")
    # e.g. "1-2 sessions/day", "2-3 brief sessions/day", "1-2 gentle sessions/day"
    m_sd = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s*(?:brief|gentle|calming|supervised|short)?\s*(?:sessions?|bouts?|times?|x)\s*/?\s*(?:day|daily)", sl)
    if m_sd:
        n = m_sd.group(1).replace(" ", "")
        return (f"{n} раз/день", f"kuniga {n} marta", f"кунига {n} марта")
    # e.g. "every 48h"
    m_eh = re.fullmatch(r"every\s+(\d+(?:\s*[-–]\s*\d+)?)\s*(?:h|hr|hrs|hours?)", sl)
    if m_eh:
        n = m_eh.group(1).replace(" ", "")
        return (f"каждые {n} ч", f"har {n} soatda", f"ҳар {n} соатда")
    # e.g. "2 wks" / "2 weeks"
    m_dur = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s*(?:wk|wks|weeks?)", sl)
    if m_dur:
        n = m_dur.group(1).replace(" ", "")
        return (f"{n} нед.", f"{n} hafta", f"{n} ҳафта")
    return None


def _translate_atomic_freq_clause(clause: str) -> tuple[str, str, str, bool]:
    """Translate a single frequency AST leaf clause WITHOUT discarding any suffix or qualifier."""
    s = clause.strip()
    if not s:
        return ("", "", "", True)

    # Extract trailing parenthetical qualifier if present
    paren_q: tuple[str, str, str] | None = None
    m_par = re.match(r"^(.*?)\s*\(([^()]+)\)\s*$", s)
    core = s
    if m_par:
        q_tr = _translate_paren_qualifier(m_par.group(2))
        if q_tr is None:
            # Unknown parenthetical qualifier — do NOT silently discard it!
            return ("", "", "", False)
        core = m_par.group(1).strip()
        paren_q = q_tr

    # Extract optional trailing duration qualifier ("for 12 weeks", "for 8+ weeks", "for 10-14 days")
    dur_q: tuple[str, str, str] | None = None
    m_for = re.match(r"^(.*?)\s+for\s+(\d+(?:\s*[-–]\s*\d+)?\+?)\s*(weeks?|wks?|days?)\s*$", core, re.I)
    if m_for:
        core = m_for.group(1).strip()
        dn = m_for.group(2).replace(" ", "")
        du = m_for.group(3).lower()
        if du.startswith("w"):
            dur_q = (f"в течение {dn} нед.", f"{dn} hafta davomida", f"{dn} ҳафта давомида")
        else:
            dur_q = (f"в течение {dn} дн.", f"{dn} kun davomida", f"{dn} кун давомида")

    cl = core.lower()
    base: tuple[str, str, str] | None = None

    # Exact atomic patterns (strict fullmatch — NEVER drops remaining text!)
    if re.fullmatch(r"(?:as\s+needed|prn|as\s+tolerated|symptom[- ]guided)", cl):
        base = ("по необходимости", "zaruratga koʻra", "заруратга кўра")
    elif re.fullmatch(r"daily\s+(?:workdays|weekdays)|workdays\s+daily|weekdays\s+daily", cl):
        base = ("ежедневно по рабочим дням", "ish kunlari har kuni", "иш кунлари ҳар куни")
    elif re.fullmatch(r"(?:every\s+waking\s+hour|hourly\s+while\s+awake)", cl):
        base = ("каждый час в период бодрствования", "uygʻoq paytda har soatda", "уйғоқ пайтда ҳар соатда")
    elif re.fullmatch(r"(?:every|q)\s*(\d+(?:\s*[-–]\s*\d+)?)\s*(?:h|hr|hrs|hours?)\s+(?:while\s+awake|waking\s+hours?)", cl):
        n = re.search(r"(\d+(?:\s*[-–]\s*\d+)?)", cl).group(1).replace(" ", "")
        base = (f"каждые {n} ч в период бодрствования", f"uygʻoq paytda har {n} soatda", f"уйғоқ пайтда ҳар {n} соатда")
    elif re.fullmatch(r"(?:every|q)\s*(\d+(?:\s*[-–]\s*\d+)?)\s*(?:h|hr|hrs|hours?)\s+daily", cl):
        n = re.search(r"(\d+(?:\s*[-–]\s*\d+)?)", cl).group(1).replace(" ", "")
        base = (f"каждые {n} ч ежедневно", f"har kuni har {n} soatda", f"ҳар куни ҳар {n} соатда")
    elif re.fullmatch(r"(?:every|q)\s*(\d+(?:\s*[-–]\s*\d+)?)\s*(?:h|hr|hrs|hours?)", cl):
        n = re.search(r"(\d+(?:\s*[-–]\s*\d+)?)", cl).group(1).replace(" ", "")
        base = (f"каждые {n} ч", f"har {n} soatda", f"ҳар {n} соатда")
    elif re.fullmatch(r"(?:daily|every\s*day|once\s+daily|1x\s*/?\s*day|daily\s+functional\s+practice)", cl):
        base = ("ежедневно", "har kuni", "ҳар куни")
    elif re.fullmatch(r"twice\s+daily", cl):
        base = ("2 раз/день", "kuniga 2 marta", "кунига 2 марта")
    elif re.fullmatch(r"three\s+times\s+daily", cl):
        base = ("3 раз/день", "kuniga 3 marta", "кунига 3 марта")
    elif re.fullmatch(r"(?:every\s+other\s+day|alternate\s+days)", cl):
        base = ("через день", "kunora", "кунора")
    elif re.fullmatch(r"every\s+(?:therapy\s+)?session", cl):
        base = ("на каждом занятии", "har bir mashgʻulotda", "ҳар бир машғулотда")
    else:
        # Per-day numeric: "2x daily", "1-2x/day", "2-3 sessions/day daily", "3x daily"
        m_d = re.fullmatch(
            r"(\d+(?:\s*[-–]\s*\d+)?)\s*(?:x|times?|sessions?|bouts?)?\s*(?:/\s*day|per\s+day|daily)(?:\s+daily)?",
            cl,
        )
        # Per-week numeric: "3x/week", "2-3x weekly", "5 days/week", "3x weekly supervised", "5x weekly home"
        m_w = re.fullmatch(
            r"(\d+(?:\s*[-–]\s*\d+)?)\s*(?:x|times?|days?|d|sessions?|bouts?)?\s*(?:/\s*(?:week|wk)|per\s+week|weekly)(?:\s+(supervised|home|aerobic|resistance))?",
            cl,
        )
        if m_d:
            n = m_d.group(1).replace(" ", "")
            base = (f"{n} раз/день", f"kuniga {n} marta", f"кунига {n} марта")
        elif m_w:
            n = m_w.group(1).replace(" ", "")
            mod = m_w.group(2)
            base = (f"{n} раз/нед", f"haftasiga {n} marta", f"ҳафтасига {n} марта")
            if mod and mod in _QUALIFIER_MAP_4L:
                mq = _QUALIFIER_MAP_4L[mod]
                base = (f"{base[0]} ({mq[0]})", f"{base[1]} ({mq[1]})", f"{base[2]} ({mq[2]})")

    if base is None:
        return ("", "", "", False)

    ru, ul, uc = base
    if dur_q:
        ru, ul, uc = f"{ru} {dur_q[0]}", f"{ul} {dur_q[1]}", f"{uc} {dur_q[2]}"
    if paren_q:
        ru, ul, uc = f"{ru} ({paren_q[0]})", f"{ul} ({paren_q[1]})", f"{uc} ({paren_q[2]})"
    return (ru, ul, uc, True)


_OR_SEP_RE = re.compile(r"\s+or\s+", re.I)
_PLUS_COMMA_SEP_RE = re.compile(r"\s*(?:\+|,)\s*")


def localize_frequency_ast_v4(d_freq: str) -> tuple[str, str, str, bool]:
    """Source-aware 4-language frequency AST composer.

    - Parses compound alternatives ('or'), additive/comma clauses ('+', ','), and parenthetical qualifiers.
    - Preserves EVERY qualifier (Alfredson/HSR, PRN/as needed, workdays, while awake, non-consecutive days).
    - Fail-closed: if ANY sub-clause cannot be faithfully parsed, returns parsed_ok=False without
      dropping qualifiers or emitting raw English as complete 4-lang.
    """
    raw = str(d_freq or "").strip()
    if not raw:
        return ("по назначению клинициста", "klinitsist tavsiyasiga koʻra", "клиницист тавсиясига кўра", True)

    # First split top-level ' or ' alternatives
    or_parts = _split_top_level(raw, _OR_SEP_RE)
    or_ru, or_ul, or_uc = [], [], []
    for part in or_parts:
        # Within each alternative, split top-level ',' or '+'
        sub_parts = _split_top_level(part, _PLUS_COMMA_SEP_RE)
        s_ru, s_ul, s_uc = [], [], []
        for sp in sub_parts:
            r_t, ul_t, uc_t, ok = _translate_atomic_freq_clause(sp)
            if not ok:
                return (
                    "по индивидуальной схеме клинициста",
                    "klinitsist belgilagan tartibda",
                    "клиницист белгилаган тартибда",
                    False,
                )
            s_ru.append(r_t)
            s_ul.append(ul_t)
            s_uc.append(uc_t)
        joiner = " + " if "+" in part else ", "
        or_ru.append(joiner.join(s_ru))
        or_ul.append(joiner.join(s_ul))
        or_uc.append(joiner.join(s_uc))

    return (" или ".join(or_ru), " yoki ".join(or_ul), " ёки ".join(or_uc), True)


_SETS_UNIT_MAP_V5: dict[str, tuple[str, str, str]] = {
    "set": ("подх.", "yondashuv", "ёндашув"),
    "sets": ("подх.", "yondashuv", "ёндашув"),
    "session": ("сеанс", "seans", "сеанс"),
    "sessions": ("сеансов", "seans", "сеанс"),
    "round": ("раунд", "raund", "раунд"),
    "rounds": ("раундов", "raund", "раунд"),
    "bout": ("подход", "bosqich", "босқич"),
    "bouts": ("подходов", "bosqich", "босқич"),
    "cycle": ("цикл", "sikl", "цикл"),
    "cycles": ("циклов", "sikl", "цикл"),
    "interval": ("интервал", "interval", "интервал"),
    "intervals": ("интервалов", "interval", "интервал"),
    "pass": ("проход", "oʻtish", "ўтиш"),
    "passes": ("проходов", "oʻtish", "ўтиш"),
    "circuit": ("круг", "doira", "доира"),
    "circuits": ("кругов", "doira", "доира"),
    "flight": ("пролет", "zina qismi", "зина қисми"),
    "flights": ("пролетов", "zina qismi", "зина қисми"),
    "superset": ("суперсет", "superset", "суперсет"),
    "supersets": ("суперсетов", "superset", "суперсет"),
    "trial": ("попытка", "urinish", "уриниш"),
    "trials": ("попыток", "urinish", "уриниш"),
    "breaks/day": ("перерывов/день", "kuniga tanaffus", "кунига танаффус"),
    "sessions/day": ("сеансов/день", "kuniga seans", "кунига сеанс"),
    "times/day": ("раз/день", "kuniga marta", "кунига марта"),
}


def localize_sets_ast_v5(d_sets: Any) -> tuple[str, str, str, bool]:
    """Strict fullmatch AST localizer for default_sets — NEVER truncates a trailing suffix."""
    raw = str(d_sets or "").strip()
    if not raw:
        return ("", "", "", True)
    rl = raw.lower()
    if rl == "multiple":
        return ("несколько подх.", "bir nechta yondashuv", "бир нечта ёндашув", True)
    # Pure numeric or range: "3", "1-3"
    m_num = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)", raw)
    if m_num:
        n = m_num.group(1).replace(" ", "")
        return (f"{n} подх.", f"{n} yondashuv", f"{n} ёндашув", True)
    # "3 (pyramid)"
    m_pyr = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s*\(\s*pyramid\s*\)", rl)
    if m_pyr:
        n = m_pyr.group(1).replace(" ", "")
        return (f"{n} подх. (пирамида)", f"{n} yondashuv (piramida)", f"{n} ёндашув (пирамида)", True)
    # Numeric + explicit unit: "3 sets", "1 session", "6-8 breaks/day", "2-3 bouts"
    m_u = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s+([a-z/]+)", rl)
    if m_u and m_u.group(2) in _SETS_UNIT_MAP_V5:
        n = m_u.group(1).replace(" ", "")
        u_ru, u_ul, u_uc = _SETS_UNIT_MAP_V5[m_u.group(2)]
        if m_u.group(2) in ("breaks/day", "sessions/day", "times/day"):
            return (f"{n} {u_ru}", f"{u_ul.split()[0]} {n} {u_ul.split()[1]}", f"{u_uc.split()[0]} {n} {u_uc.split()[1]}", True)
        return (f"{n} {u_ru}", f"{n} {u_ul}", f"{n} {u_uc}", True)
    return ("", "", "", False)


_REPS_UNIT_MAP_V5: dict[str, tuple[str, str, str]] = {
    "seconds": ("с", "s", "с"), "second": ("с", "s", "с"), "sec": ("с", "s", "с"), "secs": ("с", "s", "с"), "s": ("с", "s", "с"),
    "minutes": ("мин", "daq", "дақ"), "minute": ("мин", "daq", "дақ"), "min": ("мин", "daq", "дақ"), "mins": ("мин", "daq", "дақ"),
    "meters": ("м", "m", "м"), "meter": ("м", "m", "м"), "m": ("м", "m", "м"),
    "steps": ("шагов", "qadam", "қадам"), "step": ("шаг", "qadam", "қадам"),
    "breaths": ("вдохов", "nafas", "нафас"), "breath": ("вдох", "nafas", "нафас"),
    "reps": ("повт.", "takror", "такрор"), "rep": ("повт.", "takror", "такрор"), "repetitions": ("повт.", "takror", "такрор"),
    "holds": ("удержаний", "ushlab turish", "ушлаб туриш"), "hold": ("удержание", "ushlab turish", "ушлаб туриш"),
    "bouts": ("подходов", "bosqich", "босқич"), "cycles": ("циклов", "sikl", "цикл"),
    "passes": ("проходов", "oʻtish", "ўтиш"), "items": ("элементов", "element", "элемент"),
    "flights": ("пролетов", "zina qismi", "зина қисми"), "rehearsals": ("повторов", "mashq", "машқ"),
    "transfers": ("пересаживаний", "oʻtkazish", "ўтказиш"), "lifts": ("подъемов", "koʻtarish", "кўтариш"),
    "trials": ("попыток", "urinish", "уриниш"), "rounds": ("раундов", "raund", "раунд"),
    "min session": ("мин (сеанс)", "daq (seans)", "дақ (сеанс)"),
    "min bouts": ("мин (подходами)", "daq (bosqichlar)", "дақ (босқичлар)"),
}

_SCOPE_QUALIFIER_MAP_V5: dict[str, tuple[str, str, str]] = {
    "/side": ("на сторону", "har tomonga", "ҳар томонга"),
    "each side": ("на сторону", "har tomonga", "ҳар томонга"),
    "per side": ("на сторону", "har tomonga", "ҳар томонга"),
    "per leg": ("на ногу", "har oyoqqa", "ҳар оёққа"),
    "each leg": ("на ногу", "har oyoqqa", "ҳар оёққа"),
    "/leg": ("на ногу", "har oyoqqa", "ҳар оёққа"),
    "per arm": ("на руку", "har qoʻlga", "ҳар қўлга"),
    "each arm": ("на руку", "har qoʻlga", "ҳар қўлга"),
    "/arm": ("на руку", "har qoʻlga", "ҳар қўлга"),
    "each direction": ("в каждом направлении", "har yoʻnalishda", "ҳар йўналишда"),
    "per direction": ("в каждом направлении", "har yoʻnalishda", "ҳар йўналишда"),
    "/direction": ("в каждом направлении", "har yoʻnalishda", "ҳар йўналишда"),
    "each joint": ("на каждый сустав", "har boʻgʻimga", "ҳар бўғимга"),
    "per joint": ("на каждый сустав", "har boʻgʻimga", "ҳар бўғимга"),
    "each hand": ("на руку", "har qoʻlga", "ҳар қўлга"),
    "per hand": ("на руку", "har qoʻlga", "ҳар қўлга"),
    "each foot": ("на стопу", "har oyoqqa", "ҳар оёққа"),
    "per foot": ("на стопу", "har oyoqqa", "ҳар оёққа"),
    "each limb": ("на конечность", "har aʼzoga", "ҳар аъзога"),
    "per limb": ("на конечность", "har aʼzoga", "ҳар аъзога"),
    "per condition": ("на условие", "har sharoitda", "ҳар шароитда"),
    "each": ("на каждую сторону/часть", "har biri", "ҳар бири"),
}


def localize_reps_ast_v5(d_reps: Any) -> tuple[str, str, str, bool]:
    """Strict fullmatch AST localizer for default_reps — NEVER prefix-truncates any suffix!"""
    raw = str(d_reps or "").strip()
    if not raw:
        return ("", "", "", True)
    rl = raw.lower()

    # 1. Sequence progression: "12->10->8 progressive", "12->10->8", "6-4-2"
    m_seq = re.fullmatch(r"(\d+(?:\s*(?:->|→)\s*\d+)+)(?:\s+(progressive))?", rl)
    if m_seq:
        seq = re.sub(r"\s*(?:->|→)\s*", "→", m_seq.group(1))
        if m_seq.group(2):
            return (f"{seq} (прогрессивно)", f"{seq} (bosqichma-bosqich)", f"{seq} (босқичма-босқич)", True)
        return (seq, seq, seq, True)
    if re.fullmatch(r"\d+(?:-\d+){2,}", rl):
        return (rl, rl, rl, True)

    # 2. Extract optional trailing scope qualifier ONLY at the end of string
    scope_q: tuple[str, str, str] | None = None
    core = rl
    for q_key in sorted(_SCOPE_QUALIFIER_MAP_V5.keys(), key=len, reverse=True):
        if core.endswith(q_key):
            prefix = core[:-len(q_key)].strip()
            if prefix:
                core = prefix
                scope_q = _SCOPE_QUALIFIER_MAP_V5[q_key]
                break

    # 3. Strict fullmatch on numeric + optional known unit (NO unparsed tail allowed!)
    m_core = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)(?:\s*(min\s+session|min\s+bouts|[a-z]+))?", core)
    if not m_core:
        return ("", "", "", False)
    num = m_core.group(1).replace(" ", "")
    u_raw = re.sub(r"\s+", " ", (m_core.group(2) or "").strip())
    if u_raw:
        if u_raw not in _REPS_UNIT_MAP_V5:
            return ("", "", "", False)
        u_ru, u_ul, u_uc = _REPS_UNIT_MAP_V5[u_raw]
        ru, ul, uc = f"{num} {u_ru}", f"{num} {u_ul}", f"{num} {u_uc}"
    else:
        ru, ul, uc = num, num, num

    if scope_q:
        ru, ul, uc = f"{ru} {scope_q[0]}", f"{ul} {scope_q[1]}", f"{uc} {scope_q[2]}"
    return (ru, ul, uc, True)


_ZERO_HOLD_TOKENS = frozenset({"", "0", "0s", "0 s", "0 sec", "0 seconds", "none", "n/a", "-", "no hold"})


def localize_hold_value_ast_v8(d_hold: Any) -> tuple[str, str, str, str, bool, bool]:
    """Strict fullmatch AST localizer for default_hold returning standalone dimension values (no outer parens).

    Returns (en_val, ru_val, uz_latn_val, uz_cyrl_val, hold_populated, hold_parsed).
    - If d_hold is empty/zero/none -> ('', '', '', '', False, True)
    - If d_hold matches a verified fullmatch AST pattern -> (en, ru, ul, uc, True, True)
    - If d_hold is populated & non-zero but outside verified grammar ->
        (raw, '', '', '', True, False)  # EN preserves exact source; hold_parsed=False triggers marker!
    """
    if d_hold is None:
        return ("", "", "", "", False, True)
    raw = str(d_hold).strip()
    rl = raw.lower()
    if rl in _ZERO_HOLD_TOKENS:
        return ("", "", "", "", False, True)

    def _u(unit_str: str) -> tuple[str, str, str, str]:
        if unit_str.startswith("m"):
            return ("min", "мин", "daq", "дақ")
        return ("s", "с", "s", "с")

    # 1. Upper bound: "up to 2 seconds", "up to 15 s", "<= 5s"
    m_up = re.fullmatch(r"(?:up\s+to|<=)\s*(\d+(?:\s*[-–]\s*\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?)(?:\s+hold)?", rl)
    if m_up:
        n = m_up.group(1).replace(" ", "")
        ue, ur, ul, uc = _u(m_up.group(2))
        return (f"up to {n} {ue}", f"до {n} {ur}", f"{n} {ul} gacha", f"{n} {uc} гача", True, True)

    # 2. Lower bound: "at least 5 seconds", ">= 10s"
    m_lo = re.fullmatch(r"(?:at\s+least|>=)\s*(\d+(?:\s*[-–]\s*\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?)(?:\s+hold)?", rl)
    if m_lo:
        n = m_lo.group(1).replace(" ", "")
        ue, ur, ul, uc = _u(m_lo.group(2))
        return (f"at least {n} {ue}", f"не менее {n} {ur}", f"kamida {n} {ul}", f"камида {n} {uc}", True, True)

    # 3. Exact numeric or range with optional unit & optional "hold"
    m_ex = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?)?(?:\s+hold)?", rl)
    if m_ex:
        n = m_ex.group(1).replace(" ", "")
        if n == "0":
            return ("", "", "", "", False, True)
        ue, ur, ul, uc = _u(m_ex.group(2) or "s")
        return (f"{n} {ue}", f"{n} {ur}", f"{n} {ul}", f"{n} {uc}", True, True)

    # 4. Per-position / per-side hold: "60s/pos", "30-60s/pos", "5s/side", "10s each side"
    m_pos = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s*(s|sec|secs|seconds?|m|min|mins|minutes?)\s*(?:/\s*(pos|position|side)|per\s+(pos|position|side)|each\s+(pos|position|side))", rl)
    if m_pos:
        n = m_pos.group(1).replace(" ", "")
        ue, ur, ul, uc = _u(m_pos.group(2))
        sc = next(g for g in (m_pos.group(3), m_pos.group(4), m_pos.group(5)) if g)
        if sc.startswith("pos"):
            return (f"{n} {ue}/pos", f"{n} {ur} на положение", f"har holatda {n} {ul}", f"ҳар ҳолатда {n} {uc}", True, True)
        return (f"{n} {ue}/side", f"{n} {ur} на сторону", f"har tomonga {n} {ul}", f"ҳар томонга {n} {uc}", True, True)

    # 5. Peak / top pause: "2s top", "2-3s at top"
    m_top = re.fullmatch(r"(\d+(?:\s*[-–]\s*\d+)?)\s*(s|sec|secs|seconds?)\s*(?:at\s+)?top", rl)
    if m_top:
        n = m_top.group(1).replace(" ", "")
        return (f"{n} s at top", f"{n} с в верхней точке", f"yuqori nuqtada {n} s", f"юқори нуқтада {n} с", True, True)

    # 6. Qualitative brief pause: "brief", "brief pause", "brief hold", "briefly"
    if re.fullmatch(r"brief(?:\s+(?:pause|hold))?|briefly", rl):
        return ("brief hold", "короткая пауза", "qisqa ushlab turish", "қисқа ушлаб туриш", True, True)

    # Fail-closed: preserve exact source in EN, mark hold_parsed=False so explicit marker is ALWAYS emitted!
    return (raw, "", "", "", True, False)


def localize_hold_ast_v6(d_hold: Any) -> tuple[str, str, str, str, bool, bool]:
    """Backward-compatible wrapper returning parenthesized hold clauses."""
    en, ru, ul, uc, pop, ok = localize_hold_value_ast_v8(d_hold)
    if not pop:
        return ("", "", "", "", False, True)
    if not ok:
        return (f" (hold: {en})", "", "", "", True, False)
    if en == "brief hold":
        return (" (brief hold)", " (короткая пауза)", " (qisqa ushlab turish)", " (қисқа ушлаб туриш)", True, True)
    return (f" (hold {en})", f" (удержание {ru})", f" (ushlab turish {ul})", f" (ушлаб туриш {uc})", True, True)


# Keep backward-compatible alias for external probes importing format_hold_clause_v4
def format_hold_clause_v4(d_hold: Any) -> tuple[str, str, str, str]:
    en, ru, ul, uc, _, ok = localize_hold_ast_v6(d_hold)
    return (en, ru, ul, uc) if ok else ("", "", "", "")


_SCALE_LABELS: dict[str, str] = {
    "borg_6_20": "Borg 6-20",
    "borg_cr10": "Borg CR10",
    "rpe_0_10": "RPE 0-10",
    "omni_0_10": "OMNI 0-10",
}

_SCALE_DENOMINATORS: dict[str, int] = {
    "borg_6_20": 20,
    "borg_cr10": 10,
    "rpe_0_10": 10,
    "omni_0_10": 10,
}


def _fmt_num_exact(val: int | float) -> str:
    """Format numeric value preserving exact decimal digits without int coercion."""
    if isinstance(val, int) and not isinstance(val, bool):
        return str(val)
    if isinstance(val, float):
        return str(int(val)) if val.is_integer() else f"{val:g}"
    return str(val)


def format_authorized_rpe_4l(rpe_authority: dict[str, Any]) -> dict[str, str]:
    """Render an independently source-authorized exertion target preserving exact scale, digits, comparison, and qualifiers."""
    scale = str(rpe_authority["scale"])
    label = _SCALE_LABELS[scale]
    denom = _SCALE_DENOMINATORS[scale]
    comp = str(rpe_authority.get("comparison") or "<=")
    val = rpe_authority["value"]
    qualifier = str(rpe_authority.get("qualifier") or "").strip()

    if isinstance(val, (list, tuple)) and len(val) == 2:
        num_expr = f"{_fmt_num_exact(val[0])}-{_fmt_num_exact(val[1])}/{denom}"
        if comp in ("<=", "<"):
            core = f"{label} {comp} {num_expr}"
        else:
            core = f"{label} {num_expr}"
    else:
        num_expr = f"{_fmt_num_exact(val)}/{denom}"
        core = f"{label} {comp} {num_expr}" if comp in ("<=", "<", "=") else f"{label} {num_expr}"

    q_suffix = f" ({qualifier})" if qualifier else ""
    return {
        "en": f"Source-authorized exertion target ({core}{q_suffix})",
        "ru": f"Подтвержденный источником целевой уровень нагрузки ({core}{q_suffix})",
        "uz-Latn": f"Manba bilan tasdiqlangan yuklama maqsadi ({core}{q_suffix})",
        "uz-Cyrl": f"Манба билан тасдиқланган юклама мақсади ({core}{q_suffix})",
    }


def render_localized_dosage_descriptions_v9(
    d_freq: Any,
    d_sets: Any,
    d_reps: Any,
    d_hold: Any,
    rpe_max: int | float | None = None,
    *,
    is_infant: bool = False,
    is_active_dmd: bool = False,
    is_non_resistance_dmd: bool = False,
    is_behavioral_non_resistance: bool = False,
    rpe_withheld: bool = False,
    rpe_unverified_withheld: bool = False,
    rpe_authority: dict[str, Any] | None = None,
) -> tuple[dict[str, str], dict[str, bool]]:
    """v9 Full-consumption 5-dimension independent-label AST composer with strict scale source authority.

    Universally renders independently labeled recorded source dimensions across all 4 languages
    (Frequency / Sets / Repetitions-Volume / Hold / Intensity).
    NEVER synthesizes cross-field multiplication (' x ') between sets and reps/session duration.
    NEVER fabricates '/20' or numeric Borg caps from an unverified bare scalar rpe_max.
    Preserves exact scale, digits (including decimals), comparison, and qualifiers for independently
    source-authorized exertion targets.
    """
    if is_infant:
        int_en = "Caregiver/clinician behavioral & physiological tolerance (no self-reported adult exertion scale)"
        int_ru = "По поведенческой и физиологической переносимости под контролем специалиста (без взрослой шкалы Борга)"
        int_ul = "Mutaxassis va parvarishlovchi kuzatuvi ostida xulq-atvor va fiziologik bardoshlilik boʻyicha (kattalar Borg shkalasisiz)"
        int_uc = "Мутахассис ва парваришловчи кузатуви остида хулқ-атвор ва физиологик бардошлилик бўйича (катталар Борг шкаласисиз)"
    elif is_non_resistance_dmd:
        int_en = "Clinician-prescribed passive/supported or respiratory-device tolerance (no concentric resistance RPE/OMNI target)"
        int_ru = "По переносимости пассивной/позиционной или дыхательной процедуры (без концентрического RPE/OMNI)"
        int_ul = "Passiv/pozitsion yoki nafas qurilmasi bardoshliligi boʻyicha (konsentrik RPE/OMNI maqsadisiz)"
        int_uc = "Пассив/позицион ёки нафас қурилмаси бардошлилиги бўйича (концентрик RPE/OMNI мақсадисиз)"
    elif is_behavioral_non_resistance:
        int_en = "Symptom-guided behavioral self-management (no resistance exertion target)"
        int_ru = "Симптом-ориентированный поведенческий режим (без силовой шкалы нагрузки)"
        int_ul = "Simptomga yoʻnaltirilgan xulq-atvor rejimi (kuch yuklamasi shkalasisiz)"
        int_uc = "Симптомга йўналтирилган хулқ-атвор режими (куч юкламаси шкаласисиз)"
    elif rpe_withheld:
        int_en = "Clinician-guided intensity (conflicting numeric exertion target withheld pending review)"
        int_ru = "Интенсивность под контролем клинициста (противоречивый числовой порог нагрузки приостановлен до проверки)"
        int_ul = "Klinitsist nazoratidagi intensivlik (ziddiyatli raqamli yuklama chegarasi tekshiruvgacha cheklangan)"
        int_uc = "Клиницист назоратидаги интенсивлик (зиддиятли рақамли юклама чегараси текширувгача чекланган)"
    elif rpe_authority is not None:
        auth_4l = format_authorized_rpe_4l(rpe_authority)
        int_en = auth_4l["en"]
        int_ru = auth_4l["ru"]
        int_ul = auth_4l["uz-Latn"]
        int_uc = auth_4l["uz-Cyrl"]
    elif is_active_dmd:
        int_en = "Strictly submaximal concentric effort per neuromuscular clinician (no eccentric or heavy resistance; unverified numeric exertion cap withheld)"
        int_ru = "Строго субмаксимальная концентрическая нагрузка под контролем невромышечного специалиста (без эксцентрики и тяжелого сопротивления; неподтвержденный числовой порог нагрузки скрыт)"
        int_ul = "Nevromuskulyar mutaxassis nazoratida qatʼiy submaksimal konsentrik yuklama (ekssentrik va ogʻir qarshiliksiz; tasdiqlanmagan raqamli chegara cheklangan)"
        int_uc = "Невромускуляр мутахассис назоратида қатъий субмаксимал концентрик юклама (эксцентрик ва оғир қаршиликсиз; тасдиқланмаган рақамли чегара чекланган)"
    elif rpe_unverified_withheld or rpe_max is not None:
        int_en = "Clinician-guided intensity per source instructions (unverified generated numeric exertion cap withheld)"
        int_ru = "Интенсивность под контролем клинициста согласно исходным инструкциям (неподтвержденный сгенерированный числовой порог нагрузки скрыт)"
        int_ul = "Manba koʻrsatmalariga muvofiq klinitsist nazoratidagi intensivlik (tasdiqlanmagan raqamli yuklama chegarasi cheklangan)"
        int_uc = "Манба кўрсатмаларига мувофиқ клиницист назоратидаги интенсивлик (тасдиқланмаган рақамли юклама чегараси чекланган)"
    else:
        int_en = "Clinician-guided symptom-tolerated intensity"
        int_ru = "Интенсивность по переносимости под контролем клинициста"
        int_ul = "Klinitsist nazoratida bardoshlilikka mos intensivlik"
        int_uc = "Клиницист назоратида бардошлиликка мос интенсивлик"

    f_raw = str(d_freq).strip() if d_freq is not None else ""
    f_ru, f_ul, f_uc, freq_ok = localize_frequency_ast_v4(f_raw)
    en_freq = f_raw or "clinician-directed"

    s_raw = str(d_sets).strip() if d_sets is not None else ""
    r_raw = str(d_reps).strip() if d_reps is not None else ""
    s_ru, s_ul, s_uc, sets_ok = localize_sets_ast_v5(s_raw)
    r_ru, r_ul, r_uc, reps_ok = localize_reps_ast_v5(r_raw)
    h_en, h_ru, h_ul, h_uc, hold_pop, hold_ok = localize_hold_value_ast_v8(d_hold)

    fallback_ru = "по индивидуальному протоколу клинициста"
    fallback_ul = "klinitsist protokoli boʻyicha"
    fallback_uc = "клиницист протоколи бўйича"

    en_parts = [f"Frequency: {en_freq}"]
    ru_parts = [f"Частота: {f_ru}"]
    ul_parts = [f"Chastota: {f_ul}"]
    uc_parts = [f"Частота: {f_uc}"]

    if s_raw or r_raw or hold_pop:
        if s_raw:
            en_parts.append(f"Sets: {s_raw}")
            ru_parts.append(f"Подходы: {s_ru if sets_ok else fallback_ru}")
            ul_parts.append(f"Yondashuvlar: {s_ul if sets_ok else fallback_ul}")
            uc_parts.append(f"Ёндашувлар: {s_uc if sets_ok else fallback_uc}")
        if r_raw:
            en_parts.append(f"Repetitions/Volume: {r_raw}")
            ru_parts.append(f"Повторения/Объем: {r_ru if reps_ok else fallback_ru}")
            ul_parts.append(f"Takrorlar/Hajm: {r_ul if reps_ok else fallback_ul}")
            uc_parts.append(f"Такрорлар/Ҳажм: {r_uc if reps_ok else fallback_uc}")
        if hold_pop:
            en_parts.append(f"Hold: {h_en}")
            ru_parts.append(f"Удержание: {h_ru if hold_ok else fallback_ru}")
            ul_parts.append(f"Ushlab turish: {h_ul if hold_ok else fallback_ul}")
            uc_parts.append(f"Ушлаб туриш: {h_uc if hold_ok else fallback_uc}")
    else:
        en_parts.append("Volume: clinician-directed")
        ru_parts.append("Объем: по назначению клинициста")
        ul_parts.append("Hajm: klinitsist tavsiyasiga koʻra")
        uc_parts.append("Ҳажм: клиницист тавсиясига кўра")

    en_parts.append(f"Intensity: {int_en}")
    ru_parts.append(f"Интенсивность: {int_ru}")
    ul_parts.append(f"Intensivlik: {int_ul}")
    uc_parts.append(f"Интенсивлик: {int_uc}")

    accounting = {
        "frequency_populated": bool(f_raw),
        "frequency_parsed": freq_ok,
        "sets_populated": bool(s_raw),
        "sets_parsed": sets_ok,
        "reps_populated": bool(r_raw),
        "reps_parsed": reps_ok,
        "hold_populated": hold_pop,
        "hold_parsed": hold_ok,
        "intensity_populated": (
            rpe_authority is not None
            or rpe_unverified_withheld
            or is_infant
            or is_active_dmd
            or is_non_resistance_dmd
            or is_behavioral_non_resistance
            or rpe_withheld
        ),
        "intensity_parsed": True,
    }
    return (
        {
            "en": "; ".join(en_parts) + ".",
            "ru": "; ".join(ru_parts) + ".",
            "uz-Latn": "; ".join(ul_parts) + ".",
            "uz-Cyrl": "; ".join(uc_parts) + ".",
        },
        accounting,
    )


# Backward-compatible aliases so external probes importing v6/v8 get the v9 scale-safe non-multiplicative composer
render_localized_dosage_descriptions_v8 = render_localized_dosage_descriptions_v9
render_localized_dosage_descriptions_v6 = render_localized_dosage_descriptions_v9


# =============================================================================
# 8. Deep Uzbek Cyrillic Orthography & ALL-CAPS Latin Uzbek Repair
# =============================================================================

_UZ_ALLCAPS_LATIN_TO_CYRL: dict[str, str] = {
    "HECH": "ҲЕЧ", "QACHON": "ҚАЧОН", "FAQAT": "ФАҚАТ", "XUDDI": "ХУДДИ", "SHU": "ШУ",
    "IKKALA": "ИККАЛА", "DARHOL": "ДАРҲОЛ", "YOKI": "ЁКИ", "VA": "ВА", "BIR": "БИР",
    "ASLO": "АСЛО", "ALBATTA": "АЛБАТТА", "MAJBURIY": "МАЖБУРИЙ", "QILMANG": "ҚИЛМАНГ",
    "MUMKIN": "МУМКИН", "EMAS": "ЭМАС", "TAQIQLANGAN": "ТАҚИҚЛАНГАН", "DIQQAT": "ДИҚҚАТ",
    "MUHIM": "МУҲИМ", "HAR": "ҲАР", "BOSHQA": "БОШҚА", "ORQALI": "ОРҚАЛИ", "BILAN": "БИЛАН",
    "UCHUN": "УЧУН", "NAFAS": "НАФАС", "TOʻXTATING": "ТЎХТАТИНГ", "TO'XTATING": "ТЎХТАТИНГ",
    "OGʻRIQ": "ОҒРИҚ", "OG'RIQ": "ОҒРИҚ", "QATʼIY": "ҚАТЪИЙ", "QAT'IY": "ҚАТЪИЙ",
    "KEYIN": "КЕЙИН", "OLDIN": "ОЛДИН", "SOʻNG": "СЎНГ", "SEKIN": "СЕКИН", "TEZ": "ТЕЗ",
    "CHUQUR": "ЧУҚУР", "KOʻP": "КЎП", "KAM": "КАМ", "OYOQ": "ОЁҚ", "QOʻL": "ҚЎЛ",
    "TIZZA": "ТИЗЗА", "BEL": "БЕЛ", "BOSH": "БОШ", "YURAK": "ЮРАК", "DOIM": "ДОИМ",
    "TOʻGʻRI": "ТЎҒРИ", "NOTOʻGʻRI": "НОТЎҒРИ", "QATTIQ": "ҚАТТИҚ", "YUMSHOQ": "ЮМШОҚ",
    "OʻTIRING": "ЎТИРИНГ", "TURING": "ТУРИНГ", "YOTING": "ЁТИНГ", "USHLANG": "УШЛАНГ",
    "BOSMANG": "БОСМАНГ", "BUKMANG": "БУКМАНГ", "KOʻTARMANG": "КЎТАРМАНГ", "BURMANG": "БУРМАНГ",
    "SHOSHILMANG": "ШОШИЛМАНГ",
}

_UZ_ALLCAPS_RE = re.compile(
    r"\b(" + "|".join(re.escape(k) for k in sorted(_UZ_ALLCAPS_LATIN_TO_CYRL, key=len, reverse=True)) + r")\b"
)


def repair_uz_cyrl_deep(txt: str) -> str:
    if not txt:
        return txt
    t = txt
    t = re.sub(r"ё[\u02bb\u02bc'‘’ъ]", "йў", t)
    t = re.sub(r"Ё[\u02bb\u02bc'‘’ъ]", "Йў", t)
    t = re.sub(r"г[\u02bb\u02bc'‘’]", "ғ", t)
    t = re.sub(r"Г[\u02bb\u02bc'‘’]", "Ғ", t)
    t = re.sub(r"о[\u02bb\u02bc'‘’]", "ў", t)
    t = re.sub(r"О[\u02bb\u02bc'‘’]", "Ў", t)
    t = re.sub(r"(\d)\s*°\s*Ц\b", r"\1°C", t)
    t = t.replace("Wатсон", "Ватсон")
    t = _UZ_ALLCAPS_RE.sub(lambda m: _UZ_ALLCAPS_LATIN_TO_CYRL[m.group(1)], t)
    t = re.sub(r"(?<=[\u0400-\u04FF])[\u02bb\u02bc](?=[\u0400-\u04FF])", "ъ", t)
    return t


def repair_all_uz_cyrl_fields(row: dict[str, Any], *, preserve_core_identity: bool = False) -> None:
    if not preserve_core_identity:
        dn = row.get("display_name")
        if isinstance(dn, dict) and isinstance(dn.get("uz-Cyrl"), str):
            dn["uz-Cyrl"] = repair_uz_cyrl_deep(dn["uz-Cyrl"])
        ins = row.get("instructions")
        if isinstance(ins, dict) and isinstance(ins.get("uz-Cyrl"), str):
            ins["uz-Cyrl"] = repair_uz_cyrl_deep(ins["uz-Cyrl"])
    cp = row.get("clinical_profile")
    if not isinstance(cp, dict):
        return
    si = (cp.get("structured_instructions") or {}).get("uz-Cyrl")
    if isinstance(si, dict):
        for k, v in list(si.items()):
            if isinstance(v, str):
                si[k] = repair_uz_cyrl_deep(v)
            elif isinstance(v, list):
                si[k] = [repair_uz_cyrl_deep(x) if isinstance(x, str) else x for x in v]
    sl = ((cp.get("safety") or {}).get("localized") or {}).get("uz-Cyrl")
    if isinstance(sl, dict):
        for k, v in list(sl.items()):
            if isinstance(v, str):
                sl[k] = repair_uz_cyrl_deep(v)
            elif isinstance(v, list):
                sl[k] = [repair_uz_cyrl_deep(x) if isinstance(x, str) else x for x in v]
    lp = (cp.get("progression_regression") or {}).get("localized_progression")
    if isinstance(lp, dict) and isinstance(lp.get("uz-Cyrl"), str):
        lp["uz-Cyrl"] = repair_uz_cyrl_deep(lp["uz-Cyrl"])
    dd = (cp.get("fitt_vp") or {}).get("dosage_descriptions")
    if isinstance(dd, dict) and isinstance(dd.get("uz-Cyrl"), str):
        dd["uz-Cyrl"] = repair_uz_cyrl_deep(dd["uz-Cyrl"])


# =============================================================================
# 9. Full Single-Row Root Reconciliation (v4)
# =============================================================================

def reconcile_row_v4(
    row: dict[str, Any],
    *,
    is_verified_video: bool = False,
    narrative_borg_conflict_ids: frozenset[str] = frozenset(),
    hold_conflict_ids: frozenset[str] = frozenset(),
    pmid_corrections: dict[str, list[dict[str, Any]]] | None = None,
    trusted_authorizations: dict[str, Any] | None = None,
    lineage_bundle: LineageTables | None = None,
    source_revision_ledger: VerifiedSourceRevisionLedger | None = None,
) -> dict[str, Any]:
    if not isinstance(lineage_bundle, LineageTables):
        raise LineageInputError(
            "Explicit verified pinned_lineage.LineageTables is required for reconcile_row_v11; "
            "no directory-depth inference or silent fallback is permitted."
        )
    out = copy.deepcopy(row)
    eid = out["exercise_id"]
    if source_revision_ledger is not None:
        apply_source_revision_ledger_to_row(
            out, source_revision_ledger, phase="pre_reconciliation"
        )
    cp = out.get("clinical_profile") if isinstance(out.get("clinical_profile"), dict) else {}
    fitt = cp.get("fitt_vp") if isinstance(cp.get("fitt_vp"), dict) else {}
    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}
    si = cp.get("structured_instructions") if isinstance(cp.get("structured_instructions"), dict) else {}

    # 1. Governance provenance sync (988 active pending_review rows)
    ep = out.get("evidence_provenance")
    if isinstance(ep, dict) and out.get("governance_tier"):
        if ep.get("governance_tier") != out["governance_tier"]:
            _record_audit(out, "governance_provenance_synced", {"from": ep.get("governance_tier"), "to": out["governance_tier"]})
            ep["governance_tier"] = out["governance_tier"]

    # 2. PMID errata metadata (29 PMIDs / 3,128 active rows) — NLM linked citation policy
    if pmid_corrections and isinstance(ep, dict):
        for src in ep.get("verified_sources") or []:
            if not isinstance(src, dict):
                continue
            pm = str(src.get("pmid") or "").strip()
            if pm in pmid_corrections:
                links = pmid_corrections[pm]
                src["correction_notice_pmids"] = [str(x.get("pmid") or x) if isinstance(x, dict) else str(x) for x in links]
                src["erratum_status"] = "erratum_linked_review_pending"

    # 3. Protected media columns (video_url, thumbnail_url, video_status, video_content_sha256,
    #    video_content_review, video_managed_object_id) are NEVER mutated by data-only remediation
    #    regardless of video_status. Historic unavailable Azure blob URLs (45 active / 55 total)
    #    remain preserved verbatim and reported separately for backend media-association workflow.

    # 4. Full Rest Authority Reconciliation:
    #    (a) 1,141 rest_sec != rest_seconds alias conflicts
    #    (b) 2,254 rest_seconds outside [rest_seconds_min, rest_seconds_max] (e.g. NEURO_BRAIN_BALANCE_SITTING_001 75 vs 30-60)
    if isinstance(dr, dict):
        r_sec = dr.get("rest_sec")
        r_seconds = dr.get("rest_seconds")
        r_min = dr.get("rest_seconds_min")
        r_max = dr.get("rest_seconds_max")
        alias_conflict = (r_sec is not None and r_seconds is not None and r_sec != r_seconds)
        range_conflict = (
            isinstance(r_seconds, (int, float))
            and isinstance(r_min, (int, float))
            and isinstance(r_max, (int, float))
            and (r_seconds < r_min or r_seconds > r_max)
        )
        if alias_conflict or range_conflict:
            reason_parts = []
            if alias_conflict:
                reason_parts.append("rest_sec_vs_rest_seconds_alias_conflict")
            if range_conflict:
                reason_parts.append("rest_seconds_outside_rest_seconds_min_max_range")
            _withhold_authority(out, "rest", {
                "status": "withheld_rest_authority_conflict",
                "source_paths": [
                    "dosage_ranges.rest_sec",
                    "dosage_ranges.rest_seconds",
                    "dosage_ranges.rest_seconds_min",
                    "dosage_ranges.rest_seconds_max",
                    "clinical_profile.fitt_vp.rest_between_sets_s",
                ],
                "original_rest_sec": r_sec,
                "original_rest_seconds": r_seconds,
                "original_rest_seconds_min": r_min,
                "original_rest_seconds_max": r_max,
                "reason": "+".join(reason_parts),
            })
            if "rest_sec" in dr:
                dr["rest_sec"] = None
            if "rest_seconds" in dr:
                dr["rest_seconds"] = None
            if range_conflict:
                dr["rest_seconds_min"] = None
                dr["rest_seconds_max"] = None
            if isinstance(fitt, dict):
                fitt["rest_between_sets_s"] = None

    # 5. Duration-vs-Repetition Scope Preservation (17 rows, e.g. VEST_VOR_X1_HOR_001 '30-90 seconds' vs reps_min=5, reps_max=15)
    #    NEVER widen reps_min/max; preserve duration scope and withhold inapplicable repetition bounds.
    reps_str = str(out.get("default_reps") or "")
    if re.search(r"\b(?:seconds?|secs?|s|minutes?|mins?)\b", reps_str, re.I) and isinstance(dr, dict):
        if isinstance(dr.get("reps_min"), (int, float)) or isinstance(dr.get("reps_max"), (int, float)):
            _withhold_authority(out, "reps_vs_duration_scope", {
                "status": "withheld_unit_scope_mismatch_duration_not_reps",
                "source_paths": ["default_reps", "dosage_ranges.reps_min", "dosage_ranges.reps_max"],
                "default_reps_duration": reps_str,
                "original_reps_min": dr.get("reps_min"),
                "original_reps_max": dr.get("reps_max"),
            })
            dr["reps_min"] = None
            dr["reps_max"] = None

    # 6. Clear "... rest" strings mistakenly stored in default_hold (156 rows)
    dh_raw = str(out.get("default_hold") or "").strip()
    if dh_raw and re.search(r"\brest\b", dh_raw, re.I):
        _record_audit(out, "default_hold_rest_string_cleared", {"original_default_hold": dh_raw})
        out["default_hold"] = None

    # 7. Hold Conflicts — generic factory-origin replay check (v11):
    #    If a historical 1,473-CSV row had NO hold in CSV, AND replaying PR86 build_enrichment_v1259
    #    reproduces the EXACT conflicting default_hold/hold_min/hold_max, AND all 4 raw instruction
    #    locales agree on a single unambiguous hold duration in seconds, resolve the factory conflict
    #    to the source instruction hold without whole-row hold. Otherwise RETAIN the hold conflict!
    resolved_factory_hold_s: int | None = None
    is_active_hold_conflict = False
    if eid in hold_conflict_ids:
        resolved_factory_hold_s = _resolve_factory_generated_hold_conflict_v11(
            out, lineage_bundle=lineage_bundle
        )
        if resolved_factory_hold_s is not None:
            out["default_hold"] = f"{resolved_factory_hold_s} seconds"
            if isinstance(dr, dict):
                dr.pop("hold_min", None)
                dr.pop("hold_max", None)
                dr.pop("hold_sec_min", None)
                dr.pop("hold_sec_max", None)
                dr["hold_seconds"] = resolved_factory_hold_s
        else:
            is_active_hold_conflict = True
            _withhold_authority(out, "hold", {
                "status": "withheld_narrative_default_hold_conflict",
                "source_paths": ["instructions.en", "default_hold", "dosage_ranges.hold_min", "dosage_ranges.hold_max"],
                "original_default_hold": out.get("default_hold"),
                "original_hold_min": dr.get("hold_min"),
                "original_hold_max": dr.get("hold_max"),
                "reason": "explicit_instruction_hold_conflicts_with_structured_default_hold",
            })
            out["default_hold"] = None
            if isinstance(dr, dict):
                dr["hold_min"] = None
                dr["hold_max"] = None
                dr.pop("hold_sec_min", None)
                dr.pop("hold_sec_max", None)

    # 8. FITT bare-number time unit normalization (984 rows; never guess ambiguous units!)
    if isinstance(fitt, dict):
        ft = str(fitt.get("time") or "").strip()
        if re.fullmatch(r"\d+(?:-\d+)?", ft):
            dmin, dmax = dr.get("duration_min"), dr.get("duration_max")
            reps_l = reps_str.lower()
            hold_s = str(out.get("default_hold") or "").strip()
            if hold_s and re.fullmatch(r"\d+(?:-\d+)?\s*(?:s|sec|secs|seconds?)?", hold_s, re.I) and hold_s.split()[0] == ft:
                fitt["time"] = f"{ft} seconds"
            elif isinstance(dmin, (int, float)) and isinstance(dmax, (int, float)) and (ft == f"{int(dmin)}-{int(dmax)}" or ft == str(int(dmin)) or ft == str(int(dmax))):
                fitt["time"] = f"{ft} minutes"
            elif re.search(r"\b(?:min|minutes?)\b", reps_l) and ft in reps_l:
                fitt["time"] = f"{ft} minutes"
            elif re.search(r"\b(?:sec|secs|seconds?)\b", reps_l) and ft in reps_l:
                fitt["time"] = f"{ft} seconds"
            else:
                _withhold_authority(out, "fitt_time", {
                    "status": "withheld_ambiguous_bare_number",
                    "source_paths": ["clinical_profile.fitt_vp.time"],
                    "original_fitt_time": ft,
                })
                fitt["time"] = "clinician-directed duration"

    # 9. Inverted RPE reconciliation (35 active rows) — NEVER invent floor, sort bounds, or assume Borg 6-20!
    if isinstance(dr, dict) and isinstance(dr.get("rpe_min"), (int, float)) and isinstance(dr.get("rpe_max"), (int, float)):
        if dr["rpe_min"] > dr["rpe_max"]:
            _orig_rmin, _orig_rmax = dr["rpe_min"], dr["rpe_max"]
            _record_audit(out, "inverted_rpe_bounds_suppressed", {
                "original_rpe_min": _orig_rmin,
                "original_rpe_max": _orig_rmax,
                "scale": "unverified",
            })
            dr.pop("rpe_min", None)
            _withhold_authority(out, "rpe_min", {
                "status": "withheld_inverted_lower_bound",
                "scope": "dimension_only_exertion_scale",
                "source_paths": ["dosage_ranges.rpe_min", "dosage_ranges.rpe_max"],
            })

    # 10. Narrative Borg-Cap Conflicts — ONLY whole-row hold when an INDEPENDENTLY VERIFIED structured cap
    #     contradicts instructions.en! All 186 active + 3 inactive rows in production had recorded == PR86
    #     SPEC_REST_RPE factory formula (proven by astra rpe-hold-origin.json); once the factory cap is
    #     withheld in Step 17b (dimension-only intensity_exertion), no independent source conflict remains.
    rpe_withheld = False
    verified_rpe_for_conflict = get_verified_rpe_source_authorization(
        out, trusted_authorizations=trusted_authorizations
    )
    ins_en_now = str((out.get("instructions") or {}).get("en") or "")
    if verified_rpe_for_conflict is not None and verified_rpe_for_conflict.get("scale") == "borg_6_20" and ins_en_now:
        v_val = verified_rpe_for_conflict["value"]
        verified_rmax = float(v_val[1] if isinstance(v_val, list) else v_val)
        ins_rpes = [float(m.group(1)) for m in re.finditer(r"\b(?:borg|rpe)[^\d]{0,12}(\d{1,2})(?:\s*[-–]\s*(\d{1,2}))?\s*/\s*20\b", ins_en_now, re.I)]
        ins_rpes += [float(m.group(2)) for m in re.finditer(r"\b(?:borg|rpe)[^\d]{0,12}(\d{1,2})\s*[-–]\s*(\d{1,2})\s*/\s*20\b", ins_en_now, re.I)]
        if any(x > verified_rmax for x in ins_rpes):
            rpe_withheld = True
            _record_audit(out, "verified_rpe_narrative_conflict_withheld", {
                "original_structured_rpe_max": verified_rmax,
                "instruction_rpe_values": ins_rpes,
            })
            _withhold_authority(out, "rpe", {
                "status": "withheld_narrative_borg_cap_conflict",
                "source_paths": ["instructions.en", "dosage_ranges.rpe_max", "clinical_profile.fitt_vp.intensity.rpe_max"],
            })
            if isinstance(dr, dict):
                dr.pop("rpe_min", None)
                dr["rpe_max"] = None
            if isinstance(fitt, dict):
                if isinstance(fitt.get("intensity"), dict):
                    fitt["intensity"]["rpe_max"] = None
                    fitt["intensity"]["perceived_exertion"] = "Clinician-guided exertion (conflicting numeric Borg cap withheld pending review)"
                if isinstance(fitt.get("context_profiles"), list):
                    for ctx in fitt["context_profiles"]:
                        if isinstance(ctx, dict):
                            ctx["rpe_cap"] = None

    # 11. Confirmed Infant cohort — suppress adult RPE everywhere
    is_infant = is_confirmed_infant_row(out)
    if is_infant:
        suppress_infant_self_rating_everywhere(out)

    # 12. Patient-vs-Caregiver Age Disambiguation (e.g. V1259_W14_OT_022 is adult parents practicing infant care!)
    applic = cp.get("applicability") if isinstance(cp.get("applicability"), dict) else {}
    if is_adult_caregiver_practicing_row(out):
        old_ag = applic.get("age_groups")
        if old_ag != ["adult", "older_adult"]:
            _record_audit(out, "caregiver_patient_age_disambiguated", {
                "original_age_groups": old_ag,
                "corrected_age_groups": ["adult", "older_adult"],
                "reason": "exercising_subject_is_adult_parent_caregiver_not_pediatric_patient",
            })
            applic["age_groups"] = ["adult", "older_adult"]

    # 13. DMD & Passive / Positional / Respiratory Equipment separation
    dmd_cls = classify_dmd_and_passive(out)
    if dmd_cls["is_non_resistance_dmd"]:
        if isinstance(fitt, dict):
            if dmd_cls["is_respiratory_bag_lvr"]:
                fitt["type"] = "Assisted respiratory lung-volume recruitment (LVR bag breath-stacking; non-resistance)"
                fitt["tempo"] = "Synchronized clinician/parent-assisted breath stacking (2-3 gentle sequential inhalations, <=40 cmH2O, hold 2-3s)"
            elif dmd_cls["is_aquatic_float"]:
                fitt["type"] = "Supported warm-pool aquatic relaxation & breathing (device/age review required for neck-ring flotation)"
                fitt["tempo"] = "Calm relaxed diaphragmatic breathing with gentle supported floating (no resistance tempo)"
                _withhold_authority(out, "neck_float_device_safety", {
                    "status": "withheld_device_age_clinical_review_required",
                    "source_paths": ["instructions.en"],
                    "reason": "neck_ring_flotation_requires_device_and_age_specific_safety_review",
                })
            elif dmd_cls["is_standing_frame"]:
                fitt["type"] = "Supported standing-device contracture and bone maintenance (DMD; no active resistance)"
                fitt["tempo"] = "Supported standing-frame positioning per neuromuscular team (no active resistance)"
            else:
                fitt["type"] = "Gentle clinician/caregiver-assisted passive ROM (DMD; no active resistance)"
                fitt["tempo"] = "Slow clinician/caregiver-guided passive motion within pain-free range (no active resistance)"
            fitt["intensity"] = {
                "perceived_exertion": "Pain-free passive, positional, or assisted respiratory tolerance (no concentric Borg/OMNI target)",
                "heart_rate_target": "Resting physiological comfort per pediatric neuromuscular team",
                "rpe_max": None,
            }
            if isinstance(fitt.get("context_profiles"), list):
                for ctx in fitt["context_profiles"]:
                    if isinstance(ctx, dict):
                        ctx["rpe_cap"] = None
            if not dmd_cls["is_respiratory_bag_lvr"]:
                fitt["progression"] = PASSIVE_DMD_PROG_4L["en"]
                out["progression_criteria"] = PASSIVE_DMD_PROG_4L["en"]
                pr = cp.get("progression_regression")
                if isinstance(pr, dict):
                    pr["objective_progression_criteria"] = PASSIVE_DMD_PROG_4L["en"]
                    pr["localized_progression"] = dict(PASSIVE_DMD_PROG_4L)
        if isinstance(dr, dict):
            dr.pop("rpe_min", None)
            dr["rpe_max"] = None
        if not dmd_cls["is_respiratory_bag_lvr"]:
            for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                if isinstance(si.get(lg), dict):
                    si[lg]["breathing_and_tempo"] = PASSIVE_BREATH_TEMPO_4L[lg]
        out["precautions"] = [
            p for p in (out.get("precautions") or [])
            if not re.search(r"submaximal effort only.*borg rpe", str(p), re.I)
        ]
    elif dmd_cls["is_dmd"]:
        if isinstance(fitt, dict) and str(fitt.get("type") or "").lower().startswith("progressive resistance"):
            fitt["type"] = "Strictly submaximal concentric functional maintenance (DMD; Birnkrant 2018 — avoid eccentric/high resistance)"
    elif dmd_cls["is_passive"]:
        if isinstance(fitt, dict):
            if str(fitt.get("type") or "").lower().startswith("progressive resistance"):
                fitt["type"] = "Clinician/caregiver-assisted passive range of motion (no active resistance)"
            if re.search(r"concentric|eccentric", str(fitt.get("tempo") or ""), re.I):
                fitt["tempo"] = "Slow clinician/caregiver-guided passive motion within cleared pain-free ROM (no active resistance)"
                for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                    if isinstance(si.get(lg), dict):
                        si[lg]["breathing_and_tempo"] = PASSIVE_BREATH_TEMPO_4L[lg]

    # 14. ME/CFS (PAINV3_025, PAINV3_002, PAINV3_006) vs. Nonspecific RA Fatigue (RA_FATIGUE_PACE_001)
    #     v4 FIX: clear fitt_vp.volume AND every context_profiles[*].{sets, reps} on PAINV3_025 & PAINV3_006!
    is_behavioral_non_resistance = False
    if eid in ("PAINV3_025", "PAINV3_002", "PAINV3_006"):
        out["progression_criteria"] = MECFS_PACING_4L["en"]
        if isinstance(fitt, dict):
            fitt["progression"] = MECFS_PACING_4L["en"]
        pr = cp.get("progression_regression")
        if isinstance(pr, dict):
            pr["objective_progression_criteria"] = MECFS_PACING_4L["en"]
            pr["localized_progression"] = dict(MECFS_PACING_4L)
        precs = [
            p for p in (out.get("precautions") or [])
            if not re.search(r"graded_movement_exposure|progress_by_time_or_quota|\d+%.*(?:week|increase)", str(p), re.I)
        ]
        pem_prec = (
            "NICE NG206 (§§1.11.13–14) / CDC ME/CFS: Do NOT apply fixed incremental quotas or GET. "
            "Monitor for delayed post-exertional malaise (PEM; commonly 12–48 h onset); any adjustment must be "
            "individually agreed within stable energy limits."
        )
        if not any("ng206" in str(p).lower() for p in precs):
            precs.insert(0, pem_prec)
        out["precautions"] = precs

        if eid in ("PAINV3_025", "PAINV3_006"):
            is_behavioral_non_resistance = True
            _withhold_authority(out, "behavioral_non_resistance_dose", {
                "status": "withheld_inapplicable_resistance_template_on_behavioral_intervention",
                "source_paths": [
                    "default_sets", "default_reps", "dosage_ranges.rpe_max",
                    "clinical_profile.fitt_vp.volume", "clinical_profile.fitt_vp.context_profiles",
                ],
                "original_default_sets": out.get("default_sets"),
                "original_default_reps": out.get("default_reps"),
                "original_fitt_volume": fitt.get("volume"),
                "original_rpe_max": dr.get("rpe_max"),
            })
            out["default_sets"] = None
            out["default_reps"] = None
            if eid == "PAINV3_025":
                out["default_hold"] = None
            if isinstance(dr, dict):
                for k in ("sets_min", "sets_max", "reps_min", "reps_max", "hold_min", "hold_max", "rpe_min"):
                    dr.pop(k, None)
                dr["rpe_max"] = None
            if isinstance(fitt, dict):
                fitt["volume"] = None
                fitt["type"] = (
                    "Symptom-contingent energy management / activity planning (non-resistance)"
                    if eid == "PAINV3_025"
                    else "Behavioral sleep hygiene & routine optimization (non-resistance)"
                )
                fitt["tempo"] = "Self-paced daily routine (no resistance tempo)"
                fitt["intensity"] = {
                    "perceived_exertion": "Symptom-guided energy envelope (no resistance Borg RPE target)",
                    "heart_rate_target": "Not applicable to behavioral planning / sleep hygiene",
                    "rpe_max": None,
                }
                if isinstance(fitt.get("context_profiles"), list):
                    for ctx in fitt["context_profiles"]:
                        if isinstance(ctx, dict):
                            ctx["sets"] = None
                            ctx["reps"] = None
                            ctx["rpe_cap"] = None
    elif eid == "RA_FATIGUE_PACE_001":
        out["progression_criteria"] = RA_FATIGUE_PACING_4L["en"]
        if isinstance(fitt, dict):
            fitt["progression"] = RA_FATIGUE_PACING_4L["en"]
        pr = cp.get("progression_regression")
        if isinstance(pr, dict):
            pr["objective_progression_criteria"] = RA_FATIGUE_PACING_4L["en"]
            pr["localized_progression"] = dict(RA_FATIGUE_PACING_4L)
        precs = [
            p for p in (out.get("precautions") or [])
            if not re.search(r"gradual\s+10%\s+increase\s+per\s+week", str(p), re.I)
        ]
        ra_prec = (
            "Adjust duration/activity only via individually agreed clinician-guided steps based on joint flare and fatigue "
            "(avoid fixed weekly percentage quotas; if coexisting PEM is present, reduce activity on delayed worsening)."
        )
        if not any("avoid fixed weekly percentage quotas" in str(p).lower() for p in precs):
            precs.append(ra_prec)
        out["precautions"] = precs

    # 15. Pediatric-Applicable & Unrestricted SCI Autonomic Dysreflexia Upgrade (PVA 2021 Recs 2.1-2.7)
    #     v4 FIX: inspect EXISTING AD-positive pediatric-applicable rows (25 rows incl. WHEESEAT_002),
    #     NOT just absent AD guards!
    iid_sci = f"{eid} {out.get('canonical_name','')} {out.get('applicable_conditions')}".lower()
    is_sci_row = bool(re.search(r"spinal_cord_injury|tetrapleg|quadripleg|_sci_|spincordinju", iid_sci))
    ag_after = [str(x).lower() for x in (applic.get("age_groups") or [])]
    is_ped_applicable = (
        str(out.get("specialty") or "").lower() in ("pediatric", "neonatal_infant")
        or any(x in ("pediatric", "neonatal", "infant", "child", "adolescent") for x in ag_after)
    )
    if is_sci_row:
        precs = list(out.get("precautions") or [])
        safety_blob = json.dumps({
            "precautions": precs,
            "safety": cp.get("safety"),
            "instructions_en": (out.get("instructions") or {}).get("en"),
        }, ensure_ascii=False).lower()
        missing_ad = "autonomic dysreflexia" not in safety_blob
        has_adult_only_20 = any(
            "autonomic dysreflexia" in str(p).lower() and re.search(r"20\s*mmhg", str(p), re.I) and not re.search(r"15\s*mmhg", str(p), re.I)
            for p in precs
        )
        if missing_ad or (is_ped_applicable and has_adult_only_20):
            # Replace old adult-only >=20 mmHg AD line(s) with PVA 2021 age-stratified & silent-AD guard
            new_precs = [
                p for p in precs
                if not ("autonomic dysreflexia" in str(p).lower() and re.search(r"20\s*mmhg", str(p), re.I) and not re.search(r"15\s*mmhg", str(p), re.I))
            ]
            if PVA_2021_AGE_STRATIFIED_AD_GUARD_4L["en"] not in new_precs:
                new_precs.insert(0, PVA_2021_AGE_STRATIFIED_AD_GUARD_4L["en"])
            out["precautions"] = new_precs
            sl = (cp.get("safety") or {}).get("localized")
            if isinstance(sl, dict):
                for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                    if isinstance(sl.get(lg), dict):
                        sc = [
                            s for s in (sl[lg].get("stop_criteria") or [])
                            if not ("dysreflex" in str(s).lower() and re.search(r"20\s*mmhg", str(s), re.I) and not re.search(r"15\s*mmhg", str(s), re.I))
                        ]
                        if PVA_2021_AGE_STRATIFIED_AD_GUARD_4L[lg] not in sc:
                            sc.insert(0, PVA_2021_AGE_STRATIFIED_AD_GUARD_4L[lg])
                        sl[lg]["stop_criteria"] = sc

    # 16. Preserved 15 Maneuver-Specific Breath-Hold Cues (independently confirmed faithful)
    if eid in EXACT_BREATH_HOLD_CUES_4L:
        cue_4l = EXACT_BREATH_HOLD_CUES_4L[eid]
        for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            if isinstance(si.get(lg), dict):
                si[lg]["breathing_and_tempo"] = cue_4l[lg]

    # 17. Equipment Q08 (equipment_materials -> equipment_needed)
    eq_mat = [str(x).strip() for x in (out.get("equipment_materials") or []) if str(x).strip() and str(x).strip().lower() != "none"]
    eq_need = [str(x).strip() for x in (out.get("equipment_needed") or []) if str(x).strip()]
    if eq_mat:
        eq_need_l = {x.lower() for x in eq_need}
        missing = [m for m in eq_mat if m.lower() not in eq_need_l]
        if missing:
            out["equipment_needed"] = [x for x in eq_need if x.lower() != "none"] + missing

    # 17b. V10 Source-Wide Durable Source-Authority Reconciliation:
    #      (a) Formula-origin context_profiles -> audit-only history + context_profile_dosing
    #      (b) ALL factory fitt_vp.intensity members (heart_rate_target, perceived_exertion, rpe_max)
    #          across standard + qualitative + DMD + neonatal + behavioral branches -> audit-only + intensity_exertion
    #      (c) Factory fitt_vp modality/template attributes (type, tempo, volume, rest_between_reps_s,
    #          rest_between_sets_s, formula rest_seconds, non-maneuver tempo suffix) -> audit-only + fitt_modality_template
    #      (d) Unmistakable PR86 bulk-filler default_frequency / default_hold -> audit-only + factory_default_filler
    #      (e) Generic modality progression locales & factory EN fallback -> audit-only + progression_localization/progression_fallback
    reconcile_context_profiles_v9(out, trusted_authorizations=trusted_authorizations)
    rpe_authority, rpe_unverified_withheld = reconcile_intensity_source_authority_v10(
        out,
        is_infant=is_infant,
        is_non_resistance_dmd=dmd_cls["is_non_resistance_dmd"],
        is_active_dmd=(dmd_cls["is_dmd"] and not dmd_cls["is_non_resistance_dmd"]),
        is_behavioral_non_resistance=is_behavioral_non_resistance,
        rpe_conflict_held=rpe_withheld,
        trusted_authorizations=trusted_authorizations,
    )
    reconcile_fitt_modality_template_v10(
        out,
        is_exact_maneuver_hold=(eid in EXACT_BREATH_HOLD_CUES_4L),
        trusted_authorizations=trusted_authorizations,
    )
    v5_quantities_withheld = reconcile_csv_quantity_lineage_v11(
        out,
        lineage_bundle=lineage_bundle,
        is_hold_conflict=is_active_hold_conflict,
        resolved_factory_hold_s=resolved_factory_hold_s,
        is_behavioral_non_resistance=is_behavioral_non_resistance,
        trusted_authorizations=trusted_authorizations,
    )
    if not v5_quantities_withheld:
        reconcile_factory_default_filler_v10(out, trusted_authorizations=trusted_authorizations)
    _v12_post_res = None
    if source_revision_ledger is not None:
        _v12_post_res = apply_source_revision_ledger_to_row(
            out, source_revision_ledger, phase="post_reconciliation"
        )
    sync_derived_fitt_aliases_v11(out, v5_quantities_withheld=v5_quantities_withheld)
    reconcile_progression_locales_v9(out, trusted_authorizations=trusted_authorizations)

    # 18. Rebuild dosage_descriptions using full-consumption 5-dimension AST composer (v9 scale-safe)
    #     Skip when unproven v5 bulk quantities were withheld (no regenerated dosage_descriptions!).
    if isinstance(fitt, dict) and "dosage_descriptions" in fitt and not v5_quantities_withheld:
        dd_4l, acc = render_localized_dosage_descriptions_v9(
            out.get("default_frequency"),
            out.get("default_sets"),
            out.get("default_reps"),
            out.get("default_hold"),
            None,
            is_infant=is_infant,
            is_active_dmd=(dmd_cls["is_dmd"] and not dmd_cls["is_non_resistance_dmd"]),
            is_non_resistance_dmd=dmd_cls["is_non_resistance_dmd"],
            is_behavioral_non_resistance=is_behavioral_non_resistance,
            rpe_withheld=rpe_withheld,
            rpe_unverified_withheld=rpe_unverified_withheld,
            rpe_authority=rpe_authority,
        )
        fitt["dosage_descriptions"] = dd_4l
        if acc["frequency_populated"] and not acc["frequency_parsed"]:
            _withhold_authority(out, "frequency_localization", {
                "status": "withheld_unparsed_complex_frequency_prose",
                "scope": "dimension_only_display_localization",
                "source_paths": ["default_frequency", "clinical_profile.fitt_vp.dosage_descriptions"],
                "original_default_frequency": out.get("default_frequency"),
            })
        if (
            (acc["sets_populated"] and not acc["sets_parsed"])
            or (acc["reps_populated"] and not acc["reps_parsed"])
            or (acc["hold_populated"] and not acc["hold_parsed"])
        ):
            _withhold_authority(out, "volume_localization", {
                "status": "withheld_unparsed_complex_volume_prose",
                "scope": "dimension_only_display_localization",
                "source_paths": ["default_sets", "default_reps", "default_hold", "clinical_profile.fitt_vp.dosage_descriptions"],
                "original_default_sets": out.get("default_sets"),
                "original_default_reps": out.get("default_reps"),
                "original_default_hold": out.get("default_hold"),
                "sets_parsed": acc["sets_parsed"],
                "reps_parsed": acc["reps_parsed"],
                "hold_parsed": acc["hold_parsed"],
            })

    # 19. Sync truncated instructions.uz with instructions.uz-Latn (non-verified only; 26 rows)
    ins = out.get("instructions")
    if not is_verified_video and isinstance(ins, dict):
        uz = ins.get("uz")
        uzl = ins.get("uz-Latn")
        if isinstance(uz, str) and isinstance(uzl, str) and uzl.strip() and len(uz.strip()) < len(uzl.strip()) * 0.85:
            ins["uz"] = uzl

    # 20. Deep Uzbek Cyrillic repair across ALL uz-Cyrl fields
    repair_all_uz_cyrl_fields(out, preserve_core_identity=is_verified_video)

    # 21. V12 zero-leak assertion on applied source-revision ledger entries
    if (
        source_revision_ledger is not None
        and _v12_post_res is not None
        and _v12_post_res.get("status") == AUTHORIZED_RETIREMENT_STATUS
    ):
        entry = source_revision_ledger.entries_by_id.get(eid)
        if entry is not None:
            for p_tuple, text_val in walk_model_accessible_strings(out):
                for sp in entry.explicitly_retired_spans:
                    if sp in text_val:
                        raise SourceRevisionInputError(
                            f"Superseded span {sp!r} leaked after V12 reconciliation "
                            f"on {eid} at path={p_tuple!r}: {text_val!r}"
                        )
    return out


# =============================================================================
# 10. V9 Durable Source-Authority Reconciliation (Context, Scale/RPE, Progression Locales)
# =============================================================================

_MODALITY_PROG_TRIPLET_CACHE: dict[tuple[str, str, str], tuple[str, str]] | None = None
_MODALITY_PROG_PER_LOCALE_CACHE: dict[str, set[str]] | None = None

_DISALLOWED_SOURCE_REFS: frozenset[str] = frozenset({
    "",
    "auto_approved",
    "auto",
    "pmid_only",
    "narrative_agreement",
    "specialty_lookup",
    "pr86_factory",
})


def _get_modality_progression_tables() -> tuple[dict[tuple[str, str, str], tuple[str, str]], dict[str, set[str]]]:
    """Load exact MODALITY_RULES progression templates from clinical_ontology_4lang."""
    global _MODALITY_PROG_TRIPLET_CACHE, _MODALITY_PROG_PER_LOCALE_CACHE
    if _MODALITY_PROG_TRIPLET_CACHE is not None and _MODALITY_PROG_PER_LOCALE_CACHE is not None:
        return _MODALITY_PROG_TRIPLET_CACHE, _MODALITY_PROG_PER_LOCALE_CACHE
    from .legacy_factory import MODALITY_RULES  # local sibling module

    triplets: dict[tuple[str, str, str], tuple[str, str]] = {}
    per_loc: dict[str, set[str]] = {"en": set(), "ru": set(), "uz-Latn": set(), "uz-Cyrl": set()}
    for key, cfg in MODALITY_RULES.items():
        ru = str(cfg.get("progression_ru") or "")
        uzl = str(cfg.get("progression_uzl") or "")
        uzc = str(cfg.get("progression_uzc") or "")
        en = str(cfg.get("progression_en") or "")
        if ru and uzl and uzc:
            triplets[(ru, uzl, uzc)] = (key, en)
        if en:
            per_loc["en"].add(en)
        if ru:
            per_loc["ru"].add(ru)
        if uzl:
            per_loc["uz-Latn"].add(uzl)
        if uzc:
            per_loc["uz-Cyrl"].add(uzc)
    _MODALITY_PROG_TRIPLET_CACHE = triplets
    _MODALITY_PROG_PER_LOCALE_CACHE = per_loc
    return triplets, per_loc


_SCALE_CANONICAL_UNITS: dict[str, str] = {
    "borg_6_20": "/20",
    "borg_cr10": "/10_cr10",
    "rpe_0_10": "/10",
    "omni_0_10": "/10_omni",
}

_CONTEXT_CLINICAL_FIELDS: frozenset[str] = frozenset({
    "sets",
    "reps",
    "duration_min",
    "rpe_cap",
    "supervision",
    "note",
})


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _row_revision_str(row: dict[str, Any]) -> str | None:
    ver = row.get("version")
    if ver is None or str(ver).strip() == "":
        return None
    return str(ver).strip()


def _resolve_trusted_record(
    trusted_authorizations: dict[str, Any] | None,
    domain: str,
    exercise_id: str,
    subkey: str | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Resolve an independently trusted authorization record from an external ledger.

    NEVER trusts inline self-declared booleans or unresolved strings inside the row itself.
    """
    if not isinstance(trusted_authorizations, dict):
        return None, {}
    sources = trusted_authorizations.get("trusted_sources")
    if not isinstance(sources, dict) or not sources:
        return None, {}
    domain_map = (trusted_authorizations.get("records") or {}).get(domain)
    if not isinstance(domain_map, dict):
        return None, sources
    rec = domain_map.get(exercise_id)
    if subkey is not None:
        if not isinstance(rec, dict):
            return None, sources
        rec = rec.get(subkey)
    if not isinstance(rec, dict):
        return None, sources
    return rec, sources


def _is_resolved_trusted_source(source_ref: Any, trusted_sources: dict[str, Any]) -> bool:
    if not isinstance(source_ref, str) or not source_ref.strip():
        return False
    norm = source_ref.strip()
    if norm.lower() in _DISALLOWED_SOURCE_REFS:
        return False
    if re.fullmatch(r"(?:pmid[:\s]*)?\d{5,9}", norm.lower()):
        return False
    meta = trusted_sources.get(norm)
    if not isinstance(meta, dict):
        return False
    # Trusted source entry must carry an independent reviewer/citation attestation digest
    return bool(
        isinstance(meta.get("attestation_sha256"), str)
        and re.fullmatch(r"[0-9a-f]{64}", meta["attestation_sha256"])
        and isinstance(meta.get("citation"), str)
        and meta["citation"].strip()
    )


def is_verified_context_entry_authority(
    row: dict[str, Any],
    ctx: dict[str, Any],
    *,
    trusted_authorizations: dict[str, Any] | None = None,
) -> bool:
    """Return True ONLY when a context profile entry resolves against an independently trusted
    evidence ledger with exact exercise_id, revision, phase, population, source_ref, and COMPLETE
    populated-field + value digest binding.

    Self-declared inline `ctx['source_authorization']` is NEVER trusted.
    Partial `authorized_fields` (e.g. approving only 'sets' while 'reps' or 'duration_min' is populated)
    is strictly rejected.
    """
    eid = row.get("exercise_id")
    rev = _row_revision_str(row)
    phase = ctx.get("context")
    if not isinstance(eid, str) or not eid or rev is None or not isinstance(phase, str) or not phase:
        return False
    auth, trusted_sources = _resolve_trusted_record(trusted_authorizations, "context_profiles", eid, phase)
    if auth is None:
        return False
    if auth.get("exercise_id") != eid or str(auth.get("revision") or "").strip() != rev:
        return False
    if auth.get("phase") != phase:
        return False
    if not _is_resolved_trusted_source(auth.get("source_ref"), trusted_sources):
        return False

    # Exact population binding against row clinical_profile.applicability.age_groups
    row_pops = tuple(sorted(
        str(x).strip().lower()
        for x in (((row.get("clinical_profile") or {}).get("applicability") or {}).get("age_groups") or [])
        if str(x).strip()
    ))
    auth_pops = auth.get("population")
    if isinstance(auth_pops, str):
        auth_pop_tuple = (auth_pops.strip().lower(),) if auth_pops.strip() else ()
    elif isinstance(auth_pops, list):
        auth_pop_tuple = tuple(sorted(str(x).strip().lower() for x in auth_pops if str(x).strip()))
    else:
        return False
    if not row_pops or auth_pop_tuple != row_pops:
        return False

    # Every populated clinical prescribing field in ctx MUST be explicitly authorized AND match authorized_values
    fields = auth.get("authorized_fields")
    if not isinstance(fields, list) or not fields or not all(isinstance(f, str) and f in _CONTEXT_CLINICAL_FIELDS for f in fields):
        return False
    auth_field_set = set(fields)
    populated_clinical_fields = {
        k for k in _CONTEXT_CLINICAL_FIELDS
        if k in ctx and ctx[k] is not None and str(ctx[k]).strip() != ""
    }
    if not populated_clinical_fields or not populated_clinical_fields.issubset(auth_field_set):
        return False

    auth_values = auth.get("authorized_values")
    if not isinstance(auth_values, dict):
        return False
    for k in populated_clinical_fields:
        if k not in auth_values or auth_values[k] != ctx[k]:
            return False
    return True


def reconcile_context_profiles_v9(
    out: dict[str, Any],
    *,
    trusted_authorizations: dict[str, Any] | None = None,
) -> None:
    """Move unreviewed formula-origin context_profiles entries to audit-only history.

    Preserves independently source-authorized entries (only if resolved in trusted_authorizations),
    top-level supervision_level, dosage_ranges duration bounds, instructions, safety, stop criteria,
    and progression_criteria.
    Originals go ONLY to clinical_profile.remediation_audit (excluded from model).
    """
    cp = out.get("clinical_profile")
    if not isinstance(cp, dict):
        return
    fitt = cp.get("fitt_vp")
    if not isinstance(fitt, dict):
        return
    ctx_list = fitt.get("context_profiles")
    if not isinstance(ctx_list, list) or not ctx_list:
        return

    authorized: list[dict[str, Any]] = []
    archived: list[dict[str, Any]] = []
    for entry in ctx_list:
        if isinstance(entry, dict) and is_verified_context_entry_authority(
            out, entry, trusted_authorizations=trusted_authorizations
        ):
            authorized.append(entry)
        else:
            archived.append(entry)

    if archived:
        _record_audit(out, "context_profile_formula_origin_archived", {
            "origin": "build_enrichment_v1259:402-431_and_build_remediation_v1260:815-847",
            "archived_count": len(archived),
            "archived_entries": archived,
        })
        fitt["context_profiles"] = authorized
        _withhold_authority(out, "context_profile_dosing", {
            "status": "withheld_formula_origin_context_profiles",
            "scope": "dimension_only_context_profiles",
            "source_paths": ["clinical_profile.fitt_vp.context_profiles"],
        })


def get_verified_rpe_source_authorization(
    row: dict[str, Any],
    *,
    trusted_authorizations: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Resolve explicit independent row/revision/construct/scale/unit/comparison/value/task exertion
    authorization from an independently trusted evidence ledger.

    NEVER trusts inline self-declared booleans, arbitrary unresolved strings, field/narrative
    agreement, PMID existence, or AUTO_APPROVED.
    Pain, dyspnea, and symptom constructs are strictly rejected as exertion scales.
    Never auto-maps unqualified /10 to Borg CR10.
    """
    eid = row.get("exercise_id")
    rev = _row_revision_str(row)
    if not isinstance(eid, str) or not eid or rev is None:
        return None
    auth, trusted_sources = _resolve_trusted_record(trusted_authorizations, "rpe", eid)
    if auth is None:
        return None
    if auth.get("exercise_id") != eid or str(auth.get("revision") or "").strip() != rev:
        return None
    if not _is_resolved_trusted_source(auth.get("source_ref"), trusted_sources):
        return None

    construct = str(auth.get("construct") or "").strip().lower()
    if construct not in ("exertion", "perceived_exertion"):
        return None
    scale = str(auth.get("scale") or "").strip().lower()
    if scale not in _SCALE_LABELS:
        return None
    # Exact canonical unit binding for the declared scale
    unit = str(auth.get("unit") or "").strip()
    if unit != _SCALE_CANONICAL_UNITS[scale]:
        return None

    # Exact task binding to the row's canonical_name and instructions.en digest
    row_task = str(row.get("canonical_name") or "").strip()
    row_ins_en = str((row.get("instructions") or {}).get("en") or "")
    if not row_task or str(auth.get("task") or "").strip() != row_task:
        return None
    if auth.get("instructions_en_sha256") != _sha256_text(row_ins_en):
        return None

    comparison = str(auth.get("comparison") or "").strip()
    if comparison not in ("<=", "<", "=", "range", "range_ceiling"):
        return None

    lo_bound, hi_bound = (6.0, 20.0) if scale == "borg_6_20" else (0.0, 10.0)
    val = auth.get("value")
    if comparison in ("<=", "<", "="):
        # Scalar comparators strictly require a single numeric scalar (REJECTS [lo, hi] lists!)
        if not (isinstance(val, (int, float)) and not isinstance(val, bool)):
            return None
        if not (lo_bound <= float(val) <= hi_bound):
            return None
    else:
        # Range comparators ('range', 'range_ceiling') strictly require a 2-element [lo, hi] pair
        if not (isinstance(val, (list, tuple)) and len(val) == 2):
            return None
        v0, v1 = val
        if not (isinstance(v0, (int, float)) and not isinstance(v0, bool) and isinstance(v1, (int, float)) and not isinstance(v1, bool)):
            return None
        if not (lo_bound <= float(v0) <= float(v1) <= hi_bound):
            return None

    return {
        "exercise_id": eid,
        "revision": rev,
        "construct": construct,
        "scale": scale,
        "value": list(val) if isinstance(val, (list, tuple)) else val,
        "comparison": "<=" if comparison == "range_ceiling" else comparison,
        "unit": unit,
        "task": row_task,
        "qualifier": str(auth.get("qualifier") or "").strip(),
        "source_ref": auth["source_ref"].strip(),
    }


def reconcile_rpe_source_authority_v9(
    out: dict[str, Any],
    *,
    is_infant: bool,
    is_non_resistance_dmd: bool,
    is_active_dmd: bool,
    is_behavioral_non_resistance: bool,
    rpe_conflict_held: bool,
    trusted_authorizations: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """Withhold generated numeric RPE across dosage_ranges, fitt_vp.intensity, and dosage_descriptions
    unless independently source-authorized in trusted_authorizations.

    Existing positive instruction conflicts (rpe narrative conflict), infant_rpe, non_resistance_dmd,
    and behavioral_non_resistance_dose remain untouched.
    Originals go ONLY to clinical_profile.remediation_audit (excluded from model).
    """
    if is_infant or is_non_resistance_dmd or is_behavioral_non_resistance or rpe_conflict_held:
        return None, False

    cp = out.get("clinical_profile") if isinstance(out.get("clinical_profile"), dict) else {}
    fitt = cp.get("fitt_vp") if isinstance(cp.get("fitt_vp"), dict) else {}
    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}
    inten = fitt.get("intensity") if isinstance(fitt.get("intensity"), dict) else {}

    auth = get_verified_rpe_source_authorization(out, trusted_authorizations=trusted_authorizations)
    if auth is not None:
        val = auth["value"]
        scale_tag = _SCALE_LABELS[auth["scale"]]
        if isinstance(dr, dict):
            dr["rpe_scale"] = scale_tag
            if isinstance(val, list):
                dr["rpe_min"] = val[0]
                dr["rpe_max"] = val[1]
            else:
                dr.pop("rpe_min", None)
                dr["rpe_max"] = val
        if isinstance(inten, dict):
            inten["rpe_scale"] = scale_tag
            inten["rpe_max"] = val[1] if isinstance(val, list) else val
            inten["perceived_exertion"] = format_authorized_rpe_4l(auth)["en"]
        return auth, False

    has_generated_numeric_rpe = (
        isinstance(dr.get("rpe_max"), (int, float))
        or isinstance(dr.get("rpe_min"), (int, float))
        or isinstance(inten.get("rpe_max"), (int, float))
        or bool(re.search(r"(?:borg\s*rpe|omni)\s*<=?\s*\d", str(inten.get("perceived_exertion") or ""), re.I))
    )
    if not has_generated_numeric_rpe:
        return None, False

    _record_audit(out, "generated_numeric_rpe_withheld", {
        "origin": "build_remediation_v1260:757-766_799-807",
        "original_dosage_ranges_rpe_min": dr.get("rpe_min"),
        "original_dosage_ranges_rpe_max": dr.get("rpe_max"),
        "original_intensity_rpe_max": inten.get("rpe_max"),
        "original_intensity_perceived_exertion": inten.get("perceived_exertion"),
    })
    if isinstance(dr, dict):
        dr.pop("rpe_min", None)
        dr["rpe_max"] = None
        for alias_k in ("rpe_scale", "intensity_scale", "scale"):
            dr.pop(alias_k, None)
    if isinstance(inten, dict):
        inten["rpe_max"] = None
        if is_active_dmd:
            inten["perceived_exertion"] = (
                "Strictly submaximal concentric effort per neuromuscular clinician "
                "(no eccentric or heavy resistance; unverified generated numeric exertion cap withheld)"
            )
        else:
            inten["perceived_exertion"] = (
                "Clinician-guided intensity per source instructions "
                "(unverified generated numeric exertion cap withheld)"
            )
    _withhold_authority(out, "intensity_exertion", {
        "status": "withheld_unverified_generated_numeric_rpe",
        "scope": "dimension_only_exertion_scale",
        "source_paths": [
            "dosage_ranges.rpe_min",
            "dosage_ranges.rpe_max",
            "clinical_profile.fitt_vp.intensity.rpe_max",
            "clinical_profile.fitt_vp.intensity.perceived_exertion",
            "clinical_profile.fitt_vp.dosage_descriptions",
        ],
    })
    return None, True


def _has_verified_progression_locale_auth(
    row: dict[str, Any],
    locale: str,
    en_text: str,
    *,
    trusted_authorizations: dict[str, Any] | None = None,
) -> bool:
    """Return True ONLY when a locale progression translation resolves against an independently
    trusted evidence ledger for this exact exercise_id, revision, field, locale, EN source digest,
    AND actual target locale text digest.

    Self-declared inline row payloads are NEVER trusted.
    """
    eid = row.get("exercise_id")
    rev = _row_revision_str(row)
    if not isinstance(eid, str) or not eid or rev is None:
        return False
    lp = ((row.get("clinical_profile") or {}).get("progression_regression") or {}).get("localized_progression")
    if not isinstance(lp, dict):
        return False
    target_text = lp.get(locale)
    if not isinstance(target_text, str) or not target_text.strip():
        return False

    auth, trusted_sources = _resolve_trusted_record(
        trusted_authorizations, "localized_progression", eid, locale
    )
    if auth is None:
        return False
    if auth.get("exercise_id") != eid or str(auth.get("revision") or "").strip() != rev:
        return False
    if auth.get("field") != "localized_progression" or auth.get("locale") != locale:
        return False
    if auth.get("source_en_sha256") != _sha256_text(en_text):
        return False
    if auth.get("target_sha256") != _sha256_text(target_text):
        return False
    return _is_resolved_trusted_source(auth.get("source_ref"), trusted_sources)


def reconcile_progression_locales_v9(
    out: dict[str, Any],
    *,
    trusted_authorizations: dict[str, Any] | None = None,
) -> None:
    """Withhold generic MODALITY_RULES progression translations (ru, uz-Latn, uz-Cyrl).

    Retains exercise-specific EN progression in its source location with provenance.
    Classifies EN modality-fallback rows separately from EN-specific rows.
    NEVER copies EN into RU/UZ as though it were a verified translation.
    Originals go ONLY to clinical_profile.remediation_audit (excluded from model).
    """
    cp = out.get("clinical_profile")
    if not isinstance(cp, dict):
        return
    pr = cp.get("progression_regression")
    if not isinstance(pr, dict):
        return
    lp = pr.get("localized_progression")
    if not isinstance(lp, dict):
        return

    triplets, per_loc = _get_modality_progression_tables()
    en_txt = str(lp.get("en") or "")
    ru_txt = lp.get("ru")
    uzl_txt = lp.get("uz-Latn")
    uzc_txt = lp.get("uz-Cyrl")
    trip = (ru_txt, uzl_txt, uzc_txt)

    matched_mod_key: str | None = None
    en_is_modality_fallback = False
    withheld_locales: list[str] = []

    if trip in triplets:
        matched_mod_key, mod_en = triplets[trip]
        en_is_modality_fallback = (en_txt == mod_en)
        for loc in ("ru", "uz-Latn", "uz-Cyrl"):
            if not _has_verified_progression_locale_auth(
                out, loc, en_txt, trusted_authorizations=trusted_authorizations
            ):
                withheld_locales.append(loc)
    else:
        for loc, txt in (("ru", ru_txt), ("uz-Latn", uzl_txt), ("uz-Cyrl", uzc_txt)):
            if isinstance(txt, str) and txt in per_loc[loc]:
                if not _has_verified_progression_locale_auth(
                    out, loc, en_txt, trusted_authorizations=trusted_authorizations
                ):
                    withheld_locales.append(loc)
        if withheld_locales and en_txt in per_loc["en"]:
            en_is_modality_fallback = True

    if withheld_locales:
        archived_locales = {loc: lp.get(loc) for loc in withheld_locales}
        _record_audit(out, "progression_locale_template_withheld", {
            "origin": "build_enrichment_v1259:384-390_clinical_ontology_4lang",
            "matched_modality_template": matched_mod_key,
            "en_is_modality_fallback": en_is_modality_fallback,
            "retained_en_source_sha256": _sha256_text(en_txt),
            "archived_locales": archived_locales,
        })
        for loc in withheld_locales:
            lp[loc] = None

        status = (
            "withheld_modality_fallback_progression_locale"
            if en_is_modality_fallback
            else "withheld_generic_modality_progression_locale"
        )
        _withhold_authority(out, "progression_localization", {
            "status": status,
            "scope": "dimension_only_display_localization",
            "source_paths": [
                f"clinical_profile.progression_regression.localized_progression.{loc}"
                for loc in withheld_locales
            ],
        })

    # Withhold any verbatim PR86 MODALITY_RULES EN fallback string across EXACT proven matching
    # aliases ONLY (progression_criteria, fitt_vp.progression, objective_progression_criteria,
    # localized_progression.en); preserve exercise-specific EN follow-up strings unchanged.
    fitt = cp.get("fitt_vp") if isinstance(cp.get("fitt_vp"), dict) else {}
    cleared_paths: list[str] = []
    archived_en: dict[str, Any] = {}
    en_template_set = per_loc["en"]

    pc_val = out.get("progression_criteria")
    if isinstance(pc_val, str) and pc_val in en_template_set and not _has_verified_progression_locale_auth(
        out, "en", pc_val, trusted_authorizations=trusted_authorizations
    ):
        archived_en["progression_criteria"] = pc_val
        out["progression_criteria"] = None
        cleared_paths.append("progression_criteria")

    fp_val = fitt.get("progression") if isinstance(fitt, dict) else None
    if isinstance(fp_val, str) and fp_val in en_template_set and not _has_verified_progression_locale_auth(
        out, "en", fp_val, trusted_authorizations=trusted_authorizations
    ):
        archived_en["clinical_profile.fitt_vp.progression"] = fp_val
        fitt["progression"] = None
        cleared_paths.append("clinical_profile.fitt_vp.progression")

    opc_val = pr.get("objective_progression_criteria")
    if isinstance(opc_val, str) and opc_val in en_template_set and not _has_verified_progression_locale_auth(
        out, "en", opc_val, trusted_authorizations=trusted_authorizations
    ):
        archived_en["clinical_profile.progression_regression.objective_progression_criteria"] = opc_val
        pr["objective_progression_criteria"] = None
        cleared_paths.append("clinical_profile.progression_regression.objective_progression_criteria")

    lpen_val = lp.get("en")
    if isinstance(lpen_val, str) and lpen_val in en_template_set and not _has_verified_progression_locale_auth(
        out, "en", lpen_val, trusted_authorizations=trusted_authorizations
    ):
        archived_en["clinical_profile.progression_regression.localized_progression.en"] = lpen_val
        lp["en"] = None
        cleared_paths.append("clinical_profile.progression_regression.localized_progression.en")

    if cleared_paths:
        _record_audit(out, "progression_en_modality_fallback_withheld", {
            "origin": "build_enrichment_v1259:910_1003_clinical_ontology_4lang",
            "matched_modality_template": matched_mod_key,
            "archived_en_fields": archived_en,
        })
        _withhold_authority(out, "progression_fallback", {
            "status": "withheld_generated_en_modality_progression_fallback",
            "scope": "dimension_only_progression_authority",
            "source_paths": cleared_paths,
        })


reconcile_row_v9 = reconcile_row_v4


# =============================================================================
# 11. V10 Source-Wide Factory Intensity, FITT Modality & Default Filler Reconciliation
# =============================================================================

_V10_SPEC_REST_RPE_CACHE: dict[str, tuple[int, int, int]] | None = None
_V10_MODALITY_FITT_CACHE: dict[str, set[Any]] | None = None

_V10_UNMISTAKABLE_FACTORY_FREQS: frozenset[str] = frozenset({
    "2-3x/week (non-consecutive days)",
    "1-2x/day, 5-7x/week",
    "1-3x/day, 5-7x/week",
    "Daily or 5x/week",
})

_V10_SAFETY_REST_DELTA: dict[str, int] = {
    "very_low": -5,
    "low": 0,
    "moderate": 10,
    "high": 20,
}

_V10_REMEDIATION_TEMPO_PREFIXES: tuple[str, ...] = (
    "Slow, submaximal concentric",
    "Slow, gentle passive movement",
    "Self-paced educational",
    "Self-paced symptom-contingent practice",
    "Strictly submaximal concentric motion",
    "Synchronized clinician/parent-assisted",
    "Calm relaxed diaphragmatic breathing with gentle supported floating",
    "Supported standing-frame positioning",
    "Slow clinician/caregiver-guided passive motion",
    "Self-paced daily routine",
)

_V10_REMEDIATION_TYPE_PREFIXES: tuple[str, ...] = (
    "Assisted respiratory lung-volume recruitment",
    "Supported warm-pool aquatic relaxation",
    "Supported standing-device contracture",
    "Gentle clinician/caregiver-assisted passive ROM",
    "Strictly submaximal concentric functional maintenance",
    "Clinician/caregiver-assisted passive range of motion",
    "Symptom-contingent energy management",
    "Behavioral sleep hygiene",
)


def _get_v10_factory_tables() -> tuple[dict[str, tuple[int, int, int]], dict[str, set[Any]]]:
    global _V10_SPEC_REST_RPE_CACHE, _V10_MODALITY_FITT_CACHE
    if _V10_SPEC_REST_RPE_CACHE is not None and _V10_MODALITY_FITT_CACHE is not None:
        return _V10_SPEC_REST_RPE_CACHE, _V10_MODALITY_FITT_CACHE
    from .legacy_factory import MODALITY_RULES
    from . import legacy_factory as br1260

    _V10_SPEC_REST_RPE_CACHE = dict(br1260.SPEC_REST_RPE)
    _V10_MODALITY_FITT_CACHE = {
        "types": {cfg["type"] for cfg in MODALITY_RULES.values()},
        "tempos": {cfg["tempo"] for cfg in MODALITY_RULES.values()},
        "rest_reps_s": {cfg["rest_reps_s"] for cfg in MODALITY_RULES.values()},
    }
    return _V10_SPEC_REST_RPE_CACHE, _V10_MODALITY_FITT_CACHE


def reconcile_intensity_source_authority_v10(
    out: dict[str, Any],
    *,
    is_infant: bool,
    is_non_resistance_dmd: bool,
    is_active_dmd: bool,
    is_behavioral_non_resistance: bool,
    rpe_conflict_held: bool,
    trusted_authorizations: dict[str, Any] | None = None,
) -> tuple[dict[str, Any] | None, bool]:
    """V10 source-wide withholding of ALL factory fitt_vp.intensity members (heart_rate_target,
    perceived_exertion, rpe_max) across standard, qualitative, DMD, neonatal, and behavioral
    branches, unless independently resolved in trusted_authorizations.

    Originals go EXCLUSIVELY to clinical_profile.remediation_audit (excluded from model).
    Preserves raw instructions.en, safety, stop_criteria, vital_sign_monitoring, and eligibility.
    """
    cp = out.get("clinical_profile") if isinstance(out.get("clinical_profile"), dict) else {}
    fitt = cp.get("fitt_vp") if isinstance(cp.get("fitt_vp"), dict) else {}
    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}
    inten = fitt.get("intensity") if isinstance(fitt.get("intensity"), dict) else None

    # Special existing-hold branches (infant_rpe, behavioral_non_resistance_dose, genuine verified rpe conflict):
    # STILL strip factory heart_rate_target and perceived_exertion to None so ZERO factory intensity leaks!
    if is_infant or is_behavioral_non_resistance or rpe_conflict_held:
        if isinstance(inten, dict) and (inten.get("heart_rate_target") is not None or inten.get("perceived_exertion") is not None):
            _record_audit(out, "factory_intensity_withheld", {
                "origin": "build_enrichment_v1259:512-516_and_build_remediation_v1260:790-808",
                "original_intensity_heart_rate_target": inten.get("heart_rate_target"),
                "original_intensity_perceived_exertion": inten.get("perceived_exertion"),
                "original_intensity_rpe_max": inten.get("rpe_max"),
            })
            inten["heart_rate_target"] = None
            inten["perceived_exertion"] = None
            inten["rpe_max"] = None
        return None, False

    auth = get_verified_rpe_source_authorization(out, trusted_authorizations=trusted_authorizations)
    if auth is not None:
        # Even when RPE is independently authorized, factory heart_rate_target without independent HR authority is cleared!
        if isinstance(inten, dict) and inten.get("heart_rate_target") is not None:
            _record_audit(out, "factory_heart_rate_target_withheld", {
                "origin": "build_enrichment_v1259:514_and_build_remediation_v1260:794_800_806",
                "original_intensity_heart_rate_target": inten.get("heart_rate_target"),
            })
            inten["heart_rate_target"] = None
        val = auth["value"]
        scale_tag = _SCALE_LABELS[auth["scale"]]
        if isinstance(dr, dict):
            dr["rpe_scale"] = scale_tag
            if isinstance(val, list):
                dr["rpe_min"] = val[0]
                dr["rpe_max"] = val[1]
            else:
                dr.pop("rpe_min", None)
                dr["rpe_max"] = val
        if isinstance(inten, dict):
            inten["rpe_scale"] = scale_tag
            inten["rpe_max"] = val[1] if isinstance(val, list) else val
            inten["perceived_exertion"] = format_authorized_rpe_4l(auth)["en"]
        return auth, False

    has_any_factory_intensity = (
        isinstance(dr.get("rpe_max"), (int, float))
        or isinstance(dr.get("rpe_min"), (int, float))
        or (
            isinstance(inten, dict)
            and (
                inten.get("rpe_max") is not None
                or inten.get("perceived_exertion") is not None
                or inten.get("heart_rate_target") is not None
            )
        )
    )
    if not has_any_factory_intensity:
        return None, False

    _record_audit(out, "factory_intensity_withheld", {
        "origin": "build_enrichment_v1259:512-516_and_build_remediation_v1260:757-766_790-808",
        "original_dosage_ranges_rpe_min": dr.get("rpe_min"),
        "original_dosage_ranges_rpe_max": dr.get("rpe_max"),
        "original_intensity_rpe_max": inten.get("rpe_max") if isinstance(inten, dict) else None,
        "original_intensity_perceived_exertion": inten.get("perceived_exertion") if isinstance(inten, dict) else None,
        "original_intensity_heart_rate_target": inten.get("heart_rate_target") if isinstance(inten, dict) else None,
    })
    if isinstance(dr, dict):
        dr.pop("rpe_min", None)
        dr["rpe_max"] = None
        for alias_k in ("rpe_scale", "intensity_scale", "scale"):
            dr.pop(alias_k, None)
    if isinstance(inten, dict):
        inten["rpe_max"] = None
        inten["perceived_exertion"] = None
        inten["heart_rate_target"] = None

    _withhold_authority(out, "intensity_exertion", {
        "status": "withheld_factory_intensity_targets",
        "scope": "dimension_only_intensity_authority",
        "source_paths": [
            "dosage_ranges.rpe_min",
            "dosage_ranges.rpe_max",
            "clinical_profile.fitt_vp.intensity.rpe_max",
            "clinical_profile.fitt_vp.intensity.perceived_exertion",
            "clinical_profile.fitt_vp.intensity.heart_rate_target",
            "clinical_profile.fitt_vp.dosage_descriptions",
        ],
    })
    return None, True


def reconcile_fitt_modality_template_v10(
    out: dict[str, Any],
    *,
    is_exact_maneuver_hold: bool = False,
    trusted_authorizations: dict[str, Any] | None = None,
) -> None:
    """V10 source-wide withholding of factory-derived fitt_vp modality/template attributes:
    - clinical_profile.fitt_vp.type (build_enrichment_v1259:518 MODALITY_RULES / factory remediation)
    - clinical_profile.fitt_vp.tempo (build_enrichment_v1259:521 MODALITY_RULES / factory remediation)
    - clinical_profile.fitt_vp.volume (build_enrichment_v1259:519 synthesized 'sets x reps')
    - clinical_profile.fitt_vp.rest_between_reps_s (build_enrichment_v1259:522 MODALITY_RULES)
    - clinical_profile.fitt_vp.rest_between_sets_s & dosage_ranges.rest_seconds
      (build_remediation_v1260:768,809 SPEC_REST_RPE specialty+safety formula)
    - Strips appended factory ' Tempo: ...' suffix from structured_instructions.en.breathing_and_tempo
      on non-maneuver rows (preserving all 15 exact maneuver-specific breath-hold cues untouched).
    """
    cp = out.get("clinical_profile")
    if not isinstance(cp, dict):
        return
    fitt = cp.get("fitt_vp")
    if not isinstance(fitt, dict):
        return
    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}
    spec_rest_rpe, mod_tables = _get_v10_factory_tables()

    cleared_paths: list[str] = []
    archived: dict[str, Any] = {}

    f_type = fitt.get("type")
    if isinstance(f_type, str) and (
        f_type in mod_tables["types"] or f_type.startswith(_V10_REMEDIATION_TYPE_PREFIXES)
    ):
        archived["clinical_profile.fitt_vp.type"] = f_type
        fitt["type"] = None
        cleared_paths.append("clinical_profile.fitt_vp.type")

    f_tempo = fitt.get("tempo")
    if isinstance(f_tempo, str) and (
        f_tempo in mod_tables["tempos"] or f_tempo.startswith(_V10_REMEDIATION_TEMPO_PREFIXES)
    ):
        archived["clinical_profile.fitt_vp.tempo"] = f_tempo
        fitt["tempo"] = None
        cleared_paths.append("clinical_profile.fitt_vp.tempo")

    f_vol = fitt.get("volume")
    if isinstance(f_vol, str) and " sets x " in f_vol:
        archived["clinical_profile.fitt_vp.volume"] = f_vol
        fitt["volume"] = None
        cleared_paths.append("clinical_profile.fitt_vp.volume")

    f_rr = fitt.get("rest_between_reps_s")
    if isinstance(f_rr, (int, float)) and not isinstance(f_rr, bool) and f_rr in mod_tables["rest_reps_s"]:
        archived["clinical_profile.fitt_vp.rest_between_reps_s"] = f_rr
        fitt["rest_between_reps_s"] = None
        cleared_paths.append("clinical_profile.fitt_vp.rest_between_reps_s")

    sp = str(out.get("specialty") or "msk").strip().lower()
    safety = str(out.get("safety_level") or "low").strip().lower()
    exp_rest = max(20, spec_rest_rpe.get(sp, (60, 14, 13))[0] + _V10_SAFETY_REST_DELTA.get(safety, 0))
    if fitt.get("rest_between_sets_s") == exp_rest:
        archived["clinical_profile.fitt_vp.rest_between_sets_s"] = fitt["rest_between_sets_s"]
        fitt["rest_between_sets_s"] = None
        cleared_paths.append("clinical_profile.fitt_vp.rest_between_sets_s")
    if isinstance(dr, dict) and dr.get("rest_seconds") == exp_rest:
        archived["dosage_ranges.rest_seconds"] = dr["rest_seconds"]
        dr["rest_seconds"] = None
        cleared_paths.append("dosage_ranges.rest_seconds")

    # Strip factory-appended " Tempo: {mod['tempo']}." suffix from non-maneuver breathing_and_tempo
    if not is_exact_maneuver_hold:
        si_en = (cp.get("structured_instructions") or {}).get("en")
        if isinstance(si_en, dict) and isinstance(si_en.get("breathing_and_tempo"), str):
            bt = si_en["breathing_and_tempo"]
            m_tempo = re.search(r"\s*Tempo:\s*.+$", bt)
            if m_tempo and ("clinical_profile.fitt_vp.tempo" in cleared_paths):
                archived["clinical_profile.structured_instructions.en.breathing_and_tempo"] = bt
                si_en["breathing_and_tempo"] = bt[:m_tempo.start()].strip()

    if cleared_paths:
        _record_audit(out, "factory_fitt_modality_attributes_withheld", {
            "origin": "build_enrichment_v1259:518-523_and_build_remediation_v1260:768_809",
            "archived_fields": archived,
        })
        _withhold_authority(out, "fitt_modality_template", {
            "status": "withheld_factory_fitt_modality_attributes",
            "scope": "dimension_only_fitt_metadata",
            "source_paths": cleared_paths,
        })


def reconcile_factory_default_filler_v10(
    out: dict[str, Any],
    *,
    trusted_authorizations: dict[str, Any] | None = None,
) -> None:
    """V10 source-wide withholding of unmistakable PR86 build_enrichment_v1259:293,335 bulk-filler
    default_frequency and 'up to {hold_max} seconds' default_hold strings.

    Preserves all genuinely typed/raw-sourced defaults and dosage_ranges bounds untouched.
    Originals go EXCLUSIVELY to clinical_profile.remediation_audit.
    """
    cp = out.get("clinical_profile")
    if not isinstance(cp, dict):
        return
    fitt = cp.get("fitt_vp") if isinstance(cp.get("fitt_vp"), dict) else {}
    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}

    cleared_paths: list[str] = []
    archived: dict[str, Any] = {}

    df = str(out.get("default_frequency") or "").strip()
    if df in _V10_UNMISTAKABLE_FACTORY_FREQS:
        archived["default_frequency"] = out["default_frequency"]
        out["default_frequency"] = None
        cleared_paths.append("default_frequency")
        if isinstance(dr, dict) and str(dr.get("frequency") or "").strip() == df:
            archived["dosage_ranges.frequency"] = dr["frequency"]
            dr["frequency"] = None
            cleared_paths.append("dosage_ranges.frequency")
        if isinstance(fitt, dict) and str(fitt.get("frequency") or "").strip() == df:
            archived["clinical_profile.fitt_vp.frequency"] = fitt["frequency"]
            fitt["frequency"] = None
            cleared_paths.append("clinical_profile.fitt_vp.frequency")

    dh = str(out.get("default_hold") or "").strip()
    hmax = dr.get("hold_max") if isinstance(dr, dict) else None
    hmin = dr.get("hold_min") if isinstance(dr, dict) else None
    if (
        isinstance(hmax, (int, float))
        and hmax > 0
        and (hmin is None or hmin == 0)
        and dh == f"up to {int(hmax) if float(hmax).is_integer() else hmax} seconds"
    ):
        archived["default_hold"] = out["default_hold"]
        out["default_hold"] = None
        cleared_paths.append("default_hold")
        if isinstance(fitt, dict) and str(fitt.get("time") or "").strip() == dh:
            archived["clinical_profile.fitt_vp.time"] = fitt["time"]
            fitt["time"] = None
            cleared_paths.append("clinical_profile.fitt_vp.time")

    if cleared_paths:
        _record_audit(out, "factory_default_filler_withheld", {
            "origin": "build_enrichment_v1259:293_335_modality_bulk_filler",
            "archived_fields": archived,
        })
        _withhold_authority(out, "factory_default_filler", {
            "status": "withheld_factory_default_filler",
            "scope": "dimension_only_default_dosage",
            "source_paths": cleared_paths,
        })


from .pinned_lineage import (
    LineageInputError,
    LineageTables,
    PinnedSource,
    load_lineage_tables,
)

PINNED_HISTORICAL_CSV_SHA256 = "26aa2fa37f12b95178ad494d570cbd6e08c93361f399dbd203363a22cd318541"
PINNED_V5_CSV_SHA256 = "f4d4d8e07cc40f09202f15e351299131832cf3f38457ba5859eea749ad507753"

# Content-pinned, independently adjudicated factory-hold resolutions.
# Every entry requires exact exercise_id, exact SHA-256 of ALL 4 archived raw instruction locales,
# exact historical CSV empty-hold lineage, and exact PR86 factory replay match.
# Any single-character drift, negation, qualifier change, or locale mismatch fails closed.
ADJUDICATED_FACTORY_HOLD_RESOLUTIONS: dict[str, dict[str, Any]] = {
    "WRIST_CTS_TENDON_GLIDE_001": {
        "exercise_id": "WRIST_CTS_TENDON_GLIDE_001",
        "instruction_sha256": {
            "en": "68681154fbc820821dd95b0139a36aa6a6040373fb25c0e72c65c3e7e8aa25cc",
            "ru": "8b735ec57bb873e80b5fb2e48d0e9bb4f7d675408d777f4f2cd14e20ecdeada4",
            "uz-Latn": "8bde6d2c6e00f19d4d999778971f914b46b70085325f38321e078eaa10bf5526",
            "uz-Cyrl": "30a01f194ddc0900628a607830d63b2b0c0364fd942bab4c777c322554871fbc",
        },
        "expected_replayed_modality": "mobility_stretch",
        "expected_factory_hold": "15-30 seconds",
        "expected_factory_hold_min": 15,
        "expected_factory_hold_max": 30,
        "restored_hold_seconds": 5,
        "hold_qualifier": "5 seconds per finger position",
        "primary_source": "https://pmc.ncbi.nlm.nih.gov/articles/PMC10035085/",
    },
}


def load_csv_lineage_bundle(
    *,
    historical_csv: Any,
    v5_csv: Any,
    expected_historical_sha256: str = PINNED_HISTORICAL_CSV_SHA256,
    expected_v5_sha256: str = PINNED_V5_CSV_SHA256,
) -> LineageTables:
    """Thin wrapper delegating to pinned_lineage.load_lineage_tables (immutable LineageTables)."""
    from pathlib import Path

    return load_lineage_tables(
        clinical_metadata=PinnedSource(Path(historical_csv), expected_historical_sha256),
        registry_v5=PinnedSource(Path(v5_csv), expected_v5_sha256),
    )


def _is_superseded_historical_csv_value(
    *,
    key: str,
    csv_val: Any,
    hrow: Any,
    out: dict[str, Any],
) -> bool:
    """Return True if an older historical CSV DosageRanges value was deliberately superseded
    by a newer protected clinical revision (e.g. RHEUM_FIBRO_GRADED_001 old 'baseline + 10%
    increment per 1-2 weeks' replaced by '10-30 min' and symptom-contingent 'never automatically').
    """
    key_to_cols = {
        "reps": ("DefaultReps", "default_reps"),
        "sets": ("DefaultSets", "default_sets"),
        "hold_seconds": ("DefaultHold", "default_hold"),
        "frequency": ("DefaultFrequency", "default_frequency"),
    }
    if key in key_to_cols:
        csv_col, row_col = key_to_cols[key]
        old_def = str(hrow.get(csv_col) or "").strip()
        cur_def = str(out.get(row_col) or "").strip()
        if old_def and cur_def and old_def != cur_def:
            return True
    if key == "reps":
        v_s = str(csv_val or "")
        ins_en = str((out.get("instructions") or {}).get("en") or "")
        if re.search(r"%\s*increment|increment\s+per\s+\d+", v_s, re.I) and re.search(
            r"never\s+automatically|only\s+when.{0,40}manageable|symptom[- ]contingent", ins_en, re.I
        ):
            return True
    return False


def reconcile_csv_quantity_lineage_v11(
    out: dict[str, Any],
    *,
    lineage_bundle: LineageTables,
    is_hold_conflict: bool = False,
    resolved_factory_hold_s: int | None = None,
    is_behavioral_non_resistance: bool = False,
    trusted_authorizations: dict[str, Any] | None = None,
) -> bool:
    """Reconcile quantitative dosage_ranges and defaults against explicit pinned PR86 LineageTables."""
    if not isinstance(lineage_bundle, LineageTables):
        raise LineageInputError("Explicit verified pinned_lineage.LineageTables is required.")
    eid = str(out.get("exercise_id") or "")
    hist_by_id = lineage_bundle.historical_by_id
    v5_only_ids = lineage_bundle.v5_only_ids
    h_sha = lineage_bundle.receipts[0].sha256
    v_sha = lineage_bundle.receipts[1].sha256
    cp = out.get("clinical_profile") if isinstance(out.get("clinical_profile"), dict) else {}
    fitt = cp.get("fitt_vp") if isinstance(cp.get("fitt_vp"), dict) else {}
    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}

    # Case 1: 1,473 historical CSV rows
    if eid in hist_by_id:
        hrow = hist_by_id[eid]
        try:
            hist_dr = json.loads(hrow.get("DosageRanges") or "{}")
        except Exception:
            hist_dr = {}
        if isinstance(hist_dr, dict) and hist_dr and isinstance(dr, dict):
            removed_factory_keys: dict[str, Any] = {}
            superseded_csv_keys: dict[str, Any] = {}
            for k in list(dr.keys()):
                if k not in hist_dr:
                    if resolved_factory_hold_s is not None and k == "hold_seconds" and dr.get(k) == resolved_factory_hold_s:
                        continue
                    removed_factory_keys[k] = dr.pop(k)
            for k, v in hist_dr.items():
                if is_hold_conflict and ("hold" in k.lower()):
                    continue
                if _is_superseded_historical_csv_value(key=k, csv_val=v, hrow=hrow, out=out):
                    superseded_csv_keys[k] = v
                    dr.pop(k, None)
                    continue
                if dr.get(k) != v:
                    removed_factory_keys.setdefault(f"overwritten_{k}", dr.get(k))
                    dr[k] = v
            if is_hold_conflict:
                for k in list(dr.keys()):
                    if "hold" in k.lower():
                        dr.pop(k, None)
            if removed_factory_keys:
                _record_audit(out, "factory_widened_dosage_ranges_restored_from_csv_lineage", {
                    "origin": "build_enrichment_v1259:299-308_and_build_remediation_v1260:771-784",
                    "csv_source_sha256": h_sha,
                    "archived_factory_dosage_ranges": removed_factory_keys,
                })
            if superseded_csv_keys:
                _record_audit(out, "superseded_historical_csv_field_not_restored", {
                    "origin": "newer_protected_clinical_guidance_supersedes_old_csv_field",
                    "csv_source_sha256": h_sha,
                    "rejected_superseded_csv_fields": superseded_csv_keys,
                })
        cleared_csv_empty: dict[str, Any] = {}
        for row_col, csv_col in (
            ("default_sets", "DefaultSets"),
            ("default_reps", "DefaultReps"),
            ("default_hold", "DefaultHold"),
            ("default_frequency", "DefaultFrequency"),
        ):
            if row_col == "default_hold" and resolved_factory_hold_s is not None:
                continue
            if not str(hrow.get(csv_col) or "").strip() and out.get(row_col) is not None:
                cleared_csv_empty[row_col] = out[row_col]
                out[row_col] = None
        if cleared_csv_empty:
            _record_audit(out, "factory_filled_empty_csv_defaults_cleared", {
                "origin": "build_enrichment_v1259:293_325-336",
                "csv_source_sha256": h_sha,
                "archived_factory_defaults": cleared_csv_empty,
            })
        if not is_hold_conflict and hrow.get("DefaultHold") == "0" and out.get("default_hold") != "0":
            _record_audit(out, "factory_positive_hold_reverted_to_csv_zero", {
                "original_generated_default_hold": out.get("default_hold"),
            })
            out["default_hold"] = "0"
        return False

    # Case 2: 988 v5-only rows (exercise_registry_v5_2461.csv has ZERO quantitative dose columns)
    if eid in v5_only_ids:
        archived_q = {
            "default_sets": out.get("default_sets"),
            "default_reps": out.get("default_reps"),
            "default_hold": out.get("default_hold"),
            "default_frequency": out.get("default_frequency"),
            "dosage_ranges": copy.deepcopy(dr),
            "fitt_vp_frequency": fitt.get("frequency") if isinstance(fitt, dict) else None,
            "fitt_vp_time": fitt.get("time") if isinstance(fitt, dict) else None,
        }
        _record_audit(out, "unproven_v5_bulk_quantity_withheld", {
            "origin": "exercise_registry_v5_2461.csv_has_no_quantitative_dose_columns",
            "v5_csv_source_sha256": v_sha,
            "archived_quantities": archived_q,
        })
        out["default_sets"] = None
        out["default_reps"] = None
        out["default_hold"] = None
        out["default_frequency"] = None
        if isinstance(dr, dict):
            dr.clear()
        if isinstance(fitt, dict):
            fitt["frequency"] = None
            fitt["time"] = None
            fitt["dosage_descriptions"] = None
        if not is_behavioral_non_resistance:
            _withhold_authority(out, "factory_quantity_lineage", {
                "status": "withheld_unproven_v5_bulk_quantities",
                "scope": "dimension_only_dosage_quantities",
                "source_paths": [
                    "default_sets",
                    "default_reps",
                    "default_hold",
                    "default_frequency",
                    "dosage_ranges",
                    "clinical_profile.fitt_vp.frequency",
                    "clinical_profile.fitt_vp.time",
                    "clinical_profile.fitt_vp.dosage_descriptions",
                ],
            })
        return True

    return False


def sync_derived_fitt_aliases_v11(
    out: dict[str, Any],
    *,
    v5_quantities_withheld: bool = False,
) -> None:
    """Universally rebuild or clear derived fitt_vp.frequency and fitt_vp.time from the
    adjudicated final source fields AFTER hold, CSV lineage, and default-filler reconciliation.
    """
    if v5_quantities_withheld:
        return
    cp = out.get("clinical_profile")
    if not isinstance(cp, dict):
        return
    fitt = cp.get("fitt_vp")
    if not isinstance(fitt, dict):
        return
    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}

    archived_stale: dict[str, Any] = {}

    adj_freq = str(out.get("default_frequency") or dr.get("frequency") or "").strip() or None
    cur_fitt_freq = fitt.get("frequency")
    if cur_fitt_freq != adj_freq:
        if cur_fitt_freq is not None:
            archived_stale["clinical_profile.fitt_vp.frequency"] = cur_fitt_freq
        fitt["frequency"] = adj_freq

    adj_time: str | None = None
    dmin, dmax = dr.get("duration_min"), dr.get("duration_max")
    dmins = dr.get("duration_minutes")
    dh = str(out.get("default_hold") or "").strip()
    dh_nonzero = bool(dh and dh.lower() not in _ZERO_HOLD_TOKENS)

    if isinstance(dmin, (int, float)) and isinstance(dmax, (int, float)) and dmin > 0 and dmax > 0:
        lo_s = _fmt_num_exact(dmin)
        hi_s = _fmt_num_exact(dmax)
        adj_time = f"{lo_s}-{hi_s} min" if lo_s != hi_s else f"{lo_s} min"
    elif isinstance(dmin, (int, float)) and dmin > 0:
        adj_time = f"{_fmt_num_exact(dmin)} min"
    elif isinstance(dmins, (int, float)) and dmins > 0:
        adj_time = f"{_fmt_num_exact(dmins)} min"
    elif isinstance(dmins, str) and dmins.strip():
        adj_time = dmins.strip()
    elif dh_nonzero:
        adj_time = f"{dh} seconds" if re.fullmatch(r"\d+(?:-\d+)?", dh) else dh

    cur_fitt_time = fitt.get("time")
    if cur_fitt_time != adj_time:
        if cur_fitt_time is not None:
            archived_stale["clinical_profile.fitt_vp.time"] = cur_fitt_time
        fitt["time"] = adj_time

    if archived_stale:
        _record_audit(out, "stale_fitt_alias_cleared_from_adjudicated_source", {
            "origin": "build_enrichment_v1259:511_517_stale_derived_fitt_mirror",
            "archived_stale_aliases": archived_stale,
        })


def _resolve_factory_generated_hold_conflict_v11(
    out: dict[str, Any],
    *,
    lineage_bundle: LineageTables,
) -> int | None:
    """Content-pinned, independently adjudicated factory-hold conflict resolution.

    NEVER uses regex extraction on free-text instructions (which fails on negations,
    conditionals, demonstrations, other components, or decimal fractions).
    Resolves ONLY when ALL 5 cryptographic/lineage bindings match exactly:
      1. Explicit verified `pinned_lineage.LineageTables` provided.
      2. Row has an explicit entry in `ADJUDICATED_FACTORY_HOLD_RESOLUTIONS`.
      3. Historical 1,473 CSV has empty `DefaultHold` and NO hold keys in CSV `DosageRanges`.
      4. PR86 factory replay (`classify_modality` -> `MODALITY_RULES`) reproduces the exact
         conflicting `default_hold`, `hold_min`, and `hold_max` recorded on the row.
      5. ALL 4 raw instruction locales (`en`, `ru`, `uz-Latn`, `uz-Cyrl`) match their exact
         content-pinned SHA-256 digests byte-for-byte.
    Any mismatch fails closed and retains the whole-row `hold` conflict.
    """
    if not isinstance(lineage_bundle, LineageTables):
        raise LineageInputError("Explicit verified pinned_lineage.LineageTables is required.")
    eid = str(out.get("exercise_id") or "")
    adjudicated = ADJUDICATED_FACTORY_HOLD_RESOLUTIONS.get(eid)
    if not adjudicated:
        return None

    hrow = lineage_bundle.historical_by_id.get(eid)
    if not hrow:
        return None
    if str(hrow.get("DefaultHold") or "").strip():
        return None
    try:
        hist_dr = json.loads(hrow.get("DosageRanges") or "{}")
    except Exception:
        return None
    if any("hold" in str(k).lower() for k in hist_dr):
        return None

    from .legacy_factory import MODALITY_RULES, classify_modality

    mod_key = classify_modality(out)
    if mod_key != adjudicated["expected_replayed_modality"]:
        return None
    mdr = (MODALITY_RULES.get(mod_key) or {}).get("dosage_ranges") or {}
    hmin, hmax = mdr.get("hold_min"), mdr.get("hold_max")
    if hmin != adjudicated["expected_factory_hold_min"] or hmax != adjudicated["expected_factory_hold_max"]:
        return None
    replayed_hold = f"{int(hmin)}-{int(hmax)} seconds"
    if replayed_hold != adjudicated["expected_factory_hold"]:
        return None

    dr = out.get("dosage_ranges") if isinstance(out.get("dosage_ranges"), dict) else {}
    cur_hold = str(out.get("default_hold") or "").strip()
    if cur_hold != replayed_hold or dr.get("hold_min") != hmin or dr.get("hold_max") != hmax:
        return None

    # Exact byte-for-byte SHA-256 verification of ALL 4 archived raw instruction locales
    ins = out.get("instructions") if isinstance(out.get("instructions"), dict) else {}
    expected_digests = adjudicated["instruction_sha256"]
    for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
        raw_txt = ins.get(lg)
        if not isinstance(raw_txt, str):
            return None
        if _sha256_text(raw_txt) != expected_digests[lg]:
            return None

    sec_val = int(adjudicated["restored_hold_seconds"])
    _record_audit(out, "factory_hold_conflict_resolved_to_source_instruction", {
        "origin": "build_enrichment_v1259:283-338_replayed_factory_hold",
        "csv_source_sha256": lineage_bundle.receipts[0].sha256,
        "replayed_modality": mod_key,
        "replayed_factory_hold": replayed_hold,
        "archived_default_hold": cur_hold,
        "archived_hold_min": dr.get("hold_min"),
        "archived_hold_max": dr.get("hold_max"),
        "restored_source_hold_seconds": sec_val,
        "hold_qualifier": adjudicated["hold_qualifier"],
        "primary_source": adjudicated["primary_source"],
        "verified_instruction_sha256": dict(expected_digests),
    })
    return sec_val


reconcile_csv_quantity_lineage_v10 = reconcile_csv_quantity_lineage_v11
reconcile_row_v10 = reconcile_row_v4
reconcile_row_v11 = reconcile_row_v4


def reconcile_row_v12(
    row: dict[str, Any],
    *,
    is_verified_video: bool = False,
    narrative_borg_conflict_ids: frozenset[str] = frozenset(),
    hold_conflict_ids: frozenset[str] = frozenset(),
    pmid_corrections: dict[str, list[dict[str, Any]]] | None = None,
    trusted_authorizations: dict[str, Any] | None = None,
    lineage_bundle: LineageTables | None = None,
    source_revision_ledger: VerifiedSourceRevisionLedger | None = None,
) -> dict[str, Any]:
    if not isinstance(source_revision_ledger, VerifiedSourceRevisionLedger):
        raise SourceRevisionInputError(
            "Explicit verified VerifiedSourceRevisionLedger is required for reconcile_row_v12; "
            "no ambient ledger discovery or silent fallback is permitted."
        )
    return reconcile_row_v4(
        row,
        is_verified_video=is_verified_video,
        narrative_borg_conflict_ids=narrative_borg_conflict_ids,
        hold_conflict_ids=hold_conflict_ids,
        pmid_corrections=pmid_corrections,
        trusted_authorizations=trusted_authorizations,
        lineage_bundle=lineage_bundle,
        source_revision_ledger=source_revision_ledger,
    )


reconcile_row_v13 = reconcile_row_v12
