"""ONNX oturumlarının çalıştırma ayarı: hangi model TensorRT fp16 ile, hangisi düz CUDA ile çalışır.

Ölçüm (RTX 4070 Laptop, MHA S6E5 klibi, model başına tek çağrı):
  etiket (EVA02-L)  CUDA 83 ms  → TRT fp16 18 ms
  inceltme (ISNet)  CUDA 30 ms  → TRT fp16 25 ms
  tespit (RTMDet)   CUDA 21 ms  → TRT fp16 11 ms
  kafa (YOLO)       CUDA 15 ms  → TRT fp16  6 ms
TRT fp32 kazanç getirmedi (bazı modellerde daha yavaş), o yüzden seçenek yalnız fp16.
fp16 çıktıyı biraz oynatır; hangi modelin açılacağı KS_FP16 ile seçilir ve kararlara etkisi
tools/fp16_ab.py ile eski ayarla karşılaştırılarak doğrulanır.

KS_FP16: virgüllü anahtar listesi (etiket, inceltme, tespit, kafa, booru, ccip, rating), "hepsi" ya da boş
(boş = hepsi CUDA). Tanımlı değilse DEFAULT geçerli.
"""
from __future__ import annotations

import ctypes
import os
from pathlib import Path

import onnxruntime as ort

# anahtar → model dosya yolunda geçen parça. İlk eşleşen anahtar geçerli: gerçek mod kafası (real_head_detection/
# head_detect_v0...) anime "kafa" anahtarından önce gelmeli.
MODELS = {
    # Gerçek mod (2026-12-04, RTX 5060 tek model ölçümü CUDA → TRT fp16, research/gercek-zamanli-2026-11-30.md §3).
    # JoyTag ve SigLIP2 TRT fp16'da BOZUK (gerçek karelerde çıktı göreli hatası %29 / %21, layernorm fp32 ile bile;
    # tam A/B: kadin seviyesinde karartmanın %47'si açıldı): listede yoklar, CUDA fp32'de kalırlar.
    "g_puan": "freepik_nsfw",             # 14.8 → 5.4 ms; layernorm fp32 olmadan hata %27, ile %0.2
    "g_kafa": "real_head_detection",      # 10.4 → 4.7
    "g_yuz": "isf_det_10g",               # 8.7 → 5.2
    "g_kimlik": "isf_w600k",              # 9.4 → 5.0
    "g_yas": "isf_genderage",             # 1.8 → 0.7
    # NudeNet (1.0×), BiSeNet (1.2×) ve RTMDet (TRT'de derlenmiyor) listede yok: kazanç yok
    "etiket": "wd-eva02",
    "inceltme": "mask_refiner",
    "tespit": "anime_segmentor",
    "kafa": "head_detect",
    "booru": "yolov8s_aa11",
    "ccip": "ccip",
    "rating": "dbrating",
    # Gerçek mod (3 Ara: TRT fp16 henüz ölçülmedi; yalnız KS_FP16 ile açık, A/B: tools/fp16_ab.py mantığı)
    "joytag": "joytag.onnx",
    "kisi": "rtmdet_ins_m_person",
    "nudenet": "nudenet_640m",
    "freepik": "freepik_nsfw",
    "yuz": "isf_det_10g",
    "arcface": "isf_w600k_r50",
    "yuzparse": "faceparse_bisenet",
    "siglip": "siglip2_so400m",
}
GERCEK = {"joytag", "kisi", "nudenet", "freepik", "yuz", "arcface", "yuzparse", "siglip"}
CACHE = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "kolaysansur" / "trt"


# Varsayılan: yalnız etiket modeli. MHA ve CSM kliplerinde render çıktısı eski ayarla piksel piksel aynı
# çıktı (tools/fp16_ab.py), analiz 1.3-2.2 kat hızlandı. Maske üreten modeller (tespit, inceltme) fp16'da
# kenarı birkaç piksel oynatıyor; tam bölüm doğrulaması (tools/fp16_full.py) bitmeden varsayılana alınmaz.
DEFAULT = "etiket"


def _wanted() -> set[str]:
    raw = os.environ.get("KS_FP16", DEFAULT).strip()
    if raw == "hepsi":
        return set(MODELS)
    return {k.strip() for k in raw.split(",") if k.strip()}


FP16 = _wanted()
_trt_ok: bool | None = None
_dll_dir = None


def _load_trt() -> bool:
    """pip'le gelen TensorRT kütüphanelerini yükler (CUDA kütüphaneleri önceden yüklenmiş olmalı)."""
    global _trt_ok
    if _trt_ok is None:
        try:
            import tensorrt_libs
            d = Path(tensorrt_libs.__file__).parent
            if os.name == "nt":
                # Windows tekerleği DLL'leri farklı adla getiriyor; ORT'nin TensorRT sağlayıcısı da onları bu klasörde
                # bulabilmeli (os.add_dll_directory, tutamaç süreç boyunca açık kalmalı)
                global _dll_dir
                _dll_dir = os.add_dll_directory(str(d))
                names = ("nvinfer_10.dll", "nvinfer_plugin_10.dll", "nvonnxparser_10.dll")
            else:
                names = ("libnvinfer.so.10", "libnvinfer_plugin.so.10", "libnvonnxparser.so.10")
            for f in names:
                ctypes.CDLL(str(d / f), mode=getattr(ctypes, "RTLD_GLOBAL", 0))
            _trt_ok = "TensorrtExecutionProvider" in ort.get_available_providers()
        except Exception:
            _trt_ok = False
    return _trt_ok


def providers(model_path: str) -> list:
    # Arena istendiği kadar büyür (varsayılan: iki katına). Gerçek modda 10+ oturum 8 GB'yi dolduruyor, sonradan
    # yüklenen yüz modeli cublasCreate'te düşüyordu (The Boys 1080p, 2026-11-27). Çıktıyı değiştirmez.
    cuda = {"arena_extend_strategy": "kSameAsRequested", "cudnn_conv_use_max_workspace": "0"}
    # Oturum başına arena tavanı (MB). Masaüstü de aynı 8 GB NVIDIA kartta çiziliyor: korpus analizi 7 GB'a çıkınca
    # terminal/menü açılamadı (2026-11-27 21:30). ks-gpu.service KS_GPU_ARENA_MB verir; elle analizde yok (sınırsız).
    if os.environ.get("KS_GPU_ARENA_MB"):
        cuda["gpu_mem_limit"] = str(int(float(os.environ["KS_GPU_ARENA_MB"]) * 1024 * 1024))
    base = [("CUDAExecutionProvider", cuda) if p == "CUDAExecutionProvider" else p
            for p in ("CUDAExecutionProvider", "CPUExecutionProvider") if p in ort.get_available_providers()]
    key = next((k for k, part in MODELS.items() if part in str(model_path)), None)
    if key in FP16 and _load_trt():
        CACHE.mkdir(parents=True, exist_ok=True)
        trt = ("TensorrtExecutionProvider", {
            "trt_fp16_enable": True,
            # Transformerlarda layernorm fp16'da taşıyor (TRT uyarısı; Freepik çıktısı %27 sapıyordu): fp32'de kalır
            "trt_layer_norm_fp32_fallback": True,
            "trt_engine_cache_enable": True, "trt_engine_cache_path": str(CACHE),
            "trt_timing_cache_enable": True, "trt_timing_cache_path": str(CACHE),
        })
        if key in GERCEK:
            # LayerNorm Pow/Reduce fp32'de (ViT tabanlı JoyTag/SigLIP fp16 doğruluğu; ORT TRT EP belgesi). Anime
            # anahtarlarına uygulanmaz: doğrulanmış etiket motoru (MHA/CSM A/B) ve önbelleği değişmesin.
            trt[1]["trt_layer_norm_fp32_fallback"] = True
            # rtmdet son işlemindeki TopK, TensorRT sınırını (K ≤ 3840) aşıyor → motor kurulmuyordu (fp16 A/B 3 Ara).
            # TopK CUDA EP'de kalır.
            trt[1]["trt_op_types_to_exclude"] = "TopK"
        return [trt] + base
    return base


_SURE: dict[str, list] = {}


def _zaman_kur() -> None:
    """KS_MODEL_ZAMAN=1: her ONNX oturumunun run() süresini model dosyası adına göre biriktirir, çıkışta stderr'e yazar
    (gerçek mod analizinde hangi model ne kadar sürüyor; GPU çağrısı senkron döndüğü için duvar süresi GPU süresidir)."""
    import atexit
    import sys
    import time
    if getattr(ort.InferenceSession, "_ks_zaman", False):
        return
    asil_init, asil_run = ort.InferenceSession.__init__, ort.InferenceSession.run

    def init(self, path_or_bytes, *a, **k):
        self._ks_ad = Path(str(path_or_bytes)).name if isinstance(path_or_bytes, (str, Path)) else "bellek"
        asil_init(self, path_or_bytes, *a, **k)

    def run(self, *a, **k):
        t = time.perf_counter()
        try:
            return asil_run(self, *a, **k)
        finally:
            d = time.perf_counter() - t
            x = _SURE.setdefault(getattr(self, "_ks_ad", "?"), [0, 0.0, 0.0])
            x[0] += 1
            x[1] += d
            x[2] = max(x[2], d)     # en uzun tek çağrı: TRT profil dışı şekilde motoru yeniden derler, burada görünür

    def yaz():
        top = sum(v[1] for v in _SURE.values()) or 1.0
        for ad, (n, sn, mx) in sorted(_SURE.items(), key=lambda kv: -kv[1][1]):
            print(f"MODEL_ZAMAN {ad:40s} {n:7d} çağrı {sn:8.1f} sn  {1000 * sn / max(n, 1):7.1f} ms/çağrı  "
                  f"en uzun {mx:6.2f} sn  %{100 * sn / top:4.1f}", file=sys.stderr)

    ort.InferenceSession.__init__, ort.InferenceSession.run = init, run
    ort.InferenceSession._ks_zaman = True
    atexit.register(yaz)


if os.environ.get("KS_MODEL_ZAMAN") == "1":
    _zaman_kur()


def install() -> None:
    """imgutils'in oturum açıcısını bizim seçimimize yönlendir."""
    try:
        from imgutils.utils import onnxruntime as iu
    except Exception:
        return

    def _open(ckpt: str, provider: str, use_cpu: bool = True):
        opts = ort.SessionOptions()
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.log_severity_level = 3
        return ort.InferenceSession(ckpt, opts, providers=providers(ckpt))

    iu._open_onnx_model = _open


def run_bucketed(sess, outputs, name: str, x, buckets=(1, 4, 8, 16)):
    """Toplu girdiyi en yakın kova boyuna sıfırla doldurup çalıştırır, ilk n çıktıyı döndürür. Her yeni toplu boyut ORT
    arenasında ayrı blok açıyor ve geri verilmiyordu; değişen kırpım sayılarıyla 8 GB doluyordu (HotD 1080p, ~900.
    karede cuBLAS/cuDNN düşüşü, 2026-11-27). Örnekler birbirinden bağımsız, sonuç değişmez."""
    import numpy as np
    n = len(x)
    b = next((k for k in buckets if k >= n), n)
    if b > n:
        x = np.concatenate([x, np.zeros((b - n,) + x.shape[1:], x.dtype)])
    return [o[:n] for o in sess.run(outputs, {name: x})]
