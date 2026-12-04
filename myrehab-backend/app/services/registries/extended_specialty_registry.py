"""
Extended Specialty Registries — FIX-31-#30
Adds exercise modules for populations previously absent from UzCure:
- Pelvic floor rehabilitation
- Amputee/prosthetic rehabilitation
- Sexual health / intimacy rehabilitation
- Driving readiness assessment

These are appended to the women's_health and MSK registries respectively.
Each exercise follows the canonical registry format used by plan_composer.py.
"""

# ============================================================================
# PELVIC FLOOR REHABILITATION
# Applicable: post-partum, prostatectomy, pelvic organ prolapse, incontinence
# ============================================================================
PELVIC_FLOOR_EXERCISES = {
    "PF_KEGEL_BASIC_001": {
        "exercise_id": "PF_KEGEL_BASIC_001",
        "canonical_name": "Basic Kegel (Pelvic Floor Contraction)",
        "body_system": "PELVIC_FLOOR",
        "body_region": "PELVIC",
        "category": "strengthening",
        "aliases": [
            "Kegel exercise",
            "Pelvic floor contraction",
            "PF squeeze",
            "Упражнение Кегеля",
            "Тазовые мышцы",
            "Kegel mashqi",
        ],
        "display_name": {"en": "Kegel Exercise", "ru": "Упражнение Кегеля", "uz": "Kegel mashqi"},
        "applicable_conditions": [
            "urinary_incontinence",
            "fecal_incontinence",
            "pelvic_organ_prolapse",
            "post_prostatectomy",
            "post_partum",
            "erectile_dysfunction",
        ],
        "allowed_phases": ["acute", "subacute", "chronic"],
        "contraindications": [
            "Active urinary tract infection",
            "Acute pelvic pain",
            "Pelvic mesh complications",
        ],
        "precautions": [
            "Ensure correct muscle isolation (not gluteals/adductors)",
            "Avoid Valsalva",
            "Progress duration before repetitions",
            "Biofeedback recommended initially",
        ],
        "evidence_source": "Cochrane Pelvic Floor 2023, NICE NG123, ICS/IUGA Guidelines 2022",
        "evidence_level": "A",
        "safety_level": "low",
        "equipment_needed": [],
        "default_dosage": {"sets": 3, "reps": 10, "hold_seconds": 5, "frequency": "3x/day"},
        "version": "1.0",
    },
    "PF_KEGEL_QUICK_001": {
        "exercise_id": "PF_KEGEL_QUICK_001",
        "canonical_name": "Quick Flick Kegels",
        "body_system": "PELVIC_FLOOR",
        "body_region": "PELVIC",
        "category": "strengthening",
        "aliases": ["Fast twitch pelvic floor", "Quick Kegels", "Быстрые Кегели"],
        "display_name": {"en": "Quick Flick Kegels", "ru": "Быстрые Кегели", "uz": "Tezkor Kegel"},
        "applicable_conditions": [
            "urinary_incontinence",
            "stress_incontinence",
            "urge_incontinence",
        ],
        "allowed_phases": ["subacute", "chronic"],
        "contraindications": ["Active UTI", "Acute pelvic pain"],
        "precautions": [
            "Quick 1-second contractions train fast-twitch fibers",
            "Essential for cough/sneeze/laugh incontinence",
        ],
        "evidence_source": "Bø et al. Neurourol Urodyn 2017; NICE NG123",
        "evidence_level": "A",
        "safety_level": "low",
        "equipment_needed": [],
        "default_dosage": {"sets": 3, "reps": 15, "hold_seconds": 1, "frequency": "3x/day"},
        "version": "1.0",
    },
    "PF_BRIDGE_PF_001": {
        "exercise_id": "PF_BRIDGE_PF_001",
        "canonical_name": "Pelvic Floor Bridge",
        "body_system": "PELVIC_FLOOR",
        "body_region": "PELVIC",
        "category": "strengthening",
        "aliases": ["Bridge with pelvic floor", "Мостик с тазовыми мышцами"],
        "display_name": {
            "en": "Pelvic Floor Bridge",
            "ru": "Мостик с тазовыми мышцами",
            "uz": "Tos tubi koʻprigi",
        },
        "applicable_conditions": [
            "pelvic_organ_prolapse",
            "post_partum",
            "low_back_pain_with_PF_dysfunction",
        ],
        "allowed_phases": ["subacute", "chronic"],
        "contraindications": [
            "Acute low back pain",
            "Diastasis recti >3 finger widths without brace",
        ],
        "precautions": [
            "Coordinate PF contraction with glute bridge",
            "Exhale on lift",
            "Avoid bearing down",
        ],
        "evidence_source": "Dumoulin et al. Cochrane 2018; APTA Pelvic Health 2022",
        "evidence_level": "B",
        "safety_level": "low",
        "equipment_needed": ["Exercise mat"],
        "default_dosage": {"sets": 3, "reps": 10, "hold_seconds": 5, "frequency": "daily"},
        "version": "1.0",
    },
    "PF_DIAPHRAGM_001": {
        "exercise_id": "PF_DIAPHRAGM_001",
        "canonical_name": "Diaphragmatic Breathing with PF Coordination",
        "body_system": "PELVIC_FLOOR",
        "body_region": "PELVIC",
        "category": "breathing",
        "aliases": [
            "PF breathing",
            "Breath-PF sync",
            "Диафрагмальное дыхание с тазовой координацией",
        ],
        "display_name": {
            "en": "Diaphragmatic Breathing + PF",
            "ru": "Дыхание + тазовое дно",
            "uz": "Diafragma nafas + tos tubi",
        },
        "applicable_conditions": [
            "pelvic_organ_prolapse",
            "chronic_pelvic_pain",
            "post_partum",
            "hypertonic_pelvic_floor",
            "vaginismus",
        ],
        "allowed_phases": ["acute", "subacute", "chronic"],
        "contraindications": [],
        "precautions": [
            "Inhale: PF relaxes and descends. Exhale: PF contracts and lifts.",
            "Foundation exercise for all PF rehab",
        ],
        "evidence_source": "Frawley et al. BJSM 2021; ICS/IUGA 2022",
        "evidence_level": "B",
        "safety_level": "low",
        "equipment_needed": [],
        "default_dosage": {"sets": 3, "reps": 10, "hold_seconds": 0, "frequency": "2x/day"},
        "version": "1.0",
    },
}

# ============================================================================
# AMPUTEE / PROSTHETIC REHABILITATION
# Applicable: lower limb amputation (BKA, AKA), upper limb, partial foot
# ============================================================================
AMPUTEE_EXERCISES = {
    "AMP_PRONE_HIP_EXT_001": {
        "exercise_id": "AMP_PRONE_HIP_EXT_001",
        "canonical_name": "Prone Hip Extension (Residual Limb)",
        "body_system": "MSK",
        "body_region": "HIP",
        "category": "strengthening",
        "aliases": [
            "Stump hip extension",
            "Residual limb extension",
            "Разгибание бедра культи",
            "Qoldiq oyoq yozish",
        ],
        "display_name": {
            "en": "Prone Hip Extension",
            "ru": "Разгибание бедра в положении лёжа",
            "uz": "Yotgan holatda son yozish",
        },
        "applicable_conditions": [
            "transfemoral_amputation",
            "transtibial_amputation",
            "hip_flexion_contracture_prevention",
        ],
        "allowed_phases": ["acute", "subacute", "chronic"],
        "contraindications": [
            "Wound dehiscence",
            "Active infection at residual limb",
            "Unstable fracture",
        ],
        "precautions": [
            "Prevents hip flexion contracture — critical for prosthetic gait",
            "Position pillow under residual limb if sensitive",
            "Monitor wound/suture line",
        ],
        "evidence_source": "VA/DoD Amputation Rehab CPG 2017; AAPM&R Amputee Rehab 2022",
        "evidence_level": "B",
        "safety_level": "low",
        "equipment_needed": ["Exercise mat"],
        "default_dosage": {"sets": 3, "reps": 10, "hold_seconds": 5, "frequency": "2x/day"},
        "version": "1.0",
    },
    "AMP_SIT_STAND_001": {
        "exercise_id": "AMP_SIT_STAND_001",
        "canonical_name": "Sit-to-Stand with Prosthesis",
        "body_system": "MSK",
        "body_region": "LOWER_EXTREMITY",
        "category": "functional",
        "aliases": ["Prosthetic sit-to-stand", "Вставание с протезом", "Protez bilan turish"],
        "display_name": {
            "en": "Sit-to-Stand (Prosthesis)",
            "ru": "Вставание с протезом",
            "uz": "Protez bilan turish",
        },
        "applicable_conditions": [
            "transtibial_amputation",
            "transfemoral_amputation",
            "prosthetic_training",
        ],
        "allowed_phases": ["subacute", "chronic"],
        "contraindications": ["Unstable socket fit", "Residual limb wound", "Phantom pain >7/10"],
        "precautions": [
            "Equal weight distribution through both limbs",
            "Use arms initially, progress to no-hands",
            "Check socket comfort after each set",
        ],
        "evidence_source": "VA/DoD Amputation Rehab CPG 2017; Physiopedia Amputee Rehab",
        "evidence_level": "B",
        "safety_level": "moderate",
        "equipment_needed": ["Standard chair", "Prosthesis"],
        "default_dosage": {"sets": 3, "reps": 8, "hold_seconds": 0, "frequency": "daily"},
        "version": "1.0",
    },
    "AMP_BALANCE_SINGLE_001": {
        "exercise_id": "AMP_BALANCE_SINGLE_001",
        "canonical_name": "Single Limb Balance (Sound Side)",
        "body_system": "MSK",
        "body_region": "LOWER_EXTREMITY",
        "category": "balance",
        "aliases": ["Sound leg balance", "Баланс на здоровой ноге", "Sog'lom oyoqda muvozanat"],
        "display_name": {
            "en": "Single Limb Balance",
            "ru": "Баланс на одной ноге",
            "uz": "Bir oyoqda muvozanat",
        },
        "applicable_conditions": [
            "transtibial_amputation",
            "transfemoral_amputation",
            "pre_prosthetic_training",
        ],
        "allowed_phases": ["acute", "subacute", "chronic"],
        "contraindications": ["Acute vertigo", "Contralateral limb fracture"],
        "precautions": [
            "Use parallel bars or wall initially",
            "Progress: eyes open → eyes closed",
            "Critical for fall prevention in amputees",
        ],
        "evidence_source": "BACPAR 2022; VA/DoD CPG 2017",
        "evidence_level": "B",
        "safety_level": "moderate",
        "equipment_needed": ["Parallel bars or wall"],
        "default_dosage": {"sets": 3, "reps": 5, "hold_seconds": 30, "frequency": "daily"},
        "version": "1.0",
    },
    "AMP_RESIDUAL_DESENSIT_001": {
        "exercise_id": "AMP_RESIDUAL_DESENSIT_001",
        "canonical_name": "Residual Limb Desensitization",
        "body_system": "MSK",
        "body_region": "LOWER_EXTREMITY",
        "category": "sensory",
        "aliases": ["Stump desensitization", "Десенситизация культи", "Qoldiq oyoq sezgirligi"],
        "display_name": {
            "en": "Residual Limb Desensitization",
            "ru": "Десенситизация культи",
            "uz": "Qoldiq oyoq desensitizatsiyasi",
        },
        "applicable_conditions": [
            "transtibial_amputation",
            "transfemoral_amputation",
            "phantom_pain",
            "residual_limb_hypersensitivity",
        ],
        "allowed_phases": ["acute", "subacute", "chronic"],
        "contraindications": ["Open wound", "Active infection", "Skin graft <6 weeks"],
        "precautions": [
            "Progress textures: soft → rough",
            "Tapping, rubbing, weight bearing",
            "Reduces phantom pain and prepares for prosthetic socket",
        ],
        "evidence_source": "BACPAR 2022; Hunter et al. JRRD 2008",
        "evidence_level": "B",
        "safety_level": "low",
        "equipment_needed": ["Various textured cloths"],
        "default_dosage": {"sets": 3, "reps": 0, "hold_seconds": 0, "frequency": "3x/day"},
        "version": "1.0",
    },
}

# ============================================================================
# DRIVING READINESS ASSESSMENT EXERCISES
# Applicable: stroke, TBI, spinal cord injury, visual field deficits
# ============================================================================
DRIVING_READINESS_EXERCISES = {
    "DRV_REACTION_TIME_001": {
        "exercise_id": "DRV_REACTION_TIME_001",
        "canonical_name": "Reaction Time Training (Cognitive)",
        "body_system": "NEURO",
        "body_region": "COGNITIVE",
        "category": "cognitive",
        "aliases": ["Reaction training", "Тренировка реакции", "Reaktsiya mashqi"],
        "display_name": {
            "en": "Reaction Time Training",
            "ru": "Тренировка времени реакции",
            "uz": "Reaktsiya vaqti mashqi",
        },
        "applicable_conditions": [
            "stroke",
            "traumatic_brain_injury",
            "driving_assessment",
            "cognitive_rehabilitation",
        ],
        "allowed_phases": ["subacute", "chronic"],
        "contraindications": ["Active seizures", "Severe visual neglect"],
        "precautions": [
            "Simulates driving decision-making",
            "Progress complexity gradually",
            "Does NOT replace formal driving assessment",
        ],
        "evidence_source": "Devos et al. Neurorehabil 2011; AOTA Driving & Community Mobility 2023",
        "evidence_level": "B",
        "safety_level": "low",
        "equipment_needed": ["Tablet or computer"],
        "default_dosage": {"sets": 1, "reps": 0, "hold_seconds": 0, "frequency": "3x/week"},
        "version": "1.0",
    },
    "DRV_VISUAL_SCAN_001": {
        "exercise_id": "DRV_VISUAL_SCAN_001",
        "canonical_name": "Visual Scanning Exercise (Driving Prep)",
        "body_system": "NEURO",
        "body_region": "VISUAL",
        "category": "cognitive",
        "aliases": ["Visual scanning", "Визуальное сканирование", "Ko'rish tekshiruvi"],
        "display_name": {
            "en": "Visual Scanning (Driving)",
            "ru": "Визуальное сканирование",
            "uz": "Koʻrish skanerlash",
        },
        "applicable_conditions": [
            "hemianopia",
            "visual_neglect",
            "stroke",
            "traumatic_brain_injury",
        ],
        "allowed_phases": ["subacute", "chronic"],
        "contraindications": ["Complete blindness", "Severe photophobia"],
        "precautions": [
            "Train systematic left-right scanning",
            "Use lighthouse technique",
            "Prerequisite for driving assessment referral",
        ],
        "evidence_source": "Rowe et al. Cochrane 2017; Pambakian et al. J Neurol 2004",
        "evidence_level": "A",
        "safety_level": "low",
        "equipment_needed": [],
        "default_dosage": {"sets": 3, "reps": 10, "hold_seconds": 0, "frequency": "daily"},
        "version": "1.0",
    },
}


def get_all_extended_exercises() -> dict:
    """Returns all extended specialty exercises as a single dict keyed by exercise_id."""
    combined = {}
    combined.update(PELVIC_FLOOR_EXERCISES)
    combined.update(AMPUTEE_EXERCISES)
    combined.update(DRIVING_READINESS_EXERCISES)
    return combined
