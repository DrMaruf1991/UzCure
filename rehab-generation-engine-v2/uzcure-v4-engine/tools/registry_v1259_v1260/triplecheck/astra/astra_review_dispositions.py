"""Record manual dispositions of focused rule candidates; do not count negations as defects."""
import json
from astra_verify import BASE,BY,dump
rows=json.loads((BASE/'astra_clinical_review.json').read_text(encoding='utf-8'))
for x in rows:
    rule=x['rule'];id=x['exercise_id'];r=BY[id]
    x['disposition']='NO_CONFIRMED_DEFECT_FROM_THIS_TRIGGER'
    if rule=='masako_bolus_candidate':x['review_reason']='All six specify dry/no-bolus execution; damp swab is not a free bolus, and water in the advanced variant follows full tongue release. This trigger does not establish unsafe simultaneous bolus swallowing.'
    elif rule=='bone_fragility_loading_candidate':x['review_reason']='Reviewed text prohibits loaded flexion/twisting or uses neutral-spine/lesion-cleared loading. Supervised high-intensity loading in selected osteoporosis is not automatically contraindicated. No positive unsafe spinal-loading instruction established by this trigger.'
    elif rule=='pelvic_load_candidate':x['review_reason']='Reviewed instructions negate bearing down/Valsalva or require postnatal assessment, strength/impact screening and symptom-based stopping. Impact words alone do not establish unsafe exercise.'
    elif rule=='sternal_loading_candidate':x['review_reason']='Instructions use sternal/phase clearance, close-arm technique or pain/instability stops; several hits refer to clavicle/SCM rather than sternotomy. No new unconditional prohibited-loading instruction established by this trigger. Pending rows remain pending.'
    elif rule=='numeric_dose_outlier':x['review_reason']='Large counts describe accumulated steps/stepping activity, not thousands of isolated resistance repetitions; not an impossible dose solely by magnitude. Unit schema should explicitly encode steps.'
    elif rule=='DMD_modality_mismatch':x['review_reason']='Submaximal strength/function is not equivalent to prohibited heavy/eccentric training; generic modality label alone is insufficient to establish high-load prescription.'
    elif rule=='PEM_fixed_load_candidate':
        if id=='PAINV3_025':x['disposition']='CONFIRMED_IN_MAIN_FINDINGS';x['review_reason']='ME/CFS energy-management instructions conflict with generic strength-load progression; included once in confirmed findings.'
        else:x['disposition']='UNRESOLVED_CLINICAL_APPLICABILITY';x['review_reason']='RA fatigue row maps chronic_fatigue but not a specific ME/CFS diagnosis; fixed percentage increments need exclusion for PEM/ME-CFS. Cannot infer all fatigue is ME/CFS.'
    elif rule=='neck_float_candidate':x['disposition']='UNRESOLVED_DEVICE_AGE_SAFETY';x['review_reason']='DMD aquatic cooling-down row permits neck-ring/noodle flotation without device/age-specific criteria. FDA infant-neck-float warning is relevant to review but cannot automatically be extrapolated to every older child/device.'
extras=json.loads((BASE/'astra_additional_dose_conflicts.json').read_text(encoding='utf-8'))
for x in extras:
    if x['rule'] not in ['instruction_default_sets_conflict','instruction_default_reps_conflict']:continue
    x['disposition']='NO_CONFIRMED_DEFECT_FROM_THIS_TRIGGER'
    x['review_reason']={'V1259_PULM_033':'Rest after each five repetitions is a rest cadence, not necessarily the total 6-8 repetitions.','V1259_W9_KNEE_010':'One initial set plus three later sets equals the default four; regex extraction alone missed the singular set.','V1259_W7_PULM_CFBR_12':'Two huff sets are a component of a combined marching/huff task; not proven to conflict with whole-program default sets.'}[x['exercise_id']]
    rows.append(x)
dump('astra_review_dispositions.json',rows)
print('reviewed',len(rows))
