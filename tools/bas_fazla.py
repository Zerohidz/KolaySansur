"""Avret bandı erkeğin başını örtüyor mu? Render gerekmez: Serit maskesi × poz baş noktaları (burun, göz, kulak).

    python tools/bas_fazla.py WORK CIKTI.json

Sayılan kare: işaretsiz izin (karartılmayan kişi) o karede ölçülmüş pozunda ≥ 2 baş noktası güvenli (≥ KP_GUVEN), iz
maskesinin içinde ve bu noktaların ≥ yarısı bandın altında. Kafa dedektörü kutu vermiyorsa kafasiz=true."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

KOK = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(KOK))
from kolaysansur.gercek import avret as A  # noqa: E402
from kolaysansur.video import _Masks, render_verisi  # noqa: E402


def main():
    W = Path(sys.argv[1])
    an, karar = render_verisi(W)
    fps, fr, fl = an["fps"], an["frames"], karar["flagged_tracks"]
    atla = np.zeros(len(fr), bool)
    for s in karar["scenes"]:
        if s["action"] == "skip":
            atla[int(s["start"] * fps):int(np.ceil(s["end"] * fps))] = True
    M = _Masks(W)
    S = A.Serit(an, A.oku(W), M, A.vlm_oku(W))
    poz = {(t, x[0]): x[1] for t, ss in S.iz.items() for x in ss}
    out, t0, olcum = [], time.time(), 0
    for i in range(len(fr)):
        if "dup" in fr[i] or atla[i]:
            continue
        b = S.at(i)
        if b is None or not b.any():
            continue
        lab = M(i)
        for n, c in enumerate(fr[i].get("chars", [])):
            t = str(c["track"])
            kp = poz.get((t, i))
            if t in fl or kp is None:
                continue
            nok = [(int(y), int(x)) for x, y, g in kp[:5, :3] if g >= A.KP_GUVEN and 0 <= y < b.shape[0] and 0 <= x < b.shape[1]]
            nok = [p for p in nok if lab[p] == n + 1]
            if len(nok) < 2:
                continue
            olcum += 1
            if sum(bool(b[p]) for p in nok) * 2 >= len(nok):
                out.append({"kare": i, "cekim": int(S.shot[i]), "iz": t, "sn": round(i / fps, 2), "kafasiz": not c["heads"],
                            "tur": [k for k in ("odak", "tam", "tam_yedek", "genis", "vlm_ac") if t in getattr(S, k, ())]})
    Path(sys.argv[2]).write_text(json.dumps(out))
    g = {}
    for o in out:
        g.setdefault((o["cekim"], o["iz"]), []).append(o)
    print(f"{olcum} ölçülen (kişi, kare), başı kapalı {len(out)}, çekim-iz {len(g)}; {time.time() - t0:.0f} sn")
    for (s, t), v in g.items():
        z = v[0]["sn"]
        print(f"  çekim {s} iz {t} {int(z // 60)}:{z % 60:04.1f} {len(v)} örnek, kafasız {sum(x['kafasiz'] for x in v)} {v[0]['tur']}")


if __name__ == "__main__":
    main()
