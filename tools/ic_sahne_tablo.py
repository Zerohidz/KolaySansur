"""VLM ic_gor sahne kuralının (avret.IC_SAHNE_SN) etkilediği çekimler: solda kuralsız, sağda kurallı bant. Siyah = kapalı.
Kullanım: PYTHONPATH=<kod> python -P tools/ic_sahne_tablo.py WORK ÖNEK [saniye_aralığı]"""
import sys
from pathlib import Path
import cv2
import numpy as np
from kolaysansur.gercek import avret as A
from kolaysansur.video import _Masks, render_verisi

W, onek, adim = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
an, k = render_verisi(W); fl = set(k["flagged_tracks"]); fps, fr = an["fps"], an["frames"]; M = _Masks(W)
p, v = A.oku(W), A.vlm_oku(W)
yeni = A.Serit(an, p, M, v); A.IC_SAHNE_SN = 0; eski = A.Serit(an, p, M, v)
cek = sorted({an["tracks"][t]["shot"] for t in yeni.ic_sahne}); cap = cv2.VideoCapture(an["source"]); ims = []; art = 0
bos = np.zeros(yeni.shape, bool)
for sh in cek:
    a, b = an["shots"][sh]; son = -10 ** 9
    for i in range(a, b + 1):
        if "dup" in fr[i]:
            continue
        e, y = eski.at(i), yeni.at(i); e = bos if e is None else e; y = bos if y is None else y
        if (y & ~e).sum() > 100:
            art += 1
        if i - son < adim * fps:
            continue
        son = i; cap.set(1, i); ok, im = cap.read(); im = cv2.resize(im, (320, 180), interpolation=cv2.INTER_AREA)
        lab = M(i); kad = np.isin(lab, [n + 1 for n, c in enumerate(fr[i].get("chars", [])) if str(c["track"]) in fl])
        cift = []
        for m in (e, y):
            g = im.copy(); g[cv2.resize((m | kad).astype(np.uint8), (320, 180), interpolation=cv2.INTER_NEAREST) > 0] = 0; cift.append(g)
        g = np.hstack(cift); cv2.putText(g, f"c{sh} {int(i/fps//60)}:{i/fps%60:04.1f}", (4, 14), 0, .42, (0, 255, 255), 1)
        g[:, -2:] = (90, 90, 90); ims.append(g)
print(f"{len(cek)} çekim {cek}, kuralın ek kapattığı kare {art}")
while len(ims) % 3:
    ims.append(ims[0] * 0)
for s in range(0, len(ims), 30):
    cv2.imwrite(f"{onek}_{s//30:02d}.jpg", np.vstack([np.hstack(ims[j:j + 3]) for j in range(s, min(s + 30, len(ims)), 3)]), [1, 92])
