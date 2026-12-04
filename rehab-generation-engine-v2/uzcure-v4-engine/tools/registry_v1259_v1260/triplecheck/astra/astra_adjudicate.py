"""Explicit pair-by-pair decisions following review of live English instructions.
Verified/verified pairs are protected regardless of their semantic relationship.
No threshold-only or name-only retirement decisions.
"""
import json,collections
from astra_verify import BASE,BY,ACTIVE,RELS,LOCKS,status,dump
P=json.loads((BASE/'astra_candidate_pairs.json').read_text(encoding='utf-8'))
DUP={
3:'Same therapist-prescribed supine head-only Shaker lift; English instructions identical.',
7:'Both explicitly prescribe horizontal head-left/target-right VOR x2, not vertical VOR.',
15:'Identical SCI sliding-board transfer setup, skin protection and eligibility.',
18:'Same male urgency-suppression sequence: stop, breathe, brief pelvic-floor contractions, controlled toilet approach.',
22:'Identical SCI threshold inspiratory-muscle device training and exclusions.',
24:'Same GMI stage-1 lumbar/trunk laterality judgment using photographs without moving the spine.',
27:'Same COPD four-wheel rollator arm-braced endurance walking; same 15-25 minute target.',
28:'Same T2D 15-minute gentle walk 20-30 minutes after the evening meal, RPE 11-12.',
29:'Same Osgood-Schlatter pain-limited approximately 60-degree wall-sit, 30-45 second hold.',
39:'Same supine Shaker head-only lift; preserve the verified implementation and its neck exclusions.',
44:'Same prosthetic floor recovery via quadruped, intact-foot half-kneeling and sturdy-chair assistance.',
45:'Same bariatric recumbent wide-seat bicycle conditioning at overlapping moderate effort and duration.',
48:'Same Otago D unsupported bilateral heel raise with nearby counter; 2 versus 3 second pause is a dosage variant.',
50:'Same supine submaximal quadriceps isometric setting over a towel during active RA knee flare.',
51:'Same side-lying pelvic-floor graded elevator with full release; reconcile effort/hold variation before consolidating.',
53:'Same Otago A two-hand-supported shallow bilateral knee bends; overlapping depth is dose adaptation.',
54:'Same O&M white-cane two-point touch with opposite-foot rhythmic timing.',
55:'Same fibromyalgia warm-water walking and gentle limb exercise; retain verified row.',
56:'Same operated-side facing-wall finger climb into shoulder flexion after thoracotomy.',
57:'Same Sever disease pain-limited rear-knee-bent soleus wall stretch.',
60:'Same Otago D unsupported 10-step heel walking with emergency support nearby.',
63:'Same GMI stage-1 cervical laterality photograph discrimination; shoulder images are stimulus variation.',
64:'Same male anterior urethral lift before supine gluteal bridge, with breathing and full relaxation.',
67:'Same PAD Nordic-pole walking to 3/4 claudication followed by recovery to baseline.',
71:'Same HFrEF alternating single-leg stationary cycling with the nonworking foot supported; reconcile interval duration.',
73:'Same Levine month-1 recumbent bike base-pace conditioning with warm-up/cool-down.',
78:'Same GMI stage-2 imagined safe lumbar forward bending and return, without actual loading.',
81:'Same Otago C unsupported heel-to-toe tandem stance for 10-30 seconds.',
90:'Same tongue-on-palate controlled pain-free jaw opening with central tracking.',
91:'Same plantar-fasciopathy towel-under-toes windlass heel raise at 3-2-3 tempo.',
96:'Same COPD unsupported elevated ring-transfer arm endurance; intervals and shelf height are adjustable dose.',
98:'Same Vivifrail A seated towel grip: five-second squeeze, three-second release, continuous breathing.',
99:'Same post-COVID low-load resistance task; survivor must preserve PEM assessment, no fixed progression and cardiac clearance.',
100:'Same axSpA supported supine towel thoracic-extension opener; preserve both supported towel orientations as options.',
102:'Same assisted toilet approach, clothing management and transfer with fitted grab bars/raised seat.',
105:'Same POTS standing leg-cross plus calf/thigh/glute contraction counter-pressure maneuver.',
106:'Same sarcopenia unilateral suitcase-carry anti-lateral-flexion walk; weight/distance are dose variants.',
107:'Same posterior-capsule modified sleeper stretch with 30-45-degree backward trunk roll.',
113:'Same specialist-set SCI FES leg cycling with skin/AD screening; preserve all contraindications from both.',
114:'Same Levine horizontal cool-pool swimming/kickboard conditioning at base pace.',
115:'Same Frenkel seated visually guided heel placement onto called floor targets.',
116:'Same assessed public transport journey rehearsal including route/fare, boarding, seating, exit and support.',
123:'Same sarcopenia seated elastic row power pattern: fast pull, one-second hold, three-second release.',
127:'Same asthma Papworth gentle nasal-diaphragmatic relaxation for ten minutes.',
129:'Same supported hand-on-abdomen diaphragmatic breathing without forced depth.',
134:'Same pelvic-floor relaxation/down-training with diaphragmatic breathing and no bearing down.',
135:'Same pelvic-floor squeeze/lift/full-release Kegel exercise; retain verified row and dosage options.',
137:'Same standing resistance-band dynamic hug ending in serratus scapular protraction.',
139:'Same child-adapted JIA activity, joint mobility and supervised strengthening with flare adjustments.',
145:'Same progressive spring hand-gripper strengthening for sarcopenia; reconcile intensity and tempo before consolidation.',
147:'Same spotted manual-wheelchair steep-ramp ascent with forward lean and anti-rollback push timing.',
150:'Same proportional myoelectric hand control from gentle fragile-object closing to firmer bottle grasp.',
151:'Same Otago D unsupported single-leg stance up to thirty seconds beside support.',
152:'Same eyes-occluded fingertip Braille/texture sensory discrimination for focal hand dystonia.',
155:'Identical SCI short-sitting trunk control, supported setup and guarded weight-shift practice.',
156:'Identical SCI FES leg-cycling instructions and exclusions; retain verified row.',
157:'Identical overground gait-speed instruction, motor-quality gate and balance/cardiac exclusions.',
164:'Same supported motor handwriting retraining using adapted grip, large strokes/letters and graded size/speed.',
179:'Same safe supervised walking with a graded secondary cognitive or carrying task.',
181:'Same cleared interval return-to-throwing program; explicit stages are dosage options, not different biomechanics.',
188:'Same neuro/stroke graded functional task practice changing one demand only after successful safe performance.',
190:'Same supported hand-on-abdomen diaphragmatic breathing; retain verified row.'}
DIST={
2:'Horizontal yaw versus vertical pitch VOR x2.',
9:'Vertical pitch VOR x2 versus explicitly horizontal head-left/target-right VOR x2.',
10:'Left-side versus right-side supine rolling provocation.',
12:'Left thoracic versus right lumbar concavity expansion for different scoliosis patterns.',
16:'Dynamic small head rotations added to quadruped neutral hold versus static deep-extensor hold; vestibular/cervical progression differs.',
20:'Eyes open versus eyes closed changes visual input and balance demands.',
23:'Extrinsic finger flexor lengthening versus extensor lengthening uses opposite wrist/finger positions.',
25:'Horizontal rotation versus vertical pitch joint-position-error relocation.',
30:'Horizontal versus vertical head scanning while walking.',
32:'Manual urethral milking plus pelvic lift versus pelvic lift alone; different intervention components.',
35:'Isometric outward press without movement versus isotonic band external rotation.',
36:'Supraglottic versus super-supraglottic swallow: the latter adds firm bearing-down effort and different airway closure.',
40:'Otago B-C light cuff/fingertip support versus C heavier cuff/one-hand support; explicit graded loading and support levels.',
42:'Standing-to-half-kneeling descent versus half-kneeling-to-side-sit/supine floor transition.',
46:'Leg-only recumbent cycling intervals versus four-limb recumbent stepper/ergometer program; modality scope differs.',
47:'Long-COVID/PESE-constrained 8-12 minute RPE 11-12 variant versus general POTS 20-30 minute base-pace protocol.',
52:'Bilateral versus unilateral heel raise, separate named loading stages.',
58:'Gufoni subtype-dependent up/down head-turn umbrella versus specifically geotropic unaffected-side/head-down sequence; retain subtype scope.',
62:'Horizontal head turns versus vertical head nods on foam.',
66:'Two-hand supported versus hands-free bilateral heel raise changes balance support.',
68:'Static wall lean with optional rescue weight shift versus prescribed rhythmic calf raises/weight shifts during wall lean.',
69:'Horizontal versus vertical in-phase VOR cancellation.',
70:'Explicit supine upper-back/knee-supported kicking versus chest/hip-supported horizontal kicking; flotation and airway posture differ.',
72:'Kidney-graft-specific return-to-work protection versus general transplant incision/work conditioning; do not erase graft-specific applicability.',
74:'Elbow extension/pronation/wrist flexion with ipsilateral neck tilt versus supported flexed-elbow pronation/wrist extension; different neural loading sequence.',
79:'Wheelchair curb ascent versus descent.',
80:'Indoor tight-space power-chair navigation versus outdoor traffic/slope/traction navigation.',
82:'Bilateral versus unilateral leg press.',
83:'Three-point protected affected-leg crutch gait versus alternating four-point gait.',
85:'Combined VOR x1 plus x2 program versus fixed-target VOR x1 only.',
87:'Combined ankle circles plus flexion-extension versus sagittal flexion-extension only.',
88:'Band pull-apart from lap versus at shoulder height; arm elevation and loading demands differ at EDSS 7-8.',
89:'Isolated hallux extension versus lesser-four-toe extension with hallux grounded.',
93:'Tandem heel-to-toe line walking versus walking on heels with forefeet elevated.',
94:'PESE-constrained Long-COVID POTS dose versus general cardiac POTS dose; cannot transfer the higher workload.',
97:'Anterior pull at occiput resisted by extensors/retractors versus posterior forehead pull resisted by cervical flexors.',
101:'Anterior shoulder flexion versus lateral/scapular-plane abduction wall climb.',
103:'Horizontal versus vertical eye-first/head-second substitution targets.',
104:'Combined VOR x1/x2 multi-plane program versus dedicated vertical VOR x2.',
108:'General DPN/callus offloading arm ergometry versus active-ulcer strict cast/boot offloading interval protocol; wound eligibility differs.',
110:'Supported versus unsupported toe lifts changes fall-risk demand.',
112:'Explicit bilateral simultaneous isometric grips versus alternating hands; cardiovascular load distribution differs.',
117:'Pelvic/deep-abdominal activation during selected limb/trunk movement versus breathing-coupled pelvic lift without limb loading.',
118:'Inside knee down versus inside knee up relative to cable anchor changes asymmetrical support and anti-rotation demand.',
119:'Straight-knee gastrocnemius-only towel stretch versus combined straight/bent-knee gastrocnemius/soleus sequence.',
120:'Backward versus sideways stepping.',
121:'Horizontal yaw versus vertical pitch VOR x1.',
122:'PIP blocking flexion versus DIP blocking flexion isolates different joints/tendon contributions.',
124:'Level-height versus uneven-height wheelchair transfer.',
126:'Jaw mobility versus cervical mobility after head/neck cancer.',
128:'Verified exercise explicitly requires a single-leg raise with backpack loading; comparator describes heels plural and does not specify unilateral loading. Preserve distinct loading scope until clinician clarifies laterality; similarity is insufficient to retire it.',
130:'Explicit prone tummy-play head lift/turn versus shoulder/trunk-supported midline head control; antigravity position/task differs.',
131:'Isolated ankle dorsiflexion with knee bent and heel planted versus combined knee extension/ankle dorsiflexion.',
132:'Shoulder external versus internal rotation.',
133:'Fingertip counter contact versus hovering hands during side-stepping; support progression changes balance demand.',
136:'Near 30 cm versus far 2 m visual target changes vergence and VOR adaptation context.',
140:'Seated knee-flexed dorsiflexion versus standing knee-extended dorsiflexion at a different Brunnstrom stage.',
141:'Feet apart versus feet together eyes-closed balance changes base of support.',
142:'Heel walking versus forefoot/toe walking recruits different ankle muscle groups.',
143:'Unresisted jaw lateral ROM versus resisted lateral deviation; different load and therapeutic intent.',
144:'Low/mid-volume distal secretion huff versus high-volume proximal clearing huff.',
146:'Tandem heel-to-toe walking versus forefoot/toe walking.',
149:'Prosthetic stair ascent versus descent.',
153:'Lower-limb versus upper-limb strengthening after transplant, with distinct incision/device restrictions.',
163:'Frailty gait-speed training with repeated 10 m trials/outcome threshold versus stroke motor-quality retraining; retain disease-specific eligibility and assessment.',
176:'Isolated tip-to-tip O-shaped putty pinch versus broader key/three-finger/functional pinch program; different grip scope.'}
assert not (set(DUP)&set(DIST))
out=[]
for n,p in enumerate(P,1):
    a,b=BY[p['id_a']],BY[p['id_b']];v=dict(p,pair_index=n)
    if a['video_status']==b['video_status']=='verified':
        v.update(classification='KEEP_BOTH_VIDEO_PROTECTED',keep_id=None,retire_id=None,reason='Both live rows have video_status=verified; neither may be retired. '+a['canonical_name']+' / '+b['canonical_name']+'. Video protection is not a claim of clinical equivalence.')
    elif n in DIST:v.update(classification='CLINICALLY_DISTINCT',keep_id=None,retire_id=None,reason=DIST[n])
    elif n in DUP:
        # Protection first, then prefer richer current English safety instructions.
        ranked=sorted([a,b],key=lambda r:(r['video_status']=='verified',len(r['instructions']['en']),-r['id']),reverse=True)
        keep,retire=ranked
        v.update(classification='CONFIRMED_TRUE_DUPLICATE',keep_id=keep['exercise_id'],retire_id=retire['exercise_id'],reason=DUP[n],required_before_retirement='Union clinically appropriate applicability, contraindications, dose options, aliases and relationship links; retain video lock and survivor identity. Resolve any conflicting doses before consolidation.')
    else:raise AssertionError(f'Unadjudicated pair {n}')
    out.append(v)
# Collapse duplicate components into an executable one-retire/one-survivor plan.
# A component may contain multiple protected survivors: keep them all.
adj=collections.defaultdict(set)
for p in out:
    if p['classification']=='CONFIRMED_TRUE_DUPLICATE':
        a,b=p['id_a'],p['id_b'];adj[a].add(b);adj[b].add(a)
seen=set();plan=[]
for start in sorted(adj):
    if start in seen:continue
    stack=[start];component=set()
    while stack:
        x=stack.pop()
        if x in component:continue
        component.add(x);stack.extend(adj[x]-component)
    seen|=component
    protected=sorted(x for x in component if BY[x]['video_status']=='verified')
    survivor=protected[0] if protected else max(component,key=lambda x:(len(BY[x]['instructions']['en']),-BY[x]['id']))
    for retire in sorted(component-set(protected)-{survivor}):
        edges=[p for p in out if p['classification']=='CONFIRMED_TRUE_DUPLICATE' and retire in [p['id_a'],p['id_b']]]
        # Prefer exact-instruction matching protected survivor if directly available.
        exact=[x for x in protected if BY[x]['instructions']['en']==BY[retire]['instructions']['en']]
        keep=exact[0] if exact else survivor
        plan.append({'keep_id':keep,'retire_id':retire,'source':sorted({s for p in edges for s in p['source']}),'cos_sim':max((p['cos_sim'] for p in edges if p['cos_sim'] is not None),default=None),'reason':' '.join(dict.fromkeys(p['reason'] for p in edges)),'component_ids':sorted(component),'direct_pair_indices':[p['pair_index'] for p in edges],'requires_metadata_and_relationship_merge':True})
retired={x['retire_id'] for x in plan};locked={x['exercise_id'] for x in LOCKS}
assert not retired&locked and all(BY[x]['video_status']!='verified' for x in retired)
assert all(x['keep_id'] not in retired for x in plan)
counts=collections.Counter(r['specialty'] for r in ACTIVE if status(r)=='offerable' and r['exercise_id'] not in retired)
assert len(ACTIVE)-len(retired)>10000 and len(counts)==37 and min(counts.values())>0
dump('astra_pair_adjudications.json',out);dump('astra_retirement_plan.json',plan)
summary={'candidate_pairs':len(out),'classifications':dict(collections.Counter(x['classification'] for x in out)),'unique_retirements':len(retired),'active_after_proposed_consolidation':len(ACTIVE)-len(retired),'offerable_after_by_specialty':dict(counts),'pending_after':sum(status(r)=='pending_review' for r in ACTIVE if r['exercise_id'] not in retired),'protected_retirements':0,'affected_relationship_edges':sum(e['source_exercise_id'] in retired or e['target_exercise_id'] in retired for e in RELS)}
dump('astra_duplicate_summary.json',summary);print(json.dumps(summary,indent=2))
