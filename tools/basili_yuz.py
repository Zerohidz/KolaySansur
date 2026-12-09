"""Sahipsiz yüz taraması: altında kişi maskesi olmayan yüzler (duvar portresi, broşür, ekran, poster). Yalnız CPU.

    python tools/basili_yuz.py WORK CIKTI_ONEK [--cekim N ...] [--kare 3]

CIKTI_ONEK.json: [{kare, cekim, kutu, skor, erkek, yas, etiket}]; CIKTI_ONEK.npz: yüz çevresi kırpımları (224x224).
Cinsiyet süzgeci burada yok: eşik sonradan ölçülür (video.SAHIPSIZ ilk denemede 9 tetiğin 8'i yanlıştı)."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np

KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK))
from kolaysansur import gpu  # noqa: E402

gpu.providers = lambda *_a, **_k: ["CPUExecutionProvider"]   # GPU render'da olabilir
from kolaysansur.gercek.face import Faces  # noqa: E402
from kolaysansur.video import _Masks  # noqa: E402

BAGLAM = 1.0      # kırpım: yüz kutusunun her yanına bu kat


def kirp(im, k):
    H, W = im.shape[:2]
    x0, y0, x1, y1 = k
    s = max(x1 - x0, y1 - y0) * (0.5 + BAGLAM)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    c = im[max(0, int(cy - s)):min(H, int(cy + s)), max(0, int(cx - s)):min(W, int(cx + s))]
    return cv2.resize(c, (224, 224), interpolation=cv2.INTER_AREA)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("work", type=Path)
    ap.add_argument("onek")
    ap.add_argument("--cekim", type=int, nargs="*")
    ap.add_argument("--kare", type=int, default=3)
    a = ap.parse_args()
    cv2.setNumThreads(1)
    an = json.loads((a.work / "analysis.json").read_text())
    fr, masks, fc = an["frames"], _Masks(a.work), Faces()
    cap, pos, out, kir = cv2.VideoCapture(an["source"]), -1, [], []
    kareler = sorted({(int(b + (e - b) * (k + 1) / (a.kare + 1)), si) for si, (b, e) in enumerate(an["shots"])
                      if not a.cekim or si in a.cekim for k in range(a.kare)})
    for n, (i, si) in enumerate(kareler):
        if 0 < i - pos <= 48:
            for _ in range(i - pos - 1):
                cap.grab()
        elif i != pos:
            cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, im = cap.read()
        pos = i
        if not ok:
            continue
        H, W = im.shape[:2]
        lab = masks(fr[i].get("dup", i))
        for kutu, skor, _ in fc.detect(im):
            x0, y0, x1, y1 = [float(v) for v in kutu]
            et = 0.0
            if lab is not None:
                sy, sx = lab.shape[0] / H, lab.shape[1] / W
                p = lab[max(0, int(y0 * sy)):int(y1 * sy) + 1, max(0, int(x0 * sx)):int(x1 * sx) + 1]
                et = float((p > 0).mean()) if p.size else 0.0
            if et > 0.5:
                continue
            erkek, yas = fc.gender_age(im, np.array([x0, y0, x1, y1], np.float32))
            out.append({"kare": i, "cekim": si, "kutu": [round(v, 1) for v in (x0, y0, x1, y1)], "en": round((x1 - x0) / W, 4),
                        "skor": round(skor, 3), "erkek": round(erkek, 3), "yas": round(yas), "etiket": round(et, 2)})
            kir.append(kirp(im, (x0, y0, x1, y1)))
        if n % 200 == 0:
            print(f"{n}/{len(kareler)} kare, {len(out)} sahipsiz yüz", flush=True)
    Path(a.onek + ".json").write_text(json.dumps(out))
    np.savez_compressed(a.onek + ".npz", k=np.array(kir, np.uint8).reshape(-1, 224, 224, 3))
    print(f"bitti: {len(kareler)} kare, {len(out)} sahipsiz yüz, {len({o['cekim'] for o in out})} çekim")


if __name__ == "__main__":
    main()
