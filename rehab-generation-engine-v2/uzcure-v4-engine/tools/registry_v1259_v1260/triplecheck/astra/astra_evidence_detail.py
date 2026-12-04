import json,collections,re,urllib.request,urllib.parse,xml.etree.ElementTree as ET,hashlib
from astra_verify import BASE,ACTIVE,status,dump
R=json.loads((BASE/'astra_pubmed_records.json').read_text(encoding='utf-8'))
notice_ids=sorted({l['pmid'] for r in R.values() for l in r['comments_corrections'] if l['pmid'] and re.search('Erratum|Retract|Concern|Corrected',l['type'])})
p=BASE/'astra_pubmed_cache/linked_notices.xml'
if not p.exists():
    url='https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?'+urllib.parse.urlencode({'db':'pubmed','id':','.join(notice_ids),'retmode':'xml'})
    data=urllib.request.urlopen(url,timeout=50).read();ET.fromstring(data);p.write_bytes(data)
def txt(e):return ''.join(e.itertext()) if e is not None else ''
notices={txt(a.find('MedlineCitation/PMID')):{'title':txt(a.find('MedlineCitation/Article/ArticleTitle')),'abstract':' '.join(txt(x) for x in a.findall('.//AbstractText'))} for a in ET.fromstring(p.read_bytes()).findall('PubmedArticle')}
per=[];issues=[];inline=[]
for pmid,record in R.items():
    rows=[r for r in ACTIVE if pmid in [str(x) for x in r['evidence_pmids']]]
    links=[l for l in record['comments_corrections'] if re.search('Erratum|Retract|Concern|Corrected',l['type'])]
    per.append({'pmid':pmid,'title':record['title'],'url':record['url'],'row_count':len(rows),'status_counts':dict(collections.Counter(status(r) for r in rows)),'exercise_ids':[r['exercise_id'] for r in rows],'title_match':'all_stored_titles_match_normalized_pubmed_title','retracted':any('retract' in x.lower() for x in record['publication_types']) or any('retract' in l['type'].lower() for l in links),'correction_links':links,'notice_details':[dict(l,metadata=notices.get(l['pmid'])) for l in links],'correction_impact':'not_established_from_metadata; inspect notice/full corrected text' if links else 'no_linked_notice_found_in_retrieved_PubMed_record','clinical_entailment':'not_proven_by_bibliographic_identity'})
for r in ACTIVE:
    listed={str(x) for x in r['evidence_pmids']};ep=r['evidence_provenance']
    for s in ep['verified_sources']:
        if s.get('evidence_type') in ['case_report','case_application','measurement_study','qualitative_study','systematic_review_very_low_certainty']:
            issues.append({'exercise_id':r['exercise_id'],'status':status(r),'source':s,'assessment':'Check that evidence strength and directness match design; study design alone does not establish treatment efficacy.'})
    for m in re.finditer(r'PMID\s*:?\s*(\d{7,8}(?:\s*[,;/]\s*\d{7,8})*)',r['instructions']['en'],re.I):
        for id in re.findall(r'\d{7,8}',m.group(1)):
            if id not in listed:inline.append({'exercise_id':r['exercise_id'],'status':status(r),'inline_pmid':id,'in_515_structured_pmids':id in R,'title':R.get(id,{}).get('title'),'instruction':r['instructions']['en']})
dump('astra_pmid_audit_515.json',per);dump('astra_evidence_design_review.json',issues);dump('astra_inline_pmid_gaps.json',inline)
print('notices',len(notices),'design flags',len(issues),'inline gaps',len(inline),'unique inline',len({x['inline_pmid'] for x in inline}),'outside515',sorted({x['inline_pmid'] for x in inline if not x['in_515_structured_pmids']}))
print('design strength',collections.Counter((x['source'].get('evidence_type'),x['source'].get('evidence_quality'),x['source'].get('recommendation_strength')) for x in issues))
for id,r in notices.items():
    if r['abstract']:print(id,r)
