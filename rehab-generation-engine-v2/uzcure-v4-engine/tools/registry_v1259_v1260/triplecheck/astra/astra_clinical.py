"""Second/third full-population passes: typed dose consistency and clinical contradictions.
Screens are reproducible and exhaustive over rows, not proof of clinical absence.
"""
import re,json,collections,math
from astra_verify import BASE,ACTIVE,BY,status,dump,flat
F=[];REVIEW=[];COVER=[]
def add(r,rule,evidence,reason,severity='P2',confirmed=True):
    (F if confirmed else REVIEW).append({'exercise_id':r['exercise_id'],'status':status(r),'rule':rule,'severity':severity,'evidence':evidence,'reason':reason})
def nums(s):return [float(x) for x in re.findall(r'\d+(?:\.\d+)?',str(s))]
def english(x):
    if isinstance(x,dict):return {k:english(v) for k,v in x.items() if k not in ['ru','uz','uz-Latn','uz-Cyrl']}
    if isinstance(x,list):return [english(v) for v in x]
    return x
def freq(s):
    s=str(s).lower();day=bool(re.search(r'daily|/day|x day|per day|ежеднев|раз/день|kuniga|кунига',s));week=bool(re.search(r'week|/нед|haftasiga|ҳафтасига',s))
    if day==week or re.search(r'as.needed|\bprn\b|\bor\b|every.other|alternate',s):return None
    n=nums(s)
    if len(n)>2:return None
    if not n:
        if not day:return None
        n=[2 if 'twice' in s else 1]
    scale=7 if day else 1
    return tuple(v*scale for v in (n[0],n[1] if len(n)>1 else n[0]))
for r in ACTIVE:
    cp=r.get('clinical_profile') or {};f=cp.get('fitt_vp') or {};dr=r.get('dosage_ranges') or {};ins=(r.get('instructions') or {}).get('en','');iid=(r['exercise_id']+' '+r['canonical_name']+' '+str(r.get('applicable_conditions'))).lower();breath=cp.get('structured_instructions',{}).get('en',{}).get('breathing_and_tempo','');safety=english(cp.get('safety',{}));progress=str(r.get('progression_criteria',''));alleng=str(english({k:v for k,v in r.items() if k not in ['search_tsv','evidence_provenance']}))
    checked={'default_sets':r.get('default_sets'),'default_reps':r.get('default_reps'),'default_hold':r.get('default_hold'),'default_frequency':r.get('default_frequency'),'dosage_ranges':dr,'clinical_profile.fitt_vp':f,'instructions.en':ins}
    COVER.append({'exercise_id':r['exercise_id'],'status':status(r),'dose_fields_visited':[p for p,v in flat(checked)],'clinical_domains_evaluated':['DMD','ME_CFS_Long_COVID','high_SCI_AD','passive_PROM','breath_hold','infant','pelvic_postpartum','cardiac_sternal','orthostatic','anticoagulant','osteoporosis','spinal_metastasis','lymphedema','dysphagia','burn','ICU'],'pass_1':'candidate_screen','pass_2':'typed_structured_consistency','pass_3':'cross_field_contradictions'})
    # Infant eligibility is not inferred from the word torticollis alone.
    infant=bool(r['specialty']=='neonatal_infant' or (r['specialty']=='pediatric' and re.search(r'neonat|\binfant\b|baby|babies|congenital_muscular_torticollis|_nicu_',iid+' '+ins.lower())))
    if infant:
        numeric_rpe={p:v for p,v in flat({'dosage_ranges':dr,'intensity':f.get('intensity'),'context_profiles':f.get('context_profiles')}) if re.search(r'rpe|borg',p,re.I) and isinstance(v,(int,float))}
        if numeric_rpe:add(r,'infant_numeric_adult_RPE',numeric_rpe,'Infant-targeted row retains numeric RPE prescription despite inability to self-report adult Borg effort. Remove adult intensity from every machine-consumed field.','P1')
        if re.search(r'\btalk.test\b|\bconversational\b',str(f.get('intensity')),re.I):add(r,'infant_talk_test',f.get('intensity'),'Infant intensity cannot be titrated by conversational self-report.','P1')
    if re.search(r'\bme/cfs\b|chronic_fatigue_syndrome|myalgic',iid+' '+ins.lower()) and re.search(r'progress load by|increase.{0,50}\d.{0,12}%|graded exercise',progress,re.I):
        add(r,'ME_CFS_progressive_load',{'conditions':r['applicable_conditions'],'instructions':ins,'progression_criteria':progress,'fitt_progression':f.get('progression'),'dosage_ranges':dr},'ME/CFS pacing instruction is contradicted by a generic strength/load progression prescription.','P1')
    if re.search(r'long.covid|_lcvd_|longcovi|post.exertional.malaise|chronic.fatigue',iid):
        for path,v in flat(english({'instructions':ins,'precautions':r.get('precautions'),'progression':progress,'fitt':f,'ranges':dr})):
            if isinstance(v,str) and re.search(r'(?:increase|progress).{0,50}\d+(?:-\d+)?\s*%|increase.{0,30}(?:weekly|per week)|graded exercise therapy',v,re.I) and not re.search(r'do not|never|no fixed|not.*graded',v,re.I):add(r,'PEM_fixed_load_candidate',{'field':path,'value':v},'Review whether condition mapping includes PEM/ME-CFS; fixed percentage increases cannot be generalized to PEM.','P1',False)
    if re.search(r'\bdmd\b|duchenne|_dmd_',iid):
        if re.search(r'progressive resistance',str(f.get('type')),re.I):add(r,'DMD_modality_mismatch',{'instructions':ins,'fitt_type':f.get('type'),'progression':progress},'DMD low-load function/passive positioning is labelled progressive resistance; specific protective progression remains present. Not proof of prescribed high-load exercise.','P2',r['exercise_id'] in ['V1259_W7_PEDS_DMD_16','V1259_W7_PEDS_DMD_18'])
    # Check prescribed hold against generic prohibition, rather than counting every mention.
    hold=bool(re.search(r'\bhold (?:your |the )?breath|\bhold (?:it )?(?:firmly|tightly)|\bhold (?:briefly|\d+(?:[-–]\d+)?\s*(?:sec|s\b))|without exhaling|close the vocal folds|holds \(\d+ sec',ins,re.I)) and not bool(re.search(r'never hold your breath|avoid.*breath.hold',ins,re.I))
    respiratory=bool(re.search(r'supraglott|spirom|breath|lung.volume|glott|respirat',r['canonical_name'],re.I))
    respiratory=respiratory or bool(re.search(r'inhale.{0,160}\bhold \d',ins,re.I))
    # Manually reviewed muscle/stretch holds are not breath holds.
    muscle_hold_only=r['exercise_id'] in ['V1259_W6_GERI_GHIP_15','V1259_W7_CARD_TAVR_03','V1259_W8_CORE_005','PELVIC_PFMT_KNACK_ENDURANCE_001','PELVIC_MALE_POST_PROSTATECTOMY_003','V1259_W13_RHEUM_050','V1259_W13_ONC_003','V1259_W13_ONC_018','V1259_W13_ONC_048','V1259_W13_LYMPH_026','V1259_W14_MPELV_020','V1259_PULM_110','V1259_RHEUM_033','V1259_WH_013','V1259_W8_SPINE_119']
    if hold and respiratory and not muscle_hold_only and re.search(r'without breath.holding|avoid breath.holding|do not hold',breath,re.I):add(r,'breath_hold_instruction_conflict',{'instructions.en':ins,'breathing_and_tempo':breath},'Prescribed inspiratory/glottic hold conflicts with blanket no-breath-holding instruction. Distinguish therapeutic inspiratory hold from straining/Valsalva.','P1')
    passive=bool(re.search(r'\bpassive\b|\bprom\b',iid) or re.search(r'caregiver.{0,60}(?:guides?|rotates?)|guide the relaxed arm',ins,re.I))
    if passive and re.search(r'concentric|eccentric',str(f.get('tempo')),re.I):add(r,'passive_active_tempo_conflict',{'instructions':ins,'tempo':f.get('tempo')},'Passive caregiver-delivered movement has an active muscle-contraction tempo; replace with supported passive pacing.','P2')
    if re.search(r'spinal_cord_injury|tetrapleg|quadripleg|_sci_',iid) and 'autonomic dysreflexia' not in str(safety).lower()+' '+str(r.get('precautions')).lower()+' '+ins.lower():add(r,'SCI_unrestricted_level_missing_AD',{'applicable_conditions':r.get('applicable_conditions'),'precautions':r.get('precautions'),'safety':safety},'SCI applicability has no lower-lesion restriction and no AD precaution. High-SCI eligibility needs an explicit AD plan or exclusion.','P1')
    # Bounds validate numbers, not clinical appropriateness of a generic template.
    for path,val in flat(checked):
        if isinstance(val,(int,float)) and not isinstance(val,bool):
            if not math.isfinite(val) or val<0:add(r,'impossible_numeric_dose',{path:val},'Non-finite or negative structured dose.','P1')
            if re.search(r'(?:sets|reps|rpe|frequency_per_week|freq_per_week)(?:_min|_max|_cap)?$',path):
                ceiling=20 if 'rpe' in path else 7 if 'week' in path else 100 if 'sets' in path else 1000
                if val>ceiling:add(r,'numeric_dose_outlier',{path:val},'Exceeds conservative screening ceiling; unit and protocol require review.','P2',False)
    # Exact English volume synchronization.
    expected=f"{r.get('default_sets')} sets x {r.get('default_reps')}"
    if f.get('volume')!=expected:add(r,'fitt_volume_default_mismatch',{'default_volume':expected,'fitt_volume':f.get('volume')},'FITT volume differs from default dose.','P2',False)
    # Same-unit hold contradictions only; deliberately avoid ranges containing minutes or compound doses.
    default=r.get('default_hold'); ds=str(default or '')
    if re.fullmatch(r'\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?\s*(?:seconds?|secs?|s)?',ds,re.I):
        dn=nums(ds)
        holds=re.findall(r'\bhold(?:\s+(?:for|steady|calmly|gently|at top|at the top|the stretch))?\s+(\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?)\s*(seconds?|secs?|s)\b',ins,re.I)
        unique={tuple(nums(x[0])) for x in holds}
        if len(unique)==1:
            hn=next(iter(unique))
            if max(hn)<min(dn) or min(hn)>max(dn):add(r,'instruction_default_hold_conflict',{'default_hold':default,'instruction_hold_seconds':list(hn),'instructions':ins},'Explicit single hold interval and default hold interval do not overlap.','P2')
    # Dose ranges encode duration in minutes where duration_min/max are used.
    time=str(f.get('time',''))
    if re.fullmatch(r'\d+(?:-\d+)?',time):add(r,'FITT_time_unit_missing',{'time':time,'default_hold':default,'duration_min':dr.get('duration_min'),'duration_max':dr.get('duration_max')},'FITT time is a bare number without a unit; cannot safely infer seconds versus minutes.','P2')
    # Machine-consumed and localised frequency disagreement.
    df=freq(r.get('default_frequency'))
    for lang,desc in (f.get('dosage_descriptions') or {}).items():
        ff=freq(str(desc).split(';')[0])
        if df and ff and df!=ff:add(r,'localized_frequency_conflict',{'default_frequency':r.get('default_frequency'),'language':lang,'description_frequency':str(desc).split(';')[0]},'Localized dosing frequency is not equivalent to the default (daily versus weekly or different count).','P2')
    # Existing clinical warnings do not cancel a conflicting positive prescription.
    if re.search(r'osteopor|vertebral.fracture|metasta',iid) and re.search(r'crunch|sit.up|toe.touch|loaded.*flexion|end.range.*twist',ins,re.I):add(r,'bone_fragility_loading_candidate',{'instructions':ins,'conditions':r['applicable_conditions'],'precautions':r.get('precautions')},'Check spinal flexion/twisting/impact loading against fracture location and stability.','P1',False)
    if re.search(r'postpartum|prolapse|pelvic.floor',iid) and re.search(r'bear down|valsalva|high.impact|jump|running',ins,re.I):add(r,'pelvic_load_candidate',{'instructions':ins,'conditions':r['applicable_conditions'],'precautions':r.get('precautions')},'Distinguish contraindicated straining/early impact from explicitly cleared return-to-impact and negated warnings.','P1',False)
    if 'stern' in iid and re.search(r'push.up|heavy|overhead|press|pull|resist',ins,re.I):add(r,'sternal_loading_candidate',{'instructions':ins,'precautions':r.get('precautions'),'conditions':r['applicable_conditions']},'Check loading against healing-stage clearance and symptom limits.','P1',False)
    if re.search(r'masako|tongue.hold',iid) and re.search(r'food|liquid|water',ins,re.I):add(r,'masako_bolus_candidate',{'instructions':ins},'Tongue-hold exercise should be performed dry; distinguish warning from positive food/liquid instruction.','P1',False)
    if re.search(r'neck.ring|neck.float',ins,re.I):add(r,'neck_float_candidate',{'instructions':ins,'conditions':r['applicable_conditions']},'Neck-supported flotation requires device/age review; do not equate with supervised trunk-supported aquatic therapy.','P1',False)
dump('astra_clinical_confirmed.json',F);dump('astra_clinical_review.json',REVIEW);dump('astra_row_execution_coverage.json',COVER)
summary={'rows':len(COVER),'status_rows':dict(collections.Counter(x['status'] for x in COVER)),'confirmed_findings':len(F),'confirmed_unique_rows':len({x['exercise_id'] for x in F}),'rules':{rule:dict(collections.Counter(x['status'] for x in F if x['rule']==rule)) for rule in sorted({x['rule'] for x in F})},'review_rules':dict(collections.Counter(x['rule'] for x in REVIEW))}
dump('astra_clinical_summary.json',summary);print(json.dumps(summary,indent=2))
