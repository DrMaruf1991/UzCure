"""Read-only exhaustive audit. Run with the isolated audit venv Python."""
import collections,gzip,hashlib,json,pathlib,re,sys,time,unicodedata,platform
import numpy as np
import scipy,sklearn
from scipy.sparse import csr_matrix
from sklearn.feature_extraction.text import TfidfVectorizer,CountVectorizer
B=pathlib.Path(__file__).parent
START=time.perf_counter()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def readrows(p):return [json.loads(s) for s in gzip.open(p,'rt',encoding='utf-8') if s.strip()]
baseline=json.loads((B/'astra_v1262_hashes_before.json').read_text())
assert all(sha(pathlib.Path(p))==v['sha256'] for p,v in baseline.items()),'Inputs changed since initial hash'
new=readrows(B/'candidate_v1262_new_only.jsonl.gz')
live_all=readrows(B.parent/'audit_v1260/live_post_v1260.jsonl.gz');live=[r for r in live_all if r.get('is_active') is True]
verified=json.loads((B/'verified_v1262_pmids.json').read_text());pm=verified['by_pmid']
assert (len(new),len(live_all),len(live),len(pm))==(6073,10539,10221,287)
assert len({r['exercise_id'] for r in new})==len(new)
def dump(name,obj): (B/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
def txt(x):
    if isinstance(x,str):return x
    if isinstance(x,dict):return ' '.join(txt(v) for v in x.values())
    if isinstance(x,list):return ' '.join(txt(v) for v in x)
    return '' if x is None else str(x)
def en(x):return x.get('en','') if isinstance(x,dict) else txt(x)
def norm(s):return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',s).casefold().replace('_',' ')))
def has(p,s):return bool(re.search(p,s,re.I))
def affirmative(s):
    # Clause-level exclusion: warning vocabulary must not become a prescribed action.
    return ' ; '.join(c for c in re.split(r'[.;]|\b(?:and|but)\b',s) if not has(r'\b(?:avoid|never|without|no|not|stop|prevent|zero|eliminate|instead of|rather than)\b',c))
clinical=[];dosage=[];evidence=[];reviews=[];coverage=collections.Counter();cross_pm=collections.Counter()
def add(arr,r,code,detail,**kw):arr.append({'exercise_id':r['exercise_id'],'name':r['canonical_name'],'code':code,'detail':detail,**kw})
def pair(s):
    m=re.search(r'(\d+(?:\.\d+)?)\s*(?:[-–]|to)?\s*(\d+(?:\.\d+)?)?',str(s))
    return (float(m[1]),float(m[2] or m[1])) if m else None
def frequency(s):
    s=str(s).casefold();n=r'(\d+(?:\s*[-–]\s*\d+)?)'
    # Parse numeric frequency adjacent to its unit, never the sets/reps at start of sentence.
    for pat,unit in [(n+r'\s*(?:x|times?|sessions?|days?|раза?|раз|дня?|дней)?\s*(?:/|per |в )\s*(?:day|день|сутки)', 'day'),(n+r'\s*(?:x|times?|sessions?|days?|раза?|раз)?\s*(?:/|per |в )\s*(?:week|неделю)', 'week'),(r'(?:kuniga|кунига)\s*'+n,'day'),(r'(?:haftasiga|ҳафтасига)\s*'+n,'week')]:
        m=re.search(pat,s)
        if m:return (*pair(m[1]),unit)
    if has(r'daily|ежедневно|har kuni|ҳар куни',s):return (1.,1.,'day')
    return None
DOMAIN={
 'stroke':r'stroke|cerebrovascular',
 'parkinson':r'parkinson|freezing.of.gait',
 'multiple_sclerosis':r'multiple.sclerosis',
 'brain_injury':r'traumatic.brain|brain.injur|concussion|\btbi\b|post.concuss',
 'sci':r'spinal.cord|tetrapleg|parapleg|\bsci\b',
 'cerebral_palsy':r'cerebral.palsy|spastic.dipleg|spastic.quadripleg',
 'dmd':r'duchenne|becker|muscular.dystroph|\bdmd\b',
 'scoliosis':r'scoliosis|schroth',
 'infant':r'infant|neonat|preterm|torticollis|plagioceph',
 'juvenile_arthritis':r'juvenile.*arthrit|\bjia\b',
 'rheumatoid':r'rheumatoid', 'osteoarthritis':r'osteoarthrit',
 'osteoporosis':r'osteoporo|vertebral.fracture',
 'fibromyalgia':r'fibromyalgia', 'crps':r'complex.regional.pain|\bcrps\b',
 'vestibular':r'vestibul|vertigo|dizziness|\bbppv\b|meniere',
 'diabetes':r'diabet|glycemi|glycaemi|insulin.resistan',
 'obesity':r'obes|overweight|metabolic.syndrome',
 'cancer':r'cancer|oncolo|chemotherap|neoplasm|mastectomy',
 'lymphedema':r'lymphedema|lymphoedema',
 'amputation':r'amput|prosthe(?:tic|sis)',
 'pelvic':r'pelvic.floor|urinar|incontinence|prostate|postpartum|post.partum|pregnan|perineal|prolapse',
 'long_covid':r'long.covid|post.covid|post.viral|post.exertional|chronic.fatigue|me.cfs|\bpem\b',
 'copd':r'\bcopd\b|chronic.obstructive', 'asthma':r'asthma',
 'pulmonary_fibrosis':r'pulmonary.fibrosis|interstitial.lung',
 'heart_failure':r'heart.failure|cardiac.failure',
 'coronary':r'coronary|angina|myocardial.infarct|\bcabg\b',
 'hypertension':r'hypertens', 'pad':r'peripheral.arter|claudication',
 'sarcopenia':r'sarcopen|frail',
 'achilles':r'achilles', 'acl':r'anterior.cruciate|\bacl\b',
 'ankle':r'ankle.sprain|ankle.instability|ankle.fracture',
 'hamstring':r'hamstring', 'back_pain':r'low.back.pain|lumbar.*pain|low.back|sciatica',
 'neck_pain':r'neck.pain|cervical.radicul|cervicalgia',
 'shoulder':r'shoulder|rotator.cuff|adhesive.capsul',
 'hip':r'hip.fracture|hip.arthroplast|hip.replacement',
 'knee':r'knee|patell|menisc',
 'wrist':r'wrist|carpal|distal.radius',
 'humeral_fracture':r'humeral.fracture|humerus.fracture|proximal.humer',
 'tendinopathy':r'tendinopath|tendinitis|tendon',
 'gluteal_tendinopathy':r'gluteal.tendinopath|greater.trochanteric',
 'valve':r'heart.valve|valve.surgery|valvular|valve.replacement',
 'atrial_fibrillation':r'atrial.fibrillation',
 'cardiac_rehab':r'cardiac.rehabilitation|cardiac.rehab',
 'geriatric_falls':r'older.adults|elderly|fall.prevention|aged.care|geriatric|otago',
 'critical_ventilation':r'critically.ill|mechanical.ventilation|ventilat.*wean|wean.*ventilat',
 'bronchiectasis':r'bronchiectasis',
 'inspiratory_training':r'inspiratory.muscle.training|\bimt\b|powerbreath',
 'elbow':r'ulnar.collateral|elbow|epicondyl',
 'ankylosing':r'ankylosing|spondyloarthrit|\baxspa\b',
 'chronic_pain':r'chronic.pain',
 'prison':r'prison|incarcerat',
}
def concepts(s):return {k for k,p in DOMAIN.items() if has(p,s.replace('_',' '))}
ncbi=json.loads((B/'astra_ncbi_verification.json').read_text()) if (B/'astra_ncbi_verification.json').exists() else {'articles':{},'errors':['not fetched'],'missing':list(pm)}
article_domains={p:concepts(v['title']) for p,v in pm.items()}
domain_rows=[];all_citations=set();citation_count=0
for r in new:
    c=r['clinical_profile'];f=c['fitt_vp'];d=r['dosage_ranges'];si=c['structured_instructions'];se=si.get('en',{});safety=c['safety']
    target=' '.join([r['canonical_name'],txt(r['applicable_conditions']),r['category'],r['subcategory'],r['specialty']]).replace('_',' ').lower()
    action=' ; '.join([r['canonical_name'],en(r['instructions']),se.get('execution',''),f.get('tempo','')])
    positive=affirmative(action)
    precautions=txt(r['precautions']);stops=txt(safety.get('stop_criteria'));progress=en(r['progression_criteria'])
    context=' '.join([precautions,stops,progress,se.get('breathing_and_tempo','')])
    if has(DOMAIN['dmd'],target):
        coverage['DMD']+=1
        if has(r'eccentric|high.resistance|high.load|heavy.resistance|to.failure|plyometric|drop.jump',positive):add(clinical,r,'DMD_ECCENTRIC_HIGH_LOAD','Prescribed action: '+positive)
    if has(r'long.covid|post.covid|post.viral.fatigue|post.exertional.malaise|me.cfs|chronic.fatigue.syndrome|\bpem\b',target):
        coverage['PEM_LongCOVID']+=1
        guard=has(r'24.?48|48.hour|delayed|next.day',context) and has(r'PEM|PESE|post.exertional|symptom',context)
        if has(r'increase|progress|extend|add |graded.exercise',progress) and not guard:add(clinical,r,'PEM_PROGRESSION_WITHOUT_DELAYED_GUARD',progress,conditions=r['applicable_conditions'])
        if has(r'fixed.increment|graded.exercise.therapy|increase.{0,30}(?:each|every).(?:day|week)',affirmative(progress)):add(clinical,r,'PEM_FIXED_GET',progress)
    elif has(r'chronic.fatigue',target) and not has(r'24.?48|delayed|next.day',context):
        add(reviews,r,'NONSPECIFIC_FATIGUE_PEM_SCREEN_NEEDED',progress,conditions=r['applicable_conditions'])
    if has(DOMAIN['sci'],target):
        coverage['SCI']+=1
        if not has(r'autonomic.dysreflexia',precautions):add(clinical,r,'SCI_MISSING_AD_PRECAUTION',precautions)
        if not (has(r'autonomic.dysreflexia',stops) and has(r'stop',stops) and has(r'headache|blood.pressure|BP|flushing',stops)):add(clinical,r,'SCI_MISSING_AD_STOP',stops)
    if has(r'\bpassive\b|\bprom\b',target):
        coverage['passive_PROM']+=1
        for lang,ins in si.items():
            tempo=txt(ins.get('breathing_and_tempo',''))
            if has(r'concentric|eccentric|концентр|эксцентр|konsentr|eksentr',affirmative(tempo)):add(clinical,r,'PASSIVE_ACTIVE_TEMPO',tempo,language=lang)
    if has(r'\binspiratory[ -](?:hold|pause)\b|\bhold (?:peak |the |a gentle |gentle therapeutic peak )?(?:inspiration|breath)\b|\b(?:hold|holding) (?:your |the )?breath\b|\bbreath[ -]hold\b',positive):
        coverage['inspiratory_hold']+=1
        for lang,ins in si.items():
            bt=ins.get('breathing_and_tempo','')
            if has(r'without breath.hold|no breath.hold|не задержива|без задержки дыхания|nafasni ushlama|нафасни ушлама',bt):add(clinical,r,'INSPIRATORY_HOLD_BLANKET_PROHIBITION',bt,language=lang)
    # Infant only when patient population is pediatric; excludes ergonomic infant lifting by adult parents.
    if r['specialty']=='pediatric' and has(r'infant|neonat|newborn|torticollis|plagioceph',target):
        coverage['infant_neonatal']+=1
        if any(isinstance(d.get(k),(float,int)) for k in ['rpe_min','rpe_max']) or any(isinstance(f.get('intensity',{}).get(k),(float,int)) for k in ['rpe_min','rpe_max']):add(clinical,r,'INFANT_NUMERIC_RPE',str(d))
    vulnerable=has(r'cardiac|pelvic|osteopor|heart.failure|coronary|prolapse',target)
    if vulnerable:
        coverage['Valsalva_vulnerable']+=1
        if has(r'perform.{0,12}valsalva|bear.down|strain.forcefully|hold.your.breath.{0,30}(?:lift|push)',positive):add(clinical,r,'UNSAFE_VALSALVA',positive)
    if has(r'osteopor',target):
        coverage['osteoporosis']+=1
        if has(r'sit.up|crunch|toe.touch|round.{0,15}(?:spine|back)|loaded.{0,15}(?:spinal|trunk).flexion|spinal.roll.down',positive):add(clinical,r,'OSTEOPOROSIS_FLEXION',positive)
    if r['safety_level']=='high':
        coverage['high_safety']+=1
        if r['approval_status']!='pending_review' or r['governance_tier']!='REVIEW_REQUIRED':add(clinical,r,'HIGH_AUTO_APPROVED',str((r['approval_status'],r['governance_tier'])))
    # Every min/max field in every nested dictionary, not only known dose fields.
    def check_ranges(obj,path=''):
        if isinstance(obj,dict):
            for k,v in obj.items():
                if k.endswith('_min') and k[:-4]+'_max' in obj:
                    mx=obj[k[:-4]+'_max'];coverage['numeric_range_pairs']+=1
                    if isinstance(v,(int,float)) and isinstance(mx,(int,float)):
                        if not np.isfinite(v) or not np.isfinite(mx) or v>mx:add(dosage,r,'INVERTED_NONFINITE_RANGE',f'{path}.{k}={v}, max={mx}')
                    elif v is not None or mx is not None:add(dosage,r,'NONNUMERIC_RANGE',f'{path}.{k}={v}, max={mx}')
                check_ranges(v,path+'.'+k)
        elif isinstance(obj,list):
            for i,v in enumerate(obj):check_ranges(v,path+f'[{i}]')
    check_ranges(r)
    for field,lo,hi in [('sets',1,10),('reps',1,100),('hold',0,300),('duration',.1,120)]:
        for suffix in ['min','max']:
            k=field+'_'+suffix
            if k in d and (not isinstance(d[k],(float,int)) or not lo<=d[k]<=hi):add(dosage,r,'DOSE_OUTSIDE_SCREENING_BOUND',f'{k}={d[k]}; screen [{lo},{hi}]',certainty='requires_clinical_review')
    rests=[d.get('rest_sec'),d.get('rest_seconds'),f.get('rest_sec'),f.get('rest_seconds')]
    if any(x is None for x in rests) or len(set(rests))!=1:add(dosage,r,'REST_ALIAS_MISMATCH',str(rests))
    if not isinstance(rests[0],(int,float)) or not 0<=rests[0]<=600:add(dosage,r,'REST_IMPLAUSIBLE',str(rests))
    intensity=f.get('intensity',{});it=en(intensity)
    if 'rpe_min' in d:
        scale=(6,20) if '6-20' in it else (0,10) if '0-10' in it else None
        if scale is None:add(dosage,r,'RPE_SCALE_UNSPECIFIED',it)
        elif not(scale[0]<=d['rpe_min']<=d['rpe_max']<=scale[1]):add(dosage,r,'RPE_OUT_OF_SCALE',str(d)+' '+it)
        if (d.get('rpe_min'),d.get('rpe_max'))!=(intensity.get('rpe_min'),intensity.get('rpe_max')):add(dosage,r,'RPE_CROSSFIELD_MISMATCH',str(intensity))
    for default,field in [('default_sets','sets'),('default_reps','duration' if 'duration_min' in d and 'reps_min' not in d else 'reps'),('default_hold','hold')]:
        if field+'_min' in d and pair(r.get(default))!=(d[field+'_min'],d[field+'_max']):add(dosage,r,'DEFAULT_RANGE_MISMATCH',f'{default}={r.get(default)} vs {field}={d.get(field+"_min")}-{d.get(field+"_max")}')
    expected=frequency(r['default_frequency'])
    for path,val in [('dosage_ranges.frequency',d.get('frequency')),('fitt_vp.frequency',f.get('frequency'))]+[(f'dosage_descriptions.{lang}',s) for lang,s in f.get('dosage_descriptions',{}).items()]:
        coverage['frequency_representations']+=1;got=frequency(val)
        if got is None or expected is None:add(dosage,r,'FREQUENCY_UNPARSED',f'{path}={val}')
        elif got!=expected:add(dosage,r,'FREQUENCY_MISMATCH',f'{r["default_frequency"]} -> {path}={val}',per_day_rendered_per_week=expected[2]=='day' and got[2]=='week')
    if expected and not (0<expected[0]<=expected[1]<=(7 if expected[2]=='week' else 24)):add(dosage,r,'FREQUENCY_IMPLAUSIBLE',r['default_frequency'])
    if 'duration_min' in d and pair(f.get('time'))!=(d['duration_min'],d['duration_max']):add(dosage,r,'FITT_DURATION_MISMATCH',f'{f.get("time")} vs {d["duration_min"]}-{d["duration_max"]}')
    if 'hold_seconds' in d and not d['hold_min']<=d['hold_seconds']<=d['hold_max']:add(dosage,r,'HOLD_ALIAS_OUTSIDE_RANGE',str(d))
    if all(k in d for k in ['sets_min','reps_min','hold_min']) and pair(f.get('time')):
        minimum=d['sets_min']*d['reps_min']*d['hold_min']+max(0,d['sets_min']-1)*d['rest_sec']
        if minimum>pair(f['time'])[1]*60:add(dosage,r,'FITT_TIME_BELOW_MINIMUM_HOLD_VOLUME',f'Minimum holds + interset rest require {minimum}s; FITT time={f["time"]}')
    for m in re.finditer(r'rest(?:ing)?\s+(\d+)\s*(?:seconds|s)\s+between sets',en(r['instructions']),re.I):
        if float(m[1])!=d['rest_sec']:add(dosage,r,'INSTRUCTION_INTERSET_REST_MISMATCH',f'{m[0]} vs structured rest={d["rest_sec"]}')
    ep=r.get('evidence_provenance',{});ps=set(map(str,r.get('evidence_pmids',[])));sources=ep.get('sources',[])
    if ep.get('governance_tier')!=r['governance_tier']:add(evidence,r,'GOVERNANCE_TIER_MISMATCH',str((ep.get('governance_tier'),r['governance_tier'])))
    if ps!=set(map(str,ep.get('pmids',[]))) or ps!={str(s.get('pmid')) for s in sources}:add(evidence,r,'PMID_CROSSFIELD_MISMATCH',str(ep))
    # All PMID-valued fields and PMID/URL literals anywhere in the row.
    cited=set(ps)|set(map(str,ep.get('pmids',[])))|{str(s.get('pmid')) for s in sources}
    raw=json.dumps(r);cited.update(re.findall(r'(?:PMID\s*:?\s*|pubmed\.ncbi\.nlm\.nih\.gov/)(\d+)',raw,re.I))
    all_citations.update(cited);citation_count+=len(cited)
    for p in sorted(cited):
        if p not in pm:add(evidence,r,'PMID_NOT_IN_VERIFIED_SET',p);continue
        pv=pm[p];livep=ncbi['articles'].get(p)
        if livep is None:add(evidence,r,'PMID_LIVE_UNVERIFIED',p)
        else:
            bad=[x for x in livep['pub_types'] if has(r'retract|erratum|expression.of.concern',x)]+[x['type'] for x in livep['corrections'] if has(r'retract|errat|expressionofconcern',x['type'])]
            if bad:add(evidence,r,'PMID_RETRACTION_ERRATUM',p+': '+str(bad))
            if norm(livep['title'])!=norm(pv['title']):add(evidence,r,'PMID_TITLE_MISMATCH',p+': '+pv['title']+' != '+livep['title'])
        for s in sources:
            if str(s.get('pmid'))==p and norm(s.get('title',''))!=norm(pv['title']):add(evidence,r,'PROVENANCE_TITLE_MISMATCH',p)
        ac=article_domains[p];rc=concepts(target)
        # Condition-specific evidence is not transferable merely because it shares a broad specialty pool.
        compatible=bool(ac&rc)
        if ac=={'sarcopenia'} and r['specialty']=='geriatric':compatible=True
        if ac=={'cancer'} and 'lymphedema' in rc:compatible=True
        if ac=={'pelvic'} and r['specialty'] in ['womens_health','pelvic_health_male']:compatible=True
        status='condition_overlap' if compatible else 'condition_mismatch' if ac else 'broad_or_unclassified'
        domain_rows.append({'exercise_id':r['exercise_id'],'pmid':p,'title':pv['title'],'article_domains':sorted(ac),'row_domains':sorted(rc),'status':status})
        cross_pm[status]+=1
        if ac and rc and not compatible:add(evidence,r,'PMID_CONDITION_DOMAIN_MISMATCH',f'PMID {p}: {pv["title"]}',article_domains=sorted(ac),row_domains=sorted(rc),certainty='title_demonstrates_different_target_population_or_region')
        elif not compatible:add(reviews,r,'PMID_ALIGNMENT_UNRESOLVED',f'PMID {p}: {pv["title"]}')
print('Rows checked',len(new),'clinical',len(clinical),'dosage',len(dosage),'evidence',len(evidence),flush=True)
dump('astra_v1262_domain_alignment.json',domain_rows)
dump('astra_v1262_row_checks.json',{'clinical':clinical,'dosage':dosage,'evidence':evidence,'reviews':reviews,'coverage':dict(coverage),'citation_count':citation_count,'unique_cited_pmids':len(all_citations),'domain_status':dict(cross_pm)})

# Exact complete all-pairs lexical screen: all new-vs-live and upper triangle new-vs-new.
rows=live+new;L=len(live);N=len(new);names=[r.get('canonical_name') or en(r.get('display_name')) for r in rows];normalized=[norm(s) for s in names]
cv=CountVectorizer(tokenizer=str.split,token_pattern=None,binary=True,lowercase=False,dtype=np.int32);X=cv.fit_transform(normalized);sizes=np.asarray(X.sum(axis=1)).ravel()
matches={}
def record(i,j,metric,score):
    if i>=j and j>=L:return
    key=(i,j);m=matches.setdefault(key,{});m[metric]=float(score)
for k in range(0,N,128):
    S=(X[L+k:L+min(k+128,N)]@X.T).tocoo()
    vals=S.data/(sizes[L+k+S.row]+sizes[S.col]-S.data)
    for z in np.flatnonzero(vals>=.80-1e-12):record(L+k+int(S.row[z]),int(S.col[z]),'token_jaccard',vals[z])
print('Jaccard pairs',len(matches),flush=True)
for label,docs in [('title_tfidf',normalized),('content_tfidf',[norm(names[i]+' '+en(r.get('instructions',{})).split('Stop immediately')[0].split('Monitor for Autonomic Dysreflexia')[0]) for i,r in enumerate(rows)])]:
    vectorizer=TfidfVectorizer(ngram_range=(1,2),stop_words='english',sublinear_tf=True,norm='l2',dtype=np.float64)
    T=vectorizer.fit_transform(docs)
    for k in range(0,N,128):
        S=(T[L+k:L+min(k+128,N)]@T.T).tocoo()
        for z in np.flatnonzero(S.data>=.82-1e-12):record(L+k+int(S.row[z]),int(S.col[z]),label,S.data[z])
    print(label,'cumulative pairs',len(matches),flush=True)
byname=collections.defaultdict(list)
for i,s in enumerate(normalized):byname[s].append(i)
for i in range(L,L+N):
    for j in byname[normalized[i]]:
        if i!=j:record(i,j,'normalized_exact',1)
    for j in byname[normalized[i]]:
        if i!=j and names[i]==names[j]:record(i,j,'exact',1)
dupes=[]
for (i,j),metrics in sorted(matches.items()):
    a,b=rows[i],rows[j]
    # No automatic merging of laterality, population, loading, equipment or posture variants.
    ai=norm(en(a.get('instructions',{})).split('Stop immediately')[0].split('Monitor for Autonomic Dysreflexia')[0]);bi=norm(en(b.get('instructions',{})).split('Stop immediately')[0].split('Monitor for Autonomic Dysreflexia')[0])
    confirmed='normalized_exact' in metrics or (ai==bi and bool(ai) and set(a.get('applicable_conditions',[]))==set(b.get('applicable_conditions',[])) and set(a.get('equipment_needed',[]))==set(b.get('equipment_needed',[])))
    dupes.append({'new_id':a['exercise_id'],'other_id':b['exercise_id'],'other_set':'live' if j<L else 'new','new_name':names[i],'other_name':names[j],'metrics':metrics,'confirmed':confirmed,'basis':'identical normalized title' if 'normalized_exact' in metrics else 'identical execution, conditions and equipment' if confirmed else 'similarity candidate; clinical equivalence not established'})
dump('astra_v1262_duplicate_pairs.json',dupes)
after={p:{'sha256':sha(pathlib.Path(p)),'bytes':pathlib.Path(p).stat().st_size} for p in baseline}
dump('astra_v1262_run_metadata.json',{'input_hashes_before':baseline,'input_hashes_after':after,'inputs_unchanged':baseline==after,'new_rows':N,'live_total':len(live_all),'live_active':L,'cross_pairs':N*L,'within_pairs':N*(N-1)//2,'elapsed_seconds':round(time.perf_counter()-START,3),'python':platform.python_version(),'numpy':np.__version__,'scipy':scipy.__version__,'sklearn':sklearn.__version__,'script_sha256':sha(pathlib.Path(__file__)),'duplicate_pairs':len(dupes),'confirmed_pairs':sum(x['confirmed'] for x in dupes)})
print('DONE',round(time.perf_counter()-START,2),'seconds',flush=True)
