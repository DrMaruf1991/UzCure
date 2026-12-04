import collections,datetime,hashlib,json,pathlib
from astra_verify import BASE,ROWS,ACTIVE,BY,RELS,LOCKS,status,dump
def load(n):return json.loads((BASE/n).read_text(encoding='utf-8'))
scan=load('astra_scan_summary.json');dups=load('astra_duplicate_summary.json');pairs=load('astra_pair_adjudications.json');plan=load('astra_retirement_plan.json');clinical=load('astra_clinical_confirmed.json');extra=load('astra_additional_dose_conflicts.json');screens=load('astra_screen_flags.json');evidence=load('astra_evidence_issues.json');pmid=load('astra_pmid_audit_515.json');review=load('astra_review_dispositions.json')
for x in screens:
    if x['rule'] in ['default_outside_range','inverted_range','negative_dosage','nonfinite_dosage']:
        clinical.append({'exercise_id':x['exercise_id'],'status':x['status'],'rule':x['rule'],'severity':'P2','evidence':x['fields'],'reason':'Inconsistent structured dosage: default outside same-unit range or inverted minimum/maximum. This establishes a data contradiction, not that either number is universally unsafe.'})
clinical += [x for x in extra if x['rule'] in ['rest_alias_conflict','instruction_RPE_exceeds_structured_cap']]
grouped={}
for x in clinical:
    id=x['exercise_id'];g=grouped.setdefault(id,{'exercise_id':id,'status':x['status'],'specialty':BY[id]['specialty'],'findings':[]});g['findings'].append({k:v for k,v in x.items() if k not in ['exercise_id','status']})
counts={rule:{s:len({x['exercise_id'] for x in clinical if x['rule']==rule and x['status']==s}) for s in ['offerable','pending_review']} for rule in sorted({x['rule'] for x in clinical})}
before=load('astra_inputs_sha256_before.json');after={p:hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() for p in before};assert before==after;dump('astra_inputs_sha256_after.json',after)
hashes={pathlib.Path(p).name:{'path':p,'before':h,'after':after[p],'unchanged':h==after[p]} for p,h in before.items()}
notice_rows={x['exercise_id'] for x in evidence if x['rule']=='pmid_correction_retraction_notice'}
gov=[x for x in evidence if x['rule']=='provenance_governance_mismatch']
time=datetime.datetime.now(datetime.timezone.utc).isoformat()
result={
 'audit':'independent supplied live post-v1260 dump audit','generated_at_utc':time,'verdict':'FAIL_RESIDUAL_CLINICAL_DOSAGE_AND_PROVENANCE_DEFECTS','inputs_sha256':hashes,
 'population':{'total':len(ROWS),'active':len(ACTIVE),'offerable':8259,'pending_review':1962,'inactive':318,'relationships':len(RELS),'specialties':37,'supplied_video_locks':len(LOCKS),'all_live_verified_rows':sum(r['video_status']=='verified' for r in ACTIVE)},
 'input_discrepancies':[{'file':'live_pgvec_ge0968.tsv','advertised_pairs':155,'observed_data_pairs':154,'non_pair_lines':['SET'],'action':'All 154 supplied data pairs adjudicated; no invented 155th pair.'}],
 'execution':{'active_rows_in_each_programmatic_pass':10221,'passes':['cohort and hazard candidate screen','typed dose and cross-field consistency','instruction-dose extraction and domain safeguards'],'coverage_file':'astra_row_execution_coverage.json','dose_inventory':'astra_instruction_dose_inventory.json','cross_status_scan':load('astra_cross_status_summary.json'),'scope':'Full-population rule execution; not full-text clinical proof for every article and not exhaustive embedding search over the database.'},
 'clinical_defects':list(grouped.values()),'clinical_rule_unique_row_counts':counts,'clinical_defect_unique_rows_by_status':dict(collections.Counter(x['status'] for x in grouped.values())),
 'evidence_audit':{'unique_pmids_requested':515,'unique_pmids_retrieved':515,'row_source_title_checks':27771,'title_mismatches':sum(x['rule']=='pmid_title_mismatch' for x in evidence),'year_mismatches':sum(x['rule']=='pmid_year_mismatch' for x in evidence),'url_mismatches':sum(x['rule']=='pmid_url_mismatch' for x in evidence),'pmid_set_mismatches':sum(x['rule']=='provenance_pmid_set_mismatch' for x in evidence),'retracted_pmids_found':sum(x['retracted'] for x in pmid),'pmids_with_linked_corrections':sum(bool(x['correction_links']) for x in pmid),'correction_exposed_unique_rows':len(notice_rows),'correction_exposed_rows_by_status':dict(collections.Counter(status(BY[x]) for x in notice_rows)),'correction_links_recorded_in_provenance':0,'provenance_governance_mismatches':gov,'all_515_pmid_results':pmid,'limits':'Bibliographic identity and indexed notices checked. Citation identity does not establish exercise-specific scientific support. Correction significance requires notice/full-text disposition; absence of PubMed retraction is not a worldwide negative guarantee.'},
 'adjudicated_duplicates':plan,'pair_adjudications':pairs,'protected_video_pairs':[x for x in pairs if x['classification']=='KEEP_BOTH_VIDEO_PROTECTED'],'clinically_distinct_count':sum(x['classification']=='CLINICALLY_DISTINCT' for x in pairs),'duplicate_summary':dups,
 'constraints':{'verified_retirements':0,'supplied_lock_retirements':0,'projected_active_rows':dups['active_after_proposed_consolidation'],'active_row_floor_gt_10000':dups['active_after_proposed_consolidation']>10000,'specialties_with_zero_offerable_after':0,'all_37_specialty_counts_after':dups['offerable_after_by_specialty'],'semantic_unique_concept_count':'Not established globally; projected active rows are not proof of global semantic uniqueness. Protected semantic overlaps may remain.'},
 'unresolved_reviews':[x for x in review if x['disposition'].startswith('UNRESOLVED')],'review_dispositions_file':'astra_review_dispositions.json','domain_guard_review':load('astra_domain_guard_review.json'),
 'limitations':['No direct production database connection was used; supplied dump identity verified by hashes and v1260 update markers.','TSV has 154 actual pairs, not the advertised 155.','HNSW threshold candidates are approximate retrieval output; neither all below-threshold pairs nor global semantic uniqueness can be certified.','Rule coverage is 100% of rows; clinical sensitivity of rules is not 100%. Unflagged rows are not certified safe.','All 515 citations were checked against live PubMed XML, including correction links; every full article and correction text was not independently clinically reappraised.','No production changes, input edits or retirements were performed. Proposed consolidation requires metadata and relationship reconciliation.']}
dump('astra_v1260_triplecheck_dups.json',result)
lines=[]
def w(s=''):lines.append(s)
w('# Independent post-v1260 production-dump triple-check')
w(f'Generated {time}. **Verdict: FAIL — residual clinical, dosage and evidence-governance defects. Do not sign off as clinically clean.**')
w()
w('Audited only the four supplied files. All 10,539 rows carry `updated_by=v1260_astra_fable_remediation`; `V1259_*` identifiers are retained identifiers inside this post-v1260 dump. No candidate or prior audit result was substituted. This verifies the supplied snapshot, not a fresh independent production-server query.')
w()
w('| Population / invariant | Executed result |\n|---|---:|')
for label,value in [('Total rows',10539),('Active offerable',8259),('Active pending_review',1962),('Inactive',318),('Active specialties with offerable rows',37),('Relationship edges / invalid endpoints','14,123 / 0'),('Supplied video locks / mismatches','957 / 0'),('All active verified rows',959),('Unique structured active PMIDs / retrieved','515 / 515')]:w(f'| {label} | {value} |')
w()
w('**Input discrepancy:** `live_pgvec_ge0968.tsv` contains 155 lines: one `SET` command-status line and **154 actual nine-column pairs**. All 154 were adjudicated. The advertised 155th pair does not exist in the supplied file.')
w()
w('Three full-population Python passes visited **8,259 offerable + 1,962 pending_review rows each**: candidate screening; typed dosage/cross-field consistency; instruction-dose extraction and domain safeguards. The row execution ledger records every visited field. These are programmatic passes, not three independent clinician reviews. No population sampling was used.')
w()
w('## Confirmed residual findings')
w('Counts below are unique affected rows **within each rule**, not additive across rules. “Confirmed” establishes a stored contradiction or integrity defect; it does not assert patient harm or that every conflicting number is unsafe.')
w()
w('| Finding | Offerable | Pending review |\n|---|---:|---:|')
labels={'ME_CFS_progressive_load':'ME/CFS-aware self-management text versus generic load/percentage progression','infant_numeric_adult_RPE':'Infant-targeted row retains numeric adult RPE fields','breath_hold_instruction_conflict':'Therapeutic inspiratory/glottic hold versus blanket no-breath-holding','SCI_unrestricted_level_missing_AD':'Unrestricted SCI applicability without AD precaution','passive_active_tempo_conflict':'Passive intervention labelled with active concentric tempo','DMD_modality_mismatch':'DMD passive stretch/standing labelled progressive resistance','inverted_range':'Inverted RPE minimum > maximum','default_outside_range':'Default dose outside same-unit stored bounds','rest_alias_conflict':'rest_sec versus rest_seconds disagree','instruction_RPE_exceeds_structured_cap':'Explicit /20 instruction exceeds stored RPE cap','instruction_default_hold_conflict':'Explicit hold and default hold intervals do not overlap','FITT_time_unit_missing':'FITT time is numeric text without units','localized_frequency_conflict':'Translated frequency differs from default'}
for rule,c in counts.items():w(f"| {labels.get(rule,rule)} | {c['offerable']:,} | {c['pending_review']:,} |")
w()
cc=result['clinical_defect_unique_rows_by_status'];w(f"Across these rules: **{len(grouped):,} unique rows** ({cc.get('offerable',0):,} offerable; {cc.get('pending_review',0):,} pending). All exact IDs, fields and values are in `clinical_defects` in the requested JSON.")
w()
w('Highest-priority examples and exact smaller cohorts:')
w()
w('- **ME/CFS / pacing:** `PAINV3_025` explicitly requires energy-limited ME/CFS pacing but prescribes 5–10% strength-load progression after 3×12 repetitions. `PAINV3_002` retains the same template despite its PEM exception; `PAINV3_006` assigns percentage task progression to sleep-routine education. Fix the entire FITT/default/progression bundle. This conflicts with individualized energy management; NICE excludes fixed incremental GET. [NICE NG206, recommendations 1.11.13–1.11.14](https://www.ncbi.nlm.nih.gov/books/NBK579533/).')
w('- **Infant RPE:** 134 infant-targeted rows retain numeric RPE fields even when their visible intensity text was changed to behavioral/physiological tolerance. Example: `PED_CMT_STRETCH_001` still has `dosage_ranges.rpe_max=11`. The retained value is not validated by a null RPE in another field.')
for rule,title in [('breath_hold_instruction_conflict','Breathing contradictions'),('passive_active_tempo_conflict','Passive/active tempo contradictions'),('DMD_modality_mismatch','Passive DMD modality mismatch'),('SCI_unrestricted_level_missing_AD','SCI applicability gap')]:
    ids=[f"`{x['exercise_id']}` ({x['status']})" for x in clinical if x['rule']==rule];w(f"- **{title}:** "+'; '.join(ids)+'.')
w('- **Dose examples:** `V1259_NEURO_131` has RPE minimum 14 > maximum 13; `V1259_GERI_080` has 16 > 12. `NEURO_BRAIN_BALANCE_SITTING_001` has rest 75 seconds outside its 30–60-second range. `WRIST_CTS_TENDON_GLIDE_001` says hold 5 seconds while its default says 15–30 seconds. `NEURO_BRAIN_UL_REACH_SUP_001` says twice daily in English/defaults but twice weekly in translated dosage descriptions.')
w()
w('The SCI gap is `V1259_W12_PEDS_130`, pending review: its applicability includes SCI without a lesion-level restriction, but its safeguards omit AD. This is not proof that an explicitly documented T6+ offerable row lacks AD language. High lesions need an AD plan. [PVA AD guideline](https://pva.org/wp-content/uploads/2023/01/Autonomic-Dysreflexia-CPG-COMBINED_v2.pdf). Therapeutic breath holds must be distinguished from Valsalva; a blanket prohibition also conflicts with prescribed glottic closure. [ASHA dysphagia guidance](https://www.asha.org/Practice-Portal/Clinical-Topics/Adult-Dysphagia/).')
w()
w('DMD screens did **not** establish a residual positive prescription for heavy/eccentric exercise: many raw hits are explicit prohibitions. Four passive interventions still have an active concentric tempo; that is a real metadata error, not an eccentric-loading finding. DMD guidance advises avoiding eccentric/high-resistance work. [DMD care considerations](https://stacks.cdc.gov/view/cdc/52837/cdc_52837_DS1.pdf). Long-COVID exercise eligibility also requires PESE and cardiopulmonary screening. [WHO rehabilitation guidance](https://www.who.int/teams/health-care-readiness/post-COVID-19-condition).')
w()
w('Pelvic/prolapse/postpartum, cardiac/sternal, orthostatic, anticoagulant, osteoporosis/metastasis, lymphedema, dysphagia, burn and ICU rules ran across all rows. Focused positive-word candidates were adjudicated separately: dry Masako precautions, negated spinal flexion, and cleared postpartum impact were not counted as unsafe prescriptions. Broad safety-language presence is **not** clinical clearance. Ten missing-guard screens remain review items, including four post-DVT/anticoagulation rows without bleeding-specific wording; these are not automatically proven defects.')
w()
w('Unresolved focused issues: `RA_FATIGUE_PACE_001` maps nonspecific chronic fatigue while retaining percentage increases (clarify PEM exclusion); `V1259_W12_PEDS_135` permits neck-ring/noodle flotation without device/age criteria. The FDA warning specifically concerns babies, so it cannot be extrapolated blindly to every DMD child. [FDA warning](https://content.govdelivery.com/accounts/USFDA/bulletins/31e10ae).')
w()
w('## Evidence and provenance — all 515 PMIDs')
w('Retrieved and cached live NCBI PubMed XML for **515/515 PMIDs**. Compared **27,771 row/source entries**: zero normalized-title mismatches, zero publication-year mismatches (including MedlineDate), zero PMID/URL mismatches, zero source/list PMID-set mismatches, and zero explicit inline-PMID gaps. **Zero indexed retractions found.** The lower-design source types inspected retain Low/Very Low and Conditional labels; they were not misreported as high-certainty trials.')
w()
w(f"**29 PMIDs have linked correction notices**, affecting {len(notice_rows):,} unique rows (2,672 offerable; 458 pending); none has an explicit correction disposition in stored provenance. These are **errata, not 29 retractions**. Twenty-seven uniquely identified linked notice records were fetched; four links have no PMID. One SCI correction (`30287872`) explicitly concerns affiliations. Other correction impacts remain unestablished from metadata; do not delete or replace every corrected article indiscriminately. NLM documents these distinctions. [NLM linked-citation policy](https://www.nlm.nih.gov/bsd/policy/errata.html).")
w()
w('Correction-linked cited PMIDs: '+', '.join(f"[{x['pmid']}]({x['url']})" for x in pmid if x['correction_links'])+'.')
w()
w('**988 pending rows** have top-level `REVIEW_REQUIRED` but `evidence_provenance.governance_tier=AUTO_APPROVED` (example `STROKE_RTMS_001`). This is confirmed provenance inconsistency; the top-level pending gate remains intact. Bibliographic identity does not prove that a source supports the specific maneuver, dose or recommendation strength. Full-text exercise-by-exercise entailment and every correction’s clinical effect are not certified. Complete per-PMID results and affected IDs are in `evidence_audit.all_515_pmid_results`.')
w()
w('## Duplicate adjudication and constrained proposal')
w('All **190 distinct candidate pairs** received one of the three requested classifications: **62 true-duplicate pairs**, **62 both-video-verified protected pairs**, **66 clinically distinct pairs**. Protected status does not assert clinical equivalence. Distinctions preserve plane, side, eye condition, muscle/joint target, support, unilateral loading, disease-specific eligibility and maneuver scope.')
w()
w('Retrieval: 154 vector pairs plus 36 additional pairs from exact instruction/name collisions. Exact English instructions form 6 collision groups; normalized names form 30 Russian, 26 Uzbek Latin and 26 Uzbek Cyrillic groups. Normalization uses NFKC, case-folding, apostrophe harmonization, punctuation/space normalization and Russian ё→е. None of those candidates crosses status. An additional TF-IDF name comparison evaluated the full **16,204,158 cross-status universe** (zero-overlap pairs are zero by construction); no pair reached 0.90. This is lexical coverage, not an all-pairs semantic guarantee.')
w()
w('Collapse overlapping duplicate pairs into **60 unique retirements**: **10,161 active rows = 8,199 offerable + 1,962 pending** afterward. All 37 specialties remain offerable; minimum is burns at 15. **Zero verified rows and zero of 957 owner locks are proposed for retirement.** Two additional live verified rows absent from the supplied lock baseline (`NEURO_OROFAC_MEND_001`, `SPINE_LBP_DEAD_BUG_001`) are protected too. The proposal touches 236 relationship edges and must reconcile edges, aliases, applicability, restrictions and conflicting dose options before any retirement. No changes were executed.')
w()
w('The >10,000 **active-row** constraint passes. A worldwide/global count of unique clinical concepts is not established: HNSW candidates are approximate, below-threshold semantic duplicates may exist, and protected overlaps remain. Do not relabel 10,161 as a proven global semantic-unique count.')
w()
w('| Retire ID | Keep ID |\n|---|---|')
for p in plan:w(f"| `{p['retire_id']}` | `{p['keep_id']}` |")
w()
w('The JSON records the clinical justification, source and cosine for each proposal, all 190 individual pair decisions, protected pairs, and all 37 post-proposal specialty counts. Pair decisions and the flattened retirement plan are separate so a retirement is never counted twice.')
w()
w('## Integrity and reproducibility')
w('All four SHA-256 digests were recorded before analysis and verified unchanged after analysis:')
w()
w('| Input | SHA-256 before = after |\n|---|---|')
for name,h in hashes.items():w(f"| `{name}` | `{h['before']}` |")
w()
w('Scripts in this directory: `astra_verify.py`, `astra_pubmed.py`, `astra_evidence_detail.py`, `astra_clinical.py`, `astra_additional_checks.py`, `astra_cross_status.py`, `astra_adjudicate.py`, `astra_review_dispositions.py`, `astra_report.py`, `astra_validate.py`. Run in that order. The PubMed fetcher uses cached raw XML on repeat runs, preserving the evidence snapshot. `astra_validation.json` records final assertions and output/script hashes.')
w()
w('The audit proves execution over 100% of the active population and the listed defects. It does not prove absence of all clinical defects, validate every full-text scientific claim, or reconstruct a missing vector pair. Those limitations prevent a clean production-safety sign-off.')
(BASE/'astra_v1260_triplecheck.md').write_text('\n\n'.join([]) if False else '\n'.join(lines)+'\n',encoding='utf-8')
print(json.dumps({'verdict':result['verdict'],'clinical_unique_rows':len(grouped),'clinical_by_status':cc,'rule_counts':counts,'retirements':len(plan),'projected_active':dups['active_after_proposed_consolidation'],'outputs':['astra_v1260_triplecheck.md','astra_v1260_triplecheck_dups.json']},indent=2))
