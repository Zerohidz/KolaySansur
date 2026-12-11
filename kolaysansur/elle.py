"""WORK/elle_kapat.json: gözle görülmüş, otomatik yakalanamayan kaçaklar için elle kapatma kutuları (yalnız siyah EKLER).

[[bas_sn, son_sn, [x0, y0, x1, y1], [x0, y0, x1, y1], "neden", "hepsi"?], ...]; koordinatlar kareye oran (0-1). İlk kutu başlangıçta, ikincisi
sonda geçerli, arası doğrusal. Kutular çekime özgüdür. Erkek olduğu bilinen işaretsiz kişilerin pikselleri kutuda da açık kalır;
"hepsi" yazılı kutuda istisna yok (maske kadının uzvunu arkadaki erkeğe yapıştırmışsa, BB E01 12:53 ve 13:03).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

AD = "elle_kapat.json"
EN_UZUN = 30.0      # sn: daha uzun kayıt muhtemelen yazım hatası


def oku(work: str | Path) -> list[tuple]:
    p = Path(work) / AD
    if not p.exists():
        return []
    out = []
    for b, e, k0, k1, *ek in json.loads(p.read_text()):
        b, e = float(b), float(e)
        if not 0 < e - b <= EN_UZUN:
            raise ValueError(f"{AD}: süre geçersiz {b}-{e}")
        for k in (k0, k1):
            if len(k) != 4 or not (0 <= k[0] < k[2] <= 1 and 0 <= k[1] < k[3] <= 1):
                raise ValueError(f"{AD}: kutu geçersiz {k}")
        out.append((b, e, np.asarray(k0, float), np.asarray(k1, float), "hepsi" in ek[1:]))
    return out


def maske(kayitlar: list[tuple], t: float, w: int, h: int, hepsi: bool = False) -> np.ndarray | None:
    """t saniyesindeki kutuların (h, w) bool maskesi, yoksa None. hepsi: yalnız istisnasız kutular / yalnız ötekiler."""
    m = None
    for b, e, k0, k1, z in kayitlar:
        if z == hepsi and b <= t <= e:
            x0, y0, x1, y1 = k0 + (k1 - k0) * ((t - b) / (e - b))
            m = np.zeros((h, w), bool) if m is None else m
            m[int(y0 * h):int(np.ceil(y1 * h)), int(x0 * w):int(np.ceil(x1 * w))] = True
    return m


# ---- Gözle onaylı "bu kişi erkek"
AD_ERKEK = "elle_erkek.json"


AD_KADIN = "elle_kadin.json"


def kadin_izleri(analysis: dict, masks, work: str | Path) -> set[str]:
    """WORK/elle_kadin.json: elle_erkek ile aynı biçim, tersi: noktadaki iz baştan sona yetişkin kadın sayılır. Kalabalıkta küçük ya da
    kısmen görünen kadın erkek sayılıp korunuyordu (BB E04 0:37, E05 9:14, 11 Ara). İzde bir ara erkek de varsa o da kararır."""
    return erkek_izleri(analysis, masks, work, ad=AD_KADIN)


def erkek_izleri(analysis: dict, masks, work: str | Path, giyinik: bool = False, ad: str = AD_ERKEK) -> set[str]:
    """WORK/elle_erkek.json: [[saniye, x, y, "neden", "giyinik"?], ...] (x, y kareye oran) → o pikseldeki iz numaraları. Numara yerine nokta
    yazılır, yeniden analizde numaralar değişir. Noktada kimse yoksa hata: kayıt eskimiş demektir, sessizce geçilirse
    başka birinin saçı açılabilir ya da düzeltme kaybolur. Aynı kişi için her çekime ayrı kayıt gerekir.
    giyinik=True: yalnız "giyinik" yazılı kayıtlar (avret bandı almaz: iç çamaşırlı Walt'ın sahnesindeki ceketli adam tümden
    kararıyordu, BB E01 48:18). Yalnız bel-diz arası görünmeyen ya da pantolonlu olduğu gözle görülen kişiye yazılır."""
    p = Path(work) / ad
    if not p.exists():
        return set()
    out = set()
    for t, x, y, *ek in json.loads(p.read_text()):
        if giyinik and "giyinik" not in ek[1:]:
            continue
        i = int(round(float(t) * analysis["fps"]))
        i = analysis["frames"][i].get("dup", i)
        lab = masks(i)
        q = int(lab[int(y * lab.shape[0]), int(x * lab.shape[1])]) if lab is not None else 0
        if not q:
            raise ValueError(f"{ad}: {t} sn ({x}, {y}) noktasında kişi yok")
        out.add(str(analysis["frames"][i]["chars"][q - 1]["track"]))
    return out
