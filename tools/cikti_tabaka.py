"""Bitmiş çıktının TAMAMINDAN küçük kare tabakaları: her kesmede en az bir, yoksa ~1.5 sn'de bir kare, üstünde çıktı zamanı.

Neden: otomatik denetimler yalnız bildikleri kaçak sınıfını arar. BB E04'te (10 Ara 2026) erkek_bant_denetim 11 aday verdi,
hiçbiri kaçak değildi; asıl kaçak (banyo, uyluk yakın planı) ancak bu tabakalarda görüldü. Onaydan önceki son adım budur.
Aramadığı: 1.5 sn'den kısa, kesmesiz kaçaklar; 240 pikselde seçilmeyen küçük bölgeler.
  python tools/cikti_tabaka.py ÇIKTI.mp4 ÖNEK [en_çok_aralık_sn=1.5]   # ÖNEK_00.jpg, _01.jpg ... (80 kare/tabaka)
"""
import sys

import cv2
import numpy as np

KESME, EN_AZ_SN = 14, 0.25


def kareler(yol: str, aralik: float):
    c = cv2.VideoCapture(yol)
    if not c.isOpened():
        sys.exit(f"açılamadı: {yol}")
    fps = c.get(cv2.CAP_PROP_FPS)
    onceki, son, i = None, None, 0
    while c.grab():
        if i % 4 == 0:
            ok, f = c.retrieve()
            if ok:
                s = cv2.resize(f, (240, 135), interpolation=cv2.INTER_AREA)
                g = cv2.resize(cv2.cvtColor(s, cv2.COLOR_BGR2GRAY), (32, 18)).astype(np.float32)
                kes = onceki is None or np.abs(g - onceki).mean() > KESME
                gecen = 1e9 if son is None else (i - son) / fps
                if kes and gecen > EN_AZ_SN or gecen >= aralik:
                    t = i / fps
                    cv2.putText(s, f"{int(t // 60)}:{t % 60:04.1f}", (3, 12), 0, .4, (0, 255, 255), 1)
                    son = i
                    yield s
                onceki = g
        i += 1


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    T = list(kareler(sys.argv[1], float(sys.argv[3]) if len(sys.argv) > 3 else 1.5))
    for p in range(0, len(T), 80):
        b = T[p:p + 80]
        b += [np.zeros_like(T[0])] * (80 - len(b))
        cv2.imwrite(f"{sys.argv[2]}_{p // 80:02d}.jpg",
                    np.vstack([np.hstack(b[j:j + 8]) for j in range(0, 80, 8)]), [cv2.IMWRITE_JPEG_QUALITY, 93])
    print(len(T), "kare,", -(-len(T) // 80), "tabaka")
