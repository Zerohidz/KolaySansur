"""Anahtar kare + yayma benzetimi: tools/kf_gt.py yer gerçeğinden (her karede RTMDet) anahtar kareleri seçer, aradaki
kareleri kolaysansur/keyframe.py ile doldurur, her ara karede yer gerçeğiyle karşılaştırır.

Ölçüler (yalnız ara kareler; anahtar karede sonuç birebir aynı):
  kapsama   : yer gerçeği kişi piksellerinin doldurulmuş maskelerle örtülen payı (güvenlik ölçüsü)
  k<95 / k<90: kapsaması %95 / %90 altında kalan kare sayısı
  kaçan     : kare alanının ≥ %0.2'si olan yer gerçeği kişisinin %80'den azı örtülü olduğu (kare, kişi) sayısı
  büyük     : aynısı, kare alanının ≥ %1'i olan kişiler (tek karelik küçük dedektör titremesi hariç)
  fazla     : fazladan örtülen piksel / yer gerçeği pikseli (kalite bedeli)
  seg       : anahtar kare oranı (RTMDet çağrısı / kare)

  python tools/kf_sim.py GT.npz [GT2.npz ...] [--izgara] [--k 6 --butce 12]
"""
from __future__ import annotations

import argparse
import itertools
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kolaysansur import keyframe as kf  # noqa: E402


def load(path):
    z = np.load(path)
    mw, mh = (int(v) for v in z["size"])
    nper, owner = z["nper"], z["owner"]
    starts = np.concatenate([[0], np.cumsum(nper)])
    masks = z["masks"]
    boxes = z["boxes"]
    sm = z["smalls"].astype(np.float32)
    diff = np.concatenate([[255.0], np.abs(np.diff(sm, axis=0)).mean(axis=(1, 2))])

    def frame(t):
        return [kf.Inst(np.unpackbits(masks[i])[:mw * mh].reshape(mh, mw).astype(bool), boxes[i])
                for i in range(starts[t], starts[t + 1])]
    sc = mw / sm.shape[2]
    g = np.zeros((len(sm), 2))
    for t in range(1, len(sm)):
        g[t] = np.array(kf.global_shift(sm[t - 1], sm[t])) * sc
    return frame, len(nper), diff, (mw, mh), float(z["seg_ms"]), g


def cuts_from_diff(diff):
    """gercek/backend.py göreli kesme kuralı (TransNet yokken): fark ≥ 10 ve önceki 6 karenin ortancasının 6 katı."""
    new = np.zeros(len(diff), bool)
    new[0] = True
    for n in range(1, len(diff)):
        med = float(np.median(diff[max(0, n - 6):n])) if n else 1.0
        new[n] = diff[n] > 28.0 or (diff[n] >= 10.0 and diff[n] >= 6.0 * max(med, 1.0))
    return new


def keyframes(diff, new_shot, k_max, budget):
    sel = kf.Selector(k_max, budget)
    key = np.zeros(len(diff), bool)
    for n in range(len(diff)):
        key[n] = sel.push(0.0 if new_shot[n] else diff[n], bool(new_shot[n]))
        if new_shot[n] and n > 0:
            key[n - 1] = True           # çekimin son karesi de anahtar: doldurma kesmeyi aşmaz
    key[-1] = True
    return key


def run(gt, k_max, budget, quiet=False):
    frame, n, diff, (mw, mh), seg_ms, gm = gt
    new_shot = cuts_from_diff(diff)
    key = keyframes(diff, new_shot, k_max, budget)
    kidx = np.nonzero(key)[0]
    cache = {}

    def F(t):
        if t not in cache:
            cache[t] = frame(t)
            if len(cache) > 40:
                cache.pop(min(cache))
        return cache[t]
    min_area = 0.002 * mw * mh
    tot_gt = tot_cov = tot_over = 0
    k95 = k90 = miss = miss_b = nfr = 0
    worst = []
    for k0, k1 in zip(kidx[:-1], kidx[1:]):
        if k1 - k0 < 2:
            continue
        p = kf.plan(F(k0), F(k1))
        for t in range(k0 + 1, k1):
            alpha = (t - k0) / (k1 - k0)
            pred = np.zeros((mh, mw), bool)
            ga, gb = gm[k0 + 1:t + 1].sum(0), gm[t + 1:k1 + 1].sum(0)
            if new_shot[t + 1:k1 + 1].any():
                gb = np.zeros(2)
            for inst, *_ in kf.fill(p, alpha, ga, gb):
                pred |= inst.mask
            g = F(t)
            ug = np.zeros((mh, mw), bool)
            for gi in g:
                ug |= gi.mask
                a = np.count_nonzero(gi.mask)
                if a >= min_area and np.count_nonzero(gi.mask & pred) / a < 0.8:
                    miss += 1
                    miss_b += a >= 5 * min_area
            A = np.count_nonzero(ug)
            if A == 0:
                continue
            c = np.count_nonzero(ug & pred)
            tot_gt += A; tot_cov += c; tot_over += np.count_nonzero(pred & ~ug)
            r = c / A
            nfr += 1
            k95 += r < 0.95; k90 += r < 0.90
            worst.append((r, t))
    worst.sort()
    res = {"k_max": k_max, "butce": budget, "seg": key.mean(), "kapsama": tot_cov / max(tot_gt, 1),
           "k<95": k95, "k<90": k90, "kaçan": miss, "kaçan_b": miss_b, "fazla": tot_over / max(tot_gt, 1), "ara_kare": nfr,
           "en_kotu": [(round(r, 3), t) for r, t in worst[:5]]}
    if not quiet:
        print(res)
    return res


def main():
    p = argparse.ArgumentParser()
    p.add_argument("gt", nargs="+")
    p.add_argument("--izgara", action="store_true")
    p.add_argument("--k", type=int, default=kf.K_MAX)
    p.add_argument("--butce", type=float, default=kf.MOTION_BUDGET)
    p.add_argument("--r", default=None, help="R_BASE,R_MOT,R_DEF")
    x = p.parse_args()
    if x.r:
        kf.R_BASE, kf.R_MOT, kf.R_DEF = (float(v) for v in x.r.split(","))
        kf.R_BASE = int(kf.R_BASE)
    gts = [(g, load(g)) for g in x.gt]
    grid = list(itertools.product((4, 6, 8, 12), (12.0, 20.0, 30.0, 1e9))) if x.izgara else [(x.k, x.butce)]
    print(f"{'klip':12} {'K':>3} {'bütçe':>6} {'seg':>6} {'kapsama':>8} {'k<95':>5} {'k<90':>5} {'kaçan':>6} {'büyük':>6} {'fazla':>6}")
    for k, b in grid:
        for name, gt in gts:
            r = run(gt, k, b, quiet=True)
            print(f"{Path(name).stem[:12]:12} {k:3d} {b if b < 1e8 else 0:6.0f} {r['seg']:6.3f} {r['kapsama']:8.4f} "
                  f"{r['k<95']:5d} {r['k<90']:5d} {r['kaçan']:6d} {r['kaçan_b']:6d} {r['fazla']:6.3f}  {r['en_kotu'][:3]}", flush=True)


if __name__ == "__main__":
    main()
