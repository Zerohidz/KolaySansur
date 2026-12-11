"""Odak render denetimi: sansürlü parçada hâlâ görünen, işaretsiz bir kişiye ait olmayan kol/bacak teni ya da saç (ATR).

tools/odak.py'nin --list ve --tmp'si ile çalışır; s<NN>.mp4 parçasını kaynağın aynı karesiyle karşılaştırır.
Kullanım: PYTHONPATH=. python tools/acik_ten.py --list X.json --tmp DIR -o IZGARA.jpg [--adim 12] [--sac]
--sac bakılacak yer listesidir, saç miktarı değil: ATR yüzdeki gölgeyi de saç sanıyor (BB E05 Skyler, 11 Ara 2026).
--bosluk: ATR yerine maske düşmesi. İşaretli izin maskesinde ≤ 24 kare önce ve sonra bulunan, şu an hiçbir izde olmayan, görüntüsü
değişmemiş ve rengi o izin yüz tenine yakın piksel. ATR gövdeden uzak eli ten saymıyor (BB E04 18:22, 11 Ara 2026).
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
ap.add_argument("--bosluk", action="store_true", help="ATR yerine maske düşmesi + yüz teni rengi")
a = ap.parse_args()
PENCERE, ADIM_M, GORUNTU, RENK = 24, 4, 14, 7      # kare, kare, parlaklık farkı, Lab a/b farkı


def yuz_rengi(an, W_M, kay, izler, bas, son):
    """İzlerin bu aralıktaki kafa kutularının ortasından ortanca Lab (a, b); yüz yoksa None."""
    o = []
    for f in range(bas, son + 1, max(1, (son - bas) // 12)):
        sr = an["frames"][f].get("dup", f)
        L = W_M(sr)
        for c in an["frames"][sr].get("chars") or []:
            if str(c["track"]) not in izler or not c["heads"] or L is None:
                continue
            x0, y0, x1, y1 = (float(z) for z in c["heads"][0][:4])
            kay.set(cv2.CAP_PROP_POS_FRAMES, f)
            ok, im = kay.read()
            if not ok:
                continue
            kx, ky = im.shape[1] / L.shape[1], im.shape[0] / L.shape[0]
            w, h = x1 - x0, y1 - y0
            p = im[int((y0 + .45 * h) * ky):int((y0 + .75 * h) * ky), int((x0 + .35 * w) * kx):int((x0 + .65 * w) * kx)]
            if p.size:
                o.append(np.median(cv2.cvtColor(p, cv2.COLOR_BGR2LAB).reshape(-1, 3)[:, 1:], axis=0))
    return np.median(o, axis=0) if o else None


class Sirali:
    """Kaynağı ileri doğru sırayla okuyan, son kareleri küçük ve bulanık saklayan okuyucu (rastgele arama 12 kat yavaştı)."""

    def __init__(self, src):
        self.v, self.yer, self.o = cv2.VideoCapture(src), 0, {}

    def __call__(self, f):
        if f in self.o:
            return self.o[f]
        if not 0 <= f - self.yer <= 120:
            self.v.set(cv2.CAP_PROP_POS_FRAMES, f)
            self.yer = f
        while self.yer < f:
            self.v.grab()
            self.yer += 1
        ok, q = self.v.read()
        self.yer += 1
        self.o[f] = cv2.GaussianBlur(cv2.resize(q, (640, 360), interpolation=cv2.INTER_AREA), (5, 5), 0).astype(np.int16) if ok else None
        while len(self.o) > 80:
            self.o.pop(next(iter(self.o)))
        return self.o[f]


def bosluk(an, isaretli, M, kay, i, im, renk, oku_k):
    """i karesinde maskesi düşmüş, ten renkli pikseller (im boyutunda bool)."""
    H, G = im.shape[:2]
    cek = next(c for c in an["shots"] if c[0] <= i <= c[1])
    oku = lambda f: cv2.resize(M(an["frames"][f].get("dup", f)), (G, H), interpolation=cv2.INTER_NEAREST) \
        if M(an["frames"][f].get("dup", f)) is not None else np.zeros((H, G), np.uint8)
    komsu = [f for f in (*range(i - PENCERE, i, ADIM_M), *range(i + ADIM_M, i + PENCERE + 1, ADIM_M)) if cek[0] <= f <= cek[1]]
    kare_ = {f: oku_k(f) for f in sorted([i, *komsu])}
    bos, simdi, yan = oku(i) == 0, kare_[i], {}
    for f in komsu:
        q = kare_[f]
        if q is None or simdi is None:
            continue
        ayni = cv2.resize((np.abs(q - simdi).max(2) < GORUNTU).astype(np.uint8), (G, H), interpolation=cv2.INTER_NEAREST) > 0
        L = oku(f)
        for n, c in enumerate(an["frames"][an["frames"][f].get("dup", f)].get("chars") or []):
            t = str(c["track"])
            if t in isaretli:
                k = yan.setdefault(t, [np.zeros((H, G), bool), np.zeros((H, G), bool)])
                k[f > i] |= (L == n + 1) & ayni
    lab, out = cv2.cvtColor(cv2.GaussianBlur(im, (5, 5), 0), cv2.COLOR_BGR2LAB).astype(float), np.zeros((H, G), bool)
    for t, (o, s) in yan.items():
        if (cek[0], t) not in renk:
            renk[cek[0], t] = yuz_rengi(an, M, kay, {t}, *cek)
            if renk[cek[0], t] is None:     # çekimde kafa kutusu yok (BB E04 213): aynı sahnenin işaretli yüzleri
                s30 = int(30 * an["fps"])
                renk[cek[0], t] = yuz_rengi(an, M, kay, set(isaretli), max(0, cek[0] - s30), min(len(an["frames"]) - 1, cek[1] + s30))
            if renk[cek[0], t] is None:
                print(f"UYARI-RENK yok: çekim {cek[0]} iz {t}, bu iz taranmadı", flush=True)
        r = renk[cek[0], t]
        if r is not None:
            out |= o & s & bos & (np.abs(lab[..., 1:] - r).max(2) < RENK)
    return out


SINIF = (2,) if a.sac else None      # None: kisisiz.TEN

g, onbellek, bulgu, kirp, renk = None if a.bosluk else Giysi(), {}, [], [], {}
kare = kayik = 0
for m, e in enumerate(json.loads(Path(a.list).read_text())):
    W = Path(e["work"]).expanduser()
    if W not in onbellek:
        an, k = render_verisi(W)
        onbellek = {W: (an, k["flagged_tracks"], _Masks(W), cv2.VideoCapture(an["source"]))}
    an, isaretli, M, kay = onbellek[W]
    sirali = Sirali(an["source"])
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
        aday = bosluk(an, isaretli, M, kay, i, im, renk, sirali) if a.bosluk else parcali(g, im, SINIF) > 0
        ten = (aday & gor & ~serbest & (im.max(2) > 30)).astype(np.uint8)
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
