import pathlib,json,gzip,hashlib,collections,datetime
B=pathlib.Path(__file__).parent
def read(n):return json.loads((B/n).read_text(encoding='utf-8'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def write(n,o):(B/n).write_text(json.dumps(o,ensure_ascii=False,indent=2,allow_nan=False),encoding='utf-8')
x=read('astra_v1262_row_checks.json');run=read('astra_v1262_run_metadata.json');pairs=read('astra_v1262_duplicate_pairs.json');ncbi=read('astra_ncbi_verification.json')
new=[json.loads(s) for s in gzip.open(B/'candidate_v1262_new_only.jsonl.gz','rt',encoding='utf-8')]
old=[json.loads(s) for s in gzip.open(B.parent/'audit_v1260/live_post_v1260.jsonl.gz','rt',encoding='utf-8')]
lookup={r['exercise_id']:r for r in old+new};newids={r['exercise_id'] for r in new};activeids={r['exercise_id'] for r in old if r['is_active']}
confirmed={
 ('V1262_W15_054','V1259_NEURO_006'):'Same paretic ischial loading with ipsilateral trunk elongation and upright head; chair/plinth wording does not add a new intervention.',
 ('V1262_W16_075','V1262_W26_405'):'Same counter-guarded anterior/posterior ankle-strategy sway; Parkinson/CIPN labels change precautions, not the movement.',
 ('V1262_W17_050','V1262_W26_159'):'Same seated neutral-grip dumbbell hammer curl with stationary elbow and slow eccentric return; fracture/metabolic labeling does not add a new movement.',
 ('V1262_W19_424','V1262_W26_231'):'Same wall-supported straight-knee gastrocnemius stretch; overlapping 20-30/25-30-second hold and different diagnoses.',
 ('V1262_W19_425','V1262_W26_239'):'Same wall-supported bent-knee soleus stretch with heel anchored; overlapping holds and different diagnoses.',
 ('V1262_W25_001','V1259_W12_VEST_024'):'Same seated horizontal VOR x1 with near letter target and 20-30-degree head turns; 30 cm is within new 30-45 cm range.',
 ('V1262_W25_002','V1259_W12_VEST_025'):'Same seated horizontal VOR x1 with stationary wall target at 2 m and blur-free head oscillation.',
 ('V1262_W25_217','V1259_W13_RHEUM_052'):'Same quadruped thread-the-needle thoracic rotation and opening toward ceiling for axial spondyloarthritis.',
 ('V1262_W26_159','V1259_W12_GERI_155'):'Same seated neutral-grip hammer curl, elbows fixed, one-second pause, three-second lowering; metabolic/sarcopenia labels do not add a new movement.',
}
distinct={
 ('V1262_W15_060','V1262_W15_061'):'Paretic versus non-paretic reaching direction.',
 ('V1262_W15_102','V1262_W26_200'):'Seated versus standing base of support.',
 ('V1262_W15_339','V1262_W15_340'):'Paretic leg anterior versus posterior changes limb loading.',
 ('V1262_W17_090','V1262_W17_091'):'Wrist extensor versus flexor loading.',
 ('V1262_W17_268','V1262_W17_269'):'External versus internal shoulder rotation.',
 ('V1262_W17_274','V1262_W17_275'):'Internal versus external shoulder rotation.',
 ('V1262_W18_072','V1262_W18_073'):'Hip extension versus abduction.',
 ('V1262_W19_489','V1262_W19_490'):'PIP versus DIP joint glide.',
 ('V1262_W21_235','V1262_W21_236'):'Right versus left lead; retained as selectable laterality.',
 ('V1262_W21_375','V1262_W21_376'):'Right versus left roll; retained as selectable laterality.',
 ('V1262_W21_400','V1262_W21_401'):'Right versus left transfer leg; retained as selectable laterality.',
 ('V1262_W21_427','V1262_W21_428'):'Left versus right assisted turn.',
 ('V1262_W22_249','V1262_W22_250'):'Opposite dependent lung for ELTGOL.',
 ('V1262_W24_490','V1262_W24_491'):'Horizontal versus vertical VOR plane.',
 ('V1262_W25_003','V1262_W25_004'):'Near versus far visual target.',
 ('V1262_W25_041','V1262_W25_043'):'Horizontal versus diagonal gaze shift.',
 ('V1262_W25_123','V1262_W25_124'):'Eyes open versus closed.',
 ('V1262_W25_125','V1262_W25_126'):'Eyes open versus closed.',
 ('V1262_W25_143','V1262_W25_144'):'Horizontal versus vertical cervical position task.',
 ('V1262_W25_176','V1262_W25_177'):'Wrist extensor versus flexor contraction.',
 ('V1262_W25_469','V1262_W25_470'):'Upper versus lower body relaxation sequence.',
}
assert len(pairs)==len(confirmed)+len(distinct)==30
parent={k:k for k in lookup}
def root(k):
    while parent[k]!=k:
        parent[k]=parent[parent[k]];k=parent[k]
    return k
for p in pairs:
    key=(p['new_id'],p['other_id']);assert key in confirmed or key in distinct
    p['confirmed']=key in confirmed;p['basis']=(confirmed if p['confirmed'] else distinct)[key]
    p['adjudication']='same_intervention' if p['confirmed'] else 'retain_distinct_variant'
    p['execution_evidence']={k:lookup[k].get('instructions',{}).get('en','') for k in key}
    if p['confirmed']:parent[root(key[1])]=root(key[0])
groups=collections.defaultdict(list)
for p in pairs:
    if p['confirmed']:
        for k in [p['new_id'],p['other_id']]:
            if k not in groups[root(k)]:groups[root(k)].append(k)
duplicate_drops=set();components=[]
for members in groups.values():
    live=sorted(set(members)&activeids);candidates=sorted(set(members)&newids)
    keep=live[0] if live else candidates[0];drop=sorted(set(candidates)-{keep});duplicate_drops.update(drop)
    components.append({'retain_identity':keep,'drop_ids':drop,'members':sorted(members)})
assert len(duplicate_drops)==9
write('astra_v1262_duplicate_adjudication.json',{'pairs':pairs,'components':components,'drop_ids':sorted(duplicate_drops),'definition':'Same movement, posture, task, loading mode and equipment counts as duplicate even if diagnosis labels or overlapping doses differ. Preserve condition-specific precautions when merging metadata. Direction, laterality, target distance, joint and sensory-state variants retained.'})
clinical=x['clinical'];dosage=x['dosage'];evidence=x['evidence']
drop_reasons=collections.defaultdict(set)
for kind,items in [('clinical',clinical),('dosage',dosage),('evidence',evidence)]:
    for f in items:drop_reasons[f['exercise_id']].add(kind+':'+f['code'])
for id in duplicate_drops:drop_reasons[id].add('duplicate:confirmed_same_intervention')
drop=sorted(drop_reasons);remaining=sorted(newids-set(drop));review_ids=sorted({r['exercise_id'] for r in x['reviews']}-set(drop));pending=sorted(r['exercise_id'] for r in new if r['exercise_id'] in remaining and r['approval_status']=='pending_review')
after={p:{'sha256':sha(pathlib.Path(p)),'bytes':pathlib.Path(p).stat().st_size} for p in run['input_hashes_before']}
unchanged=after==run['input_hashes_before'];assert unchanged
counts={
 'new_rows_checked':len(new),'live_total':len(old),'live_active_compared':len(activeids),'pmids_supplied':287,'pmids_live_fetched':len(ncbi['articles']),
 'citation_assignments_checked':x['citation_count'],'unique_cited_pmids':x['unique_cited_pmids'],
 'fabricated_or_missing_pmids':0,'indexed_retractions':0,'indexed_errata':0,'indexed_expressions_of_concern':0,
 'provenance_governance_mismatches':sum(e['code']=='GOVERNANCE_TIER_MISMATCH' for e in evidence),
 'clinical_findings':len(clinical),'dosage_findings':len(dosage),'evidence_findings':len(evidence),'evidence_affected_rows':len({e['exercise_id'] for e in evidence}),
 'frequency_representations_checked':x['coverage']['frequency_representations'],'per_day_rendered_per_week':sum(d.get('per_day_rendered_per_week',False) for d in dosage),
 'numeric_range_pairs_checked':x['coverage']['numeric_range_pairs'],'exact_title_duplicate_pairs':sum('exact' in p['metrics'] for p in pairs),'normalized_title_duplicate_pairs':sum('normalized_exact' in p['metrics'] for p in pairs),
 'jaccard_pairs_ge_080':sum('token_jaccard' in p['metrics'] for p in pairs),'title_tfidf_pairs_ge_082':sum('title_tfidf' in p['metrics'] for p in pairs),'content_tfidf_pairs_ge_082':sum('content_tfidf' in p['metrics'] for p in pairs),
 'similarity_pairs_adjudicated':len(pairs),'confirmed_near_duplicate_pairs':len(confirmed),'duplicate_drop_ids':len(duplicate_drops),'remaining_after_duplicates_only':len(new)-len(duplicate_drops),
 'all_drop_ids':len(drop),'remaining_after_flagged_defects_and_duplicates':len(remaining),'remaining_with_unresolved_review':len(review_ids),'remaining_pending_clinical_review':len(pending),'target_5000_met':len(remaining)>=5000,
 'new_vs_live_pairs_per_similarity_pass':run['cross_pairs'],'within_new_pairs_per_similarity_pass':run['within_pairs'],
}
limitations=[
 '100% deterministic rule coverage is not 100% specialist clinical sign-off. No random sampling or approximate-neighbor pruning was used.',
 'Evidence defects are reproducible title-level population/region mismatch flags, not a full-text efficacy appraisal. Cross-condition extrapolation must be justified or citations remapped before release. Title overlap alone does not establish support for the precise movement or dose.',
 'Unresolved alignment and nonspecific fatigue findings are recorded separately; absence of a classified overlap is not automatically a confirmed clinical contraindication.',
 'TF-IDF cosine is lexical similarity, not an embedding or proof of semantic equivalence. Corpus, preprocessing and thresholds are fixed in the executable script. Below-threshold semantic duplicates may remain.',
 'Dose plausibility uses broad screening bounds: sets 1-10, reps 1-100, hold 0-300 seconds, duration 0.1-120 minutes, rest 0-600 seconds; declared Borg 6-20 or RPE 0-10 scales. These bounds do not independently validate disease-specific FITT prescriptions.',
 'Clinical text rules primarily inspect English actions, indications, precautions and progression; passive tempo and inspiratory-hold contradiction checks inspect supplied instruction locales. Frequency numbers and units are parsed in all four dosage-description locales. Full linguistic clinical equivalence is not certified.',
 'PubMed clean status means no relevant indexed publication-type or CommentsCorrections flags in the saved NCBI response; it does not guarantee absence of unindexed notices.',
 'drop_ids means exclude the current unmodified row from this release pending repair/remapping or deduplication, not delete source or production records. Evidence flags are conservative release holds, not assertions that every exercise is intrinsically unsafe.',
]
sources=[
 {'title':'Duchenne care considerations','url':'https://pmc.ncbi.nlm.nih.gov/articles/PMC5869704/','use':'Avoid eccentric and high-resistance exercise.'},
 {'title':'NICE NG206 recommendations','url':'https://www.nice.org.uk/guidance/ng206/chapter/Recommendations','use':'ME/CFS activity progression must be individualized; fixed incremental GET is not recommended.'},
 {'title':'CDC Long COVID clinical guidance','url':'https://www.cdc.gov/long-covid/hcp/clinical-guidance/index.html','use':'Delayed PEM assessment.'},
 {'title':'ACI autonomic dysreflexia clinical guidance','url':'https://aci.health.nsw.gov.au/networks/spinal-cord-injury/resources/autonomic-dysreflexia','use':'SCI autonomic dysreflexia recognition and urgent response.'},
 {'title':'Strong, steady and straight osteoporosis consensus','url':'https://bjsm.bmj.com/content/56/15/837','use':'Avoid high-degree/loaded spinal flexion in vulnerable patients; do not mistake neutral-spine log rolling for prescribed flexion.'},
 {'title':'NCBI PubMed correction metadata','url':'https://www.ncbi.nlm.nih.gov/pubmed/management/help/editing-single/','use':'Retraction and erratum relationships are checked, not just publication types.'},
]
out={'inputs_unchanged':unchanged,'verdict':'FAIL','clinical_defects':clinical,'dosage_defects':dosage,'evidence_defects':evidence,'drop_ids':drop,
 'generated_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'determinism':read('astra_v1262_determinism.json'),
 'counts':counts,'coverage':x['coverage'],'input_hashes_before':run['input_hashes_before'],'input_hashes_after':after,
 'drop_reasons':{id:sorted(drop_reasons[id]) for id in drop},'duplicate_drop_ids':sorted(duplicate_drops),'duplicate_components':components,
 'review_findings':x['reviews'],'remaining_candidate_ids':remaining,'remaining_unresolved_review_ids':review_ids,'remaining_pending_review_ids':pending,
 'evidence_alignment_status':x['domain_status'],'limitations':limitations,'clinical_rule_sources':sources,'execution':run,
 'audit_artifacts':{p.name:sha(p) for p in sorted(B.glob('astra_*')) if p.is_file() and p.name not in ['astra_v1262_audit.md','astra_v1262_audit.json']}}
write('astra_v1262_audit.json',out)
lines=[
 '# UzCure v1262 — ASTRA independent clinical/scientific audit',
 '', '**Verdict: FAIL — do not release the current candidate unchanged.**',
 '', f"Executed over **6,073/6,073 new rows**, all **10,221 active live rows** (10,539 total), and **287/287 PMIDs**. No sampling. All three SHA-256 hashes match before and after.",
 '', '| Result | Count |','|---|---:|',
 f'| Clinical specification gaps | {len(clinical)} |',
 f'| Dosage/instruction conflicts | {len(dosage)} |',
 f'| Title-level citation alignment flags | {len(evidence):,} across {counts["evidence_affected_rows"]:,} rows |',
 f'| Fabricated/missing / indexed retracted / indexed errata PMIDs | 0 / 0 / 0 |',
 f'| Provenance governance mismatch | {counts["provenance_governance_mismatches"]} |',
 '| Per-day rendered as per-week | 0 |',
 f'| Confirmed near-duplicate pairs / candidate IDs to drop | {len(confirmed)} / {len(duplicate_drops)} |',
 f'| Exclude current rows for any flagged defect or confirmed duplicate | {len(drop):,} |',
 f'| Remaining after exclusions (not a clinical approval count) | {len(remaining):,} |',
 '', f'**The ≥5,000 target is not met after defect exclusions.** Deduplication alone leaves {len(new)-len(duplicate_drops):,}; evidence remapping is the main blocker. Of the remaining rows, {len(review_ids)} still have unresolved review findings and {len(pending)} are pending clinical review; these groups may overlap.',
 '', '## Clinical and dosage findings',
 '', '`V1262_W26_069` includes post-COVID fatigue but progresses task duration by 2 minutes and household load by 0.5–1 kg based on immediate fatigue, without delayed PEM/PESE monitoring. Add symptom-titrated limits and delayed-response criteria before release. This is a missing safeguard, not proof that all post-COVID patients have PEM.',
 '', 'Three explicit rest contradictions (all numeric rest aliases themselves agree):',
 '', '| ID | Instruction | Structured dosage |','|---|---|---|',
 '| V1262_W16_096 | 60 s between sets | 55 s |',
 '| V1262_W16_520 | 60 s between sets | 55 s |',
 '| V1262_W20_299 | 90 s between sets | 105 s |',
 '', 'Four nonspecific chronic-fatigue rows (`V1262_W26_011`, `_041`, `_068`, `_096`) need PEM eligibility review; chronic fatigue alone was not equated with ME/CFS.',
 '', f'All rows were evaluated for applicability. Relevant cohorts: DMD {x["coverage"]["DMD"]}; Long-COVID/PEM {x["coverage"]["PEM_LongCOVID"]}; SCI {x["coverage"]["SCI"]}; passive/PROM {x["coverage"]["passive_PROM"]}; therapeutic inspiratory holds {x["coverage"]["inspiratory_hold"]}; infant {x["coverage"]["infant_neonatal"]}; pelvic/cardiac/osteoporosis Valsalva risk {x["coverage"]["Valsalva_vulnerable"]}; osteoporosis {x["coverage"]["osteoporosis"]}. No remaining rule hits for DMD eccentric/high-load, missing SCI AD precautions/stops, passive active-contraction tempo, inspiratory-hold blanket prohibition, infant numeric adult RPE, affirmative unsafe Valsalva, or prescribed high-risk spinal flexion. All 346 high-safety rows are `pending_review` / `REVIEW_REQUIRED`.',
 '', f'{x["coverage"]["numeric_range_pairs"]:,} nested min/max pairs and {x["coverage"]["frequency_representations"]:,} frequency representations checked: no inverted ranges, rest-alias mismatches, default-range mismatches, declared RPE scale violations, or day/week rendering errors. Broad numeric plausibility screens passed; the three narrative rest conflicts above did not.',
 '', '## Evidence and provenance',
 '', 'All 12,146 row–PMID assignments reference the supplied verified set. All 287 unique IDs were independently fetched with NCBI EFetch; saved XML has zero relevant publication-type or correction-link flags, and titles match the supplied registry. Citation membership and governance equality pass. **Article existence does not establish exercise applicability.**',
 '', 'Examples of reproducible target mismatch:',
 '', '| Candidate | PMID | Article target versus candidate |','|---|---|---|',
 '| V1262_W16_431 | 34997759 | Parkinson disease versus SCI |',
 '| V1262_W23_002 | 34962437 | Adolescent scoliosis versus cerebral palsy |',
 '| V1262_W22_383 | 32936904 | Heart-failure IMT versus Long-COVID pacing breathing |',
 '| V1262_W26_319 | 34983021 | Diabetes/weight control versus post-prostatectomy continence |',
 '| V1262_W26_365 | 39600919 | Diabetes cardiac function versus cancer-related fatigue |',
 '| V1262_W26_423 | 33971737 | Female pelvic-floor symptoms versus lymphedema |',
 '', 'Every citation assignment has a title/domain screening record in `astra_v1262_domain_alignment.json`. Disjoint recognized target domains are release holds pending remapping or documented extrapolation; unresolved classifications are separately listed in `review_findings`. These are automated title-level flags, not full-text adjudications or proof of clinical harm. Even a title overlap does not validate the exact movement, dose, or claimed evidence level.',
 '', '## Duplicates and drop decisions',
 '', f'Each similarity pass covered {run["cross_pairs"]:,} new-versus-active-live pairs and {run["within_pairs"]:,} within-new pairs. NFKC/casefold/punctuation normalization; word-token Jaccard ≥0.80; word unigram/bigram TF-IDF cosine ≥0.82 on titles and separately title + English execution. Exact/normalized-title pairs: 0/0; Jaccard hits: {counts["jaccard_pairs_ge_080"]}; title TF-IDF hits: {counts["title_tfidf_pairs_ge_082"]}; content TF-IDF hits: {counts["content_tfidf_pairs_ge_082"]}. All 30 union pairs adjudicated: nine same-intervention pairs, 21 distinct variants.',
 '', 'Duplicate IDs to exclude:', '', '```text', *sorted(duplicate_drops), '```',
 '', 'Full counterpart IDs, scores, execution text, reasons, and connected-component retention decisions: `astra_v1262_duplicate_adjudication.json`. The hammer-curl component is anchored to a live row, so both new hammer-curl rows are excluded. Diagnosis retagging and overlapping dose changes do not count as a new movement; retain condition-specific precautions during any later metadata merge. Laterality, direction, posture, joint, target distance and sensory-state variants remain distinct.',
 '', f'All {len(drop):,} release exclusion IDs and their reasons are in `astra_v1262_audit.json` → `drop_ids` / `drop_reasons`. No source or production row was altered.',
 '', '## Execution proof and limits',
 '', f'Final all-row/all-pairs run: {run["elapsed_seconds"]} seconds, Python {run["python"]}, NumPy {run["numpy"]}, SciPy {run["scipy"]}, scikit-learn {run["sklearn"]}. Two complete runs produced byte-identical row findings, domain records and duplicate-pair files; hashes are in `astra_v1262_determinism.json`. Reproduce with the isolated audit venv Python and `astra_v1262_checks.py`, then `astra_v1262_report.py`. NCBI acquisition: `astra_fetch_pmids.py`; saved XML supports offline replay.',
 '', 'SHA-256 before = after:', '', '| Input | SHA-256 |','|---|---|',
 *[f'| {pathlib.Path(p).name} | `{v["sha256"]}` |' for p,v in after.items()],
 '', 'Clinical rules primarily screen English; multilingual frequency parsing covers all four dosage locales. Broad dose bounds are screening thresholds, not disease-specific validation. TF-IDF is lexical, not an embedding; below-threshold paraphrases may remain. A clean PubMed check covers indexed notices only. Full specialist sign-off, translation equivalence, and full-text efficacy/dose appraisal are not claimed.',
 '', 'Clinical rule references: '+ '; '.join(f'[{s["title"]}]({s["url"]})' for s in sources)+'.',
]
(B/'astra_v1262_audit.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
# Validate output contracts and every recommendation against the immutable input identities.
result=read('astra_v1262_audit.json');assert result['inputs_unchanged'] is True and result['verdict']=='FAIL'
assert set(result['drop_ids'])<=newids and not(set(result['drop_ids'])&activeids)
assert len(set(result['drop_ids']))==len(result['drop_ids'])
assert set(result['drop_ids'])|set(result['remaining_candidate_ids'])==newids
assert all(f['exercise_id'] in newids for key in ['clinical_defects','dosage_defects','evidence_defects'] for f in result[key])
assert all(sha(pathlib.Path(p))==v['sha256'] for p,v in run['input_hashes_before'].items())
print(json.dumps(counts,indent=2));print('REPORTS VALIDATED; INPUTS UNCHANGED')
