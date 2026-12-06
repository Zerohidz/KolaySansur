"""JoyTag (fancyfeast/joytag, Apache-2.0): danbooru sözlüğüyle eğitilmiş, fotoğrafta da çalışan etiketleyici.

Anime modundaki WD EVA02'nin yerini tutar: kurallar (rules.py) aynı etiket adlarını kullanır. Sözlük
kurallardaki 227 etiketin 203'ünü içeriyor; eksikler nadir kesik/banyo türleri (research/gercek/).
Ön işleme model deposundaki örnekle aynı: beyaz dolguyla kareye tamamla, 448 bicubic, CLIP normalizasyonu.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image

from .. import gpu
from .models import fetch

SIZE = 448
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)


def _prep(img: Image.Image) -> np.ndarray:
    img = img.convert("RGB")
    w, h = img.size
    m = max(w, h)
    pad = Image.new("RGB", (m, m), (255, 255, 255))
    pad.paste(img, ((m - w) // 2, (m - h) // 2))
    if m != SIZE:
        pad = pad.resize((SIZE, SIZE), Image.BICUBIC)
    x = (np.asarray(pad, np.float32) / 255.0 - MEAN) / STD
    return x.transpose(2, 0, 1)


BATCH = 4   # kova 1/4: HotD 1080p 8 GB doluyordu (gpu.run_bucketed)
# Süre toplu boyla doğrusal (RTX 5060: 1/2/3/4 → 15/30/46/62 ms): 2 kırpımı 4'e doldurmak yarısını boşa harcıyordu.
# Sabit dört boy: arena bloğu sınırlı kalır, çıktı örnek başına aynı.
BUCKETS = (1, 2, 3, 4)


class JoyTag:
    def __init__(self):
        path = fetch("joytag")
        self.tags = [l.strip() for l in Path(fetch("joytag_tags")).read_text().splitlines() if l.strip()]
        so = ort.SessionOptions()
        so.log_severity_level = 3
        self.sess = ort.InferenceSession(str(path), so, providers=gpu.providers(str(path)))

    def __call__(self, imgs: list[Image.Image], keep: float = 0.1) -> list[dict[str, float]]:
        if not imgs:
            return []
        # Parça parça: kalabalık karede (The Boys açılışı) tek toplu çağrı dikkat katmanında 8 GB'yi aşıyordu
        logits = np.concatenate([gpu.run_bucketed(self.sess, None, "input", np.stack([_prep(i) for i in imgs[k:k + BATCH]]),
                                                  BUCKETS)[0]
                                 for k in range(0, len(imgs), BATCH)])[:, : len(self.tags)]
        p = 1.0 / (1.0 + np.exp(-logits))
        out = []
        for row in p:
            idx = np.nonzero(row >= keep)[0]
            out.append({self.tags[i]: round(float(row[i]), 4) for i in idx})
        return out
