"""Gerçek mod model dosyaları: nereden indirileceği. İlk kullanımda models/gercek/ altına indirilir."""
from __future__ import annotations

import os
import urllib.request
from pathlib import Path

DIR = Path(os.environ.get("KS_GERCEK_MODELS", Path(__file__).resolve().parents[2] / "models" / "gercek"))

# ad → (dosya adı, indirme adresi)
FILES = {
    # Bedenden cinsiyet (sırttan da): SigLIP2 so400m görüntü kodlayıcı, sıfır atış (gercek/gender.py)
    "siglip2_vision": ("siglip2_so400m_vision_fp16.onnx",
                       "https://huggingface.co/onnx-community/siglip2-so400m-patch14-224-ONNX/resolve/main/onnx/vision_model_fp16.onnx"),
    "joytag": ("joytag.onnx", "https://huggingface.co/fancyfeast/joytag/resolve/main/model.onnx"),
    "joytag_tags": ("joytag_top_tags.txt", "https://huggingface.co/fancyfeast/joytag/resolve/main/top_tags.txt"),
    "rtmdet_person": ("rtmdet_ins_m_person.onnx",
                      "https://huggingface.co/tori29umai/rtmdet-ins-onnx-person-masks/resolve/main/models/m/rtmdet-ins_m_640x640.onnx"),
    "nudenet": ("nudenet_640m.onnx", "https://github.com/notAI-tech/NudeNet/releases/download/v3.4-weights/640m.onnx"),
    "freepik": ("freepik_nsfw_fp16.onnx",
                "https://huggingface.co/sitatech/freepik_nsfw_detector_onnx/resolve/main/onnx/model_fp16.onnx"),
    "scrfd": ("isf_det_10g.onnx", "https://huggingface.co/deepghs/insightface/resolve/main/buffalo_l/det_10g.onnx"),
    "arcface": ("isf_w600k_r50.onnx", "https://huggingface.co/deepghs/insightface/resolve/main/buffalo_l/w600k_r50.onnx"),
    "genderage": ("isf_genderage.onnx", "https://huggingface.co/deepghs/insightface/resolve/main/buffalo_l/genderage.onnx"),
    # avret şeridi (gercek/avret.py): giysi ayrıştırma SegFormer-B2 (mattmdjaga/segformer_b2_clothes, ATR veri seti;
    # Xenova ONNX dönüşümü). Poz modeli rtmo_m_body7_640.onnx elle indirilir (mmpose zip içinden end2end.onnx).
    "giysi": ("segformer_b2_clothes.onnx", "https://huggingface.co/Xenova/segformer_b2_clothes/resolve/main/onnx/model.onnx"),
    # yüz bölütleme: BiSeNet ResNet18, CelebAMask-HQ 19 sınıf (yakhyo/face-parsing, kod MIT; veri seti
    # CelebAMask-HQ "non-commercial research" — insightface modelleriyle aynı kısıt)
    "faceparse": ("faceparse_bisenet_r18.onnx",
                  "https://github.com/yakhyo/face-parsing/releases/download/weights/resnet18.onnx"),
    # çekim sınırı: TransNetV2 (Souček & Lokoč 2020, MIT), elya5 ONNX dönüşümü (gercek/transnet.py)
    "transnet": ("transnetv2.onnx", "https://huggingface.co/elya5/transnetv2/resolve/main/transnetv2.onnx"),
}


def fetch(name: str) -> Path:
    fn, url = FILES[name]
    p = DIR / fn
    if not p.exists():
        DIR.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".part")
        print(f"  model indiriliyor: {fn}", flush=True)
        # GitHub release adresi tarayıcısız istemcide HTML dönebiliyor: içerik denetlenir. Giriş sayfası birkaç boş
        # satırla başlıyor (2026-11-29, NudeNet): baştaki boşluk kırpılmazsa denetim kaçırıp sayfayı model diye saklıyordu.
        urllib.request.urlretrieve(url, tmp)
        with open(tmp, "rb") as f:
            head = f.read(512).lstrip().lower()
        if head.startswith((b"<!doctype", b"<html")):
            tmp.unlink()
            raise RuntimeError(f"{fn} indirilemedi ({url}); elle indirip {DIR}/ altına koyun")
        tmp.replace(p)
    return p
