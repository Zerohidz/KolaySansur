"""Tek kare analizi: modelleri çalıştırır, ham skorları döndürür. Karar vermez (bkz. decide.py).

İki parça:
- `segment`: karakter maskeleri + kafalar. Ucuz; videoda her farklı karede çalışır.
- `classify`: rating, sahne etiketleri, karakter etiketleri, booru bölgeleri. Pahalı; örnek
  karelerde çalışır.
Ham skor saklanır ki seviye/eşik değişince modeller yeniden çalışmasın.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
from PIL import Image

from imgutils.detect.booru_yolo import detect_with_booru_yolo
from imgutils.detect.head import detect_heads
from imgutils.metrics import ccip_extract_feature
from imgutils.tagging.wd14 import get_wd14_tags
from imgutils.validate.dbrating import anime_dbrating_score

from .instances import AnimeInsSeg
from . import gpu

gpu.install()

TAGGER = "EVA02_Large"                 # SmilingWolf/wd-eva02-large-tagger-v3
HEAD_MODEL = "head_detect_v2.0_m_yv11"
BOORU_MODEL = "yolov8s_aa11"
TAG_KEEP_THR = 0.1                     # bu skorun altındaki etiketler saklanmaz
CROP_MARGIN = 0.08


@dataclass
class Character:
    box: list[float]                   # x1, y1, x2, y2
    score: float
    mask: np.ndarray                   # (H, W) bool
    heads: list[list[float]] = field(default_factory=list)
    tags: dict[str, float] = field(default_factory=dict)
    booru: list[dict] = field(default_factory=list)   # {"cls", "score", "box"}
    ccip: np.ndarray | None = None     # CCIP kimlik vektörü (768): aynı karakteri sahneler arası tanımak


@dataclass
class SceneScores:
    rating: dict[str, float]
    tags: dict[str, float]


def _rgb(img_bgr: np.ndarray) -> Image.Image:
    return Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))


def _keep(tags: dict) -> dict:
    # Eşiği geçen tüm genel etiketler saklanır (yalnız kural listesindekiler değil): yeni bir kural
    # (ör. 'skirt' + 'long_skirt') eski analizler yeniden çalıştırılmadan denenebilsin.
    return {k: round(float(v), 4) for k, v in tags.items() if v >= TAG_KEEP_THR}


def _overlap(box: list[float], mask: np.ndarray) -> float:
    """Kutunun ne kadarı maskenin içinde (0-1)."""
    x1, y1, x2, y2 = (int(round(v)) for v in box)
    region = mask[max(y1, 0):max(y2, 0), max(x1, 0):max(x2, 0)]
    return float(region.mean()) if region.size else 0.0


class Analyzer:
    @property
    def backend(self):
        from .mod import backend
        return backend("anime")

    def __init__(self, ins_model_dir=None):
        self.ins = AnimeInsSeg(ins_model_dir)

    # ------------------------------------------------------------------ ucuz
    def segment(self, img_bgr: np.ndarray) -> list[Character]:
        return self.segment_ex(img_bgr)[0]

    def segment_ex(self, img_bgr: np.ndarray):
        """(karakterler, zayıf adaylar) — zayıf adaylar kaybolan izleri sürdürmek için."""
        inst, weak = self.ins.detect(img_bgr)
        chars = [Character(box=i.box.tolist(), score=i.score, mask=i.mask) for i in inst]
        self.last_heads = []
        if not chars and (weak is None or not len(weak.scores)):
            return chars, weak
        # Kafa tespiti güçlü karakter olmasa da çalışır: zayıf tespitle sürdürülen izin yüzü açık kalmalı
        # (KNY S3E04 klip 319-459: yakın planda yalnız zayıf iz vardı, kafa hiç aranmadı, yüz karardı)
        self.last_heads = [list(map(float, hb)) for hb, _, _ in detect_heads(_rgb(img_bgr), model_name=HEAD_MODEL)]
        for hb in self.last_heads:
            best, best_ov = None, 0.2       # kafayı en çok örtüştüğü karaktere ata
            for ch in chars:
                ov = _overlap(hb, ch.mask)
                if ov > best_ov:
                    best, best_ov = ch, ov
            if best is not None:
                best.heads.append(hb)
        return chars, weak

    # ------------------------------------------------------------------ pahalı
    def tag(self, img: Image.Image) -> dict[str, float]:
        _, general, _ = get_wd14_tags(img, model_name=TAGGER, general_threshold=TAG_KEEP_THR)
        return _keep(general)

    def character_crop(self, img_bgr: np.ndarray, ch: Character) -> Image.Image:
        """Karakteri beyaz zemine kırp: komşu karakterlerin etiketleri bulaşmasın."""
        h, w = img_bgr.shape[:2]
        x1, y1, x2, y2 = ch.box
        mx, my = (x2 - x1) * CROP_MARGIN, (y2 - y1) * CROP_MARGIN
        x1, y1 = int(max(0, x1 - mx)), int(max(0, y1 - my))
        x2, y2 = int(min(w, x2 + mx)), int(min(h, y2 + my))
        if x2 <= x1 or y2 <= y1:
            # Kutu kare dışında/sıfır alan (Cyberpunk S2E09 çökmesi): görünür bölge yok → boş beyaz
            return Image.new("RGB", (8, 8), "white")
        # Genişletmeyi yalnız kırpım bölgesinde yap (çekirdek yarıçapı 7 px pay): tüm karede
        # yapmakla piksel piksel aynı sonuç, ~10 kat ucuz
        p = 7
        X1, Y1, X2, Y2 = max(0, x1 - p), max(0, y1 - p), min(w, x2 + p), min(h, y2 + p)
        m = cv2.dilate(ch.mask[Y1:Y2, X1:X2].astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
        m = m[y1 - Y1:y2 - Y1, x1 - X1:x2 - X1]
        crop = np.where(m[..., None], img_bgr[y1:y2, x1:x2], 255)
        return _rgb(crop)

    def classify(self, img_bgr: np.ndarray, chars: list[Character], want_ccip: list[bool] | None = None) -> SceneScores:
        """Sahne skorlarını döndürür, karakterlerin tags/booru alanlarını doldurur."""
        pil = _rgb(img_bgr)
        scene = SceneScores(
            rating={k: round(float(v), 4) for k, v in anime_dbrating_score(pil).items()},
            tags=self.tag(pil),
        )
        if chars:
            booru = [{"cls": c, "score": round(float(s), 4), "box": list(map(float, b))}
                     for b, c, s in detect_with_booru_yolo(pil, model_name=BOORU_MODEL, conf_threshold=0.2)
                     if c != "head"]
            for k, ch in enumerate(chars):
                crop = self.character_crop(img_bgr, ch)
                ch.tags = self.tag(crop)
                # Kimlik yüzden/saçtan gelir: kafası görünmeyen kırpımda vektör anlamsız
                want = ch.heads and (want_ccip is None or want_ccip[k])
                ch.ccip = ccip_extract_feature(crop) if want else None
                ch.booru = [b for b in booru if _overlap(b["box"], ch.mask) > 0.3]
        return scene

    def __call__(self, img_bgr: np.ndarray) -> tuple[SceneScores, list[Character]]:
        chars = self.segment(img_bgr)
        return self.classify(img_bgr, chars), chars
