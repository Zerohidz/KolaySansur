"""Anahtar kare benzetimi için yer gerçeği: klibin HER karesinde kişi segmentasyonu (RTMDet-Ins), maskeler küçük
çözünürlükte saklanır. tools/kf_sim.py bu dosyadan anahtar kare seçimi + yaymayı benzetir ve kapsamayı ölçer.

  python tools/kf_gt.py KLIP CIKTI.npz [--uzun 480]
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("clip")
    p.add_argument("out")
    p.add_argument("--uzun", type=int, default=480)
    x = p.parse_args()
    from kolaysansur import gpu
    gpu.install()
    from kolaysansur.gercek.segment import PersonSeg
    from kolaysansur.video import _small
    seg = PersonSeg()
    cap = cv2.VideoCapture(x.clip)
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    s = x.uzun / max(w, h)
    mw, mh = int(round(w * s)), int(round(h * s))
    masks, owner, boxes, scores, smalls, nper = [], [], [], [], [], []
    t0, n, tseg = time.time(), 0, 0.0
    while True:
        ok, img = cap.read()
        if not ok:
            break
        smalls.append(_small(img).astype(np.float16))
        t = time.perf_counter()
        inst, _ = seg.detect(img)
        tseg += time.perf_counter() - t
        for i in inst:
            masks.append(np.packbits(cv2.resize(i.mask.astype(np.uint8), (mw, mh), interpolation=cv2.INTER_NEAREST)
                                     .astype(bool)))
            owner.append(n)
            boxes.append(np.asarray(i.box, np.float32) * s)
            scores.append(i.score)
        nper.append(len(inst))
        n += 1
        if n % 200 == 0:
            print(f"  {n} kare  {tseg / n * 1000:.1f} ms/kare seg", file=sys.stderr, flush=True)
    np.savez_compressed(x.out, masks=np.array(masks, np.uint8).reshape(len(masks), -1), owner=np.array(owner, np.int32),
                        boxes=np.array(boxes, np.float32).reshape(-1, 4), scores=np.array(scores, np.float32),
                        smalls=np.stack(smalls), nper=np.array(nper, np.int32), size=np.array([mw, mh]), fps=fps,
                        seg_ms=tseg / max(n, 1) * 1000)
    print(f"{n} kare, {len(masks)} örnek, {time.time() - t0:.0f} sn → {x.out}")


if __name__ == "__main__":
    main()
