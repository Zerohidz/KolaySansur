"""İki analiz klasörünü aynı ayarla render edip kare kare karşılaştırır (tools/fp16_ab.py karşılaştırmasının genel hali).

"Açılma" = A çıktısında karartılmış, B'de açık piksel (kaynak karede zaten siyah olanlar hariç): güvenlik kaybı.
"Fazladan" = B'de karartılmış, A'da açık: kalite bedeli. "Uzak açılma" = açılan piksellerden B'nin en yakın karartmasına
15 px'ten uzak olanlar: maske biçim farkını (Cutie'li / Cutie'siz, genişletilmiş maske) ayıklar, kaçırılan kişiyi sayar. Sahne atlaması (skip) çıktı süresini değiştirdiği için iki
tarafın atlama aralıkları aynı olmalı; değilse araç uyarır ve karşılaştırma kayar.

  python tools/ab_render.py WORK_A WORK_B [--seviye orta] [--kodlayici x264] [--yaymasiz]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def render(work: Path, level: str, enc: str, propagate: bool) -> Path:
    out = work / f"ab_{level}{'' if propagate else '_yaymasiz'}.mp4"
    if not out.exists():
        from kolaysansur.video import render_video
        render_video(work, level, out, quiet=True, encoder=enc, propagate=propagate, hardsub="off")
    return out


def compare(a: Path, b: Path, src: str) -> dict:
    ca, cb, cs = cv2.VideoCapture(str(a)), cv2.VideoCapture(str(b)), cv2.VideoCapture(src)
    acil, kapan, blk, worst, n, uzak = [], [], 0, [], 0, 0
    ker = np.ones((31, 31), np.uint8)
    while True:
        oa, fa = ca.read(); ob, fb = cb.read(); os_, s = cs.read()
        if not (oa and ob and os_):
            break
        src_dark = s.max(2) < 30
        ka = (fa.max(2) < 12) & ~src_dark
        kb = (fb.max(2) < 12) & ~src_dark
        A = int(ka.sum())
        op = ka & ~kb
        o, c = int(op.sum()), int((kb & ~ka).sum())
        if o:
            uzak += int((op & (cv2.dilate(kb.astype(np.uint8), ker) == 0)).sum())
        blk += A
        acil.append(o); kapan.append(c)
        if A > 2000:
            worst.append((o / A, n))
        n += 1
    worst.sort(reverse=True)
    return {"kare": n, "karartilmis_px": blk, "acilma_px": int(sum(acil)), "acilma_%": 100 * sum(acil) / max(blk, 1),
            "fazladan_%": 100 * sum(kapan) / max(blk, 1),
            "uzak_acilma_%": 100 * uzak / max(blk, 1), "acilma_1%_kare": sum(1 for r, _ in worst if r > 0.01),
            "acilma_5%_kare": sum(1 for r, _ in worst if r > 0.05),
            "en_kotu": [(round(r, 3), f) for r, f in worst[:8]]}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("a")
    p.add_argument("b")
    p.add_argument("--seviye", default="orta")
    p.add_argument("--kodlayici", default="nvenc")
    p.add_argument("--yaymasiz", action="store_true")
    x = p.parse_args()
    wa, wb = Path(x.a), Path(x.b)
    ra = render(wa, x.seviye, x.kodlayici, not x.yaymasiz)
    rb = render(wb, x.seviye, x.kodlayici, not x.yaymasiz)
    da = json.loads((wa / f"decision_{x.seviye}.json").read_text())
    db = json.loads((wb / f"decision_{x.seviye}.json").read_text())
    sa = [(s["start"], s["end"]) for s in da["scenes"] if s["action"] == "skip"]
    sb = [(s["start"], s["end"]) for s in db["scenes"] if s["action"] == "skip"]
    if sa != sb:
        print(f"UYARI: atlama aralıkları farklı\n  A {sa}\n  B {sb}")
    src = json.loads((wa / "analysis.json").read_text())["source"]
    r = compare(ra, rb, src)
    r.update({"seviye": x.seviye, "iz_A": len(da["flagged_tracks"]), "iz_B": len(db["flagged_tracks"]),
              "sahne_A": len(da["scenes"]), "sahne_B": len(db["scenes"])})
    print(json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
