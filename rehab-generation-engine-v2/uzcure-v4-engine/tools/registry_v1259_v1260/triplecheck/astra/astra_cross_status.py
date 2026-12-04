"""Exhaustive sparse lexical TF-IDF comparison of active names across statuses.
This complements exact multilingual matching; it is not a semantic all-pairs proof.
"""
import collections,math,json,re
from astra_verify import ACTIVE,BASE,BY,norm,status,dump
tokens=[set(norm(r['canonical_name']).split())-{'the','a','of','and','with','for','in','to','on','or'} for r in ACTIVE]
df=collections.Counter(t for ts in tokens for t in ts);idf={t:math.log((len(ACTIVE)+1)/(v+1))+1 for t,v in df.items()}
vectors=[];post=collections.defaultdict(list)
for i,ts in enumerate(tokens):
    denom=math.sqrt(sum(idf[t]**2 for t in ts));v={t:idf[t]/denom for t in ts} if denom else {};vectors.append(v)
    if status(ACTIVE[i])=='offerable':
        for t,w in v.items():post[t].append((i,w))
results=[];compared=0
for i,r in enumerate(ACTIVE):
    if status(r)!='pending_review':continue
    dots=collections.defaultdict(float)
    for t,w in vectors[i].items():
        for j,v in post[t]:dots[j]+=w*v
    compared+=len(dots)
    for j,score in dots.items():
        if score>=.90:
            ids=sorted([r['exercise_id'],ACTIVE[j]['exercise_id']]);results.append({'id_a':ids[0],'id_b':ids[1],'source':['cross_status_name_tfidf_ge090'],'cos_sim':None,'lexical_tfidf_cosine':round(score,6)})
dump('astra_cross_status_candidates.json',results);dump('astra_cross_status_summary.json',{'active_rows_vectorized':len(ACTIVE),'cross_status_universe':sum(status(r)=='offerable' for r in ACTIVE)*sum(status(r)=='pending_review' for r in ACTIVE),'nonzero_lexical_pairs_evaluated':compared,'zero_overlap_pairs_implicitly_zero':sum(status(r)=='offerable' for r in ACTIVE)*sum(status(r)=='pending_review' for r in ACTIVE)-compared,'threshold':.9,'candidate_count':len(results)})
print('RESULTS',len(results))
for i,p in enumerate(results,191):
    print('\nPAIR',i,p['lexical_tfidf_cosine'])
    for k in ['id_a','id_b']:
        r=BY[p[k]];print(r['exercise_id'],r['canonical_name'],status(r),r['video_status'],'|',r['instructions']['en'])
