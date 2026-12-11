"""Elle düzeltme kayıtlarını (research/gercek/elle_kapat_bb.json, elle_erkek_bb.json, elle_kadin_bb.json) canlı iş klasörlerine yazar.

Kutu zamanları saniye; çekim sınırına KENAR kareden yakın uç tam sınıra (yarım kare dışına) çekilir: yuvarlanmış saniye çekimin
ilk/son karesini açıkta bırakıyordu (BB E02 7:02.9, 11 Ara). Kullanım: python -P tools/elle_yaz.py
"""
import json
from bisect import bisect_right
from pathlib import Path

KENAR = 3


def yasla(shots: list, fps: float, b: float, e: float) -> tuple[float, float]:
    st = [s[0] for s in shots]
    o = shots[max(0, bisect_right(st, (b + e) / 2 * fps) - 1)]      # kutunun ortasının düştüğü çekim
    if abs(b * fps - o[0]) <= KENAR:
        b = (o[0] - .4) / fps
    if abs(e * fps - o[1]) <= KENAR:
        e = (o[1] + .4) / fps
    return round(b, 4), round(e, 4)


if __name__ == "__main__":
    kok = Path(__file__).resolve().parents[1] / "research/gercek"
    for ad in ("elle_kapat", "elle_erkek", "elle_kadin"):
        for film, kayit in json.loads((kok / f"{ad}_bb.json").read_text()).items():
            W = Path.home() / "Videos/gercek" / film / "is"
            if ad == "elle_kapat":
                an = json.loads((W / "analysis.json").read_text())
                yeni = [[*yasla(an["shots"], an["fps"], k[0], k[1]), *k[2:]] for k in kayit]
                for k, y in zip(kayit, yeni):
                    print(film[-3:], k[:2], "→", y[:2], k[4])
                kayit = yeni
            (W / f"{ad}.json").write_text(json.dumps(kayit, ensure_ascii=False))
            print(film[-3:], ad, len(kayit), "kayıt")
