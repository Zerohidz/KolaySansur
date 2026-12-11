"""Bitmiş bölüm videosunda (WORK/render.mp4) açık kalan, işaretsiz kişiye ait olmayan kol/bacak teni. Yeni render gerekmez.

Çıktı kaynaktan atlamalar çıkarılmış hâlidir: 64x36 gri karelerle kayma bulunur, 48 karede bir (2 sn) ATR ile bakılır.
Kullanım: PYTHONPATH=. python -P tools/tam_ten_denetim.py WORK IZGARA.jpg [ADIM] [maske]
maske: ten yerine, GÜNCEL kararda işaretli izlerin maskesinin videoda görünen payı (GPU gerekmez; giyinik kaçağı ve eskiyen videoyu bulur).
Sınırı: saç ve kıyafet aramaz, 2 sn'den kısa kaçağı ve karenin %0.25'inden küçük parçayı görmeyebilir; yüze giden el de sayılır.
"""
import cv2,subprocess,sys,numpy as np
from pathlib import Path
from kolaysansur.video import render_verisi,_Masks
from kolaysansur.gercek.avret import Giysi
from kolaysansur.gercek.kisisiz import parcali
W=Path(sys.argv[1]); OUT=sys.argv[2]; AD=int(sys.argv[3]) if len(sys.argv)>3 else 48; MASKE="maske" in sys.argv[4:]; a,k=render_verisi(W); fl=k["flagged_tracks"]; fps=a["fps"]; NP=Path(OUT+".kucuk.npz")
def kucuk(p): b=subprocess.run(["ffmpeg","-v","error","-i",str(p),"-map","0:v:0","-vf","scale=64:36","-pix_fmt","gray","-fps_mode","passthrough","-f","rawvideo","-"],stdout=subprocess.PIPE).stdout; return np.frombuffer(b,np.uint8).reshape(-1,36,64)
if NP.exists(): z=np.load(NP); R,S=z["r"],z["s"]
else: R,S=kucuk(W/"render.mp4"),kucuk(a["source"]); np.savez_compressed(NP,r=R,s=S)
print("küçük",len(R),len(S),flush=True); EN=len(S)-len(R)+200
def uy(r,o):
    if not 0<=r+o<len(S): return None
    m=R[r]>24
    if m.mean()<.15: return None
    f=R[r][m].astype(int)-S[r+o][m].astype(int); return float(np.median(np.abs(f-np.median(f))))   # sabit parlaklık farkı (eski BB E02 render'ı +4) sayılmaz
E={}; o=0; D=[]
for r in range(12,len(R),AD):
    pen=[q for q in range(r-6,r+7,3) if q<len(R)]
    def puan(of):
        v=[x for x in (uy(q,of) for q in pen) if x is not None]; return np.mean(v) if len(v)>=3 else None
    p=puan(o)
    if p is None: continue
    if p>4:
        Z=[(puan(c),c) for c in range(o,min(EN,o+2400))]; Z=[z for z in Z if z[0] is not None]
        if not Z: continue
        q,c=min(Z)
        if q<2.5 and q<p-2: o=c; D.append((r,o,round(q,1)))
        else: continue
    E[r]=r+o
print("eşlenen",len(E),"/",len(range(12,len(R),AD)),"kayma adımları",D,flush=True)
if len(E)<.5*len(range(12,len(R),AD)): sys.exit("HİZALANAMADI: sonuç geçersiz")
g=None if MASKE else Giysi(); IZ={}; M=_Masks(W); v=cv2.VideoCapture(str(W/"render.mp4")); c=cv2.VideoCapture(a["source"]); B=[]; K=[]; n=0
def ileri(cap,t,son):
    if 0<t-son<=150:
        for _ in range(t-son-1): cap.grab()
    else: cap.set(1,t)
    return cap.read()
pr=ps=-999
for r,i in E.items():
    o1,s=ileri(v,r,pr); pr=r; o2,im=ileri(c,i,ps); ps=i
    if not(o1 and o2): continue
    n+=1; s,im=[cv2.resize(x,(1280,720),interpolation=cv2.INTER_AREA) for x in (s,im)]; sr=a["frames"][i].get("dup",i); L=M(sr); ch=a["frames"][sr].get("chars") or []
    if L is None or not any(str(x["track"]) in fl for x in ch): continue
    L=cv2.resize(L,(1280,720),interpolation=0)
    if MASKE:
        # Kaynakla aynı görünen ve kaynakta siyah olmayan piksel. Koyu giysi ölçülemez: ölçülebilen pay < %30 ise kare sayılmaz.
        f=s.astype(int)-im.astype(int); ay=im.max(2)>40; gor=ay&(np.abs(f).max(2)<24)&(s.max(2)>.6*im.max(2))
        for q,x in enumerate(ch):
            t=str(x["track"]); m_=cv2.erode((L==q+1).astype(np.uint8),np.ones((5,5),np.uint8))>0; al=int(m_.sum())
            if t not in fl or fl[t].get("erkek_bas") or al<.004*1280*720 or (m_&ay).sum()<.3*al: continue
            IZ.setdefault(t,[]).append((round(float((m_&gor).sum()/(m_&ay).sum()),2),al,i,r))
        continue
    ser=np.isin(L,[q+1 for q,x in enumerate(ch) if str(x["track"]) not in fl])
    gor=(np.abs(s.astype(int)-im.astype(int)).max(2)<24)&(im.max(2)>30); t=((parcali(g,im)>0)&gor&~ser).astype(np.uint8); t=cv2.morphologyEx(t,cv2.MORPH_OPEN,np.ones((7,7),np.uint8)); m,lab,st,_=cv2.connectedComponentsWithStats(t)
    for q in range(1,m):
        x,y,w,h,al=map(int,st[q])
        if al<.0025*1280*720: continue
        B.append((i,al)); b=max(260,int(2*max(w,h*4/3))); b=min(b,960); bh=b*3//4; x0=max(0,min(x+w//2-b//2,1280-b)); y0=max(0,min(y+h//2-bh//2,720-bh)); z=[cv2.resize(u[y0:y0+bh,x0:x0+b],(140,105)) for u in (im,s)]; ts=i/fps; cv2.putText(z[0],f"{len(B)} {int(ts)//60}:{int(ts)%60:02d}",(2,12),0,.4,(0,255,255),1); K.append(np.hstack(z)); print(len(B),f"{int(ts)//60}:{ts%60:04.1f}",al,flush=True)
if MASKE:
    Y=sorted(((float(np.median([z[0] for z in v])),t,v) for t,v in IZ.items() if np.median([z[0] for z in v])>=.5),key=lambda z:-sum(q[1] for q in z[2]))
    print("ölçülen iz",len(IZ),"görünen (ortanca ≥ 0.5)",len(Y),"| son kayma",o,"beklenen",len(S)-len(R))
    for p_,t,v_ in Y:
        ts=a["tracks"][t]["first"]/fps; print(f"{int(ts)//60}:{ts%60:04.1f} iz {t} görünen {p_:.2f} alan %{100*max(z[1] for z in v_)/921600:.1f} {(a['tracks'][t]['last']-a['tracks'][t]['first'])/fps:.1f}sn {a['_fg'].get(t)} {fl[t]['reasons'][:2]}")
    for p_,t,v_ in Y[:48]:
        _,al,i,r=max(v_,key=lambda z:z[1]); v.set(1,r); s=cv2.resize(v.read()[1],(1280,720)); sr=a["frames"][i].get("dup",i); L=cv2.resize(M(sr),(1280,720),interpolation=0); q=[b for b,x in enumerate(a["frames"][sr]["chars"]) if str(x["track"])==t][0]
        cs,_x=cv2.findContours((L==q+1).astype(np.uint8),0,1); cv2.drawContours(s,cs,-1,(0,255,255),5); z=cv2.resize(s,(240,135),interpolation=cv2.INTER_AREA); ts=i/fps; cv2.putText(z,f"{t} {int(ts)//60}:{int(ts)%60:02d}",(3,12),0,.42,(0,255,0),1); K.append(z)
    while len(K)%8: K.append(K[0]*0)
    if K: cv2.imwrite(OUT,np.vstack([np.hstack(K[j:j+8]) for j in range(0,len(K),8)]))
    sys.exit()
print("bakılan kare",n,"bulgu",len(B),"| son kayma",o,"beklenen",len(S)-len(R))
K=K[:84]
while len(K)%7: K.append(K[0]*0)
if K: cv2.imwrite(OUT,np.vstack([np.hstack(K[j:j+7]) for j in range(0,len(K),7)]))
