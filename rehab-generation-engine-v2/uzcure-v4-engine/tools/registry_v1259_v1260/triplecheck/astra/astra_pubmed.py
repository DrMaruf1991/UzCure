import json, pathlib, urllib.request, urllib.parse, time, xml.etree.ElementTree as ET, difflib, re
from astra_verify import BASE,ACTIVE,dump,status,norm
def text(el):return ''.join(el.itertext()) if el is not None else ''
pmids=sorted({str(p) for r in ACTIVE for p in r.get('evidence_pmids',[])},key=int)
cache=BASE/'astra_pubmed_cache';cache.mkdir(exist_ok=True)
records={};errors=[]
for i in range(0,len(pmids),80):
    batch=pmids[i:i+80];p=cache/f'pubmed_{i:03d}.xml'
    if not p.exists():
        url='https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi?'+urllib.parse.urlencode({'db':'pubmed','id':','.join(batch),'retmode':'xml','tool':'read_only_registry_audit'})
        for attempt in range(3):
            try:
                raw=urllib.request.urlopen(url,timeout=50).read();root=ET.fromstring(raw)
                if root.tag!='PubmedArticleSet':raise ValueError(raw[:200])
                p.write_bytes(raw);break
            except Exception as e:
                if attempt==2:errors.append({'batch':batch,'error':str(e)})
                else:time.sleep(2)
        time.sleep(.4)
    if not p.exists():continue
    root=ET.fromstring(p.read_bytes())
    for article in root.findall('PubmedArticle'):
        id=text(article.find('MedlineCitation/PMID'));title=text(article.find('MedlineCitation/Article/ArticleTitle'))
        links=[{'type':el.get('RefType'),'pmid':text(el.find('PMID')),'source':text(el.find('RefSource'))} for el in article.findall('.//CommentsCorrections')]
        years={text(x) for x in article.findall('.//PubDate/Year')+article.findall('.//ArticleDate/Year')}
        for x in article.findall('.//PubDate/MedlineDate'):years.update(re.findall(r'\b(?:19|20)\d{2}\b',text(x)))
        records[id]={'pmid':id,'title':title,'publication_types':[text(x) for x in article.findall('.//PublicationType')],'comments_corrections':links,'years':sorted(years),'doi':[text(x) for x in article.findall('.//ArticleId') if x.get('IdType')=='doi'],'abstract':' '.join(text(x) for x in article.findall('.//AbstractText')),'url':f'https://pubmed.ncbi.nlm.nih.gov/{id}/'}
    print('Fetched',i,len(records),flush=True)
issues=[];comparisons=[]
for r in ACTIVE:
    ep=r.get('evidence_provenance') or {};listed={str(p) for p in r.get('evidence_pmids',[])};sources=ep.get('verified_sources') or [];verified={str(s.get('pmid')) for s in sources if s.get('pmid')}
    def issue(rule,detail):issues.append({'exercise_id':r['exercise_id'],'status':status(r),'rule':rule,'detail':detail})
    if listed!=verified:issue('provenance_pmid_set_mismatch',{'listed':sorted(listed),'verified':sorted(verified)})
    if ep.get('governance_tier')!=r.get('governance_tier'):issue('provenance_governance_mismatch',{'outer':r.get('governance_tier'),'inner':ep.get('governance_tier')})
    for s in sources:
        id=str(s.get('pmid',''))
        if not id:continue
        rec=records.get(id)
        if not rec:issue('pmid_unresolved',id);continue
        a,b=norm(s.get('title','')),norm(rec['title']);ratio=difflib.SequenceMatcher(None,a,b).ratio();match=a==b
        comparisons.append({'exercise_id':r['exercise_id'],'pmid':id,'title_exact_normalized':match,'title_similarity':round(ratio,4)})
        if not match:issue('pmid_title_mismatch',{'pmid':id,'claimed':s.get('title'),'actual':rec['title'],'similarity':round(ratio,4)})
        if s.get('url') and 'pubmed.ncbi.nlm.nih.gov' in s['url'] and not re.search(r'/'+re.escape(id)+r'(?:/|$|\?)',s['url']):issue('pmid_url_mismatch',s)
        if str(s.get('year')) not in rec['years']:issue('pmid_year_mismatch',{'pmid':id,'claimed':s.get('year'),'pubmed_years':rec['years']})
        flags=[l for l in rec['comments_corrections'] if re.search(r'Erratum|Retract|Concern|Corrected',l['type'])]
        if flags or any(re.search(r'Retract|Erratum|Concern',x,re.I) for x in rec['publication_types']):issue('pmid_correction_retraction_notice',{'pmid':id,'links':flags,'publication_types':rec['publication_types']})
dump('astra_pubmed_records.json',records);dump('astra_evidence_issues.json',issues);dump('astra_evidence_comparisons.json',comparisons)
dump('astra_pubmed_summary.json',{'requested':len(pmids),'retrieved':len(records),'missing':sorted(set(pmids)-records.keys()),'errors':errors,'row_source_comparisons':len(comparisons),'notice_pmids':[id for id,r in records.items() if any(re.search(r'Erratum|Retract|Concern|Corrected',l['type']) for l in r['comments_corrections'])]})
print('DONE',len(records),'issues',len(issues))
