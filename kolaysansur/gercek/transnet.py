"""Çekim sınırı: TransNetV2 (Souček & Lokoč 2020, arXiv:2008.04838, MIT; ONNX: elya5/transnetv2).

Neden (2026-11-27, research/gercek/sahne-ve-onceki-isler.md §3): kare farkı kuralı (video._segment_stream) hızlı
kamera hareketinde/odak kaymasında/önden geçen nesnede sahte kesme üretiyor (Mentalist klip 8 dk: 12 sahte sınır,
çoğu art arda tek karelik "çekim" dizisi; her kesme izleri sıfırlıyor) ve yavaş geçişi (dissolve) ve bazı gerçek
kesmeleri kaçırıyordu (Spartacus klip 186: 135.0 sn, 14.7 sn, 28.5 sn). TransNetV2 iki klipte de elle bakılan
farkların hemen hepsinde doğruydu.

Giriş 48×27 RGB (0-255), 100 karelik pencere, 50 kare kayar, her pencerenin ortadaki 50 karesi tutulur.
Çıkış (sigmoid'li): tek = kare başına kesme olasılığı, gecis = geçiş içi olasılık.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

ESIK = 0.5


def _kareler(src: str) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(src), "-map", "0:v:0", "-fps_mode", "passthrough",
                          "-vf", "scale=48:27", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, 27, 48, 3)


def tahmin(fr: np.ndarray, sess) -> tuple[np.ndarray, np.ndarray]:
    n = len(fr)
    son = 25 + 50 - (n % 50 if n % 50 else 50)
    v = np.concatenate([np.repeat(fr[:1], 25, 0), fr, np.repeat(fr[-1:], son, 0)]).astype(np.float32)
    tek, gec = [], []
    for i in range(0, len(v) - 50, 50):
        o1, o2 = sess.run(None, {"input": v[None, i:i + 100]})
        tek.append(o1[0, 25:75, 0])
        gec.append(o2[0, 25:75, 0])
    return np.concatenate(tek)[:n], np.concatenate(gec)[:n]


def olasilik(src: str | Path, work: str | Path | None = None, gpu: bool = True) -> np.ndarray:
    """Kare başına kesme olasılığı; work verilirse work/transnet.npz önbelleği.

    GPU (2026-12-04): CPU'da pencere başına 584 ms (2 dk klipte 34 sn, analizin %7'si), GPU'da ~9 ms. 2026-11-27'de
    CPU'ya alınmıştı (A Beautiful Life klip 2771 RTMDet OOM): oturum artık arenayı istenen kadar büyütüyor
    (kSameAsRequested), iş bitince kapanıyor; bellek hatasında CPU'ya düşer."""
    if work is not None:
        p = Path(work) / "transnet.npz"
        if p.exists():
            return np.load(p)["tek"]
    import onnxruntime as ort
    from .models import fetch
    prov = ["CPUExecutionProvider"]
    if gpu and "CUDAExecutionProvider" in ort.get_available_providers():
        prov = [("CUDAExecutionProvider", {"arena_extend_strategy": "kSameAsRequested",
                                           "cudnn_conv_use_max_workspace": "0"})] + prov
    so = ort.SessionOptions()
    so.log_severity_level = 3
    so.intra_op_num_threads = 4
    kareler = _kareler(str(src))
    try:
        sess = ort.InferenceSession(str(fetch("transnet")), so, providers=prov)
        tek, gec = tahmin(kareler, sess)
    except Exception as e:
        if "alloc" not in str(e).lower() or len(prov) == 1:
            raise
        sess = ort.InferenceSession(str(fetch("transnet")), so, providers=["CPUExecutionProvider"])
        tek, gec = tahmin(kareler, sess)
    del sess
    if work is not None:
        np.savez(Path(work) / "transnet.npz", tek=tek, gecis=gec)
    return tek


def cekimler(p: np.ndarray, esik: float = ESIK) -> list[list[int]]:
    """Orijinal predictions_to_scenes: eşik üstü kareler sınır, aralarındaki koşular çekim."""
    t = (p > esik).astype(np.uint8)
    sc, start, tp = [], 0, 0
    for i, x in enumerate(t):
        if tp == 1 and x == 0:
            start = i
        if tp == 0 and x == 1 and i != 0:
            sc.append([start, i])
        tp = x
    if t[-1] == 0:
        sc.append([start, len(t) - 1])
    return sc
