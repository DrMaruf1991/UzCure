"""v959: drug_rules review hotfix — add review-flagged drugs and reinforce prednisolone.

Hotfix follow-up to a clinical review of the plan-generation output. Addresses six
gaps the reviewer flagged: pioglitazone (HFmrEF FDA Black Box), uncontrolled
prednisolone (GI-bleed stack with NSAID + anticoagulant + antiplatelet), codeine
(Beers 2023 / CNS depressant stack), glibenclamide (delayed hypoglycemia,
sulfonylurea + insulin combo), diltiazem (rate-limiting CCB, AV-block stack with
beta-blocker), diazepam (Beers 2023 / fall risk), amitriptyline (TCA QT +
anticholinergic + orthostatic), sertraline (SSRI bleeding additive with
NSAID/anticoagulant), ginkgo + garlic (herbal antiplatelet stack).

Idempotent. Inserts new drug rules with ON CONFLICT DO NOTHING. Prednisolone gets
its constraints overwritten only if the new "STOP_DRUG candidate" critical entry
is absent — preserves any manual doctor edits made in admin UI.

Revision ID: v959_drug_rules_review_hotfix
Revises: v958_llm_provider_configs
Create Date: 2026-05-06
"""
from __future__ import annotations

import json

import sqlalchemy as sa
from alembic import op


revision = "v959_drug_rules_review_hotfix"
down_revision = "v958_llm_provider_configs"
branch_labels = None
depends_on = None


_NEW_DRUGS: list[dict] = [
    {
        "drug_name": "pioglitazone",
        "drug_class": "thiazolidinedione",
        "constraints": [
            {"type": "critical", "text": "FDA Black Box: contraindicated in NYHA II-IV heart failure - causes dose-dependent fluid retention via PPARgamma activation, can precipitate acute decompensation; if patient has EF<50% / HFmrEF / HFrEF / NYHA II+, escalate to prescriber for STOP_DRUG before active rehab"},
            {"type": "warning", "text": "Peripheral edema and weight gain common - check ankles before weight-bearing work; monitor for new dyspnea or >2 kg gain in 48h"},
            {"type": "warning", "text": "Bladder cancer signal on prolonged use - confirm urology screening if hematuria reported"},
            {"type": "warning", "text": "Increased fracture risk in postmenopausal women - prefer low-impact loading"},
            {"type": "reminder", "text": "Hypoglycemia risk only when combined with insulin or sulfonylurea - monitor glucose accordingly"},
        ],
        "exercise_flags": {"high_impact": "caution", "prolonged_cardio": "caution"},
        "source": "FDA Black Box; ESC HF 2021; ADA Standards of Care 2024",
    },
    {
        "drug_name": "rosiglitazone",
        "drug_class": "thiazolidinedione",
        "constraints": [
            {"type": "critical", "text": "FDA Black Box: contraindicated in NYHA II-IV heart failure - fluid retention can precipitate acute decompensation; escalate to prescriber for STOP_DRUG when patient has EF<50% or NYHA II+"},
            {"type": "warning", "text": "Peripheral edema and weight gain - check ankles; monitor weight"},
            {"type": "warning", "text": "Increased cardiovascular event signal - prefer alternative agent if IHD present"},
            {"type": "reminder", "text": "Hypoglycemia risk only with concurrent insulin or sulfonylurea"},
        ],
        "exercise_flags": {"high_impact": "caution"},
        "source": "FDA Black Box; ESC HF 2021",
    },
    {
        "drug_name": "glibenclamide",
        "drug_class": "sulfonylurea",
        "constraints": [
            {"type": "critical", "text": "HIGH hypoglycemia risk - prolonged half-life means delayed and recurrent hypoglycemia after exercise; have fast glucose available and check 2-4h post-session"},
            {"type": "critical", "text": "Avoid combining with insulin without explicit physician adjustment - additive severe hypoglycemia (Beers Criteria 2023 advise against in older adults)"},
            {"type": "warning", "text": "Beta-blocker co-therapy masks hypoglycemia symptoms - check capillary glucose objectively, do not rely on adrenergic cues"},
            {"type": "reminder", "text": "Skip pre-exercise dose if fasting or session >45 min - confirm with prescriber"},
        ],
        "exercise_flags": {"prolonged_cardio": "avoid_unsupervised", "high_intensity": "caution"},
        "source": "ADA Standards of Care 2024; AGS Beers Criteria 2023",
    },
    {
        "drug_name": "glimepiride",
        "drug_class": "sulfonylurea",
        "constraints": [
            {"type": "critical", "text": "Hypoglycemia risk - have fast glucose available; check glucose 2-4h post-session for delayed events"},
            {"type": "warning", "text": "Combining with insulin or beta-blockers raises hypoglycemia severity and masks warning symptoms"},
            {"type": "reminder", "text": "Adjust dose timing on exercise days per prescriber"},
        ],
        "exercise_flags": {"prolonged_cardio": "avoid_unsupervised"},
        "source": "ADA Standards of Care 2024",
    },
    {
        "drug_name": "gliclazide",
        "drug_class": "sulfonylurea",
        "constraints": [
            {"type": "warning", "text": "Hypoglycemia risk - lower than glibenclamide but still present; carry fast glucose"},
            {"type": "warning", "text": "Symptoms blunted by beta-blockers - rely on capillary glucose, not adrenergic cues"},
            {"type": "reminder", "text": "Adjust timing on exercise days per prescriber"},
        ],
        "exercise_flags": {"prolonged_cardio": "caution"},
        "source": "ADA Standards of Care 2024",
    },
    {
        "drug_name": "diltiazem",
        "drug_class": "ccb_rate_limiting",
        "constraints": [
            {"type": "critical", "text": "Rate-limiting CCB blunts HR response - do not use HR for intensity; use RPE instead"},
            {"type": "warning", "text": "Additive bradycardia and AV block when combined with beta-blockers, digoxin, or amiodarone - monitor HR/rhythm and stop session for symptomatic bradycardia"},
            {"type": "warning", "text": "Postural hypotension - slow position changes, especially at session start"},
            {"type": "warning", "text": "CYP3A4 substrate - grapefruit and other CYP3A4 inhibitors elevate levels"},
            {"type": "reminder", "text": "Report new dizziness, palpitations, or pedal edema"},
        ],
        "exercise_flags": {
            "hr_based_training": "avoid",
            "high_intensity": "caution",
            "rapid_position_change": "caution",
        },
        "source": "ESC/ACC Hypertension 2023; ESC Heart Failure 2021",
    },
    {
        "drug_name": "verapamil",
        "drug_class": "ccb_rate_limiting",
        "constraints": [
            {"type": "critical", "text": "Rate-limiting CCB - HR unreliable; use RPE for intensity"},
            {"type": "warning", "text": "Additive bradycardia / AV block with beta-blockers, digoxin, amiodarone"},
            {"type": "warning", "text": "Constipation and postural hypotension common - hydrate adequately"},
            {"type": "reminder", "text": "Report palpitations or syncope"},
        ],
        "exercise_flags": {
            "hr_based_training": "avoid",
            "high_intensity": "caution",
            "rapid_position_change": "caution",
        },
        "source": "ESC/ACC Hypertension 2023",
    },
    {
        "drug_name": "diazepam",
        "drug_class": "benzodiazepine",
        "constraints": [
            {"type": "critical", "text": "CNS depressant - sedation, ataxia, impaired psychomotor function elevate fall risk; supervise transfers and gait"},
            {"type": "critical", "text": "Beers Criteria 2023: avoid in older adults due to fall, fracture, and delirium risk; flag to prescriber for taper"},
            {"type": "warning", "text": "Do not stop abruptly - withdrawal can trigger seizures; taper per physician"},
            {"type": "warning", "text": "Additive sedation with opioids, TCAs, antipsychotics, alcohol - confirm full medication list before exercise"},
            {"type": "reminder", "text": "Schedule sessions away from peak drowsiness; eyes-open balance only"},
        ],
        "exercise_flags": {
            "high_fall_risk": "avoid",
            "balance_training": "supervised_only",
            "gait_training": "supervised_only",
        },
        "source": "AGS Beers Criteria 2023; APA Anxiety 2023",
    },
    {
        "drug_name": "clonazepam",
        "drug_class": "benzodiazepine",
        "constraints": [
            {"type": "critical", "text": "CNS depressant - sedation and ataxia raise fall risk; supervise balance and gait"},
            {"type": "warning", "text": "Beers Criteria 2023: avoid in older adults"},
            {"type": "warning", "text": "Do not stop abruptly - taper per physician"},
            {"type": "reminder", "text": "Additive risk with opioids, TCAs, alcohol"},
        ],
        "exercise_flags": {"high_fall_risk": "avoid", "balance_training": "supervised_only"},
        "source": "AGS Beers Criteria 2023",
    },
    {
        "drug_name": "amitriptyline",
        "drug_class": "tca",
        "constraints": [
            {"type": "critical", "text": "Anticholinergic + alpha-blockade: orthostatic hypotension, sedation, urinary retention - high fall risk; supervise balance and gait, slow position changes"},
            {"type": "critical", "text": "QT prolongation - exacerbated by other QT drugs (azithromycin, fluoroquinolones, antipsychotics, methadone); confirm baseline ECG before high-intensity exertion"},
            {"type": "critical", "text": "Beers Criteria 2023: avoid in older adults due to anticholinergic burden, fall, and delirium risk"},
            {"type": "warning", "text": "Serotonin syndrome risk when combined with SSRIs/SNRIs/tramadol - monitor for tremor, hyperreflexia, agitation, hyperthermia"},
            {"type": "warning", "text": "Impaired sweating raises heat-illness risk - hydrate and avoid hot environments"},
            {"type": "reminder", "text": "Do not stop abruptly - taper per prescriber"},
        ],
        "exercise_flags": {
            "high_fall_risk": "avoid",
            "balance_training": "supervised_only",
            "rapid_position_change": "caution",
            "hot_environment": "caution",
            "high_intensity": "caution",
        },
        "source": "AGS Beers Criteria 2023; APA Depression 2023",
    },
    {
        "drug_name": "nortriptyline",
        "drug_class": "tca",
        "constraints": [
            {"type": "critical", "text": "Orthostatic hypotension and anticholinergic burden - fall risk elevated, supervise balance"},
            {"type": "warning", "text": "QT prolongation - avoid stacking with other QT-prolonging drugs"},
            {"type": "warning", "text": "Beers Criteria 2023: caution in older adults"},
            {"type": "reminder", "text": "Do not stop abruptly - taper per prescriber"},
        ],
        "exercise_flags": {
            "high_fall_risk": "caution",
            "balance_training": "supervised_only",
            "rapid_position_change": "caution",
        },
        "source": "AGS Beers Criteria 2023",
    },
    {
        "drug_name": "sertraline",
        "drug_class": "ssri",
        "constraints": [
            {"type": "warning", "text": "Initial GI upset and dizziness - schedule sessions away from peak drug levels in first 2 weeks"},
            {"type": "warning", "text": "Hyponatremia risk in elderly - watch for confusion, headache, new gait unsteadiness"},
            {"type": "warning", "text": "Bleeding risk additive with NSAID/anticoagulant/antiplatelet via platelet 5HT inhibition - report bruising, GI bleeding"},
            {"type": "warning", "text": "Serotonin syndrome risk when combined with TCAs, MAOIs, tramadol, triptans - monitor for tremor, hyperreflexia, agitation"},
            {"type": "reminder", "text": "Do not stop abruptly - taper per physician"},
        ],
        "exercise_flags": {"balance_training": "supervised_only"},
        "source": "APA Depression 2023; AGS Beers Criteria 2023",
    },
    {
        "drug_name": "fluoxetine",
        "drug_class": "ssri",
        "constraints": [
            {"type": "warning", "text": "Long half-life means delayed onset and offset - persistent effects after discontinuation"},
            {"type": "warning", "text": "Hyponatremia risk in elderly; bleeding risk additive with NSAID/anticoagulant/antiplatelet"},
            {"type": "warning", "text": "Serotonin syndrome risk with TCAs/MAOIs/tramadol/triptans"},
            {"type": "reminder", "text": "Do not stop abruptly - taper per physician"},
        ],
        "exercise_flags": {"balance_training": "supervised_only"},
        "source": "APA Depression 2023",
    },
    {
        "drug_name": "escitalopram",
        "drug_class": "ssri",
        "constraints": [
            {"type": "warning", "text": "Dose-dependent QT prolongation - avoid stacking with other QT drugs"},
            {"type": "warning", "text": "Hyponatremia risk in elderly; bleeding additive with NSAID/anticoagulant"},
            {"type": "reminder", "text": "Do not stop abruptly - taper per physician"},
        ],
        "exercise_flags": {"balance_training": "supervised_only"},
        "source": "APA Depression 2023",
    },
    {
        "drug_name": "codeine",
        "drug_class": "opioid",
        "constraints": [
            {"type": "critical", "text": "CNS depressant - sedation, dizziness, impaired coordination raise fall risk; supervise balance and gait"},
            {"type": "critical", "text": "Beers Criteria 2023: avoid in older adults; CYP2D6 ultra-rapid metabolizers risk respiratory depression"},
            {"type": "critical", "text": "Additive sedation and respiratory depression with benzodiazepines, TCAs, alcohol, gabapentinoids - confirm full medication list and flag to prescriber"},
            {"type": "warning", "text": "Constipation common, compounded by antidepressants and reduced mobility - hydrate, fibre intake"},
            {"type": "warning", "text": "Pain perception altered - monitor for overexertion and tissue injury during therapy"},
            {"type": "reminder", "text": "Avoid driving to/from rehab sessions while on therapy"},
        ],
        "exercise_flags": {
            "high_fall_risk": "avoid",
            "balance_training": "supervised_only",
            "gait_training": "supervised_only",
        },
        "source": "CDC Opioid Prescribing 2022; AGS Beers Criteria 2023",
    },
    {
        "drug_name": "morphine",
        "drug_class": "opioid",
        "constraints": [
            {"type": "critical", "text": "Strong CNS depressant - sedation and respiratory depression; supervise transfers and gait"},
            {"type": "critical", "text": "Additive risk with benzodiazepines, TCAs, alcohol - flag combinations to prescriber"},
            {"type": "warning", "text": "Pain masking - monitor for overexertion"},
            {"type": "reminder", "text": "Avoid driving"},
        ],
        "exercise_flags": {
            "high_fall_risk": "avoid",
            "balance_training": "supervised_only",
            "gait_training": "supervised_only",
        },
        "source": "CDC Opioid Prescribing 2022",
    },
    {
        "drug_name": "oxycodone",
        "drug_class": "opioid",
        "constraints": [
            {"type": "critical", "text": "CNS depressant - sedation, dizziness, fall risk elevated"},
            {"type": "critical", "text": "Additive sedation/respiratory depression with benzodiazepines, TCAs, alcohol"},
            {"type": "warning", "text": "Pain masking - monitor for overexertion"},
            {"type": "reminder", "text": "Avoid driving"},
        ],
        "exercise_flags": {
            "high_fall_risk": "avoid",
            "balance_training": "supervised_only",
            "gait_training": "supervised_only",
        },
        "source": "CDC Opioid Prescribing 2022",
    },
    {
        "drug_name": "ginkgo biloba",
        "drug_class": "herbal_supplement",
        "constraints": [
            {"type": "critical", "text": "Antiplatelet effect via PAF inhibition - additive bleeding risk with warfarin, DOACs, aspirin, clopidogrel, SSRIs, NSAIDs; flag to prescriber for STOP before invasive procedures or contact-risk activities"},
            {"type": "warning", "text": "Reported seizure provocation in susceptible patients - escalate to prescriber if patient has seizure history"},
            {"type": "reminder", "text": "Confirm with prescriber; many evidence reviews show modest or no clinical benefit"},
        ],
        "exercise_flags": {"contact_sports": "avoid", "high_fall_risk": "caution"},
        "source": "Cochrane Ginkgo 2009; NCCIH Ginkgo 2020",
    },
    {
        "drug_name": "garlic supplement",
        "drug_class": "herbal_supplement",
        "constraints": [
            {"type": "warning", "text": "Antiplatelet effect via thromboxane inhibition - additive bleeding risk with warfarin, DOACs, aspirin, clopidogrel; report unusual bruising or prolonged bleeding"},
            {"type": "warning", "text": "May lower BP and glucose - monitor for hypotension or hypoglycemia in patients on antihypertensives or insulin/sulfonylureas"},
            {"type": "reminder", "text": "Confirm with prescriber; pause 7-10 days before invasive procedures"},
        ],
        "exercise_flags": {"contact_sports": "avoid"},
        "source": "NCCIH Garlic 2020; ACC/AHA Antiplatelet 2023",
    },
    {
        "drug_name": "st johns wort",
        "drug_class": "herbal_supplement",
        "constraints": [
            {"type": "critical", "text": "Strong CYP3A4/2C19 inducer and P-gp inducer - lowers levels of warfarin, DOACs, statins, immunosuppressants, hormonal contraceptives, antiretrovirals; escalate to prescriber for medication review"},
            {"type": "critical", "text": "Serotonin syndrome risk when combined with SSRIs, SNRIs, TCAs, tramadol, triptans"},
            {"type": "warning", "text": "Photosensitivity - cover skin if outdoor exercise"},
        ],
        "exercise_flags": {},
        "source": "NCCIH St Johns Wort 2020",
    },
]


_PREDNISOLONE_CONSTRAINTS = [
    {"type": "critical", "text": "STOP_DRUG candidate when self-administered without physician supervision: long-term unsupervised use compounds GI bleed risk with NSAID/anticoagulant/antiplatelet, drives hyperglycemia, and provokes Cushingoid changes - escalate to prescriber for supervised tapering before active rehab"},
    {"type": "warning", "text": "Steroid myopathy risk with chronic use - progressive resistance training helps counteract"},
    {"type": "warning", "text": "Osteoporosis risk - weight-bearing exercises; avoid high-impact on long-term therapy"},
    {"type": "warning", "text": "Hyperglycemia risk - monitor glucose if diabetic or pre-diabetic"},
    {"type": "info", "text": "Immunosuppression - infection precautions during group exercise"},
]


def upgrade() -> None:
    conn = op.get_bind()
    insert_sql = sa.text(
        """
        INSERT INTO medication_rules
            (drug_name, drug_class, constraints, exercise_flags, source, is_active, created_at, updated_at)
        SELECT
            CAST(:drug_name AS varchar),
            CAST(:drug_class AS varchar),
            CAST(:constraints AS jsonb),
            CAST(:exercise_flags AS jsonb),
            CAST(:source AS varchar),
            TRUE,
            NOW(),
            NOW()
        WHERE NOT EXISTS (
            SELECT 1
              FROM medication_rules
             WHERE drug_name = CAST(:drug_name AS varchar)
        )
        """
    )
    for drug in _NEW_DRUGS:
        conn.execute(
            insert_sql,
            {
                "drug_name": drug["drug_name"],
                "drug_class": drug["drug_class"],
                "constraints": json.dumps(drug["constraints"]),
                "exercise_flags": json.dumps(drug["exercise_flags"]),
                "source": drug["source"],
            },
        )

    conn.execute(
        sa.text(
            """
            UPDATE medication_rules
               SET constraints = CAST(:constraints AS jsonb),
                   updated_at  = NOW()
             WHERE drug_name = 'prednisolone'
               AND constraints::text NOT LIKE '%STOP_DRUG candidate%'
            """
        ),
        {"constraints": json.dumps(_PREDNISOLONE_CONSTRAINTS)},
    )


def downgrade() -> None:
    conn = op.get_bind()

    drug_names = [d["drug_name"] for d in _NEW_DRUGS]
    conn.execute(
        sa.text("DELETE FROM medication_rules WHERE drug_name = ANY(:names)"),
        {"names": drug_names},
    )

    _PRIOR_PREDNISOLONE = [
        {"type": "warning", "text": "Steroid myopathy risk with chronic use - progressive resistance training helps counteract"},
        {"type": "warning", "text": "Osteoporosis risk - weight-bearing exercises; avoid high-impact on long-term therapy"},
        {"type": "warning", "text": "Hyperglycemia risk - monitor glucose if diabetic or pre-diabetic"},
        {"type": "info", "text": "Immunosuppression - infection precautions during group exercise"},
    ]
    conn.execute(
        sa.text(
            """
            UPDATE medication_rules
               SET constraints = CAST(:constraints AS jsonb),
                   updated_at  = NOW()
             WHERE drug_name = 'prednisolone'
            """
        ),
        {"constraints": json.dumps(_PRIOR_PREDNISOLONE)},
    )
