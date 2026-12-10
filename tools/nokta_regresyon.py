"""Kullanıcının bildirdiği ve gözle doğrulanmış noktalar hâlâ doğru mu? (K: kapalı olmalı, A: açık olmalı)

Neden (10 Ara 2026): BB E01-E04 geri bildirimleri kuralla düzeltildi ama hiçbiri otomatik sınanmıyordu. bant_regresyon yalnız
"kapalı kaldı mı" der; gereksiz karartmanın (giyinik Walt, Hank, uzun saçlı öğrenci) geri gelmesini görmez.
Nokta kadraj oranıyla yazılır, iz numarasına bağlı değildir. Bakılan: kadın izi maskesi ∪ avret bandı (render'ın yumuşatması ve
baş payı yok). Sonu '?' olanlar bilinen kusur: testi düşürmez, düzelince haber verir.
  PYTHONPATH=. python -P tools/nokta_regresyon.py      # bozulan varsa çıkış 1
"""
import os, sys
from pathlib import Path

import numpy as np

from kolaysansur.gercek import avret as A
from kolaysansur.video import _Masks, render_verisi

V = Path(os.environ.get("KS_NOKTA_KOK", Path.home() / "Videos/gercek"))
# bölüm → [(kaynak sn, x, y, beklenen, açıklama)]
N = {
    "breaking_bad_s01e01": [
        (99.5, .47, .65, "A", "kırmızı ceketli Jesse"), (107.5, .20, .50, "K", "iç çamaşırlı Walt, tam beden"),
        (254.3, .49, .35, "K", "yatakta kadın"), (314.5, .14, .71, "A", "Walt'ın eli"), (314.5, .10, .20, "K", "kadın kolu"),
        (317, .10, .50, "K", "kadın, kol + saç"), (210.2, .295, .325, "A", "çölde Walt'ın başı, arkadan"), (215.8, .69, .16, "A", "yolda Walt'ın başı"), (215.8, .70, .55, "K", "yolda Walt, iç çamaşırı"),
        (395.5, .08, .45, "K", "ön planda kadının saçı, kahvaltı"),
        (395.5, .62, .45, "A", "Walt Jr. kahvaltıda"), (321.3, .39, .51, "A", "masadaki Walt Jr."), (321.3, .68, .47, "K", "kafes arkasındaki kadın"),
        (447.3, .48, .51, "A", "Walt tahtada"), (447.3, .03, .70, "A?", "arkadan uzun saçlı erkek öğrenci"),
        (783.4, .39, .77, "A", "partide Hank"), (783.4, .78, .21, "K?", "partide arkadaki sarışın kadın")],
    "breaking_bad_s01e02": [
        (611, .35, .66, "A", "Walt sınıfta"), (670, .53, .64, "A", "uzun saçlı erkek öğrenci"), (670, .83, .44, "A", "öğrenci"),
        (670, .26, .38, "K", "kız öğrenci")],
    "breaking_bad_s01e04": [
        (20, .56, .27, "A", "Hank sunumda"), (20, .67, .40, "A", "turuncu gömlekli adam"), (20, .73, .36, "K", "sunumdaki kadın"),
        (335, .29, .52, "A", "Hank masada"), (335, .71, .58, "K", "masadaki kadın"), (439, .43, .72, "A", "Walt masada"),
        (439, .95, .50, "K", "ön plandaki kadın"), (960, .50, .60, "K", "banyo, uyluk"), (1546.5, .41, .64, "A", "Jesse bahçede")],
    "breaking_bad_s01e05": [
        (1927.8, .15, .50, "K", "koltuk, ön planda kadının saçı"), (1934.8, .15, .50, "K", "aynı, sonraki çekim"),
        (1927.8, .50, .75, "A", "Walt Jr. koltukta")],
}


def main() -> int:
    kotu = bakilan = 0
    for ad, L in N.items():
        W = V / ad / "is"
        if not (W / "analysis.json").exists():
            print("ATLANDI (çalışma klasörü yok):", ad)
            continue
        an, k = render_verisi(W)
        fl, M, fr = set(k["flagged_tracks"]), _Masks(W), an["frames"]
        s = A.Serit(an, A.oku(W), M, A.vlm_oku(W))
        for t in sorted({x[0] for x in L}):
            i = int(round(t * an["fps"]))
            while "dup" in fr[i]:
                i -= 1
            for j in range(i - A.SERIT_KAYIP, i):
                s.at(j)
            b, lab = s.at(i), M(i)
            kap = np.isin(lab, [n + 1 for n, c in enumerate(fr[i].get("chars", [])) if str(c["track"]) in fl])
            kap = kap if b is None else kap | b
            for _, x, y, bek, ac in (q for q in L if q[0] == t):
                d = "K" if kap[int(y * kap.shape[0]), int(x * kap.shape[1])] else "A"
                bakilan += 1
                iyi = d == bek[0]
                if bek.endswith("?"):
                    if iyi:
                        print(f"DÜZELMİŞ {ad[-3:]} {t:7.1f} {ac} (soru işaretini kaldır)")
                elif not iyi:
                    kotu += 1
                    print(f"BOZULDU  {ad[-3:]} {t:7.1f} {ac}: beklenen {bek}, bulunan {d}")
    print(f"{bakilan} nokta, bozulan {kotu}")
    return 1 if kotu or not bakilan else 0


if __name__ == "__main__":
    sys.exit(main())
