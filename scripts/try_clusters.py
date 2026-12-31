import sqlite3,numpy as np,json,collections,time,warnings
warnings.filterwarnings('ignore')
from sklearn.cluster import AgglomerativeClustering,HDBSCAN,KMeans
from sklearn.decomposition import PCA
from sklearn.metrics import silhouette_score
c=sqlite3.connect('file:data/mediahub.db?mode=ro',uri=True)
r=c.execute("select e.asset_id,a.kind,vector from embeddings e join assets a on a.id=e.asset_id where frame=-1 order by 1").fetchall()
X=np.stack([np.frombuffer(v,'<f4') for *_,v in r]).astype(float); X/=np.linalg.norm(X,axis=1,keepdims=True)
S=X@X.T; o=S[np.triu_indices(len(X),1)]
print('sim pct',np.percentile(o,[1,10,50,90,99]).round(3))
kinds=np.array([k for _,k,_ in r])
print('photo-video mean sim',S[kinds=='photo'][:,kinds=='video'].mean().round(3),'pp',S[kinds=='photo'][:,kinds=='photo'].mean().round(3),'vv',S[kinds=='video'][:,kinds=='video'].mean().round(3))
def rep(n,l):
    ct=collections.Counter(l); s=sorted([v for k,v in ct.items() if k!=-1],reverse=True)
    print(n,'clusters',len(s),'noise',ct.get(-1,0),'singles',sum(v==1 for v in s),'<4',sum(v<4 for v in s),'top',s[:8],'sil',round(silhouette_score(X,l,metric='cosine'),3) if len(ct)>1 else '')
for pc in (32,):
  P=PCA(pc,random_state=0).fit_transform(X)
  for m in (4,6,10):
    for sel in('eom','leaf'): rep(f'hdb pca{pc} m{m} {sel}',HDBSCAN(min_cluster_size=m,min_samples=2,cluster_selection_method=sel,copy=True).fit_predict(P))
for t in (.2,.25,.3,.35,.4,.45): rep(f'avg {t}',AgglomerativeClustering(None,metric='cosine',linkage='average',distance_threshold=t).fit_predict(X))
for k in (15,20,25,30,40):
    t=time.time();rep(f'ward {k}',AgglomerativeClustering(k,linkage='ward').fit_predict(X))
# names: tags that are common in the cluster and rare elsewhere
tags={a:json.loads(t) for a,t in c.execute("select asset_id,tags from descriptions")}
ids=[a for a,*_ in r]; df=collections.Counter(t for a in ids for t in set(tags.get(a,[])))
def names(l,k=12):
    for g,n in collections.Counter(l).most_common(k):
        tf=collections.Counter(t for a,x in zip(ids,l) if x==g for t in set(tags.get(a,[])))
        print('  ',g,n,[t for t,_ in sorted(tf.items(),key=lambda z:-(z[1]/n)*np.log(len(ids)/df[z[0]]))[:3]])
print('ward 25'); names(AgglomerativeClustering(25,linkage='ward').fit_predict(X),25)
P=PCA(32,random_state=0).fit_transform(X)
print('hdb leaf 6'); names(HDBSCAN(min_cluster_size=6,min_samples=2,cluster_selection_method='leaf',copy=True).fit_predict(P),15)
