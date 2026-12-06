"""Bedenden cinsiyet: SigLIP2-so400m sıfır atış (kişi kırpımı → kadın skoru).

Yüz görünmeyen kişide (arkadan, yandan, kısmi) JoyTag'in 1girl/1boy'u güvenilmez: Mentalist klibinde
gözle etiketlenmiş yüzsüz kırpımlarda (254 kadın, 373 erkek) JoyTag kuralı kadınların %15'ini kaçırıp
erkeklerin yalnız %49'unu tanıyordu. SigLIP2-so400m, eşik 0'da: kadın kaçırma %0, erkek doğru %88; iz
düzeyinde erkek izlerinin tamamı doğru (2026-11-26 ölçümü; yaya nitelik modelleri PETA BEiT / Awiros ve
CLIP L/14 daha kötüydü). Zor olan: uzun saçlı erkek → kadın (güvenli yönde hata).

skor = cos(görüntü, kadın cümleleri ort.) − cos(görüntü, erkek cümleleri ort.); ≥ 0 → kadın. Ölçek ~0.09.
Metin gömmeleri önceden hesaplandı (siglip2_cinsiyet_metin.npz, 6 cümle/sınıf: 'a photo of a woman seen from
behind' ...); çalışma anında metin modeli gerekmez.
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .. import gpu
from .models import fetch

CROP_MARGIN = 0.08
# run_bucketed kovaları 1/2/4/8: süre toplu boyla doğrusal (1/2/4/8 → 12/19/37/83 ms), 2 kırpımı 4'e doldurmak boşa
KADIN_ESIK = -0.0009   # ham skor; ölçümdeki "eşik 0" (yüzlü kümede iki sınıf medyanının ortası)
TEXT = Path(__file__).with_name("siglip2_cinsiyet_metin.npz")
# Kafası hiç görülmeyen iz için (gercek/prep.py): aynı görüntü gömmesinden iki skor daha.
# kisi: max(kişi cümleleri) − max(kişi-değil: el, nesne, bulanık arka plan, ağaç, kâğıt, kamera, camda yansıma,
# duvar, kol). Mentalist'te 422 kafasız izde eller/kamera/çiçek −0.01'in altında, kişiler üstünde.
# sirt: arkadan kadın cümleleri (uzun saç, at kuyruğu, kadın sırtı/omzu) − erkek (kısa saç, erkek sırtı, ceket).
# Genel kadın skoru yalnız saç görünen kırpımda yanılıyor (arkadan uzun sarı saç −0.016); sirt bunu düzeltiyor.
# uzuv_skor: max("a photo of a hand / an arm / legs"); uzuv_kadin: kadın eli/kolu/bacağı (oje, yüzük) − erkek
# (kıllı el, saat, pantolonlu bacak). cocuk_skor: çocuk cümleleri − yetişkin; genderage yaşı çocukta işe yaramıyor
# (GoT Bran/Arya 24-34 yaş dedi), SigLIP Rickon/Bran/Arya +0.012..+0.045, yetişkinler ≤ −0.035. el_skor: "el" − max("kol", "bacak"); > 0 → kırpım ağırlıkla el. Mentalist 5:04 kadının yüzüklü elleri +0.041; polis/muhabir kolları −0.05..−0.01.
TEXT2 = Path(__file__).with_name("siglip2_kisi_sirt_metin.npz")


def crop_box(box, w: int, h: int, margin: float = CROP_MARGIN):
    x1, y1, x2, y2 = box
    mx, my = (x2 - x1) * margin, (y2 - y1) * margin
    return (int(max(0, x1 - mx)), int(max(0, y1 - my)), int(min(w, x2 + mx)), int(min(h, y2 + my)))


class BodyGender:
    def __init__(self):
        import onnxruntime as ort
        from .. import gpu
        provs = [("CUDAExecutionProvider", {"cudnn_conv_algo_search": "HEURISTIC", "arena_extend_strategy": "kSameAsRequested",
                  "cudnn_conv_use_max_workspace": "0"}),
                 "CPUExecutionProvider"]   # arena: gpu.providers ile aynı (8 GB dolunca yüz modeli düşüyordu, HotD)
        provs = [p for p in provs if (p[0] if isinstance(p, tuple) else p) in ort.get_available_providers()]
        # TensorRT fp16 yok: SigLIP2 çıktısı fp16'da %21 sapıyor, skor ölçeği ~0.09 (gpu.py notu)
        self.sess = ort.InferenceSession(str(fetch("siglip2_vision")), providers=provs)
        t = np.load(TEXT)
        self.w = (t["woman"] - t["man"]).astype(np.float32)
        t2 = np.load(TEXT2)
        self.person, self.nonperson = t2["person"], t2["nonperson"]
        self.w_sirt = (t2["sirt_woman"] - t2["sirt_man"]).astype(np.float32)
        self.limb = t2["limb"]
        self.w_uzuv = (t2["uzuv_woman"] - t2["uzuv_man"]).astype(np.float32)
        self.w_cocuk = t2["cocuk"].astype(np.float32)

    @staticmethod
    def _prep(crop_bgr: np.ndarray) -> np.ndarray:
        # Ölçümdeki gibi: RGB, oranı korumadan 224×224 BICUBIC, (x/255 − 0.5)/0.5
        from PIL import Image
        im = Image.fromarray(cv2.cvtColor(crop_bgr, cv2.COLOR_BGR2RGB)).resize((224, 224), Image.BICUBIC)
        x = np.asarray(im, np.float32) / 255.0
        return ((x - 0.5) / 0.5).transpose(2, 0, 1)

    def scores(self, crops_bgr: list[np.ndarray], batch: int = 8) -> list[dict]:
        """Kırpım başına {kadin_skor, kisi_skor, sirt_skor, uzuv_skor, uzuv_kadin}."""
        out = []
        for i in range(0, len(crops_bgr), batch):
            x = np.stack([self._prep(c) for c in crops_bgr[i:i + batch]])
            e = gpu.run_bucketed(self.sess, ["pooler_output"], "pixel_values", x, (1, 2, 4, 8))[0].astype(np.float32)
            e /= np.linalg.norm(e, axis=1, keepdims=True) + 1e-9
            kisi = (e @ self.person.T).max(1) - (e @ self.nonperson.T).max(1)
            ls = e @ self.limb.T                      # [el, kol, bacak]
            uzuv, el = ls.max(1), ls[:, 0] - ls[:, 1:].max(1)
            out += [{"kadin_skor": round(float(a), 4), "kisi_skor": round(float(b), 4), "sirt_skor": round(float(c), 4),
                     "uzuv_skor": round(float(d), 4), "uzuv_kadin": round(float(f), 4), "el_skor": round(float(g), 4),
                     "cocuk_skor": round(float(h), 4)}
                    for a, b, c, d, f, g, h in zip(e @ self.w, kisi, e @ self.w_sirt, uzuv, e @ self.w_uzuv, el,
                                                   e @ self.w_cocuk)]
        return out

    def embed(self, crops_bgr: list[np.ndarray], batch: int = 8) -> np.ndarray:
        """Kırpım başına birim SigLIP2 görüntü gömmesi [n, d] (tools/gercek_gomme.py: karşılıklı çekim eşleşmesi)."""
        out = []
        for i in range(0, len(crops_bgr), batch):
            x = np.stack([self._prep(c) for c in crops_bgr[i:i + batch]])
            e = gpu.run_bucketed(self.sess, ["pooler_output"], "pixel_values", x, (1, 2, 4, 8))[0].astype(np.float32)
            out.append(e / (np.linalg.norm(e, axis=1, keepdims=True) + 1e-9))
        return np.concatenate(out) if out else np.zeros((0, 1), np.float32)

    def __call__(self, img_bgr: np.ndarray, boxes) -> list[dict]:
        h, w = img_bgr.shape[:2]
        crops = []
        for b in boxes:
            x1, y1, x2, y2 = crop_box(b, w, h)
            crops.append(img_bgr[y1:max(y2, y1 + 2), x1:max(x2, x1 + 2)])
        return self.scores(crops) if crops else []
