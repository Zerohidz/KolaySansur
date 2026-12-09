"""KS_KAFA_POZ'un açtığı her çekim-iz: kapalı/açık Serit farkının en büyük olduğu karenin tablosu (bant siyah, açılan yer
yeşil çizgi; işaretli kişiler siyah). python tools/bas_acilan.py WORK ONEK"""
import json
import sys
from pathlib import Path

import cv2
import numpy as np

KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK))
from kolaysansur.gercek import avret as A  # noqa: E402
from kolaysansur.video import _Masks, render_verisi  # noqa: E402

W, onek = Path(sys.argv[1]), sys.argv[2]
an, karar = render_verisi(W)
fps, fr, fl, M = an["fps"], an["frames"], karar["flagged_tracks"], _Masks(W)
atla = np.zeros(len(fr), bool)
for s in karar["scenes"]:
    if s["action"] == "skip":
        atla[int(s["start"] * fps):int(np.ceil(s["end"] * fps))] = True
S = [A.Serit(an, A.oku(W), M, A.vlm_oku(W)) for _ in range(2)]
en, kare, yeni = {}, 0, 0
for i in range(len(fr)):
    if "dup" in fr[i] or atla[i]:
        continue
    A.KAFA_POZ = False
    a = S[0].at(i)
    A.KAFA_POZ = True
    b = S[1].at(i)
    if a is None or b is None:
        continue
    ac = a & ~b
    yeni += bool((b & ~a).sum() > 50)
    if ac.sum() < 50:
        continue
    kare += 1
    sh = int(S[0].shot[i])
    if sh not in en or ac.sum() > en[sh][1]:
        en[sh] = (i, int(ac.sum()), b.copy(), ac)
print(f"açılan kare {kare}, çekim {len(en)}; yeni kapanan kare {yeni}")
cap, ims = cv2.VideoCapture(an["source"]), []
for sh, (i, _n, b, ac) in sorted(en.items()):
    cap.set(1, i)
    ok, im = cap.read()
    im = cv2.resize(im, (640, 360), interpolation=cv2.INTER_AREA)
    lab = cv2.resize(M(i), (640, 360), interpolation=cv2.INTER_NEAREST)
    k = cv2.resize(b.astype(np.uint8), (640, 360), interpolation=cv2.INTER_NEAREST) > 0
    for n, c in enumerate(fr[i].get("chars", [])):
        if str(c["track"]) in fl:
            k |= lab == n + 1
    im[k] = 0
    o = cv2.resize(ac.astype(np.uint8), (640, 360), interpolation=cv2.INTER_NEAREST)
    cv2.drawContours(im, cv2.findContours(o, 0, 2)[0], -1, (0, 255, 0), 1)
    z = i / fps
    cv2.putText(im, f"c{sh} {int(z // 60)}:{z % 60:04.1f}", (6, 22), 0, .7, (0, 255, 255), 2)
    ims.append(im)
for s in range(0, len(ims), 15):
    p = ims[s:s + 15]
    while len(p) % 3:
        p.append(ims[0] * 0)
    cv2.imwrite(f"{onek}_{s // 15:02d}.jpg", np.vstack([np.hstack(p[j:j + 3]) for j in range(0, len(p), 3)]))
