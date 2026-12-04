import re,json,collections
from astra_verify import ACTIVE,BASE,status,dump,flat
out=[];dose=[];conflicts=[];coverage=collections.Counter()
for r in ACTIVE:
    cp=r['clinical_profile'];f=cp['fitt_vp'];dr=r['dosage_ranges'];ins=r['instructions']['en'];identity=' '.join([r['specialty'],r['canonical_name'],str(r['applicable_conditions'])]).lower();safe=str(r['precautions'])+' '+str(r['contraindications'])+' '+str(cp.get('safety'))+' '+ins
    domains={'cardiac':('cardiac|heart.failure|post_mi|cabg','chest|angina|arrhythm|cardiac|blood.pressure|bp|heart.rate'),'sternal':('sternotom|sternal|cabg','stern|incision|clearance|surg'),'orthostatic':('orthostat|pots','syncope|presyncope|faint|dizz|blood.pressure|bp|orthostat'),'anticoagulant':('anticoagul|haemophil|hemophil','bleed|trauma|bruise|hemarth|haemarth'),'osteoporosis':('osteopor|vertebral.fracture','fracture|spinal|spine|flexion|bone'),'spinal_metastasis':('spinal.*metasta|spine.*metasta|metasta.*spine','stability|stabili|fracture|clearance|oncolog'),'lymphedema':('lymphedema|lymphoedema','cellulitis|infection|skin|swelling|lymph'),'dysphagia':('dysphagia|swallow','swallow|aspirat|chok|speech|therapist|consistency'),'burn':('burn','graft|wound|skin|surgeon|healing'),'icu':('icu|critical.illness','vital|oxygen|spo2|hemodynam|haemodynam|map|blood.pressure|bp|clinician|therapist')}
    for domain,(cohort,guard) in domains.items():
        coverage[(domain,status(r),'evaluated')]+=1
        if re.search(cohort,identity):
            coverage[(domain,status(r),'applicable')]+=1
            if not re.search(guard,safe,re.I):out.append({'exercise_id':r['exercise_id'],'status':status(r),'domain':domain,'finding':'required_domain_guard_not_detected','instructions':ins,'precautions':r['precautions']})
    # Unit-aware extraction inventories for every English dose field.
    matches=[]
    patterns={'sets':r'\b(\d+(?:[-–]\d+)?)\s+sets\b','reps':r'\b(\d+(?:[-–]\d+)?)\s+(?:reps|repetitions)\b','hold_seconds':r'\bhold\s+(\d+(?:[-–]\d+)?)\s*(?:seconds?|sec|s)\b','duration_minutes':r'\b(\d+(?:[-–]\d+)?)\s*(?:minutes?|min)\b','rest_seconds':r'\brest\s+(\d+(?:[-–]\d+)?)\s*(?:seconds?|sec|s)\b','intensity_borg20':r'\b(?:Borg\s+)?RPE\s*(?:<=|≤)?\s*(\d+(?:[-–]\d+)?)/20\b','frequency_day':r'\b(\d+(?:[-–]\d+)?)\s*(?:x/day|times daily)\b'}
    for kind,pat in patterns.items():
        for m in re.finditer(pat,ins,re.I):matches.append({'kind':kind,'text':m.group(0),'range':[float(x) for x in re.findall(r'\d+',m.group(1))]})
    def conflict(rule,evidence):conflicts.append({'exercise_id':r['exercise_id'],'status':status(r),'rule':rule,'severity':'P2','evidence':evidence,'reason':'Contradictory values for the same dose dimension; reconcile before automated prescription.'})
    cap=dr.get('rpe_max')
    for d in matches:
        if d['kind']=='intensity_borg20' and isinstance(cap,(int,float)) and max(d['range'])>cap:conflict('instruction_RPE_exceeds_structured_cap',{'instruction_rpe':d,'dosage_ranges.rpe_max':cap})
    if isinstance(dr.get('rest_sec'),(int,float)) and isinstance(dr.get('rest_seconds'),(int,float)) and dr['rest_sec']!=dr['rest_seconds']:conflict('rest_alias_conflict',{'dosage_ranges.rest_sec':dr['rest_sec'],'dosage_ranges.rest_seconds':dr['rest_seconds']})
    for kind,field in [('sets','default_sets'),('reps','default_reps')]:
        default=str(r.get(field,''));intervals={tuple(x['range']) for x in matches if x['kind']==kind}
        if len(intervals)==1 and re.fullmatch(r'\d+(?:[-–]\d+)?\s*(?:sets?|reps?)?',default,re.I):
            dn=[float(x) for x in re.findall(r'\d+',default)];iv=next(iter(intervals))
            if max(iv)<min(dn) or min(iv)>max(dn):conflict('instruction_default_'+kind+'_conflict',{field:default,'instruction_range':iv,'instructions':ins})
    dose.append({'exercise_id':r['exercise_id'],'status':status(r),'parsed_instruction_doses':matches,'default_sets':r['default_sets'],'default_reps':r['default_reps'],'default_hold':r['default_hold'],'default_frequency':r['default_frequency'],'dosage_ranges':dr,'fitt_intensity':f.get('intensity'),'fitt_time':f.get('time')})
dump('astra_additional_dose_conflicts.json',conflicts);dump('astra_domain_guard_review.json',out);dump('astra_instruction_dose_inventory.json',dose);dump('astra_additional_coverage.json',[{'domain':k[0],'status':k[1],'check':k[2],'count':v} for k,v in coverage.items()])
print('MISSING GUARDS',len(out));print(json.dumps(out,ensure_ascii=False,indent=2));print('instruction dose matches',sum(len(x['parsed_instruction_doses']) for x in dose))
