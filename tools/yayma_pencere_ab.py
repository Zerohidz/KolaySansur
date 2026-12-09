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
    a = ap.parse_args()
    W = Path(a.work)
    analysis = json.loads((W / "analysis.json").read_text())
    flagged = json.loads((W / f"decision_{a.seviye}.json").read_text())["flagged_tracks"]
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
    for pen in (False, True):
        stabilize.PENCERE = pen
        t = time.time()
        sonuc[pen] = stabilize.propagate(analysis, flagged, masks, analysis["source"], shots_keep=keep)
        sure[pen] = time.time() - t
    fark = 0
    for key in sonuc[False]:
        (m0, c0), (m1, c1) = sonuc[False][key], sonuc[True][key]
        assert set(m0) == set(m1), key
        for i in m0:
            x, y = dict.__getitem__(m0, i), dict.__getitem__(m1, i)
            if not np.array_equal(np.asarray(x), np.asarray(y)) or abs(c0[i] - c1[i]) > 1e-6:
                fark += 1
    n = sum(len(v[0]) for v in sonuc[False].values())
    print(f"gruplar {len(sonuc[False])}, kare {n}, farklı kare {fark}; "
          f"tam {sure[False]:.0f} sn, pencere {sure[True]:.0f} sn ({sure[False] / max(sure[True], 1e-9):.1f}x)")


if __name__ == "__main__":
    main()
