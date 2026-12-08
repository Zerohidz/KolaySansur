"""Kişi maskesi olmayan çıplak bacak/kol derisi taraması (ekran içi görüntü, poster, kırpık uzuv).

Neden (8 Ara 2026, BB S01E02 13:35): Skyler'in laptop ekranındaki profil fotoğrafında kadın bacakları sansürsüz kaldı.
Kişi dedektörü ekran içindeki kırpık bacakları insan saymıyor, iz yok → hiçbir karartma kuralı devreye girmiyor.
Mantık kolaysansur/gercek/kisisiz.py'de (render aynı kuralı uygular): 2x2 parçalı ATR → kişi maskesine değmeyen bacak/kol
derisi → SigLIP2 doğrulaması. Satırda her ATR adayının SigLIP skoru; tabloya yalnız ≥ ESIK olanlar (--hepsi: tümü).
Kare tablosu KAYNAKTAN: yalnız denetleyici bakar.

  python tools/kisisiz_ten.py WORK [TABLO_ONEK] [--kare N] [--hepsi]       # N: çekim başına örnek kare (varsayılan 3)
  python tools/kisisiz_ten.py WORK [TABLO_ONEK] --onbellek                  # render'ın kararttığı kutular (kisisiz.json)
--onbellek: tarama yapmaz; render'ın kullandığı yoğun ölçümlerden çekim başına orta kare + kutu. bolum_izle render
sonrası çalıştırır: denetleyici kuralın yanlış yere (nesne) basıp basmadığına bakar.
"""
import argparse, json, sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kolaysansur.gercek.avret import Giysi          # noqa: E402
from kolaysansur.gercek.kisisiz import ESIK, Dogrula, kisi_maskesi, parcali, sahipsiz   # noqa: E402,F401
from kolaysansur.video import _Masks                # noqa: E402


def main():
    p = argparse.ArgumentParser()
    p.add_argument("work")
    p.add_argument("onek", nargs="?")
    p.add_argument("--kare", type=int, default=3)
    p.add_argument("--cekim", type=int, nargs="*", help="yalnız bu çekimler (pozitif kontrol)")
    p.add_argument("--hepsi", action="store_true", help="SigLIP'in elediği ATR adaylarını da tabloya koy")
    p.add_argument("--onbellek", action="store_true", help="render önbelleğindeki (kisisiz.json) kutuları göster")
    x = p.parse_args()
    w = Path(x.work).expanduser()
    onek = x.onek or str(w / "denetim_kisisiz")
    a = json.loads((w / "analysis.json").read_text())
    f = a["fps"]
    cap = cv2.VideoCapture(a["source"])
    if x.onbellek:
        yol = w / "kisisiz.json"
        yog = json.loads(yol.read_text()).get("yogun", {}) if yol.exists() else {}
        aday = []
        for si, olc in sorted(yog.items(), key=lambda t: int(t[0])):
            dolu = sorted((int(i), k) for i, k in olc.items() if k)
            if not dolu:
                continue
            i, kut = dolu[len(dolu) // 2]
            print(f"  çekim {si} {int(i / f // 60)}:{i / f % 60:04.1f} ölçüm {len(dolu)}/{len(olc)} kutu {kut}")
            aday += [(int(si), i, tuple(k) + (0,)) for k in kut]
        print("karartılan çekim", len({c for c, _, _ in aday}))
        tablo(cap, aday, f, onek)
        return
    d = json.loads((w / "decision_kadin.json").read_text())
    sk = [(s["start_frame"], s["end_frame"]) for s in d["scenes"] if s["action"] == "skip"]
    M = _Masks(w)
    g = Giysi()
    dg = Dogrula()
    aday = []
    for si, (b, e) in enumerate(a["shots"]):
        if x.cekim and si not in x.cekim:
            continue
        kareler = sorted({int(b + (e - b) * (k + 1) / (x.kare + 1)) for k in range(x.kare)})
        for i in kareler:
            if any(s0 <= i <= s1 for s0, s1 in sk):
                continue
            cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            ok, im = cap.read()
            if not ok:
                continue
            kisi = kisi_maskesi(M, a["frames"][i].get("dup", i), im.shape)
            for kutu in sahipsiz(parcali(g, im), kisi):
                sk_ = dg.skor(im, kutu)
                print(f"  çekim {si} kare {i} {int(i / f // 60)}:{i / f % 60:04.1f} kutu {kutu[:4]} piksel {kutu[4]}"
                      f" siglip {sk_:+.3f}{' TEN' if sk_ >= ESIK else ''}", flush=True)
                if sk_ >= ESIK or x.hepsi:
                    aday.append((si, i, kutu))
    print("aday", len(aday), "çekim", len({c for c, _, _ in aday}), f"(SigLIP ≥ {ESIK})")
    tablo(cap, aday, f, onek)


def tablo(cap, aday, f, onek):
    ims = []
    for si, i, (x0, y0, x1, y1, _) in aday[:96]:
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, im = cap.read()
        if not ok:
            continue
        cv2.rectangle(im, (x0, y0), (x1, y1), (0, 255, 255), 3)
        im = cv2.resize(im, (384, 216))
        cv2.putText(im, f"{si} {int(i / f // 60)}:{i / f % 60:04.1f}", (4, 16), 0, 0.5, (0, 255, 255), 1)
        ims.append(im)
    if not ims:
        return
    for k in range(0, len(ims), 24):
        sayfa = ims[k:k + 24]
        while len(sayfa) % 6:
            sayfa.append(np.zeros_like(ims[0]))
        cv2.imwrite(f"{onek}_{k // 24:02d}.jpg", np.vstack([np.hstack(sayfa[j:j + 6]) for j in range(0, len(sayfa), 6)]))


if __name__ == "__main__":
    main()
