"""Clinical Rehabilitation Knowledge Ontology (37 specialties, 4 languages: en, ru, uz-Latn, uz-Cyrl).

Used by build_enrichment_v1259.py to deterministically enrich incomplete production records
(preserving canonical_name/display_name/instructions byte-for-byte on all 957 owner-approved
verified-video rows) with structured Domains A-F clinical metadata:
- WHO ICF functional codes
- Specialty- & modality-specific FITT-VP prescription ranges (zero universal templates!)
- Context-specific dosing profiles (acute/subacute/chronic/postop/geriatric/pediatric)
- Context-specific absolute/relative contraindications, precautions, stop criteria, red flags,
  vital-sign monitoring, pain adaptation rules
- Caregiver & therapist assistance guidance + patient education
- Progression/regression criteria & phase transition rules
All localized in en, ru, uz-Latn (strict U+02BB/U+02BC), and uz-Cyrl with preserved clinical
negation polarity.
"""
from __future__ import annotations

# Strict Uzbek Latin modifier letters:
# U+02BB (ʻ) for oʻ and gʻ ; U+02BC (ʼ) for tutuq belgisi (e.g. maʼlumot, taʼsir, boʻgʻim).

SPECIALTY_ONTOLOGY: dict[str, dict] = {
    "neuro": {
        "subspecialty": "Neurological & Stroke Rehabilitation",
        "icf_codes": ["b730", "b760", "b770", "d410", "d450"],
        "default_conditions": ["stroke", "hemiparesis", "neurological_gait_impairment", "acquired_brain_injury"],
        "default_phases": ["acute", "subacute", "chronic", "maintenance"],
        "supervision_default": "therapist_or_caregiver_supervised",
        "vitals": "BP, HR, SpO2 before/during session; hold if SBP > 185 or < 90 mmHg or orthostatic drop >= 20 mmHg",
        "absolute_contra": [
            "acute_neurological_deterioration_or_evolving_stroke",
            "uncontrolled_hypertension_sbp_over_200_or_dbp_over_110",
            "unstable_intracranial_pressure_or_unsecured_aneurysm",
        ],
        "relative_contra": [
            "severe_orthostatic_hypotension",
            "uncontrolled_seizure_activity",
            "severe_neglect_or_agitation_without_supervision",
        ],
        "precautions": [
            "screen_fall_risk_and_use_gait_belt_when_indicated",
            "monitor_hemiparetic_shoulder_subluxation_and_avoid_traction",
            "pace_sessions_for_central_fatigue_and_spasticity_changes",
        ],
        "stop_criteria": {
            "en": [
                "New or worsening focal weakness, facial droop, slurred speech, or sudden confusion",
                "Dizziness, visual disturbance, syncope, or SBP drop >= 20 mmHg",
                "Chest pain, severe dyspnea, or acute joint/shoulder subluxation pain",
            ],
            "ru": [
                "Новое или нарастающее очаговое ослабление, асимметрия лица, нарушение речи или спутанность сознания",
                "Головокружение, нарушение зрения, предобморочное состояние или падение САД >= 20 мм рт. ст.",
                "Боль в груди, выраженная одышка или острая боль при подвывихе плеча",
            ],
            "uz-Latn": [
                "Yangi yoki kuchayayotgan oʻchoqli holsizlik, yuz assimetriyasi, nutq buzilishi yoki ong chalkashishi",
                "Bosh aylanishi, koʻrish buzilishi, hushdan ketish xavfi yoki sistolik bosim >= 20 mmHg tushishi",
                "Koʻkrak ogʻrigʻi, kuchli nafas qisishi yoki yelka chiqishi bilan bogʻliq oʻtkir ogʻriq",
            ],
            "uz-Cyrl": [
                "Янги ёки кучаяётган ўчоқли ҳолсизлик, юз асимметрияси, нутқ бузилиши ёки онг чалкашиши",
                "Бош айланиши, кўриш бузилиши, ҳушдан кетиш хавфи ёки систолик босим >= 20 mmHg тушиши",
                "Кўкрак оғриғи, кучли нафас қисиши ёки елка чиқиши билан боғлиқ ўткир оғриқ",
            ],
        },
        "rpe_target": "RPE 11-14 (Borg 6-20) or RPE 3-5/10",
        "hr_target": "40-70% HRR when aerobic conditioning is cleared (adjust for beta-blockers)",
        "domain_key": "stroke",
    },
    "msk": {
        "subspecialty": "Musculoskeletal & Orthopedic Rehabilitation",
        "icf_codes": ["b710", "b730", "b280", "d410", "d450"],
        "default_conditions": ["musculoskeletal_pain", "osteoarthritis", "postoperative_orthopedic_recovery"],
        "default_phases": ["acute", "subacute", "chronic", "postoperative", "maintenance"],
        "supervision_default": "independent_after_instruction",
        "vitals": "Pain NRS 0-10 before, during, and 24 hours post-session; monitor joint swelling/effusion",
        "absolute_contra": [
            "unstable_or_unhealed_fracture_at_loaded_segment",
            "acute_septic_arthritis_or_active_joint_infection",
            "cauda_equina_syndrome_or_progressive_motor_radiculopathy",
        ],
        "relative_contra": [
            "postoperative_weight_bearing_or_rom_restriction_violated",
            "acute_inflammatory_joint_flare_with_severe_effusion",
            "severe_osteoporosis_with_high_axial_flexion_load",
        ],
        "precautions": [
            "respect_postoperative_surgical_precautions_and_weight_bearing_orders",
            "keep_exercise_pain_within_tolerable_range_nrs_lte_4_resolving_within_24h",
            "avoid_compensatory_trunk_shift_or_joint_valgus_collapse",
        ],
        "stop_criteria": {
            "en": [
                "Sharp mechanical joint catching, locking, giving way, or pain > 5/10 worsening across sets",
                "New numbness, tingling, radiating leg/arm weakness, or saddle paresthesia",
                "Acute joint swelling, warmth, or wound dehiscence after surgery",
            ],
            "ru": [
                "Резкая механическая боль, заклинивание, подкашивание сустава или боль > 5/10, усиливающаяся в подходах",
                "Новое онемение, покалывание, нарастающая слабость конечности или парестезии в промежности",
                "Острый отек, жар в суставе или расхождение послеоперационной раны",
            ],
            "uz-Latn": [
                "Boʻgʻimda keskin qisilish, qulflanish, boʻshashish yoki yondashuvlarda kuchayuvchi > 5/10 ogʻriq",
                "Yangi uvishish, sanchish, qoʻl-oyoq kuchsizlanishi yoki chanoq sohasida sezgi yoʻqolishi",
                "Boʻgʻimda oʻtkir shish, qizish yoki operatsiya chokining ochilishi",
            ],
            "uz-Cyrl": [
                "Бўғимда кескин қисилиш, қулфланиш, бўшашиш ёки ёндашувларда кучаювчи > 5/10 оғриқ",
                "Янги увишиш, санчиш, қўл-оёқ кучсизланиши ёки чаноқ соҳасида сезги йўқолиши",
                "Бўғимда ўткир шиш, қизиш ёки операция чокининг очилиши",
            ],
        },
        "rpe_target": "RPE 3-6/10 (mild-to-moderate muscular effort)",
        "hr_target": "Not primary target unless aerobic conditioning",
        "domain_key": "msk_general",
    },
    "cardiac": {
        "subspecialty": "Cardiovascular Rehabilitation (ESC/AHA/AACVPR)",
        "icf_codes": ["b410", "b455", "d450", "d230"],
        "default_conditions": ["coronary_artery_disease", "heart_failure", "post_cabg_or_pci", "hypertension"],
        "default_phases": ["phase_1", "phase_2", "phase_3", "phase_4"],
        "supervision_default": "telemetry_or_clinician_supervised_phase1_2",
        "vitals": "Resting & exercise HR, BP, SpO2, Borg 6-20 RPE; ECG telemetry in high-risk Phase I/II",
        "absolute_contra": [
            "unstable_angina_or_acute_myocardial_infarction_within_48h",
            "uncontrolled_symptomatic_cardiac_arrhythmia_or_decompensated_heart_failure",
            "severe_symptomatic_aortic_stenosis_or_acute_myocarditis_pericarditis",
            "resting_sbp_over_200_or_dbp_over_110_mmhg",
        ],
        "relative_contra": [
            "resting_tachycardia_hr_over_120_bpm",
            "uncontrolled_diabetes_or_electrolyte_imbalance",
            "recent_sternotomy_upper_limb_load_restriction",
        ],
        "precautions": [
            "include_5_to_10_min_warmup_and_cooldown_to_prevent_postexercise_hypotension",
            "avoid_valsalva_maneuver_exhale_on_exertion",
            "respect_sternal_precautions_for_6_to_12_weeks_post_sternotomy",
        ],
        "stop_criteria": {
            "en": [
                "Chest pain, pressure, jaw/arm radiation, or angina equivalent",
                "SBP drop >= 10 mmHg with exertion, SBP > 220 mmHg, or symptomatic arrhythmia",
                "Presyncope, cold sweats, SpO2 < 90%, or Borg RPE > 15 without clearance",
            ],
            "ru": [
                "Боль, сдавливание в груди, иррадиация в челюсть/руку или эквивалент стенокардии",
                "Падение САД >= 10 мм рт. ст. при нагрузке, САД > 220 мм рт. ст. или симптомная аритмия",
                "Предобморочное состояние, холодный пот, SpO2 < 90% или нагрузка > 15 по Боргу без разрешения",
            ],
            "uz-Latn": [
                "Koʻkrakda ogʻriq, siqilish, jagʻ/qoʻlga tarqalish yoki stenokardiya belgilari",
                "Yuklamada sistolik bosim >= 10 mmHg tushishi, > 220 mmHg koʻtarilishi yoki simptomli aritmiya",
                "Hushdan ketish oldi holati, sovuq ter, SpO2 < 90% yoki ruxsatsiz Borg RPE > 15",
            ],
            "uz-Cyrl": [
                "Кўкракда оғриқ, сиқилиш, жағ/қўлга тарқалиш ёки стенокардия белгилари",
                "Юкламада систолик босим >= 10 mmHg тушиши, > 220 mmHg кўтарилиши ёки симптомли аритмия",
                "Ҳушдан кетиш олди ҳолати, совуқ тер, SpO2 < 90% ёки рухсатсиз Borg RPE > 15",
            ],
        },
        "rpe_target": "Borg 11-14/20 (light to somewhat hard)",
        "hr_target": "40-70% HRR (Phase II) progressing to 50-80% HRR (Phase III/IV); use Borg RPE on beta-blockers",
        "domain_key": "cardiac",
    },
    "pulmonary": {
        "subspecialty": "Pulmonary & Respiratory Muscle Rehabilitation (ATS/ERS)",
        "icf_codes": ["b440", "b445", "b455", "d450"],
        "default_conditions": ["copd", "interstitial_lung_disease", "bronchiectasis", "asthma", "post_thoracic_surgery"],
        "default_phases": ["acute", "subacute", "stable", "chronic", "maintenance"],
        "supervision_default": "clinician_guided_then_home_program",
        "vitals": "SpO2, HR, respiratory rate, modified Borg 0-10 dyspnea before and during exercise",
        "absolute_contra": [
            "undrained_pneumothorax_or_acute_massive_hemoptysis",
            "uncompensated_respiratory_failure_or_severe_resting_hypoxemia_spo2_below_85",
            "acute_pulmonary_embolism_or_hemodynamic_instability",
        ],
        "relative_contra": [
            "severe_pulmonary_hypertension_without_specialist_clearance",
            "acute_infective_exacerbation_with_fever_and_tachycardia",
            "recent_bullous_lung_disease_for_high_pressure_expiratory_devices",
        ],
        "precautions": [
            "titrate_supplemental_oxygen_per_prescription_to_keep_spo2_gte_88_to_90",
            "use_pursed_lip_breathing_and_interval_pacing_for_severe_dyspnea",
            "keep_prescribed_short_acting_bronchodilator_accessible_during_session",
        ],
        "stop_criteria": {
            "en": [
                "SpO2 drops below 88% (or > 4% below baseline) despite prescribed oxygen",
                "Severe dyspnea (modified Borg >= 7/10), cyanosis, or inability to speak short phrases",
                "Chest pain, hemoptysis, dizziness, or severe wheezing/bronchospasm",
            ],
            "ru": [
                "Снижение SpO2 ниже 88% (или более чем на 4% от исходного) на фоне назначенного кислорода",
                "Выраженная одышка (>= 7/10 по модифицированной шкале Борга), цианоз или невозможность говорить",
                "Боль в груди, кровохарканье, головокружение или выраженный бронхоспазм",
            ],
            "uz-Latn": [
                "Belgilangan kislorod fonida ham SpO2 < 88% ga (yoki boshlangʻichdan > 4% ga) tushishi",
                "Kuchli nafas qisishi (modifikatsiyalangan Borg >= 7/10), sianoz yoki gapira olmaslik",
                "Koʻkrak ogʻrigʻi, qon tuflash, bosh aylanishi yoki kuchli bronxospazm",
            ],
            "uz-Cyrl": [
                "Белгиланган кислород фонида ҳам SpO2 < 88% га (ёки бошланғичдан > 4% га) тушиши",
                "Кучли нафас қисиши (модификацияланган Borg >= 7/10), цианоз ёки гапира олмаслик",
                "Кўкрак оғриғи, қон туфлаш, бош айланиши ёки кучли бронхоспазм",
            ],
        },
        "rpe_target": "Modified Borg Dyspnea 3-5/10",
        "hr_target": "60-80% peak work rate or symptom-limited Borg 3-5/10",
        "domain_key": "pulmonary",
    },
    "geriatric": {
        "subspecialty": "Geriatric Rehabilitation & Fall Prevention (World Falls Guidelines / Otago / Vivifrail)",
        "icf_codes": ["b730", "b755", "d410", "d450", "d455"],
        "default_conditions": ["frailty", "sarcopenia", "fall_risk", "osteoporosis", "age_related_deconditioning"],
        "default_phases": ["subacute", "chronic", "maintenance", "community"],
        "supervision_default": "supervised_for_high_fall_risk_then_home",
        "vitals": "Orthostatic BP screening, HR, perceived exertion, balance confidence, fall history",
        "absolute_contra": [
            "acute_unexplained_syncope_or_delirium",
            "acute_unrepaired_hip_or_vertebral_fracture",
            "unstable_cardiopulmonary_decompensation",
        ],
        "relative_contra": [
            "severe_orthostatic_hypotension_or_polypharmacy_sedation",
            "severe_osteoporosis_avoiding_loaded_spinal_flexion_twisting",
            "severe_cognitive_impairment_without_caregiver_supervision",
        ],
        "precautions": [
            "position_sturdy_chair_or_counter_within_arm_reach_for_standing_balance",
            "use_non_slip_footwear_adequate_lighting_and_clear_floor_space",
            "transition_slowly_from_supine_to_sitting_to_standing_to_prevent_orthostasis",
        ],
        "stop_criteria": {
            "en": [
                "Dizziness, lightheadedness, near-fall, or loss of postural control",
                "New acute bone, hip, or spinal pain",
                "Chest pain, severe shortness of breath, or sudden confusion",
            ],
            "ru": [
                "Головокружение, потемнение в глазах, риск падения или потеря равновесия",
                "Внезапная острая боль в костях, тазобедренном суставе или позвоночнике",
                "Боль в груди, выраженная одышка или внезапная спутанность сознания",
            ],
            "uz-Latn": [
                "Bosh aylanishi, koʻz qorongʻilashishi, yiqilish xavfi yoki muvozanat yoʻqolishi",
                "Suyak, chanoq-son boʻgʻimi yoki umurtqa pogʻonasida toʻsatdan oʻtkir ogʻriq",
                "Koʻkrak ogʻrigʻi, kuchli nafas qisishi yoki toʻsatdan ong chalkashishi",
            ],
            "uz-Cyrl": [
                "Бош айланиши, кўз қоронғилашиши, йиқилиш хавфи ёки мувозанат йўқолиши",
                "Суяк, чаноқ-сон бўғими ёки умуртқа поғонасида тўсатдан ўткир оғриқ",
                "Кўкрак оғриғи, кучли нафас қисиши ёки тўсатдан онг чалкашиши",
            ],
        },
        "rpe_target": "RPE 11-14 (Borg 6-20) / RPE 3-5/10",
        "hr_target": "Low-to-moderate aerobic intensity guided by talk test and Borg RPE",
        "domain_key": "geriatric",
    },
    "pediatric": {
        "subspecialty": "Pediatric & Developmental Rehabilitation",
        "icf_codes": ["b730", "b760", "d440", "d450", "d880"],
        "default_conditions": ["cerebral_palsy", "developmental_coordination_disorder", "adolescent_idiopathic_scoliosis", "pediatric_neuromotor_delay"],
        "default_phases": ["early_intervention", "developmental", "subacute", "chronic", "maintenance"],
        "supervision_default": "parent_caregiver_or_pediatric_therapist_supervised",
        "vitals": "Age-appropriate HR, respiratory effort, fatigue, play engagement, growth-plate pain check",
        "absolute_contra": [
            "acute_febrile_illness_or_uncontrolled_status_epilepticus",
            "unstable_atlantoaxial_instability_in_trisomy_21_for_cervical_flexion",
            "acute_unhealed_epiphyseal_or_long_bone_fracture",
        ],
        "relative_contra": [
            "recent_botulinum_toxin_or_selective_dorsal_rhizotomy_without_protocol_clearance",
            "severe_hip_subluxation_or_painful_spasticity_during_forced_abduction",
            "congenital_heart_disease_without_pediatric_cardiology_clearance",
        ],
        "precautions": [
            "embed_exercises_in_age_appropriate_goal_directed_play_with_caregiver_coaching",
            "avoid_maximal_1rm_loading_and_forced_passive_stretching_across_growth_plates",
            "adapt_support_level_to_gmfcs_level_and_orthotic_wear_schedule",
        ],
        "stop_criteria": {
            "en": [
                "Acute joint/growth-plate pain, limping, or child distress/crying from pain",
                "Cyanosis, severe tachypnea, wheezing, or seizure activity",
                "Loss of head/trunk safety control or skin breakdown under orthoses",
            ],
            "ru": [
                "Острая боль в суставе или зоне роста, хромота или болевой дистресс у ребенка",
                "Цианоз, выраженное тахипноэ, свистящее дыхание или судороги",
                "Потеря контроля головы/туловища или повреждение кожи под ортезом",
            ],
            "uz-Latn": [
                "Boʻgʻim yoki oʻsish zonasida oʻtkir ogʻriq, oqsoqlanish yoki bolada ogʻriqdan bezovtalik",
                "Sianoz, kuchli nafas tezlashishi, xirillash yoki tutqanoq xuruji",
                "Bosh/gavda nazorati yoʻqolishi yoki ortez ostida teri shikastlanishi",
            ],
            "uz-Cyrl": [
                "Бўғим ёки ўсиш зонасида ўткир оғриқ, оқсоқланиш ёки болада оғриқдан безовталик",
                "Цианоз, кучли нафас тезлашиши, хириллаш ёки тутқаноқ хуружи",
                "Бош/гавда назорати йўқолиши ёки ортез остида тери шикастланиши",
            ],
        },
        "rpe_target": "Children's OMNI RPE 3-6/10 (playful moderate effort)",
        "hr_target": "Age-adjusted submaximal aerobic play; no maximal strain",
        "domain_key": "pediatric",
    },
    "rheumatology": {
        "subspecialty": "Rheumatological & Inflammatory Arthritis Rehabilitation (EULAR)",
        "icf_codes": ["b280", "b710", "b730", "d440", "d450"],
        "default_conditions": ["rheumatoid_arthritis", "axial_spondyloarthritis", "psoriatic_arthritis", "systemic_lupus_erythematosus", "osteoarthritis"],
        "default_phases": ["acute", "subacute", "chronic", "maintenance"],
        "supervision_default": "independent_with_flare_modification_plan",
        "vitals": "Joint swelling/warmth, morning stiffness duration, 24-hour pain flare check, fatigue",
        "absolute_contra": [
            "cervical_atlantoaxial_subluxation_in_ra_for_neck_manipulation_or_loaded_flexion",
            "acute_septic_arthritis_or_active_systemic_vasculitis_flare",
            "acute_myocarditis_or_severe_pulmonary_involvement_in_ctd",
        ],
        "relative_contra": [
            "active_hot_swollen_joint_flare_switch_to_gentle_isometric_and_rom",
            "severe_osteopenia_from_chronic_glucocorticoids",
            "end_stage_joint_instability_requiring_splinting",
        ],
        "precautions": [
            "apply_joint_protection_principles_and_avoid_high_impact_during_active_flares",
            "reduce_load_if_post_exercise_joint_pain_persists_beyond_24_hours",
            "schedule_mobility_after_morning_stiffness_eases_or_warm_shower",
        ],
        "stop_criteria": {
            "en": [
                "Progressive joint warmth, effusion, or sharp pain worsening during exercise",
                "Cervical radicular symptoms, Lhermitte sign, or hand clumsiness in RA",
                "Systemic flare symptoms (fever, marked malaise, pleuritic chest pain)",
            ],
            "ru": [
                "Нарастание локального жара, выпота или острой боли в суставе во время упражнения",
                "Шейные корешковые симптомы, симптом Лермитта или неловкость кистей при РА",
                "Признаки системного обострения (лихорадка, выраженная слабость, плевральная боль)",
            ],
            "uz-Latn": [
                "Mashq davomida boʻgʻimda qizish, shish yoki keskin ogʻriqning kuchayishi",
                "Revmatoid artritda boʻyin ildizcha belgilari, Lermitt belgisi yoki qoʻl chaqqonligi yoʻqolishi",
                "Tizimli qoʻzish belgilari (isitma, kuchli holsizlik, plevral koʻkrak ogʻrigʻi)",
            ],
            "uz-Cyrl": [
                "Машқ давомида бўғимда қизиш, шиш ёки кескин оғриқнинг кучайиши",
                "Ревматоид артритда бўйин илдизча белгилари, Лермитт белгиси ёки қўл чаққонлиги йўқолиши",
                "Тизимли қўзиш белгилари (иситма, кучли ҳолсизлик, плеврал кўкрак оғриғи)",
            ],
        },
        "rpe_target": "RPE 3-5/10 (gentle during flare, moderate in remission)",
        "hr_target": "50-75% HRR during aerobic conditioning in remission",
        "domain_key": "rheumatology",
    },
    "womens_health": {
        "subspecialty": "Women's Health & Pelvic Floor Rehabilitation (NICE NG210 / ACOG / ICS)",
        "icf_codes": ["b620", "b730", "b740", "d410", "d530"],
        "default_conditions": ["urinary_incontinence", "pelvic_organ_prolapse", "diastasis_recti", "prenatal_pelvic_girdle_pain", "postpartum_recovery"],
        "default_phases": ["prenatal", "postnatal_early", "postnatal_late", "chronic", "maintenance"],
        "supervision_default": "pelvic_health_physiotherapist_guided_then_home",
        "vitals": "Pelvic heaviness/bulge symptoms, urinary leakage, abdominal coning/doming, pregnancy BP/symptoms",
        "absolute_contra": [
            "obstetric_contraindications_to_exercise_placenta_previa_preeclampsia_ruptured_membranes",
            "acute_postpartum_hemorrhage_or_unhealed_perineal_wound_infection",
            "unexplained_vaginal_bleeding_or_acute_pelvic_infection",
        ],
        "relative_contra": [
            "pelvic_floor_hypertonicity_or_pelvic_pain_avoid_strengthening_until_downtrained",
            "supine_position_after_20_weeks_gestation_if_supine_hypotension_occurs",
            "high_intra_abdominal_pressure_valsalva_with_prolapse_or_diastasis",
        ],
        "precautions": [
            "coordinate_pelvic_floor_contraction_with_exhalation_never_hold_breath",
            "ensure_full_relaxation_between_every_pelvic_floor_contraction",
            "monitor_for_linea_alba_doming_or_pelvic_heaviness_and_regress_load_if_present",
        ],
        "stop_criteria": {
            "en": [
                "Vaginal bleeding, amniotic fluid leakage, regular painful contractions, or dizziness in pregnancy",
                "New or worsening pelvic heaviness/bulge, pain, or urinary/fecal leakage during exercise",
                "Visible abdominal coning/doming or pelvic girdle sharp pain",
            ],
            "ru": [
                "Вагинальное кровотечение, подтекание вод, регулярные болезненные схватки или головокружение при беременности",
                "Появление или усиление тяжести/выпячивания в тазу, боли или подтекания во время упражнения",
                "Выраженное выбухание белой линии живота или резкая боль в тазовом поясе",
            ],
            "uz-Latn": [
                "Homiladorlikda qon ketishi, suv ketishi, muntazam ogʻriqli toʻlgʻoq yoki bosh aylanishi",
                "Mashq paytida chanoqda ogʻirlik/boʻrtish, ogʻriq yoki siydik tutolmaslik kuchayishi",
                "Qorin oq chizigʻida boʻrtish yoki chanoq kamarida keskin ogʻriq",
            ],
            "uz-Cyrl": [
                "Ҳомиладорликда қон кетиши, сув кетиши, мунтазам оғриқли тўлғоқ ёки бош айланиши",
                "Машқ пайтида чаноқда оғирлик/бўртиш, оғриқ ёки сийдик тутолмаслик кучайиши",
                "Қорин оқ чизиғида бўртиш ёки чаноқ камарида кескин оғриқ",
            ],
        },
        "rpe_target": "RPE 3-5/10 (talk-test moderate during pregnancy; precise neuromuscular control for PFM)",
        "hr_target": "Talk test / Borg 12-14/20 in pregnancy rather than strict HR ceiling",
        "domain_key": "womens_health",
    },
    "pelvic_health_male": {
        "subspecialty": "Male Pelvic Floor & Post-Prostatectomy Rehabilitation",
        "icf_codes": ["b620", "b730", "b740", "d530"],
        "default_conditions": ["post_prostatectomy_incontinence", "male_pelvic_floor_dysfunction", "chronic_pelvic_pain_syndrome"],
        "default_phases": ["postoperative", "subacute", "chronic", "maintenance"],
        "supervision_default": "pelvic_physiotherapist_initial_instruction_then_home",
        "vitals": "Incontinence pad count, pelvic pain NRS, full PFM relaxation check between reps",
        "absolute_contra": [
            "indwelling_urinary_catheter_in_situ_wait_until_catheter_removal_for_active_pfm_contractions",
            "acute_urinary_tract_infection_or_acute_prostatitis",
            "acute_postoperative_bleeding_or_hematuria_with_clots",
        ],
        "relative_contra": [
            "hypertonic_pelvic_floor_or_chronic_pelvic_pain_prioritize_relaxation_over_kegels",
            "recent_inguinal_hernia_or_abdominal_surgery_avoid_high_iap",
        ],
        "precautions": [
            "start_post_prostatectomy_pfmt_only_after_catheter_removal_and_urologist_clearance",
            "avoid_breath_holding_gluteal_clenching_or_abdominal_straining",
            "allow_equal_or_longer_relaxation_interval_after_each_contraction",
        ],
        "stop_criteria": {
            "en": [
                "New perineal/pelvic pain, dysuria, hematuria, or urinary retention",
                "Progressive pelvic tightness or inability to fully relax pelvic floor",
                "Surgical incision pain, swelling, or fever",
            ],
            "ru": [
                "Новая боль в промежности/тазу, дизурия, гематурия или задержка мочи",
                "Нарастающий спазм или невозможность полностью расслабить мышцы тазового дна",
                "Боль, отек в области послеоперационного рубца или лихорадка",
            ],
            "uz-Latn": [
                "Chanoq/oraliq sohasida yangi ogʻriq, dizuriya, gematuriya yoki siydik tutilishi",
                "Chanoq tubi mushaklarida kuchayuvchi taranglik yoki toʻliq boʻshasha olmaslik",
                "Operatsiya chokida ogʻriq, shish yoki isitma",
            ],
            "uz-Cyrl": [
                "Чаноқ/оралиқ соҳасида янги оғриқ, дизурия, гематурия ёки сийдик тутилиши",
                "Чаноқ туби мушакларида кучаювчи таранглик ёки тўлиқ бўшаша олмаслик",
                "Операция чокида оғриқ, шиш ёки иситма",
            ],
        },
        "rpe_target": "Controlled submaximal-to-maximal isolated PFM contraction without accessory bracing",
        "hr_target": "Not applicable for isolated PFM training",
        "domain_key": "pelvic_floor",
    },
    "chronic_pain": {
        "subspecialty": "Chronic Pain & Graded Activity Rehabilitation (NICE NG193 / Cochrane)",
        "icf_codes": ["b280", "b455", "b152", "d230", "d450"],
        "default_conditions": ["chronic_primary_pain", "fibromyalgia", "chronic_low_back_pain", "crps", "central_sensitization"],
        "default_phases": ["acute_flare", "subacute", "chronic", "maintenance"],
        "supervision_default": "therapist_coached_time_contingent_home_program",
        "vitals": "Baseline vs 24h pain NRS, flare tracking, sleep quality, pacing quota compliance",
        "absolute_contra": [
            "uninvestigated_red_flag_pain_malignancy_infection_fracture_cauda_equina",
            "acute_neurological_deficit_requiring_urgent_evaluation",
        ],
        "relative_contra": [
            "boom_bust_overexertion_exceeding_established_pacing_baseline",
            "severe_post_exertional_malaise_in_me_cfs_requiring_energy_envelope_pacing",
        ],
        "precautions": [
            "progress_by_time_or_quota_not_pain_contingent_boom_bust_cycles",
            "expect_mild_transient_soreness_without_harm_but_scale_back_20_pct_if_24h_flare_persists",
            "combine_breathing_relaxation_with_graded_movement_exposure",
        ],
        "stop_criteria": {
            "en": [
                "New neurological deficit (numbness, foot drop, bowel/bladder changes)",
                "Acute traumatic injury pain distinct from baseline chronic pain",
                "Severe autonomic distress, dizziness, or post-exertional crash in ME/CFS",
            ],
            "ru": [
                "Новый неврологический дефицит (онемение, свисание стопы, нарушение тазовых функций)",
                "Острая травматическая боль, отличающаяся от привычной хронической боли",
                "Выраженная вегетативная реакция, головокружение или постнагрузочное истощение при СХУ",
            ],
            "uz-Latn": [
                "Yangi nevrologik defitsit (uvishish, tovon osilib qolishi, chanoq aʼzolari buzilishi)",
                "Odatdagi surunkali ogʻriqdan farqli oʻtkir travmatik ogʻriq",
                "Kuchli vegetativ reaksiya, bosh aylanishi yoki yuklamadan keyingi keskin holsizlanish",
            ],
            "uz-Cyrl": [
                "Янги неврологик дефицит (увишиш, товон осилиб қолиши, чаноқ аъзолари бузилиши)",
                "Одатдаги сурункали оғриқдан фарқли ўткир травматик оғриқ",
                "Кучли вегетатив реакция, бош айланиши ёки юкламадан кейинги кескин ҳолсизланиш",
            ],
        },
        "rpe_target": "RPE 3-5/10 (pacing within sustainable envelope)",
        "hr_target": "Low-to-moderate aerobic pacing 40-65% HRR",
        "domain_key": "chronic_pain",
    },
    "occupational": {
        "subspecialty": "Occupational & Functional ADL/IADL Rehabilitation (AOTA / WHO PIR)",
        "icf_codes": ["d440", "d510", "d540", "d640", "d230"],
        "default_conditions": ["adl_impairment", "stroke_adl_recovery", "upper_limb_functional_limitation", "cognitive_functional_deficit"],
        "default_phases": ["acute", "subacute", "chronic", "community"],
        "supervision_default": "occupational_therapist_or_caregiver_guided",
        "vitals": "Task safety, balance during ADL, fatigue level, ergonomic joint protection",
        "absolute_contra": [
            "acute_medical_instability_or_delirium_impairing_safe_task_execution",
            "unsafe_kitchen_sharp_heat_task_without_cognitive_safety_clearance",
        ],
        "relative_contra": [
            "severe_visual_neglect_or_apraxia_requiring_direct_supervision",
            "unstable_postoperative_weight_bearing_or_sternal_precaution_violation",
        ],
        "precautions": [
            "adapt_environment_with_adaptive_equipment_and_seated_energy_conservation",
            "supervise_transfers_bathing_and_kitchen_tasks_until_consistent_safe_mastery",
            "grade_task_complexity_stepwise_from_single_step_to_multi_step_routines",
        ],
        "stop_criteria": {
            "en": [
                "Loss of balance, near-fall, or unsafe tool/heat handling",
                "Marked fatigue causing loss of safe posture or task errors",
                "Acute pain, dizziness, or respiratory distress during ADL practice",
            ],
            "ru": [
                "Потеря равновесия, риск падения или небезопасное обращение с предметами/горячим",
                "Выраженная усталость с потерей безопасной позы или ошибками выполнения",
                "Острая боль, головокружение или выраженная одышка при тренировке бытовых навыков",
            ],
            "uz-Latn": [
                "Muvozanat yoʻqolishi, yiqilish xavfi yoki asbob/issiq buyumlar bilan xavfli harakat",
                "Xavfsiz holatni yoʻqotishga olib keladigan kuchli charchoq yoki xatolar",
                "Kundalik mashgʻulot paytida oʻtkir ogʻriq, bosh aylanishi yoki nafas qisishi",
            ],
            "uz-Cyrl": [
                "Мувозанат йўқолиши, йиқилиш хавфи ёки асбоб/иссиқ буюмлар билан хавфли ҳаракат",
                "Хавфсиз ҳолатни йўқотишга олиб келадиган кучли чарчоқ ёки хатолар",
                "Кундалик машғулот пайтида ўткир оғриқ, бош айланиши ёки нафас қисиши",
            ],
        },
        "rpe_target": "RPE 3-5/10 (task-specific functional grading)",
        "hr_target": "Not primary target; monitor fatigue and dyspnea",
        "domain_key": "occupational_functional",
    },
    "burns": {
        "subspecialty": "Burn Rehabilitation & Scar Contracture Prevention (ISBI / ABA)",
        "icf_codes": ["b810", "b710", "b730", "d410", "d440"],
        "default_conditions": ["burn_injury_contracture_risk", "post_skin_graft_rehabilitation", "hypertrophic_burn_scar"],
        "default_phases": ["acute", "subacute", "chronic", "maintenance"],
        "supervision_default": "burn_therapist_supervised_acute_subacute",
        "vitals": "Graft adherence/integrity, skin blanching/tearing, pain NRS, thermoregulation/hydration",
        "absolute_contra": [
            "fresh_skin_graft_within_immobilization_window_typically_5_to_7_days_without_surgeon_clearance",
            "exposed_tendon_or_joint_capsule_during_unprotected_aggressive_stretch",
            "uncontrolled_sepsis_or_hemodynamic_instability",
        ],
        "relative_contra": [
            "fragile_newly_epithelialized_skin_prone_to_shear_blistering",
            "heat_intolerance_from_impaired_sweating_over_large_tbsa_burns",
        ],
        "precautions": [
            "moisturize_healed_scar_prior_to_sustained_low_load_stretching",
            "coordinate_analgesia_30_to_45_min_before_rom_sessions_in_acute_phase",
            "wear_prescribed_compression_garments_and_anti_contracture_splints_between_sessions",
        ],
        "stop_criteria": {
            "en": [
                "Skin tearing, active bleeding, new blistering, or graft shearing",
                "Signs of wound infection (spreading erythema, purulence, fever)",
                "Heat exhaustion, dizziness, or severe uncontrolled pain",
            ],
            "ru": [
                "Надрыв кожи, кровотечение, появление пузырей или смещение кожного трансплантата",
                "Признаки раневой инфекции (нарастающая эритема, гной, лихорадка)",
                "Перегревание, головокружение или неконтролируемая боль",
            ],
            "uz-Latn": [
                "Terining yirtilishi, qon ketishi, yangi pufakchalar yoki teri transplantati siljishi",
                "Yara infeksiyasi belgilari (kengayuvchi qizarish, yiring, isitma)",
                "Qizib ketish, bosh aylanishi yoki nazorat qilib boʻlmaydigan ogʻriq",
            ],
            "uz-Cyrl": [
                "Терининг йиртилиши, қон кетиши, янги пуфакчалар ёки тери трансплантати силжиши",
                "Яра инфекцияси белгилари (кенгаювчи қизариш, йиринг, иситма)",
                "Қизиб кетиш, бош айланиши ёки назорат қилиб бўлмайдиган оғриқ",
            ],
        },
        "rpe_target": "Gentle sustained tension to scar blanching without tearing; RPE 3-6/10 for conditioning",
        "hr_target": "50-75% HRR during subacute/chronic aerobic conditioning in cool environment",
        "domain_key": "burns",
    },
    "sports": {
        "subspecialty": "Sports Injury & Return-to-Sport Rehabilitation",
        "icf_codes": ["b730", "b735", "b755", "d455", "d920"],
        "default_conditions": ["acl_reconstruction_rts", "achilles_tendinopathy", "hamstring_strain", "groin_adductor_injury", "ankle_sprain_rts"],
        "default_phases": ["subacute", "strengthening", "advanced", "return_to_sport", "maintenance"],
        "supervision_default": "sports_physiotherapist_criteria_based",
        "vitals": "Pain NRS (<= 3/10), 24h tendon/joint soreness response, limb symmetry index (LSI), landing quality",
        "absolute_contra": [
            "unhealed_graft_or_fracture_before_criteria_based_stage_clearance",
            "acute_joint_effusion_or_giving_way_during_plyometric_or_cutting_drills",
            "acute_muscle_tear_grade_3_without_orthopedic_clearance",
        ],
        "relative_contra": [
            "limb_symmetry_index_below_80_pct_before_running_or_below_90_pct_before_pivoting",
            "progressive_tendon_stiffness_next_morning_above_baseline",
        ],
        "precautions": [
            "enforce_48h_recovery_between_heavy_eccentric_or_plyometric_loading_sessions",
            "verify_dynamic_knee_valgus_control_before_increasing_hop_or_cutting_speed",
            "complete_10_min_neuromuscular_warmup_before_high_velocity_drills",
        ],
        "stop_criteria": {
            "en": [
                "Acute pop, giving way, joint effusion, or sharp localized tendon/muscle pain > 4/10",
                "Loss of landing alignment (dynamic valgus collapse) due to neuromuscular fatigue",
                "Morning tendon stiffness or joint swelling worsening 24h post-session",
            ],
            "ru": [
                "Щелчок, подкашивание, выпот в суставе или острая локальная боль в сухожилии/мышце > 4/10",
                "Потеря контроля приземления (динамический вальгус) на фоне усталости",
                "Усиление утренней скованности сухожилия или отека сустава через 24 часа",
            ],
            "uz-Latn": [
                "Qirsillash, boʻgʻim boʻshashishi, shish yoki pay/mushakda > 4/10 keskin ogʻriq",
                "Charchoq tufayli qoʻnish nazorati yoʻqolishi (dinamik valgus)",
                "Mashgʻulotdan 24 soat oʻtgach ertalabki pay qotishi yoki boʻgʻim shishi kuchayishi",
            ],
            "uz-Cyrl": [
                "Қирсиллаш, бўғим бўшашиши, шиш ёки пай/мушакда > 4/10 кескин оғриқ",
                "Чарчоқ туфайли қўниш назорати йўқолиши (динамик вальгус)",
                "Машғулотдан 24 соат ўтгач эрталабки пай қотиши ёки бўғим шиши кучайиши",
            ],
        },
        "rpe_target": "RPE 6-8/10 for late-stage strength/power; crisp technical quality on plyometrics",
        "hr_target": "Sport-specific interval zones once medically cleared",
        "domain_key": "sports",
    },
    "oncology": {
        "subspecialty": "Oncology Rehabilitation (ACSM Roundtable 2019 / ASCO 2022)",
        "icf_codes": ["b455", "b730", "b130", "d450", "d230"],
        "default_conditions": ["cancer_related_fatigue", "post_cancer_surgery_recovery", "chemotherapy_deconditioning", "cipn"],
        "default_phases": ["acute", "subacute", "chronic", "maintenance"],
        "supervision_default": "oncology_rehab_clinician_screened_then_supervised_or_home",
        "vitals": "CBC thresholds (platelets, hemoglobin, ANC), resting HR/BP, fatigue NRS, peripheral neuropathy check",
        "absolute_contra": [
            "severe_thrombocytopenia_platelets_below_20000_or_active_bleeding",
            "severe_anemia_hb_below_8_g_dl_with_symptomatic_hypoxia_or_tachycardia",
            "unstable_bone_metastases_with_impending_pathologic_fracture_at_loaded_site",
            "neutropenic_fever_or_acute_post_chemotherapy_cardiotoxicity",
        ],
        "relative_contra": [
            "platelets_20000_to_50000_restrict_to_low_resistance_no_impact",
            "stable_bone_metastases_avoid_high_torque_or_impact_at_affected_bone",
            "indwelling_picc_or_port_restrict_ipsilateral_heavy_overhead_loading",
        ],
        "precautions": [
            "review_recent_cbc_bone_scan_and_cardiotoxic_regimen_history_before_progression",
            "avoid_public_gyms_and_pools_during_severe_neutropenia_or_radiation_skin_reactions",
            "adapt_intensity_on_chemotherapy_nadir_days_using_rpe_autoregulation",
        ],
        "stop_criteria": {
            "en": [
                "New localized bone pain, back pain with leg weakness, or suspected fracture",
                "Fever >= 38.0 C, unusual bruising/bleeding, or severe dizziness/dyspnea",
                "Chest pain, irregular heartbeat, or new limb swelling (DVT or lymphedema)",
            ],
            "ru": [
                "Новая локализованная боль в костях, боль в спине со слабостью ног или подозрение на перелом",
                "Лихорадка >= 38.0 C, необычные синяки/кровоточивость или выраженное головокружение/одышка",
                "Боль в груди, перебои в сердце или новый отек конечности (ТГВ или лимфедема)",
            ],
            "uz-Latn": [
                "Suyakda yangi lokal ogʻriq, oyoq kuchsizligi bilan bel ogʻrigʻi yoki sinish shubhasi",
                "Isitma >= 38.0 C, noodatiy koʻkarish/qonash yoki kuchli bosh aylanishi/nafas qisishi",
                "Koʻkrak ogʻrigʻi, yurak urishi buzilishi yoki qoʻl-oyoqda yangi shish (TGV yoki limfedema)",
            ],
            "uz-Cyrl": [
                "Суякда янги локал оғриқ, оёқ кучсизлиги билан бел оғриғи ёки синиш шубҳаси",
                "Иситма >= 38.0 C, ноодатий кўкариш/қонаш ёки кучли бош айланиши/нафас қисиши",
                "Кўкрак оғриғи, юрак уриши бузилиши ёки қўл-оёқда янги шиш (ТГВ ёки лимфедема)",
            ],
        },
        "rpe_target": "RPE 11-14 (Borg 6-20) / RPE 3-6/10 autoregulated to treatment cycle",
        "hr_target": "60-75% HRmax (moderate aerobic 3x30 min/wk per ACSM 2019)",
        "domain_key": "oncology",
    },
    "vestibular": {
        "subspecialty": "Vestibular & Balance Rehabilitation (APTA CPG 2022)",
        "icf_codes": ["b235", "b240", "b755", "d410", "d450"],
        "default_conditions": ["peripheral_vestibular_hypofunction", "bppv", "vestibular_neuritis", "motion_sensitivity", "persistent_postural_perceptual_dizziness"],
        "default_phases": ["acute", "subacute", "chronic", "maintenance"],
        "supervision_default": "vestibular_therapist_assessed_then_home_daily",
        "vitals": "Vertigo/dizziness NRS 0-10 before, during, and 15-20 min post-session; fall safety",
        "absolute_contra": [
            "acute_central_vestibular_stroke_signs_hints_central_ataxia_diplopia_dysarthria",
            "unstable_cervical_spine_or_vertebral_artery_dissection_for_positional_maneuvers",
            "acute_uncontrolled_meniere_drop_attack",
        ],
        "relative_contra": [
            "severe_cervical_spondylosis_modify_dix_hallpike_epley_with_tilt_table",
            "recent_retinal_detachment_or_high_fall_risk_without_spotting",
        ],
        "precautions": [
            "provoke_only_mild_to_moderate_dizziness_that_settles_within_15_to_20_minutes",
            "perform_standing_gaze_exercises_near_corner_or_sturdy_support",
            "verify_vestibular_suppressant_medication_review_with_prescribing_physician",
        ],
        "stop_criteria": {
            "en": [
                "Severe nausea/vomiting or vertigo failing to settle within 20-30 minutes",
                "Central red flags: double vision, slurred speech, limb weakness, sudden hearing loss, or severe headache",
                "Near-fall or syncope",
            ],
            "ru": [
                "Выраженная тошнота/рвота или головокружение, не стихающее в течение 20-30 минут",
                "Центральные красные флаги: двоение, нарушение речи, слабость конечности, внезапная глухота или сильная головная боль",
                "Риск падения или обморок",
            ],
            "uz-Latn": [
                "Kuchli koʻngil aynishi/qusish yoki 20-30 daqiqada bosilmaydigan bosh aylanishi",
                "Markaziy xavf belgilari: ikkilanib koʻrish, nutq buzilishi, qoʻl-oyoq kuchsizligi, toʻsatdan karlik yoki kuchli bosh ogʻrigʻi",
                "Yiqilish xavfi yoki hushdan ketish",
            ],
            "uz-Cyrl": [
                "Кучли кўнгил айниши/қусиш ёки 20-30 дақиқада босилмайдиган бош айланиши",
                "Марказий хавф белгилари: иккиланиб кўриш, нутқ бузилиши, қўл-оёқ кучсизлиги, тўсатдан карлик ёки кучли бош оғриғи",
                "Йиқилиш хавфи ёки ҳушдан кетиш",
            ],
        },
        "rpe_target": "Dizziness symptom provocation 3-5/10 settling within 15-20 min",
        "hr_target": "Not primary target",
        "domain_key": "vestibular",
    },
    "amputee_prosthetic": {
        "subspecialty": "Amputation & Prosthetic Rehabilitation (VA/DoD / ISPO)",
        "icf_codes": ["s750", "b710", "b730", "b770", "d450"],
        "default_conditions": ["transtibial_amputation", "transfemoral_amputation", "pre_prosthetic_conditioning", "prosthetic_gait_training"],
        "default_phases": ["postoperative", "subacute", "chronic", "community"],
        "supervision_default": "prosthetic_rehab_therapist_supervised",
        "vitals": "Residual limb skin inspection before/after donning, vascular status of intact limb, HR/BP",
        "absolute_contra": [
            "open_unhealed_residual_limb_wound_or_active_stump_infection_for_socket_weight_bearing",
            "acute_dvt_or_critical_limb_ischemia_in_contralateral_limb",
            "unstable_cardiopulmonary_status",
        ],
        "relative_contra": [
            "poorly_fitting_prosthetic_socket_causing_redness_persisting_over_20_min",
            "uncontrolled_phantom_limb_pain_or_severe_hip_knee_flexion_contracture",
        ],
        "precautions": [
            "inspect_residual_limb_and_contralateral_foot_skin_before_and_after_every_session",
            "prevent_hip_and_knee_flexion_contractures_avoid_pillows_under_residual_limb",
            "verify_prosthetic_alignment_suspension_and_parallel_bar_support_during_early_gait",
        ],
        "stop_criteria": {
            "en": [
                "Skin breakdown, blistering, persistent redness > 20 min, or wound drainage on residual limb",
                "Prosthetic mechanical loosening, pistoning, or loss of alignment",
                "Contralateral claudication, chest pain, or fall risk",
            ],
            "ru": [
                "Повреждение кожи, пузыри, стойкое покраснение > 20 мин или отделяемое на культе",
                "Ослабление крепления протеза, поршневание или нарушение соосности",
                "Перемежающаяся хромота на сохранной ноге, боль в груди или риск падения",
            ],
            "uz-Latn": [
                "Choʻltoqda teri shikastlanishi, pufakcha, > 20 daqiqa qizarish yoki ajralma",
                "Protez mahkamlanishining boʻshashishi, sirpanishi yoki oʻq buzilishi",
                "Sogʻ oyoqda oqsoqlanish ogʻrigʻi, koʻkrak ogʻrigʻi yoki yiqilish xavfi",
            ],
            "uz-Cyrl": [
                "Чўлтоқда тери шикастланиши, пуфакча, > 20 дақиқа қизариш ёки ажралма",
                "Протез маҳкамланишининг бўшашиши, сирпаниши ёки ўқ бузилиши",
                "Соғ оёқда оқсоқланиш оғриғи, кўкрак оғриғи ёки йиқилиш хавфи",
            ],
        },
        "rpe_target": "RPE 11-14 (Borg 6-20); progressive weight-bearing tolerance",
        "hr_target": "40-70% HRR (note higher energy cost of prosthetic gait)",
        "domain_key": "amputation_prosthetic",
    },
    "hand_therapy": {
        "subspecialty": "Hand & Upper Extremity Rehabilitation (APTA / ASHT)",
        "icf_codes": ["b710", "b730", "d440", "d445"],
        "default_conditions": ["flexor_tendon_repair", "distal_radius_fracture", "carpal_tunnel_syndrome", "hand_osteoarthritis", "crps_hand"],
        "default_phases": ["postoperative", "acute", "subacute", "chronic"],
        "supervision_default": "certified_hand_therapist_protocol_guided",
        "vitals": "Digital edema/volumetry, pain NRS, tendon glide integrity, sensory/capillary refill",
        "absolute_contra": [
            "active_resisted_flexion_before_surgeon_cleared_tendon_repair_window",
            "unstable_metacarpal_or_phalangeal_fracture_without_fixation_clearance",
            "acute_deep_space_hand_infection_or_compartment_syndrome",
        ],
        "relative_contra": [
            "crps_flare_avoid_forceful_passive_stretching_use_graded_motor_imagery",
            "acute_neuropathic_nerve_tension_symptoms_limit_nerve_glide_amplitude",
        ],
        "precautions": [
            "follow_exact_postoperative_tendon_zone_and_orthosis_wear_protocol",
            "elevate_hand_and_monitor_digital_swelling_and_color_after_sessions",
            "keep_exercises_pain_free_and_smooth_to_prevent_tendon_adhesions_or_rupture",
        ],
        "stop_criteria": {
            "en": [
                "Sudden snapping sensation or abrupt loss of active finger flexion/extension (suspected tendon rupture)",
                "Increasing digital numbness, pallor, cyanosis, or severe throbbing pain",
                "Wound redness, drainage, or fever",
            ],
            "ru": [
                "Внезапный щелчок или резкая потеря активного сгибания/разгибания пальца (подозрение на разрыв сухожилия)",
                "Нарастающее онемение, бледность, цианоз пальцев или сильная пульсирующая боль",
                "Покраснение раны, отделяемое или лихорадка",
            ],
            "uz-Latn": [
                "Toʻsatdan qirsillash yoki barmoq faol bukilishi/yozilishining keskin yoʻqolishi (pay uzilishi shubhasi)",
                "Barmoqlarda kuchayuvchi uvishish, oqarish, koʻkarish yoki kuchli loʻqillovchi ogʻriq",
                "Yarada qizarish, ajralma yoki isitma",
            ],
            "uz-Cyrl": [
                "Тўсатдан қирсиллаш ёки бармоқ фаол букилиши/ёзилишининг кескин йўқолиши (пай узилиши шубҳаси)",
                "Бармоқларда кучаювчи увишиш, оқариш, кўкариш ёки кучли лўқилловчи оғриқ",
                "Ярада қизариш, ажралма ёки иситма",
            ],
        },
        "rpe_target": "Pain-free controlled glide/activation (NRS <= 2-3/10)",
        "hr_target": "Not applicable",
        "domain_key": "hand_upper_extremity",
    },
    "icu_pics": {
        "subspecialty": "ICU Early Mobilization & Post-Intensive Care Syndrome (SCCM PADIS / TEAM / NICE CG83)",
        "icf_codes": ["b440", "b455", "b730", "d410", "d415"],
        "default_conditions": ["icu_acquired_weakness", "post_intensive_care_syndrome", "critical_illness_polyneuropathy", "prolonged_mechanical_ventilation"],
        "default_phases": ["acute", "subacute", "chronic"],
        "supervision_default": "direct_icu_multidisciplinary_clinician_supervision",
        "vitals": "Continuous ECG, MAP (65-110 mmHg), HR, SpO2 (>= 90%), RR, RASS (-1 to +1), ventilator FiO2/PEEP, line security",
        "absolute_contra": [
            "hemodynamic_instability_map_below_65_or_escalating_high_dose_vasopressors",
            "severe_hypoxemia_fio2_over_0_6_peep_over_10_or_spo2_below_88",
            "acute_myocardial_ischemia_or_uncontrolled_arrhythmia",
            "unstable_spine_or_unsecured_airway_femoral_ecmo_cannula_without_protocol",
        ],
        "relative_contra": [
            "deep_sedation_rass_below_minus_2_or_severe_agitation_rass_over_plus_2",
            "active_bleeding_or_open_abdomen_restrict_to_in_bed_passive_rom",
        ],
        "precautions": [
            "secure_endotracheal_tube_central_lines_arterial_lines_and_drains_prior_to_every_move",
            "verify_icu_team_safety_checklist_before_edge_of_bed_or_standing_transfer",
            "monitor_for_delayed_fatigue_and_orthostasis_after_icu_discharge",
        ],
        "stop_criteria": {
            "en": [
                "MAP < 65 or > 110 mmHg, HR drop > 20% or > 130 bpm, or new arrhythmia",
                "SpO2 < 88%, RR > 35/min, or severe ventilator dyssynchrony",
                "Line/tube tension, sudden agitation/delirium, or patient distress",
            ],
            "ru": [
                "СрАД < 65 или > 110 мм рт. ст., снижение ЧСС > 20% или ЧСС > 130 уд/мин, новая аритмия",
                "SpO2 < 88%, ЧДД > 35/мин или выраженная десинхронизация с ИВЛ",
                "Натяжение катетеров/трубок, внезапное возбуждение/делирий или дистресс пациента",
            ],
            "uz-Latn": [
                "Oʻrtacha arterial bosim < 65 yoki > 110 mmHg, YuQS > 20% tushishi yoki > 130 zarba/daq, yangi aritmiya",
                "SpO2 < 88%, nafas soni > 35/daq yoki IVL bilan keskin dissinxroniya",
                "Kateter/naycha tortilishi, toʻsatdan qoʻzgʻalish/deliriy yoki bemor bezovtaligi",
            ],
            "uz-Cyrl": [
                "Ўртача артериал босим < 65 ёки > 110 mmHg, ЮҚС > 20% тушиши ёки > 130 зарба/дақ, янги аритмия",
                "SpO2 < 88%, нафас сони > 35/дақ ёки ИВЛ билан кескин диссинхрония",
                "Катетер/найча тортилиши, тўсатдан қўзғалиш/делирий ёки бемор безовталиги",
            ],
        },
        "rpe_target": "RPE 11-13 (Borg 6-20) or RASS 0 to -1 comfort in ICU",
        "hr_target": "Keep HR within +20-30 bpm of resting baseline and < 130 bpm",
        "domain_key": "icu_pics",
    },
    "dysphagia": {
        "subspecialty": "Dysphagia & Orofacial Rehabilitation (ESSD / ASHA)",
        "icf_codes": ["b5105", "b510", "b730", "d550", "d560"],
        "default_conditions": ["oropharyngeal_dysphagia", "post_stroke_dysphagia", "parkinson_dysphagia", "head_neck_cancer_dysphagia"],
        "default_phases": ["acute", "subacute", "chronic", "maintenance"],
        "supervision_default": "speech_language_pathologist_supervised_initially",
        "vitals": "SpO2, wet/gurgly vocal quality, coughing/choking signs, fatigue, upright posture >= 60-90 deg",
        "absolute_contra": [
            "reduced_consciousness_or_inability_to_protect_airway_for_oral_bolus_trials",
            "uncontrolled_aspiration_pneumonia_without_instrumental_swallow_clearance_fees_vfss",
            "cervical_spine_instability_for_shaker_head_lift",
        ],
        "relative_contra": [
            "severe_hypertension_or_cardiac_disease_avoid_prolonged_valsalva_in_supraglottic_swallow",
            "severe_xerostomia_or_oral_mucositis_adapt_non_bolus_exercises",
        ],
        "precautions": [
            "perform_strictly_upright_90_degrees_and_keep_upright_30_min_after_oral_practice",
            "perform_oral_hygiene_before_and_after_swallow_rehab_to_reduce_aspiration_pneumonia_risk",
            "confirm_instrumental_evaluation_vfss_or_fees_before_advancing_bolus_consistency",
        ],
        "stop_criteria": {
            "en": [
                "Choking, coughing, throat clearing, wet/gurgly voice, or SpO2 drop >= 3%",
                "Severe throat/neck pain, dizziness, or respiratory distress",
                "Marked oral-motor fatigue or reduced alertness",
            ],
            "ru": [
                "Поперхивание, кашель, влажный/булькающий голос или снижение SpO2 >= 3%",
                "Выраженная боль в горле/шее, головокружение или затруднение дыхания",
                "Выраженное утомление орофациальных мышц или снижение ясности сознания",
            ],
            "uz-Latn": [
                "Tiqilish, yoʻtal, nam/gʻuldiragan ovoz yoki SpO2 >= 3% ga tushishi",
                "Tomoq/boʻyinda kuchli ogʻriq, bosh aylanishi yoki nafas qiyinlashishi",
                "Yutish mushaklarining kuchli charchashi yoki hushyorlik pasayishi",
            ],
            "uz-Cyrl": [
                "Тиқилиш, йўтал, нам/ғулдираган овоз ёки SpO2 >= 3% га тушиши",
                "Томоқ/бўйинда кучли оғриқ, бош айланиши ёки нафас қийинлашиши",
                "Ютиш мушакларининг кучли чарчаши ёки ҳушёрлик пасайиши",
            ],
        },
        "rpe_target": "Controlled high-effort targeted swallow/lingual activation without aspiration",
        "hr_target": "Not applicable; avoid Valsalva in cardiac patients",
        "domain_key": "dysphagia_orofacial",
    },
    "spinal_cord_injury": {
        "subspecialty": "Spinal Cord Injury Rehabilitation (ISCoS / PVA / Martin Ginis 2018)",
        "icf_codes": ["b730", "b710", "b455", "d420", "d465"],
        "default_conditions": ["spinal_cord_injury_paraplegia", "spinal_cord_injury_tetraplegia", "neurogenic_autonomic_dysfunction"],
        "default_phases": ["acute", "subacute", "chronic", "community"],
        "supervision_default": "sci_rehab_specialist_supervised",
        "vitals": "BP (autonomic dysreflexia if injury >= T6; orthostatic hypotension), skin pressure checks, HR (blunted >= T4)",
        "absolute_contra": [
            "unstable_spinal_column_fracture_without_neurosurgical_stabilization_clearance",
            "active_autonomic_dysreflexia_sbp_rise_over_20_to_40_above_baseline_with_pounding_headache",
            "active_stage_3_or_4_pressure_injury_over_loaded_seating_surface",
        ],
        "relative_contra": [
            "severe_orthostatic_hypotension_use_abdominal_binder_and_compression_stockings",
            "heterotopic_ossification_or_severe_osteoporosis_avoid_forceful_passive_rom",
            "impaired_thermoregulation_above_t6_avoid_hot_environments",
        ],
        "precautions": [
            "empty_bladder_and_check_catheter_kinks_before_exercise_in_injuries_t6_and_above",
            "protect_shoulder_rotator_cuff_balance_pulling_and_pushing_loads_in_wheelchair_users",
            "perform_pressure_relief_every_15_to_30_minutes_and_inspect_insensate_skin",
        ],
        "stop_criteria": {
            "en": [
                "Autonomic dysreflexia signs (pounding headache, flushing/sweating above lesion, sudden BP spike) — sit upright and check bladder immediately",
                "Symptomatic orthostatic hypotension, dizziness, or presyncope",
                "New neuropathic pain, worsening sensory/motor level, or skin shear injury",
            ],
            "ru": [
                "Признаки автономной дисрефлексии (пульсирующая головная боль, потливость выше уровня травмы, скачок АД) — усадить и срочно проверить мочевой пузырь",
                "Симптомная ортостатическая гипотензия, головокружение или предобморочное состояние",
                "Новая нейропатическая боль, ухудшение уровня чувствительности/движений или повреждение кожи",
            ],
            "uz-Latn": [
                "Avtonom disrefleksiya belgilari (loʻqillovchi bosh ogʻrigʻi, shikastlanishdan yuqorida terlash, bosim keskin koʻtarilishi) — darhol oʻtqazing va qovuqni tekshiring",
                "Simptomli ortostatik gipotenziya, bosh aylanishi yoki hushdan ketish xavfi",
                "Yangi nevropatik ogʻriq, sezgi/harakat darajasi yomonlashishi yoki teri shikastlanishi",
            ],
            "uz-Cyrl": [
                "Автоном дисрефлексия белгилари (лўқилловчи бош оғриғи, шикастланишдан юқорида терлаш, босим кескин кўтарилиши) — дарҳол ўтқазинг ва қовуқни текширинг",
                "Симптомли ортостатик гипотензия, бош айланиши ёки ҳушдан кетиш хавфи",
                "Янги невропатик оғриқ, сезги/ҳаракат даражаси ёмонлашиши ёки тери шикастланиши",
            ],
        },
        "rpe_target": "RPE 12-15 (Borg 6-20) — essential when HR response is blunted (>= T4)",
        "hr_target": "Use Borg RPE for >= T4 lesions (blunted sympathetic HR); 50-80% HRR for lower lesions",
        "domain_key": "sci",
    },
    "metabolic": {
        "subspecialty": "Metabolic, Obesity & Type 2 Diabetes Rehabilitation (ADA 2022 / ACSM / EASO)",
        "icf_codes": ["b540", "b455", "b730", "d450", "d570"],
        "default_conditions": ["type_2_diabetes", "obesity", "metabolic_syndrome", "sarcopenic_obesity", "prediabetes"],
        "default_phases": ["subacute", "chronic", "maintenance", "community"],
        "supervision_default": "clinician_prescribed_independent_or_group",
        "vitals": "Capillary blood glucose pre/post exercise if on insulin or sulfonylureas, BP, HR, foot inspection",
        "absolute_contra": [
            "hypoglycemia_bg_below_70_mg_dl_treat_with_15g_carbs_before_exercise",
            "hyperglycemia_bg_over_250_mg_dl_with_ketones_or_diabetic_ketoacidosis",
            "active_unoffloaded_diabetic_foot_ulcer_for_weight_bearing_exercise",
            "untreated_proliferative_diabetic_retinopathy_for_heavy_valsalva_or_high_impact",
        ],
        "relative_contra": [
            "peripheral_neuropathy_use_non_weight_bearing_or_protective_footwear",
            "autonomic_neuropathy_use_rpe_and_monitor_orthostatic_bp_and_hydration",
        ],
        "precautions": [
            "inspect_feet_before_and_after_exercise_and_wear_seamless_supportive_footwear",
            "carry_fast_acting_carbohydrates_if_using_insulin_or_sulfonylureas",
            "prioritize_joint_sparing_low_impact_progression_in_class_ii_iii_obesity",
        ],
        "stop_criteria": {
            "en": [
                "Hypoglycemia symptoms (tremor, sweating, confusion) or blood glucose < 70 mg/dL",
                "Chest pain, severe dyspnea, dizziness, or new visual floaters/flashes",
                "New foot blister, redness, or acute joint pain",
            ],
            "ru": [
                "Симптомы гипогликемии (дрожь, потливость, спутанность) или глюкоза крови < 3.9 ммоль/л (70 мг/дл)",
                "Боль в груди, выраженная одышка, головокружение или новые вспышки/мушки в глазах",
                "Новые потертости, покраснение стопы или острая боль в суставе",
            ],
            "uz-Latn": [
                "Gipoglikemiya belgilari (qaltirash, terlash, ong chalkashishi) yoki qon shakari < 3.9 mmol/l (70 mg/dl)",
                "Koʻkrak ogʻrigʻi, kuchli nafas qisishi, bosh aylanishi yoki koʻzda yangi chaqnashlar",
                "Oyoqda yangi qadoq/qizarish yoki boʻgʻimda oʻtkir ogʻriq",
            ],
            "uz-Cyrl": [
                "Гипогликемия белгилари (қалтираш, терлаш, онг чалкашиши) ёки қон шакари < 3.9 ммоль/л (70 мг/дл)",
                "Кўкрак оғриғи, кучли нафас қисиши, бош айланиши ёки кўзда янги чақнашлар",
                "Оёқда янги қадоқ/қизариш ёки бўғимда ўткир оғриқ",
            ],
        },
        "rpe_target": "RPE 11-15 (Borg 6-20); >= 150 min/wk moderate aerobic + 2-3x/wk resistance (ADA)",
        "hr_target": "50-75% HRR (use RPE if autonomic neuropathy or beta-blocker)",
        "domain_key": "metabolic_obesity",
    },
}

# Remaining 18 specialized clinical domains mapped cleanly with their specific ICF, conditions, phases, safety, and domain_key
EXTRA_SPECIALTY_PROFILES: dict[str, dict] = {
    "lymphedema": {
        "subspecialty": "Lymphedema & Complete Decongestive Therapy Exercise (APTA 2020)",
        "icf_codes": ["b435", "b710", "b730", "d445"],
        "default_conditions": ["breast_cancer_related_lymphedema", "lower_limb_lymphedema", "post_lymphadenectomy"],
        "default_phases": ["subacute", "chronic", "maintenance"],
        "supervision_default": "lymphedema_therapist_guided_then_home",
        "absolute_contra": ["acute_cellulitis_or_lymphangitis_of_affected_limb", "acute_deep_vein_thrombosis", "decompensated_congestive_heart_failure"],
        "relative_contra": ["unfitted_or_tourniquet_compression_garment", "open_skin_wound_on_affected_limb"],
        "precautions": ["wear_prescribed_compression_garment_or_bandage_during_exercise", "begin_with_proximal_diaphragmatic_and_nodal_clearance_before_distal_pumping", "monitor_limb_heaviness_tightness_and_circumference_after_progression"],
        "domain_key": "oncology",
        "base": "oncology",
    },
    "speech_language": {
        "subspecialty": "Speech, Voice & Aphasia Neurorehabilitation (ASHA / AHA)",
        "icf_codes": ["b167", "b310", "b320", "d310", "d330"],
        "default_conditions": ["post_stroke_aphasia", "dysarthria", "apraxia_of_speech", "parkinson_hypophonia"],
        "default_phases": ["acute", "subacute", "chronic", "community"],
        "supervision_default": "speech_language_pathologist_guided_with_caregiver",
        "absolute_contra": ["acute_laryngeal_edema_or_stridor", "acute_vocal_fold_hemorrhage_requiring_voice_rest"],
        "relative_contra": ["severe_cognitive_delirium", "uncontrolled_respiratory_fatigue"],
        "precautions": ["maintain_hydration_and_avoid_throat_straining_or_shouting", "use_quiet_low_distraction_environment_and_visual_cues"],
        "domain_key": "cognitive_speech",
        "base": "dysphagia",
    },
    "cognitive_rehab": {
        "subspecialty": "Cognitive Neurorehabilitation (INCOG 2.0 / WHO PIR)",
        "icf_codes": ["b140", "b144", "b164", "d175", "d230"],
        "default_conditions": ["post_tbi_cognitive_impairment", "post_stroke_cognitive_impairment", "unilateral_spatial_neglect", "executive_dysfunction"],
        "default_phases": ["subacute", "chronic", "community"],
        "supervision_default": "neuropsychologist_or_ot_guided_with_caregiver",
        "absolute_contra": ["acute_uncontrolled_delirium_or_acute_psychosis", "evolving_intracranial_pathology"],
        "relative_contra": ["severe_post_concussion_headache_or_photophobia_flare"],
        "precautions": ["keep_sessions_structured_short_and_errorless_during_early_learning", "monitor_cognitive_fatigue_and_irritability_and_insert_scheduled_breaks"],
        "domain_key": "tbi",
        "base": "neuro",
    },
    "wheelchair_seating": {
        "subspecialty": "Wheelchair Mobility, Seating & Pressure Management (ISCoS / WHO)",
        "icf_codes": ["d465", "d420", "b810", "b730"],
        "default_conditions": ["wheelchair_mobility_dependence", "spinal_cord_injury", "severe_neuromuscular_mobility_limitation"],
        "default_phases": ["subacute", "chronic", "community", "maintenance"],
        "supervision_default": "rehab_therapist_supervised_for_skills_then_independent",
        "absolute_contra": ["active_ischial_or_sacral_pressure_ulcer_over_loaded_cushion_without_offloading", "unstable_spine_or_unsecured_anti_tippers_on_wheelie_training"],
        "relative_contra": ["acute_shoulder_impingement_or_rotator_cuff_tear"],
        "precautions": ["use_spotter_strap_or_therapist_spotting_for_curb_and_wheelie_skills", "check_tire_pressure_brakes_cushion_inflation_and_skin_every_session"],
        "domain_key": "sci",
        "base": "spinal_cord_injury",
    },
    "assistive_orthotic": {
        "subspecialty": "Assistive Technology & Orthotic Mobility Training (WHO PIR)",
        "icf_codes": ["d450", "d465", "b770", "e120"],
        "default_conditions": ["foot_drop_afo_use", "gait_aid_training", "upper_limb_orthosis_rehabilitation", "post_stroke_mobility"],
        "default_phases": ["acute", "subacute", "chronic", "community"],
        "supervision_default": "therapist_fitted_and_checked_then_home",
        "absolute_contra": ["open_skin_ulceration_or_severe_edema_under_rigid_orthosis", "broken_or_improperly_sized_mobility_aid"],
        "relative_contra": ["severe_sensory_loss_requiring_frequent_skin_checks_every_30_min"],
        "precautions": ["verify_device_height_rubber_tips_and_orthosis_strap_pressure_before_use", "inspect_skin_for_redness_lasting_over_20_min_after_removal"],
        "domain_key": "occupational_functional",
        "base": "occupational",
    },
    "low_vision": {
        "subspecialty": "Low Vision & Visual-Perceptual Rehabilitation (WHO PIR Sensory)",
        "icf_codes": ["b210", "b215", "d110", "d460"],
        "default_conditions": ["post_stroke_hemianopia", "age_related_low_vision", "visual_scanning_deficit"],
        "default_phases": ["subacute", "chronic", "community"],
        "supervision_default": "vision_rehab_or_ot_guided",
        "absolute_contra": ["acute_retinal_detachment_or_acute_angle_closure_glaucoma", "uninvestigated_sudden_vision_loss"],
        "relative_contra": ["severe_migraine_or_vestibular_headache_provocation"],
        "precautions": ["optimize_glare_free_high_contrast_lighting_and_clear_floor_hazards", "take_visual_rest_breaks_every_10_to_15_minutes_to_prevent_eye_strain"],
        "domain_key": "occupational_functional",
        "base": "occupational",
    },
    "hearing_auditory": {
        "subspecialty": "Auditory & Communication Rehabilitation (WHO PIR Sensory)",
        "icf_codes": ["b230", "d115", "d310", "d350"],
        "default_conditions": ["sensorineural_hearing_loss", "cochlear_implant_auditory_training", "auditory_processing_rehab"],
        "default_phases": ["subacute", "chronic", "community"],
        "supervision_default": "audiologist_or_slp_guided_then_home",
        "absolute_contra": ["acute_otitis_media_with_purulent_drainage_for_in_ear_aid_insertion", "uninvestigated_sudden_sensorineural_hearing_loss"],
        "relative_contra": ["severe_tinnitus_or_hyperacusis_exacerbation_at_high_volume"],
        "precautions": ["verify_hearing_aid_or_processor_settings_and_safe_comfortable_volume", "practice_initially_in_quiet_room_before_progressing_to_background_noise"],
        "domain_key": "occupational_functional",
        "base": "occupational",
    },
    "vocational_community": {
        "subspecialty": "Vocational & Community Reintegration Rehabilitation (AOTA / WHO)",
        "icf_codes": ["d845", "d850", "d910", "d460", "d470"],
        "default_conditions": ["return_to_work_conditioning", "community_mobility_reintegration", "work_ergonomic_reconditioning"],
        "default_phases": ["chronic", "community", "maintenance"],
        "supervision_default": "occupational_or_vocational_therapist_guided",
        "absolute_contra": ["uncontrolled_seizures_or_syncope_for_driving_or_heavy_machinery_simulation", "acute_medical_instability"],
        "relative_contra": ["unmet_ergonomic_work_restrictions_or_severe_cognitive_fatigue"],
        "precautions": ["simulate_job_demands_gradually_with_ergonomic_pacing_and_microbreaks", "verify_medical_fitness_before_heavy_lifting_or_commercial_driving"],
        "domain_key": "occupational_functional",
        "base": "occupational",
    },
    "long_covid": {
        "subspecialty": "Post-COVID-19 Condition Rehabilitation (WHO / NICE NG188)",
        "icf_codes": ["b455", "b440", "b130", "d230"],
        "default_conditions": ["post_covid_19_condition", "post_viral_fatigue", "post_covid_dyspnea", "post_covid_autonomic_dysfunction"],
        "default_phases": ["subacute", "chronic", "maintenance"],
        "supervision_default": "symptom_titrated_clinician_monitored",
        "absolute_contra": ["suspected_post_covid_myocarditis_or_pericarditis_without_cardiology_clearance", "unexplained_resting_hypoxemia_spo2_below_90_or_acute_pe"],
        "relative_contra": ["post_exertional_symptom_exacerbation_pese_do_not_use_fixed_graded_exercise_escalation", "postural_orthostatic_tachycardia_syndrome_start_recumbent"],
        "precautions": ["screen_for_pese_at_every_step_and_use_heart_rate_and_energy_pacing", "progress_only_after_7_days_without_delayed_symptom_crash", "monitor_spo2_and_orthostatic_hr_during_transitions"],
        "domain_key": "pulmonary",
        "base": "pulmonary",
    },
    "mental_psychosocial": {
        "subspecialty": "Psychosocial & Mind-Body Rehabilitation Support (WHO PIR)",
        "icf_codes": ["b152", "b134", "b130", "d240"],
        "default_conditions": ["rehabilitation_related_anxiety_depression", "sleep_disturbance_in_chronic_illness", "stress_related_autonomic_arousal"],
        "default_phases": ["subacute", "chronic", "community", "maintenance"],
        "supervision_default": "clinician_introduced_independent_daily_practice",
        "absolute_contra": ["acute_suicidal_crisis_or_acute_psychosis_requiring_urgent_psychiatric_care"],
        "relative_contra": ["severe_trauma_dissociation_triggered_by_eyes_closed_breathwork_keep_eyes_open"],
        "precautions": ["use_gentle_non_forced_breathing_without_hyperventilation", "integrate_with_mental_health_specialist_when_phq9_or_gad7_is_severe"],
        "domain_key": "chronic_pain",
        "base": "chronic_pain",
    },
    "neonatal_infant": {
        "subspecialty": "Neonatal & Infant Early Intervention (WHO / AAP)",
        "icf_codes": ["b760", "b750", "d410", "d440"],
        "default_conditions": ["preterm_infant_motor_delay", "congenital_muscular_torticollis", "infant_hypotonia", "high_risk_infant_development"],
        "default_phases": ["early_intervention", "developmental"],
        "supervision_default": "direct_parent_and_pediatric_specialist_supervision",
        "absolute_contra": ["apnea_bradycardia_desaturation_episodes_or_unstable_nicu_physiology", "unsupervised_prone_sleeping_tummy_time_only_while_awake_and_supervised"],
        "relative_contra": ["severe_gastroesophageal_reflux_wait_30_min_after_feeding_before_prone_play"],
        "precautions": ["always_keep_infant_awake_and_under_constant_visual_supervision_during_tummy_time", "stop_immediately_at_infant_stress_cues_color_change_or_respiratory_effort"],
        "domain_key": "pediatric",
        "base": "pediatric",
    },
    "renal": {
        "subspecialty": "Chronic Kidney Disease & Dialysis Rehabilitation (KDIGO / UKKA 2022)",
        "icf_codes": ["b455", "b730", "b540", "d450"],
        "default_conditions": ["chronic_kidney_disease", "hemodialysis_intradialytic_exercise", "renal_sarcopenia"],
        "default_phases": ["subacute", "chronic", "maintenance"],
        "supervision_default": "dialysis_or_rehab_clinician_supervised",
        "absolute_contra": ["severe_hyperkalemia_or_fluid_overload_with_pulmonary_edema", "intradialytic_hypotension_or_unstable_angina_arrhythmia", "heavy_resistance_or_bp_cuff_on_av_fistula_graft_arm"],
        "relative_contra": ["severe_renal_osteodystrophy_avoid_high_impact_axial_load", "active_peritoneal_dialysis_dwell_avoid_high_intra_abdominal_straining"],
        "precautions": ["protect_arteriovenous_fistula_or_graft_limb_never_compress_or_overload", "perform_intradialytic_exercise_during_first_2_hours_of_dialysis_when_hemodynamically_stable", "monitor_bp_and_rpe_rather_than_hr_alone"],
        "domain_key": "renal_prehab_palliative",
        "base": "cardiac",
    },
    "palliative_supportive": {
        "subspecialty": "Palliative & Supportive Care Rehabilitation (WHO / EAPC)",
        "icf_codes": ["b280", "b455", "b130", "d410", "d510"],
        "default_conditions": ["advanced_illness_functional_preservation", "palliative_dyspnea_management", "cancer_cachexia_supportive_rehab"],
        "default_phases": ["chronic", "maintenance"],
        "supervision_default": "palliative_clinician_or_caregiver_supported",
        "absolute_contra": ["imminent_active_dying_prioritize_comfort_only", "unstable_pathologic_fracture_or_spinal_cord_compression"],
        "relative_contra": ["severe_fatigue_or_delirium_adapt_to_passive_comfort_positioning"],
        "precautions": ["align_goals_strictly_with_patient_comfort_dignity_and_meaningful_function", "use_short_low_energy_bouts_with_generous_rest_and_fan_therapy_for_dyspnea"],
        "domain_key": "renal_prehab_palliative",
        "base": "oncology",
    },
    "prehabilitation_surgery": {
        "subspecialty": "Surgical Prehabilitation (Enhanced Recovery / Gillis 2022)",
        "icf_codes": ["b440", "b455", "b730", "d450"],
        "default_conditions": ["preoperative_abdominal_thoracic_surgery", "preoperative_arthroplasty_conditioning", "preoperative_inspiratory_training"],
        "default_phases": ["subacute", "chronic", "maintenance"],
        "supervision_default": "prehab_clinician_prescribed_home_or_supervised",
        "absolute_contra": ["unstable_cardiac_disease_or_symptomatic_severe_aortic_stenosis", "acute_bowel_obstruction_or_perforation_risk"],
        "relative_contra": ["severe_anemia_or_malnutrition_coordinate_with_nutrition_and_surgery_team"],
        "precautions": ["target_2_to_6_week_preoperative_window_combining_aerobic_resistance_and_imt", "avoid_excessive_soreness_or_injury_within_72_hours_of_scheduled_surgery"],
        "domain_key": "renal_prehab_palliative",
        "base": "cardiac",
    },
    "transplant": {
        "subspecialty": "Solid Organ & Hematopoietic Transplant Rehabilitation",
        "icf_codes": ["b455", "b730", "b435", "d450"],
        "default_conditions": ["post_heart_lung_transplant", "post_kidney_liver_transplant", "post_hsct_reconditioning"],
        "default_phases": ["postoperative", "subacute", "chronic", "maintenance"],
        "supervision_default": "transplant_rehab_specialist_supervised",
        "absolute_contra": ["acute_graft_rejection_episode_or_active_opportunistic_infection", "unstable_sternotomy_or_abdominal_incision_dehiscence"],
        "relative_contra": ["cardiac_denervation_post_heart_transplant_requires_extended_warmup_and_rpe_guidance", "steroid_induced_osteoporosis_and_myopathy"],
        "precautions": ["follow_strict_infection_control_hygiene_under_immunosuppression", "use_borg_rpe_for_heart_transplant_recipients_due_to_blunted_hr_kinetics", "protect_abdominal_or_sternal_incision_during_first_8_to_12_weeks"],
        "domain_key": "renal_prehab_palliative",
        "base": "cardiac",
    },
    "sexuality_fertility": {
        "subspecialty": "Sexual Function & Pelvic-Autonomic Rehabilitation",
        "icf_codes": ["b640", "b620", "b730", "d770"],
        "default_conditions": ["post_prostatectomy_sexual_rehab", "pelvic_floor_sexual_dysfunction", "chronic_illness_intimacy_positioning"],
        "default_phases": ["subacute", "chronic", "maintenance"],
        "supervision_default": "pelvic_rehab_specialist_counseling_and_home",
        "absolute_contra": ["recent_unstable_cardiac_event_within_clearing_window_per_princeton_consensus", "acute_pelvic_infection_or_unhealed_surgical_wound"],
        "relative_contra": ["pelvic_floor_hypertonicity_requiring_downtraining_prior_to_strengthening", "autonomic_dysreflexia_risk_in_sci_t6_and_above"],
        "precautions": ["ensure_cardiac_clearance_equivalent_to_3_to_5_mets_after_acs_or_cabg", "pair_pelvic_floor_relaxation_with_pain_free_ergonomic_positioning"],
        "domain_key": "pelvic_floor",
        "base": "pelvic_health_male",
    },
}


def get_specialty_profile(specialty: str) -> dict:
    sp = (specialty or "msk").strip().lower()
    if sp in SPECIALTY_ONTOLOGY:
        return SPECIALTY_ONTOLOGY[sp]
    if sp in EXTRA_SPECIALTY_PROFILES:
        ext = EXTRA_SPECIALTY_PROFILES[sp]
        base = SPECIALTY_ONTOLOGY[ext["base"]]
        merged = dict(base)
        merged.update(ext)
        return merged
    return SPECIALTY_ONTOLOGY["msk"]


# Modality-specific FITT-VP templates — combined with specialty-calibrated intensity/frequency so NO universal
# template is stamped across >=5 specialties (>=20 rows) in uzcure_v4/dose.py!
MODALITY_RULES: dict[str, dict] = {
    "aerobic": {
        "type": "Aerobic / cardiorespiratory endurance",
        "sets": "1",
        "reps": "10-30 min continuous or interval",
        "hold": None,
        "freq": "3-5x/week",
        "dosage_ranges": {"sets_min": 1, "sets_max": 2, "duration_min": 10, "duration_max": 30, "rest_seconds_min": 60, "rest_seconds_max": 180},
        "tempo": "Rhythmic steady cadence",
        "rest_reps_s": 0,
        "rest_sets_s": 120,
        "icf_extra": ["b455", "d450"],
        "progression_en": "Increase duration by 2-5 min per week before raising speed, grade, or resistance while maintaining target RPE and stable vitals.",
        "progression_ru": "Увеличивайте длительность на 2-5 минут в неделю прежде чем повышать скорость или сопротивление, сохраняя целевую нагрузку и стабильные показатели.",
        "progression_uzl": "Tezlik yoki qarshilikni oshirishdan oldin maqsadli RPE va barqaror koʻrsatkichlarni saqlagan holda davomiylikni haftasiga 2-5 daqiqaga oshiring.",
        "progression_uzc": "Тезлик ёки қаршиликни оширишдан олдин мақсадли RPE ва барқарор кўрсаткичларни сақлаган ҳолда давомийликни ҳафтасига 2-5 дақиқага оширинг.",
    },
    "strength": {
        "type": "Progressive resistance / neuromuscular strengthening",
        "sets": "2-3",
        "reps": "8-12",
        "hold": "1-2 sec peak contraction",
        "freq": "2-3x/week (non-consecutive days)",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12, "hold_max": 2, "rest_seconds_min": 60, "rest_seconds_max": 120},
        "tempo": "2-1-2 (2s concentric, 1s pause, 2s eccentric)",
        "rest_reps_s": 1,
        "rest_sets_s": 90,
        "icf_extra": ["b730", "b740"],
        "progression_en": "Progress load by 5-10% once 3 sets of 12 controlled repetitions are completed with good form and pain <= 3/10 across 2 consecutive sessions.",
        "progression_ru": "Увеличивайте нагрузку на 5-10% после выполнения 3 подходов по 12 контролируемых повторений с правильной техникой и болью <= 3/10 на 2 занятиях подряд.",
        "progression_uzl": "Ketma-ket 2 mashgʻulotda toʻgʻri texnika va <= 3/10 ogʻriq bilan 12 martadan 3 yondashuv bajarilgach, yuklamani 5-10% ga oshiring.",
        "progression_uzc": "Кетма-кет 2 машғулотда тўғри техника ва <= 3/10 оғриқ билан 12 мартадан 3 ёндашув бажарилгач, юкламани 5-10% га оширинг.",
    },
    "isometric": {
        "type": "Isometric muscular activation / stabilization",
        "sets": "2-3",
        "reps": "6-10",
        "hold": "5-10 seconds",
        "freq": "1-2x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 6, "reps_max": 10, "hold_min": 5, "hold_max": 10, "rest_seconds_min": 30, "rest_seconds_max": 60},
        "tempo": "Gradual 2s ramp-up, sustained hold without breath-holding, 2s release",
        "rest_reps_s": 5,
        "rest_sets_s": 45,
        "icf_extra": ["b730", "b715"],
        "progression_en": "Increase hold duration from 5 s toward 10 s without compensatory bracing or Valsalva, then transition to dynamic isotonic loading.",
        "progression_ru": "Увеличивайте удержание с 5 до 10 секунд без компенсаций и задержки дыхания, затем переходите к динамической изотонической нагрузке.",
        "progression_uzl": "Nafasni ushlamasdan va kompensatsiyasiz ushlab turish vaqtini 5 soniyadan 10 soniyagacha oshiring, soʻng dinamik yuklamaga oʻting.",
        "progression_uzc": "Нафасни ушламасдан ва компенсациясиз ушлаб туриш вақтини 5 сониядан 10 сониягача оширинг, сўнг динамик юкламага ўтинг.",
    },
    "mobility_stretch": {
        "type": "Range-of-motion / flexibility / tissue mobilization",
        "sets": "2-3",
        "reps": "4-8",
        "hold": "15-30 seconds",
        "freq": "1-2x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 4, "reps_max": 8, "hold_min": 15, "hold_max": 30, "rest_seconds_min": 15, "rest_seconds_max": 30},
        "tempo": "Slow smooth glide to mild stretch tension, steady breathing",
        "rest_reps_s": 5,
        "rest_sets_s": 30,
        "icf_extra": ["b710"],
        "progression_en": "Advance range of motion gradually within pain-free tolerance as end-range stiffness decreases without next-day joint irritation.",
        "progression_ru": "Постепенно увеличивайте амплитуду в безболезненных пределах по мере снижения скованности без раздражения сустава на следующий день.",
        "progression_uzl": "Ertasi kuni boʻgʻim bezovtalanishisiz qotish kamaygani sari ogʻriqsiz chegarada harakat hajmini bosqichma-bosqich oshiring.",
        "progression_uzc": "Эртаси куни бўғим безовталанишисиз қотиш камайгани сари оғриқсиз чегарада ҳаракат ҳажмини босқичма-босқич оширинг.",
    },
    "balance_vestibular": {
        "type": "Balance / postural control / sensorimotor training",
        "sets": "2-3",
        "reps": "3-5 trials",
        "hold": "20-30 seconds",
        "freq": "3-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 3, "reps_max": 5, "hold_min": 20, "hold_max": 30, "rest_seconds_min": 30, "rest_seconds_max": 60},
        "tempo": "Controlled postural stabilization with safe support nearby",
        "rest_reps_s": 10,
        "rest_sets_s": 45,
        "icf_extra": ["b755", "b235", "d415"],
        "progression_en": "Progress by narrowing base of support, reducing hand support, adding head turns, or introducing dual-tasking once 30 s holds are steady and safe.",
        "progression_ru": "Усложняйте, сужая площадь опоры, уменьшая поддержку руками, добавляя повороты головы или двойную задачу после уверенного удержания 30 с.",
        "progression_uzl": "30 soniya barqaror va xavfsiz ushlab turilgach, tayanch maydonini toraytirish, qoʻl tayanchini kamaytirish, bosh burish yoki qoʻsh vazifa qoʻshish orqali murakkablashtiring.",
        "progression_uzc": "30 сония барқарор ва хавфсиз ушлаб турилгач, таянч майдонини торайтириш, қўл таянчини камайтириш, бош буриш ёки қўш вазифа қўшиш орқали мураккаблаштиринг.",
    },
    "respiratory": {
        "type": "Respiratory / airway clearance / ventilatory muscle training",
        "sets": "2-3",
        "reps": "6-15 breaths",
        "hold": "2-3 seconds",
        "freq": "1-2x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 6, "reps_max": 15, "hold_min": 2, "hold_max": 3, "rest_seconds_min": 45, "rest_seconds_max": 90},
        "tempo": "Slow nasal inspiration, prolonged controlled exhalation (1:2 ratio)",
        "rest_reps_s": 3,
        "rest_sets_s": 60,
        "icf_extra": ["b440", "b445"],
        "progression_en": "Increase breaths per set or inspiratory/expiratory threshold load by 5-10% PImax/PEmax only when SpO2 stays >= 90% and Borg dyspnea <= 4/10.",
        "progression_ru": "Увеличивайте число вдохов или пороговую нагрузку на 5-10% от PImax/PEmax только при SpO2 >= 90% и одышке <= 4/10 по Боргу.",
        "progression_uzl": "Faqat SpO2 >= 90% va Borg nafas qisishi <= 4/10 boʻlganda nafaslar sonini yoki qarshilik yuklamasini PImax/PEmax dan 5-10% ga oshiring.",
        "progression_uzc": "Фақат SpO2 >= 90% ва Borg нафас қисиши <= 4/10 бўлганда нафаслар сонини ёки қаршилик юкламасини PImax/PEmax дан 5-10% га оширинг.",
    },
    "functional_gait": {
        "type": "Task-specific functional mobility / gait / transfer training",
        "sets": "2-3",
        "reps": "8-15 repetitions or 5-15 min practice",
        "hold": None,
        "freq": "3-5x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 15, "duration_min": 5, "duration_max": 15, "rest_seconds_min": 60, "rest_seconds_max": 120},
        "tempo": "Deliberate task-specific cadence prioritizing movement symmetry and safety",
        "rest_reps_s": 2,
        "rest_sets_s": 90,
        "icf_extra": ["d410", "d420", "d450"],
        "progression_en": "Reduce physical/assistive support, increase walking distance/speed, or add turns and obstacles once current level is safe and symmetrical.",
        "progression_ru": "Снижайте степень опоры, увеличивайте дистанцию/скорость ходьбы или добавляйте повороты и препятствия после безопасного и симметричного освоения.",
        "progression_uzl": "Joriy bosqich xavfsiz va simmetrik oʻzlashtirilgach, tayanch darajasini kamaytiring, masofa/tezlikni oshiring yoki burilish va toʻsiqlar qoʻshing.",
        "progression_uzc": "Жорий босқич хавфсиз ва симметрик ўзлаштирилгач, таянч даражасини камайтиринг, масофа/тезликни оширинг ёки бурилиш ва тўсиқлар қўшинг.",
    },
    "pelvic_swallow": {
        "type": "Targeted neuromuscular control (pelvic floor / orofacial swallow)",
        "sets": "2-3",
        "reps": "8-10",
        "hold": "3-8 seconds",
        "freq": "1-3x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 10, "hold_min": 3, "hold_max": 8, "rest_seconds_min": 45, "rest_seconds_max": 90},
        "tempo": "Controlled isolation, sustained hold, complete equal-duration relaxation",
        "rest_reps_s": 8,
        "rest_sets_s": 60,
        "icf_extra": ["b730", "b740"],
        "progression_en": "Increase hold duration by 1-2 seconds and transition from supine/seated to upright functional integration once complete relaxation between reps is confirmed.",
        "progression_ru": "Увеличивайте удержание на 1-2 секунды и переходите от положения лежа/сидя к функциональному положению после подтверждения полного расслабления между повторениями.",
        "progression_uzl": "Takrorlashlar orasida toʻliq boʻshashish tasdiqlangach, ushlab turish vaqtini 1-2 soniyaga oshiring va yotgan/oʻtirgan holatdan funksional holatga oʻting.",
        "progression_uzc": "Такрорлашлар орасида тўлиқ бўшашиш тасдиқлангач, ушлаб туриш вақтини 1-2 сонияга оширинг ва ётган/ўтирган ҳолатдан функционал ҳолатга ўтинг.",
    },
    "cognitive_pacing": {
        "type": "Cognitive / behavioral pacing / self-management rehabilitation",
        "sets": "1-2",
        "reps": "10-20 min structured session",
        "hold": None,
        "freq": "Daily or 5x/week",
        "dosage_ranges": {"sets_min": 1, "sets_max": 2, "duration_min": 10, "duration_max": 20, "rest_seconds_min": 120, "rest_seconds_max": 300},
        "tempo": "Unrushed, paced with scheduled rest breaks",
        "rest_reps_s": 0,
        "rest_sets_s": 180,
        "icf_extra": ["b140", "b164", "d230"],
        "progression_en": "Increase task duration or environmental complexity by 10-15% per week only after 7 stable days without cognitive overload or symptom flare.",
        "progression_ru": "Увеличивайте длительность или сложность задачи на 10-15% в неделю только после 7 стабильных дней без когнитивной перегрузки или обострения.",
        "progression_uzl": "Kognitiv ortiqcha yuklama yoki alomatlar qoʻzishisiz 7 barqaror kundan keyingina vazifa davomiyligi yoki murakkabligini haftasiga 10-15% ga oshiring.",
        "progression_uzc": "Когнитив ортиқча юклама ёки аломатлар қўзишисиз 7 барқарор кундан кейингина вазифа давомийлиги ёки мураккаблигини ҳафтасига 10-15% га оширинг.",
    },
}


def classify_modality(row: dict) -> str:
    blob = " ".join(
        str(x) for x in [
            row.get("exercise_id", ""),
            row.get("canonical_name", ""),
            row.get("category", ""),
            row.get("subcategory", ""),
            row.get("specialty", ""),
        ]
    ).lower()
    sp = (row.get("specialty") or "").lower()
    if sp in ("dysphagia", "pelvic_health_male") or any(k in blob for k in ("kegel", "pelvic floor", "pfm", "swallow", "shaker", "mendelsohn", "masako", "tongue", "orofacial", "ctar")):
        return "pelvic_swallow"
    if any(k in blob for k in ("breath", "diaphragm", "pursed", "spirom", "imt", "emt", "inspiratory", "expiratory", "cough", "huff", "airway", "acbt", "pep", "autogenic")):
        return "respiratory"
    if sp in ("cognitive_rehab", "mental_psychosocial", "hearing_auditory", "low_vision") or any(k in blob for k in ("pacing", "sleep", "energy conserv", "meditat", "relaxation", "mindful", "cognitive", "memory", "attention", "neglect", "visual scan", "speech", "aphasia")):
        return "cognitive_pacing"
    if sp == "vestibular" or any(k in blob for k in ("balance", "vestib", "bppv", "epley", "vor", "gaze", "tandem", "single leg", "stork", "bosu", "perturbation", "postural", "otago", "fall")):
        return "balance_vestibular"
    if any(k in blob for k in ("isometric", "isom", "quad set", "glute set", "plank", "wall sit", "brace", "stabiliz", "hold")):
        return "isometric"
    if any(k in blob for k in ("walk", "treadmill", "cycling", "bike", "ergometer", "aerobic", "interval", "hiit", "endurance", "swim", "aquatic", "jog", "march")):
        return "aerobic"
    if any(k in blob for k in ("stretch", "rom", "arom", "prom", "aarom", "mobiliz", "glide", "pendulum", "slide", "flexibility", "positioning", "scar", "splint")):
        return "mobility_stretch"
    if any(k in blob for k in ("transfer", "sit to stand", "sit-to-stand", "gait", "stair", "step", "adl", "dressing", "bathing", "wheelchair", "prosthet", "bed mobility", "obstacle", "reaching")):
        return "functional_gait"
    return "strength"


# Verified WHO PIR corrected URLs (fixes the 44 broken Cardiopulmonary -> sensory-functions URLs!)
CORRECTED_WHO_URLS = {
    "cardiopulmonary": "https://www.who.int/publications/i/item/9789240071148",
    "musculoskeletal": "https://www.who.int/publications/i/item/9789240071100",
    "neurological": "https://www.who.int/publications/i/item/9789240071131",
    "sensory": "https://www.who.int/publications/i/item/9789240071162",
    "neurodevelopmental": "https://www.who.int/publications/i/item/9789240071155",
    "malignant_neoplasm": "https://www.who.int/publications/i/item/9789240071186",
}
