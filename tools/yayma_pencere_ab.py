"""Yayma penceresi (KS_YAYMA_PENCERE) A/B: aynı çekimlerde tam span ile çapa penceresi birebir aynı mı, ne kadar hızlı?

Kullanım: python tools/yayma_pencere_ab.py WORK [SEVIYE=kadin] [--cekim N ...] [--en-uzun K]
GPU işi: ks-gpu durdurulmuşken, tek başına koş.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from kolaysansur import stabilize  # noqa: E402
from kolaysansur.video import _Masks, _absorb_fragments, _redirect_dups  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("seviye", nargs="?", default="kadin")
    ap.add_argument("--cekim", type=int, nargs="*")
    ap.add_argument("--en-uzun", type=int, default=3, help="çapa sayısı en çok olan K grup")
    ap.add_argument("--modlar", default="01", help="iki koşu: 0 tam span, 1 pencere (11: pencere iki kez, belirlenimcilik)")
    a = ap.parse_args()
    W = Path(a.work)
    analysis = json.loads((W / "analysis.json").read_text())
    # Karar dosyadan değil yeniden: decide izleri böler (beden bölmesi), bölünen izler ham analizde yok (KeyError)
    from kolaysansur.video import decide
    import numpy as np
    ccip = W / "ccip.npy"
    flagged = decide(analysis, a.seviye, np.load(ccip) if ccip.exists() else None, W)["flagged_tracks"]
    _redirect_dups(analysis, W)
    _absorb_fragments(analysis, flagged, W)
    masks = _Masks(W)
    if a.cekim:
        keep = set(a.cekim)
    else:
        gps = stabilize.groups_per_shot(analysis, flagged, masks, None)
        sira = sorted(gps, key=lambda k: -len(stabilize.anchors(gps[k])))[:a.en_uzun]
        keep = {s for s, _ in sira}
        print("seçilen:", [(k, len(gps[k]), len(stabilize.anchors(gps[k]))) for k in sira])
    sonuc, sure = {}, {}
    modlar = [m == "1" for m in a.modlar]
    for k_, pen in enumerate(modlar):
        stabilize.PENCERE = pen
        t = time.time()
        sonuc[k_] = stabilize.propagate(analysis, flagged, masks, analysis["source"], shots_keep=keep)
        sure[k_] = time.time() - t
    fark, ious = 0, []
    for key in sonuc[0]:
        (m0, c0), (m1, c1) = sonuc[0][key], sonuc[1][key]
        assert set(m0) == set(m1), key
        for i in m0:
            x, y = dict.__getitem__(m0, i), dict.__getitem__(m1, i)
            if not np.array_equal(np.asarray(x), np.asarray(y)) or abs(c0[i] - c1[i]) > 1e-6:
                fark += 1
                u, v = np.asarray(m0[i], bool), np.asarray(m1[i], bool)
                ious.append((u & v).sum() / max(1, (u | v).sum()))
    n = sum(len(v[0]) for v in sonuc[0].values())
    print(f"modlar {a.modlar}: gruplar {len(sonuc[0])}, kare {n}, farklı kare {fark}; "
          f"süre {sure[0]:.0f} / {sure[1]:.0f} sn ({sure[0] / max(sure[1], 1e-9):.1f}x)")
    if ious:
        q = np.percentile(ious, [0, 5, 50])
        print(f"farklı karelerde IoU: en kötü {q[0]:.4f}, %5 {q[1]:.4f}, medyan {q[2]:.4f}")


if __name__ == "__main__":
    main()
