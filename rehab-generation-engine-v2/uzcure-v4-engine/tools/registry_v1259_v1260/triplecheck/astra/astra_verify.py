"""Read-only full-population post-v1260 audit. No production connection or mutations."""
import collections, gzip, hashlib, itertools, json, pathlib, re, unicodedata

BASE=pathlib.Path(__file__).resolve().parent
def dump(name,obj): (BASE/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2),encoding='utf-8')
def read(p):
    with (gzip.open(p,'rt',encoding='utf-8') if p.suffix=='.gz' else p.open(encoding='utf-8')) as f: return [json.loads(s) for s in f if s.strip()]
ROWS=read(BASE/'live_post_v1260.jsonl.gz'); ACTIVE=[r for r in ROWS if r['is_active']]; BY={r['exercise_id']:r for r in ROWS}
RELS=read(BASE/'live_post_v1260_rels.jsonl.gz'); LOCKS=read(BASE.parent/'live_prod_baseline/db/prod_media_associations.jsonl')
def status(r):return 'offerable' if r['approval_status']=='approved' and r['governance_tier']=='AUTO_APPROVED' else r['approval_status']
def norm(s):
    s=unicodedata.normalize('NFKC',str(s)).casefold().replace('ё','е')
    s=re.sub("[ʻʼ‘’'`´ʹ]",'',s)
    return re.sub(r'[^\w]+',' ',s).strip()
def flat(x,path=''):
    if isinstance(x,dict):
        for k,v in x.items(): yield from flat(v,path+'.'+k)
    elif isinstance(x,list):
        for i,v in enumerate(x):yield from flat(v,path+f'[{i}]')
    else:yield path,x
def compact(r):
    cp=r.get('clinical_profile') or {}
    return {k:r.get(k) for k in ['exercise_id','canonical_name','specialty','video_status','approval_status','applicable_conditions','allowed_phases','contraindications','precautions','default_sets','default_reps','default_hold','default_frequency','dosage_ranges','progression_criteria']}|{'instructions':r.get('instructions',{}).get('en'),'fitt':cp.get('fitt_vp'),'safety':{k:v for k,v in cp.get('safety',{}).items() if k!='localized'},'breathing':cp.get('structured_instructions',{}).get('en',{}).get('breathing_and_tempo')}

def run():
    before=json.loads((BASE/'astra_inputs_sha256_before.json').read_text())
    assert all(hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest()==h for p,h in before.items())
    assert len(ROWS)==10539 and len(ACTIVE)==10221 and len(RELS)==14123 and len(BY)==len(ROWS)
    candidates={};groups={}
    def pair(a,b,source,cos=None):
        k=tuple(sorted((a,b)));v=candidates.setdefault(k,{'id_a':k[0],'id_b':k[1],'source':[],'cos_sim':None});v['source'].append(source)
        if cos is not None:v['cos_sim']=cos
    n=0
    for line in (BASE/'live_pgvec_ge0968.tsv').read_text(encoding='utf-8').splitlines():
        s=line.split('\t')
        if len(s)==9:
            cos=float(s[0]); assert cos>=.968
            assert all(BY[t]['is_active'] and status(BY[t])=='offerable' for t in [s[1],s[5]])
            pair(s[1],s[5],'pgvector_ge0968',cos);n+=1
    assert n==154, 'Observed input contains 154 pairs plus one SET line; do not fabricate a 155th pair.'
    for field in ['instructions.en','display_name.ru','display_name.uz-Latn','display_name.uz-Cyrl']:
        g=collections.defaultdict(list);root,lang=field.split('.')
        for r in ACTIVE:
            value=(r.get(root) or {}).get(lang,'');key=value if root=='instructions' else norm(value)
            if key:g[key].append(r['exercise_id'])
        gg=[v for v in g.values() if len(v)>1];groups[field]=gg
        for ids in gg:
            for a,b in itertools.combinations(ids,2):pair(a,b,'exact_'+field)
    dump('astra_candidate_pairs.json',list(candidates.values()));dump('astra_collision_groups.json',groups)
    with (BASE/'astra_pairs_review.txt').open('w',encoding='utf-8') as f:
        for i,(k,v) in enumerate(candidates.items(),1):
            f.write(f'PAIR {i} {json.dumps(v)}\n')
            for id in k:f.write(json.dumps(compact(BY[id]),ensure_ascii=False)+'\n')
    flags=[]; coverage=collections.defaultdict(collections.Counter); numeric=[]
    def flag(r,rule,fields,severity='review'):
        flags.append({'exercise_id':r['exercise_id'],'status':status(r),'rule':rule,'severity':severity,'fields':fields})
    for r in ACTIVE:
        cp=r.get('clinical_profile') or {};f=cp.get('fitt_vp') or {};dr=r.get('dosage_ranges') or {};ins=(r.get('instructions') or {}).get('en','');breath=cp.get('structured_instructions',{}).get('en',{}).get('breathing_and_tempo','')
        identity=' '.join([r['exercise_id'],r['canonical_name'],str(r.get('applicable_conditions')),str(cp.get('applicability',{}))]).lower()
        prescribed=' '.join([ins,str(f),str(dr),str(r.get('progression_criteria')),breath]).lower()
        safety=' '.join([str(r.get('precautions')),str(r.get('contraindications')),str(cp.get('safety')),ins]).lower()
        cohorts={'dmd':r'\bdmd\b|duchenne|_dmd_|dmd/bmd','pem':r'long.covid|me/cfs|chronic.fatigue|post.exertional|_lcvd_|longcovi','sci':r'spinal.cord.injur|tetrapleg|quadripleg|_sci_|spincordinju','passive':r'\bpassive\b|\bprom\b','infant':r'neonat|\binfant\b|torticollis|_nicu_','pelvic':r'pelvic|prolapse|postpartum|postnatal','cardiac':r'cardiac|sternotom|sternal|cabg|heart.failure','orthostatic':r'orthostat|\bpots\b','anticoagulant':r'anticoagul|hemophil|haemophil','osteoporosis':r'osteopor|vertebral.fracture','metastasis':r'metasta','lymphedema':r'lymphedema|lymphoedema','dysphagia':r'dysphagi|swallow|supraglottic','burn':r'\bburn|burns','icu':r'\bicu\b|critical.illness|_icu_'}
        matched={k for k,p in cohorts.items() if re.search(p,identity)}
        for k in cohorts:coverage[k+'_evaluated'][status(r)]+=1
        for k in matched:coverage[k+'_cohort'][status(r)]+=1
        if 'dmd' in matched and re.search(r'eccentric|high.load|high.resistance|\b[6-9]\d\s*%\s*(?:1rm|mvc)',prescribed):flag(r,'dmd_load',{'instructions':ins,'fitt':f,'ranges':dr})
        if 'pem' in matched and re.search(r'progress|graded|increase|overload',prescribed):flag(r,'pem_progression',{'instructions':ins,'fitt':f,'progression':r.get('progression_criteria')})
        if 'sci' in matched and not re.search(r'autonomic.dysreflexia',safety):flag(r,'sci_missing_ad',{'identity':identity,'safety':safety})
        if 'passive' in matched and 'eccentric' in prescribed:flag(r,'passive_eccentric',{'instructions':ins,'tempo':f.get('tempo'),'breathing':breath})
        if re.search(r'supraglottic|inspiratory.hold|incentive.spirom|breath.hold',identity) and re.search(r'without breath.holding|no breath.hold|avoid breath.hold|do not hold',breath):flag(r,'breath_hold_contradiction',{'instructions':ins,'breathing':breath})
        if 'infant' in matched and re.search(r'borg|\brpe\b|rpe_|talk.test|hrr',str(f).lower()+str(dr).lower()):flag(r,'infant_adult_intensity',{'fitt':f,'ranges':dr})
        for k in ['pelvic','cardiac','orthostatic','anticoagulant','osteoporosis','metastasis','lymphedema','dysphagia','burn','icu']:
            if k in matched:
                hazards={'pelvic':r'bear.down|valsalva|jump|high.impact','cardiac':r'valsalva|high.intensity|\bhiit\b|heavy|stern','orthostatic':r'standing|upright|tilt|progress','anticoagulant':r'contact|impact|bleed|heavy','osteoporosis':r'flexion|twist|crunch|sit.up|high.impact','metastasis':r'load|resist|flexion|twist|impact','lymphedema':r'heavy|high.load|cellulitis|compress','dysphagia':r'breath|food|liquid|water|chin.tuck','burn':r'graft|stretch|splint|pressure','icu':r'ventilat|mobil|oxygen|line|vital'}
                if re.search(hazards[k],prescribed):flag(r,k+'_targeted_review',{'instructions':ins,'fitt':f,'safety':safety})
        for path,val in flat({'default_sets':r.get('default_sets'),'default_reps':r.get('default_reps'),'default_hold':r.get('default_hold'),'default_frequency':r.get('default_frequency'),'dosage_ranges':dr,'fitt_vp':f}):
            if isinstance(val,(int,float)) and not isinstance(val,bool):
                if val<0:flag(r,'negative_dosage',{path:val},'confirmed')
                if not isinstance(val,int) and (val!=val or abs(val)==float('inf')):flag(r,'nonfinite_dosage',{path:val},'confirmed')
            if isinstance(val,str) and re.search(r'(?<!\w)\d',val):numeric.append({'exercise_id':r['exercise_id'],'field':path,'value':val})
        for key,lo in dr.items():
            if key.endswith('_min') and isinstance(lo,(int,float)):
                hi=dr.get(key[:-4]+'_max')
                if isinstance(hi,(int,float)) and lo>hi:flag(r,'inverted_range',{key:lo,key[:-4]+'_max':hi},'confirmed')
        for p,aliases in [('sets',['sets']),('reps',['reps']),('hold',['hold','hold_sec']),('rest_seconds',['rest_seconds','rest_sec'])]:
            val=r.get('default_'+p) if p!='rest_seconds' else dr.get('rest_seconds')
            if val is None:continue
            sv=str(val)
            if not re.fullmatch(r'\d+(?:\.\d+)?(?:\s*[-–]\s*\d+(?:\.\d+)?)?\s*(?:sets?|reps?|seconds?|secs?|s)?',sv,re.I):continue
            ns=[float(v) for v in re.findall(r'\d+(?:\.\d+)?',sv)];vl,vh=min(ns),max(ns)
            for alias in aliases:
                lo,hi=dr.get(alias+'_min'),dr.get(alias+'_max')
                if isinstance(lo,(int,float)) and isinstance(hi,(int,float)) and (vl<lo or vh>hi):flag(r,'default_outside_range',{'field':p,'default':val,'range':[lo,hi],'range_key':alias},'confirmed')
        if str(f.get('frequency','')).lower().strip()!=str(r.get('default_frequency','')).lower().strip():flag(r,'frequency_text_mismatch',{'default':r.get('default_frequency'),'fitt':f.get('frequency'),'range':dr.get('frequency')})
        execution=cp.get('structured_instructions',{}).get('en',{}).get('execution')
        if execution and execution!=ins:flag(r,'instruction_execution_mismatch',{'instructions':ins,'execution':execution})
    pmids=sorted({str(p) for r in ACTIVE for p in r.get('evidence_pmids',[])},key=int);dump('astra_pmids.json',pmids)
    dump('astra_screen_flags.json',flags);dump('astra_numeric_fields.json',numeric)
    locked={r['exercise_id'] for r in LOCKS};verified={r['exercise_id'] for r in ROWS if r.get('video_status')=='verified'}
    badrels=[e for e in RELS if any(x not in BY or not BY[x]['is_active'] for x in [e['source_exercise_id'],e['target_exercise_id']])]
    lockdiff=[]
    for lock in LOCKS:
        r=BY.get(lock['exercise_id']);review=lock.get('review',{})
        if not r or not r['is_active'] or r['video_status']!='verified' or r['video_url']!=review.get('video_url') or r['video_content_sha256']!=review.get('content_sha256'):lockdiff.append(lock['exercise_id'])
    summary={'rows':len(ROWS),'active':len(ACTIVE),'status_counts':dict(collections.Counter(status(r) for r in ACTIVE)),'specialties':dict(collections.Counter(r['specialty'] for r in ACTIVE if status(r)=='offerable')),'relations':len(RELS),'bad_relation_endpoints':badrels,'locks':len(LOCKS),'lock_mismatches':lockdiff,'verified_not_locked':sorted(verified-locked),'locked_not_verified':sorted(locked-verified),'pmids':len(pmids),'pgvector_pairs':n,'candidate_pairs':len(candidates),'collision_group_counts':{k:len(v) for k,v in groups.items()},'cross_status_pairs':sum(status(BY[a])!=status(BY[b]) for a,b in candidates),'coverage':dict(coverage),'screen_counts':dict(collections.Counter(v['rule'] for v in flags))}
    dump('astra_scan_summary.json',summary);print(json.dumps(summary,ensure_ascii=True,indent=2))
if __name__=='__main__':run()
