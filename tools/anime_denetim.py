"""Anime çıktısı denetimi: riskli görünen ama karartılmamış/atlanmamış sahne örneklerinin ÇIKTI karelerinden ızgara.

Neden (8 Ara 2026): Cyberpunk Edgerunners S2 E05-E08 hiç denetlenmeden ~/Videos/izle'ye kondu; gerçek modda
erkek_bant_denetim / ic_sahne_tarama var, anime modunda yoktu. Aday: sahne örneğinin (questionable + explicit) puanı
ya da açık giysi/çıplaklık etiketi ≥ ESIK, atlama içinde değil ve o karede işaretli (karartılan) iz yok.
Çıktıda atlamalar kesildiği için kaynak zamanı, öncesindeki atlama sürelerince kaydırılır.

  python tools/anime_denetim.py WORK CIKTI.mkv [SEVIYE=orta] [TABLO_ONEK] [ESIK=0.35]
Tablo yalnız denetleyici içindir (kullanıcıya gösterilmez).
"""
import json, sys
from pathlib import Path

import cv2
import numpy as np

RISK = ("nude", "completely_nude", "nipples", "pussy", "penis", "sex", "cleavage", "underwear", "panties", "bra",
        "lingerie", "swimsuit", "bikini", "ass", "thighs", "navel", "midriff", "see-through", "topless", "bottomless",
        "kiss", "french_kiss", "large_breasts", "huge_breasts", "bare_shoulders", "groin", "covered_nipples")
KADIN = ("1girl", "2girls", "multiple_girls")


def cikti_zamani(f: int, fps: float, atlamalar: list) -> float:
    """Kaynak kare → çıktı saniyesi: f'den önce biten atlamaların (kesilen kareler, uçlar dahil) süresi düşülür."""
    return (f - sum(y - x + 1 for x, y in atlamalar if y < f)) / fps


def adaylar(work: Path, seviye: str, esik: float):
    a = json.loads((work / "analysis.json").read_text())
    d = json.loads((work / f"decision_{seviye}.json").read_text())
    fps = a["fps"]
    sk = sorted((s["start_frame"], s["end_frame"]) for s in d["scenes"] if s["action"] == "skip")
    fl = {str(t) for t in d["flagged_tracks"]}
    out = []
    for s in a["scene_samples"]:
        f = s["frame"]
        if any(x <= f <= y for x, y in sk):
            continue
        r = s.get("rating", {})
        tg = s.get("tags", {})
        puan = max(r.get("questionable", 0) + r.get("explicit", 0), max((tg.get(k, 0) for k in RISK), default=0))
        if puan < esik or max((tg.get(k, 0) for k in KADIN), default=0) < 0.3:
            continue
        src = a["frames"][f].get("dup", f) if f < len(a["frames"]) else f
        izler = {str(c["track"]) for c in a["frames"][src].get("chars", [])} if src < len(a["frames"]) else set()
        if izler & fl:
            continue
        neden = max(((k, tg.get(k, 0)) for k in RISK), key=lambda x: x[1])
        out.append((round(puan, 2), f, cikti_zamani(f, fps, sk), neden[0]))
    return sorted(out, reverse=True), fps


def main():
    work, cikti = Path(sys.argv[1]).expanduser(), sys.argv[2]
    seviye = sys.argv[3] if len(sys.argv) > 3 else "orta"
    onek = sys.argv[4] if len(sys.argv) > 4 else str(work / "denetim_anime")
    esik = float(sys.argv[5]) if len(sys.argv) > 5 else 0.35
    ad, fps = adaylar(work, seviye, esik)
    print("aday", len(ad))
    for p, f, t, n in ad[:80]:
        print(f"  {int(t // 60)}:{t % 60:04.1f} (kaynak kare {f}) puan {p} {n}")
    cap = cv2.VideoCapture(cikti)
    ims = []
    for p, f, t, n in sorted(ad[:48], key=lambda x: x[2]):
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, im = cap.read()
        if not ok:
            continue
        im = cv2.resize(im, (384, 216))
        cv2.putText(im, f"{int(t // 60)}:{t % 60:04.1f} {p} {n}", (4, 16), 0, 0.5, (0, 255, 255), 1)
        ims.append(im)
    for k in range(0, len(ims), 24):
        sayfa = ims[k:k + 24]
        while len(sayfa) % 6:
            sayfa.append(np.zeros_like(ims[0]))
        cv2.imwrite(f"{onek}_{k // 24:02d}.jpg", np.vstack([np.hstack(sayfa[j:j + 6]) for j in range(0, len(sayfa), 6)]))


if __name__ == "__main__":
    main()
