"""Anahtar kare + yayma (gerçek zamanlı Faz 3, research/gercek-zamanli-2026-11-30.md).

Kişi segmentasyonu (RTMDet-Ins) ve kafa tespiti her karede değil, yalnız anahtar karelerde çalışır. Aradaki kareler
iki uçtaki anahtar karenin sonucundan doldurulur. Ara kare üretilirken iki uç da elde (analiz önden yürür; ekran
modunda 0,5 sn gecikme payı ≈ 12 kare), bu yüzden doldurma GÜVENLİ YÖNLÜ yapılır:

- İki uçta eşleşen kişi: iki maske de hareket yönünde ara konuma kaydırılıp BİRLEŞTİRİLİR, sonra hareketin
  büyüklüğü kadar genişletilir (doğrusal olmayan hareket, kol/bacak savrulması için pay).
- Yalnız ilk uçta olan (çıkan) kişi: sonraki anahtar kareye kadar son maskesiyle kalır.
- Yalnız son uçta olan (giren) kişi: önceki anahtar kareden itibaren maskesiyle örtülür (önden görme payı).

Böylece iki anahtar kareden birinde görünen herkes aradaki tüm karelerde örtülü kalır. Kaçabilecek tek şey iki anahtar
kare arasında girip çıkan (< K kare görünen) kişi; anahtar kare aralığı hareket arttıkça kısalır (secici).

Maskeler çağıranın verdiği çözünürlükte işlenir (analiz küçük maske boyunda: MASK_MAX).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np

# Anahtar kare seçimi: aralık en fazla K_MAX kare; kare farkı (64x36 gri, ortalama mutlak fark) birikimi MOTION_BUDGET'ı
# geçince erken anahtar kare. Değerler tools/kf_sim.py ile yer gerçeğine karşı ayarlandı (bkz. rapor §12).
K_MAX = 4
MOTION_BUDGET = 20.0
# Genişletme yarıçapı (maske pikseli): R_BASE + R_MOT × kayma (maske pikseli) + R_DEF × şekil farkı × boy
R_BASE = 2
R_MOT = 0.5
R_DEF = 0.15
R_MAX = 40
# Kaydırılmış maske IoU'su bunun üstündeyse aynı kişi (çevrimdışı izleyicinin TRACK_IOU'su). Eşleşme iz kimliğini taşır:
# 0.15 + "yakın merkez" yedeği kalabalıkta farklı kişileri aynı ize bağlıyordu; kadın + erkek karışık iz "örneklerin
# çoğu kadın" kuralına takılıp açık kaldı (Ocean's 2 dk kadin: açılma %47, gürültü tabanı %3.5). Eşleşmeyen kişi iki
# uçtan ayrı ayrı örtüldüğü için sıkı eşik kapsamayı düşürmez.
MATCH_IOU = 0.3
MATCH_DIST = None       # sayı verilirse: IoU tutmayanlarda merkez uzaklığı < köşegen × bu ise zayıf eşleşme


@dataclass
class Inst:
    mask: np.ndarray            # (h, w) bool
    box: np.ndarray             # x1, y1, x2, y2 (maske koordinatında)
    score: float = 1.0
    heads: list = field(default_factory=list)   # maske koordinatında kutular
    ref: object = None          # çağıranın nesnesi (ör. tam çözünürlüklü Character)
    # Doldurulmuş karede sınıflama maskesi: yakın uçtaki anahtar kare maskesi, kaydırılmış, GENİŞLETİLMEMİŞ. Karartma
    # genişletilmiş birleşimle (mask) yapılır; kırpım ondan alınınca komşunun gövdesi girip cinsiyet kayıyordu.
    core: np.ndarray | None = None


def _centroid(m: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(m)
    return np.array([xs.mean(), ys.mean()]) if len(xs) else np.zeros(2)


def shift(m: np.ndarray, dx: float, dy: float) -> np.ndarray:
    dx, dy = int(round(dx)), int(round(dy))
    if dx == 0 and dy == 0:
        return m
    h, w = m.shape
    out = np.zeros_like(m)
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    if (ys.stop or h) > (ys.start or 0) and (xs.stop or w) > (xs.start or 0):
        out[yd, xd] = m[ys, xs]
    return out


def _iou(a, b) -> float:
    i = np.count_nonzero(a & b)
    return i / (np.count_nonzero(a | b) + 1e-6)


def _bbox(m: np.ndarray):
    ys, xs = np.nonzero(m.any(1))[0], np.nonzero(m.any(0))[0]
    if not len(ys):
        return None
    return np.array([xs[0], ys[0], xs[-1] + 1, ys[-1] + 1], np.float32)


def match(A: list[Inst], B: list[Inst]) -> tuple[list[tuple[int, int, np.ndarray, float]], list[int], list[int]]:
    """A (önceki anahtar kare) ↔ B (sonraki). Dönüş: [(i, j, kayma d, hizalı IoU)], eşleşmeyen A, eşleşmeyen B."""
    ca = [_centroid(a.mask) for a in A]
    cb = [_centroid(b.mask) for b in B]
    cand = []
    for i, a in enumerate(A):
        for j, b in enumerate(B):
            d = cb[j] - ca[i]
            diag = float(np.hypot(a.box[2] - a.box[0], a.box[3] - a.box[1]))
            if np.hypot(*d) > max(diag, 1.0) * 1.5:
                continue
            v = _iou(shift(a.mask, d[0], d[1]), b.mask)
            if v >= MATCH_IOU:
                cand.append((v, i, j, d))
            elif MATCH_DIST is not None:
                ha, hb = a.box[3] - a.box[1], b.box[3] - b.box[1]
                if np.hypot(*d) < diag * MATCH_DIST and 0.5 < (hb + 1) / (ha + 1) < 2.0:
                    cand.append((v * 0.5, i, j, d))      # zayıf aday: IoU eşleşmelerinden sonra
    cand.sort(key=lambda c: -c[0])
    pairs, ua, ub = [], set(range(len(A))), set(range(len(B)))
    for v, i, j, d in cand:
        if i in ua and j in ub:
            ua.discard(i); ub.discard(j)
            pairs.append((i, j, d, v))
    return pairs, sorted(ua), sorted(ub)


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    if r <= 0:
        return m
    bb = _bbox(m)
    if bb is None:
        return m
    h, w = m.shape
    x1, y1 = max(0, int(bb[0]) - r), max(0, int(bb[1]) - r)
    x2, y2 = min(w, int(bb[2]) + r), min(h, int(bb[3]) + r)
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
    out = np.zeros_like(m)
    out[y1:y2, x1:x2] = cv2.dilate(m[y1:y2, x1:x2].astype(np.uint8), k).astype(bool)
    return out


@dataclass
class Plan:
    """İki anahtar kare arası doldurma planı (eşleşme bir kez hesaplanır, her ara kare için kullanılır)."""
    A: list[Inst]
    B: list[Inst]
    pairs: list
    only_a: list[int]
    only_b: list[int]


def plan(A: list[Inst], B: list[Inst]) -> Plan:
    pairs, ua, ub = match(A, B)
    return Plan(A, B, pairs, ua, ub)


def radius(d: np.ndarray, iou_aligned: float, box) -> int:
    size = float(max(box[2] - box[0], box[3] - box[1]))
    r = R_BASE + R_MOT * float(np.hypot(*d)) + R_DEF * (1.0 - iou_aligned) * size
    return int(min(R_MAX, round(r)))


def fill(p: Plan, alpha: float, ga=(0.0, 0.0), gb=(0.0, 0.0)) -> list[tuple[Inst, str, int | None, int | None]]:
    """alpha ∈ (0, 1): ara karenin iki anahtar kare arasındaki konumu. Dönüş: [(Inst, kaynak, a indeksi, b indeksi)];
    kaynak 'ab' (eşleşen), 'a' (çıkan), 'b' (giren). Kafalar yakın uçtaki anahtar kareden kaydırılarak gelir.
    ga: önceki anahtar kareden bu kareye genel (kamera) kayması, gb: bu kareden sonraki anahtar kareye (maske pikseli).
    Eşleşmeyen kişi kamera hareketiyle taşınır: hızlı kaydırmada kadrajdan çıkan kişi eski yerinde kalıyordu (Snatch
    50:00 klibi 1535-1537, kapsama %13-25)."""
    out = []
    ga, gb = np.asarray(ga, float), np.asarray(gb, float)
    for i, j, d, v in p.pairs:
        a, b = p.A[i], p.B[j]
        m = shift(a.mask, alpha * d[0], alpha * d[1]) | shift(b.mask, -(1 - alpha) * d[0], -(1 - alpha) * d[1])
        m = _dilate(m, radius(d, v, b.box))
        bb = _bbox(m)
        if bb is None:
            continue
        if alpha <= 0.5:
            heads = [np.asarray(h, np.float32) + np.tile(alpha * d, 2) for h in a.heads]
            core = shift(a.mask, alpha * d[0], alpha * d[1])
        else:
            heads = [np.asarray(h, np.float32) - np.tile((1 - alpha) * d, 2) for h in b.heads]
            core = shift(b.mask, -(1 - alpha) * d[0], -(1 - alpha) * d[1])
        out.append((Inst(m, bb, min(a.score, b.score), heads, None, core), "ab", i, j))
    for i in p.only_a:
        a = p.A[i]
        core = shift(a.mask, ga[0], ga[1])
        m = _dilate(core, radius(ga, 1.0, (0, 0, 0, 0)))
        bb = _bbox(m)
        if bb is not None:
            out.append((Inst(m, bb, a.score, [np.asarray(h, np.float32) + np.tile(ga, 2) for h in a.heads], None,
                             core), "a", i, None))
    for j in p.only_b:
        b = p.B[j]
        core = shift(b.mask, -gb[0], -gb[1])
        m = _dilate(core, radius(gb, 1.0, (0, 0, 0, 0)))
        bb = _bbox(m)
        if bb is not None:
            out.append((Inst(m, bb, b.score, [np.asarray(h, np.float32) - np.tile(gb, 2) for h in b.heads], None,
                             core), "b", None, j))
    return out


def global_shift(prev_gray: np.ndarray, gray: np.ndarray) -> tuple[float, float]:
    """İki küçük gri kare arası genel kayma (faz korelasyonu, alt piksel), girdi pikseli. Güven düşükse (0, 0)."""
    if prev_gray is None:
        return 0.0, 0.0
    a, b = prev_gray.astype(np.float32), gray.astype(np.float32)
    win = _hann(a.shape)
    (dx, dy), resp = cv2.phaseCorrelate(a, b, win)
    return (float(dx), float(dy)) if resp >= 0.1 else (0.0, 0.0)


_HANN: dict = {}


def _hann(shape):
    if shape not in _HANN:
        _HANN[shape] = cv2.createHanningWindow((shape[1], shape[0]), cv2.CV_32F)
    return _HANN[shape]


class Selector:
    """Akan karelerde anahtar kare kararı: aralık K_MAX'a ulaşınca, hareket bütçesi aşılınca ya da çekim değişince."""

    def __init__(self, k_max: int = K_MAX, budget: float = MOTION_BUDGET):
        self.k_max, self.budget = k_max, budget
        self.since, self.acc = 0, 0.0

    def push(self, diff: float, new_shot: bool) -> bool:
        """Bu kare anahtar kare mi? (diff: önceki kareye göre 64x36 gri fark; ilk karede new_shot=True)."""
        self.since += 1
        self.acc += diff
        if new_shot or self.since >= self.k_max or self.acc >= self.budget:
            self.since, self.acc = 0, 0.0
            return True
        return False
