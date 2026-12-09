"""İki kişi tek maskede: işaretsiz (erkek) izin maskesindeki ikinci yüz kadın mı? Yalnız CPU, yalnız ölçüm.

    python tools/cift_kafa.py WORK CIKTI_ONEK [--adim 6]

Aday kare: işaretsiz izin ≥ 2 birbirinden ayrı kafa kutusu var (IoU < 0.3). Her adayda yüzler bulunur, cinsiyeti ölçülür
ve aynı çekimde oylanır. BB E04 42:44 broşürdeki çift, Cyberpunk E10 17:37 sarılma."""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK))
from kolaysansur import gpu  # noqa: E402

gpu.providers = lambda *_a, **_k: ["CPUExecutionProvider"]
from kolaysansur.gercek.face import Faces  # noqa: E402
from kolaysansur.video import _Masks, _box_iou, render_verisi  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work", type=Path)
    ap.add_argument("onek")
    ap.add_argument("--adim", type=int, default=6)
    a = ap.parse_args()
    cv2.setNumThreads(1)
    an, karar = render_verisi(a.work)
    fl, fr, fps = karar["flagged_tracks"], an["frames"], an["fps"]
    atla = [(s["start"] * fps, s["end"] * fps) for s in karar["scenes"] if s["action"] == "skip"]
    aday = defaultdict(list)                     # (çekim, iz) → [(kare, etiket)]
    for si, (b, e) in enumerate(an["shots"]):
        for i in range(b, e + 1):
            if "dup" in fr[i] or any(x <= i <= y for x, y in atla):
                continue
            for n, c in enumerate(fr[i].get("chars", [])):
                hs = c["heads"]
                if str(c["track"]) not in fl and len(hs) > 1 and \
                        any(_box_iou(p, q) < 0.3 for k, p in enumerate(hs) for q in hs[k + 1:]):
                    aday[(si, str(c["track"]))].append((i, n + 1))
    print(f"{len(aday)} iz, {sum(map(len, aday.values()))} kare aday", flush=True)
    masks, fc, cap, out = _Masks(a.work), Faces(), cv2.VideoCapture(an["source"]), []
    for (si, t), ks in sorted(aday.items()):
        yuz, son = [], -10 ** 9
        for i, et in ks:
            if i - son < a.adim:
                continue
            son = i
            cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            ok, im = cap.read()
            if not ok:
                continue
            lab = masks(i)
            sy, sx = lab.shape[0] / im.shape[0], lab.shape[1] / im.shape[1]
            for k, s, _ in fc.detect(im):
                p = lab[max(0, int(k[1] * sy)):int(k[3] * sy) + 1, max(0, int(k[0] * sx)):int(k[2] * sx) + 1]
                if p.size and (p == et).mean() > 0.4:
                    yuz.append((i, [round(float(v)) for v in k], round(s, 2), round(fc.gender_age(im, k.astype(np.float32))[0], 2)))
        kad = [y for y in yuz if y[3] <= 0.3]
        out.append({"cekim": si, "iz": t, "kare": [ks[0][0], ks[-1][0]], "aday_kare": len(ks), "yuz": yuz, "kadin": len(kad)})
        z = ks[0][0] / fps
        if kad:
            print(f"çekim {si} iz {t} {z // 60:.0f}:{z % 60:04.1f} {len(ks)} kare; yüz {len(yuz)}, kadın {len(kad)}", flush=True)
    Path(a.onek + ".json").write_text(json.dumps(out))
    print("bitti:", len(out), "iz, kadın yüzlü", sum(o["kadin"] > 0 for o in out))


if __name__ == "__main__":
    main()
