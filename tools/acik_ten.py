"""Odak render denetimi: sansürlü parçada hâlâ görünen, işaretsiz bir kişiye ait olmayan kol/bacak teni ya da saç (ATR).

tools/odak.py'nin --list ve --tmp'si ile çalışır; s<NN>.mp4 parçasını kaynağın aynı karesiyle karşılaştırır.
Kullanım: PYTHONPATH=. python tools/acik_ten.py --list X.json --tmp DIR -o IZGARA.jpg [--adim 12] [--sac]
--sac bakılacak yer listesidir, saç miktarı değil: ATR yüzdeki gölgeyi de saç sanıyor (BB E05 Skyler, 11 Ara 2026).
Çıkış: her bulgu bir satır + asıl/sansürlü tam boy kırpım çiftleri. "kare" sayısı 0 ise sonuç geçersizdir.
"""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from kolaysansur.gercek.avret import Giysi
from kolaysansur.gercek.kisisiz import parcali
from kolaysansur.video import _Masks, render_verisi

ap = argparse.ArgumentParser()
ap.add_argument("--list", required=True)
ap.add_argument("--tmp", required=True)
ap.add_argument("-o", required=True)
ap.add_argument("--adim", type=int, default=12)
ap.add_argument("--alan", type=float, default=0.0006, help="kare alanına oran")
ap.add_argument("--sac", action="store_true", help="ten yerine saç (ATR 2)")
a = ap.parse_args()
SINIF = (2,) if a.sac else None      # None: kisisiz.TEN

g, onbellek, bulgu, kirp = Giysi(), {}, [], []
kare = kayik = 0
for m, e in enumerate(json.loads(Path(a.list).read_text())):
    W = Path(e["work"]).expanduser()
    if W not in onbellek:
        an, k = render_verisi(W)
        onbellek = {W: (an, k["flagged_tracks"], _Masks(W), cv2.VideoCapture(an["source"]))}
    an, isaretli, M, kay = onbellek[W]
    v = cv2.VideoCapture(str(Path(a.tmp) / f"s{m:02d}.mp4"))
    n = int(v.get(cv2.CAP_PROP_FRAME_COUNT))
    for j in range(a.adim // 2, n, a.adim):
        i = e["range"][0] + j
        v.set(cv2.CAP_PROP_POS_FRAMES, j)
        kay.set(cv2.CAP_PROP_POS_FRAMES, i)
        (o1, s), (o2, im) = v.read(), kay.read()
        if not (o1 and o2):
            continue
        H, G = s.shape[:2]
        im = cv2.resize(im, (G, H), interpolation=cv2.INTER_AREA)
        # Görünen: çıktı kaynağa yakın. Siyah karede (karartma) ten piksellerinin farkı büyüktür.
        gor = np.abs(s.astype(int) - im.astype(int)).max(2) < 24
        if gor.mean() < 0.03:
            kayik += 1                       # atlama kartı ya da kare kayması
            continue
        kare += 1
        sr = an["frames"][i].get("dup", i)
        L = M(sr)
        serbest = np.zeros((H, G), bool)
        if L is not None:
            L = cv2.resize(L, (G, H), interpolation=cv2.INTER_NEAREST)
            ch = an["frames"][sr].get("chars") or []
            serbest = np.isin(L, [q + 1 for q, x in enumerate(ch) if str(x["track"]) not in isaretli])
        ten = ((parcali(g, im, SINIF) > 0) & gor & ~serbest & (im.max(2) > 30)).astype(np.uint8)
        ten = cv2.morphologyEx(ten, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
        c, lab, st, _ = cv2.connectedComponentsWithStats(ten)
        for q in range(1, c):
            x, y, w, h, al = (int(z) for z in st[q])
            if al < a.alan * H * G:
                continue
            bulgu.append((e.get("label", m), i, al))
            b = max(200, int(1.8 * max(w, h * 4 / 3)))
            bh = b * 3 // 4
            x0, y0 = max(0, min(x + w // 2 - b // 2, G - b)), max(0, min(y + h // 2 - bh // 2, H - bh))
            cift = [cv2.resize(r[y0:y0 + bh, x0:x0 + b], (160, 120)) for r in (im, s)]
            cv2.putText(cift[0], f"{len(bulgu)}", (3, 14), 0, 0.5, (0, 255, 255), 1)
            kirp.append(np.hstack(cift))
            t = i / an["fps"]
            print(f"{len(bulgu)} {e.get('label', m)} {int(t) // 60}:{t % 60:04.1f} alan {al}", flush=True)
print(f"kare {kare}, kart/kayık {kayik}, bulgu {len(bulgu)}")
kirp = kirp[:60]
while len(kirp) % 5:
    kirp.append(np.zeros_like(kirp[0]))
if kirp:
    cv2.imwrite(a.o, np.vstack([np.hstack(kirp[j:j + 5]) for j in range(0, len(kirp), 5)]))
