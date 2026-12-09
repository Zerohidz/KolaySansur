"""Maske yayma ile karartma doldurma (DEVA tarzı birleştirme, Cutie ONNX).

Kare başı segmenter karakteri bazen bölüyor, bazen bir iki kare kaçırıyor (bacak bir anlığına açılıyor,
geniş planda Daki hiç bulunamıyor). İşaretli her karakter grubu (iz + parçaları) için sahne içinde
iyi bir maskeden başlayıp video nesne takibiyle (Cutie) maske kareden kareye taşınır ve dedektörle
birleştirilir:
    dedektör var, IoU(D, P) >= MATCH_IOU → P eklenir      (bölünen / eksik parçayı doldurur)
    dedektör var, uyuşmuyor             → P eklenmez     (P başka karaktere kaymış olabilir)
    dedektör yok                         → P eklenir, ancak güven >= PROP_CONF, alan <= AREA_MAX ×
                                           en yakın tespitler ve yakın karelerin kafaları düşülerek
Her durumda P, en yakın tespit maskelerinin CLIP_PX genişletilmişiyle kırpılır (arka plana, altyazıya
sızma). Ölçüm (KNY odak klibi, orta): açılma 1.49% → 1.07%, taşma 1.83% → 1.36% (tools/eval_prop.py).
Sonuç seviye bazında work/prop_<seviye>.pkl'de önbelleklenir.
"""
from __future__ import annotations

import hashlib
import json
import pickle
import sys
import time
import zlib
from collections import defaultdict
from pathlib import Path

import cv2
import numpy as np

CHUNK = 60          # uzun sahnede her bu kadar tespitli karede bir başlangıç (çapa) karesi
SPAN_PAD = 24       # grubun ilk/son tespitinden bu kadar benzersiz kare öteye de yay (8 iken Haikyuu S4E9
                    # 16:55 kızın son ~1 sn'si dedektörsüz kalıp açılıyordu)
MATCH_IOU = 0.5
PROP_CONF = 0.8     # Cutie: sağlam izde 0.94+, kayıpta < 0.6
AREA_MAX = 1.3
HEAD_PAD = 0.3
OTHER_SAME = 0.5   # p, işaretsiz izin maskesinin en az bu kadarını kaplıyorsa aynı kişidir
FILL_IS = int(__import__("os").environ.get("KS_FILL_IS", "8"))   # fill_masks thread sayısı
CLIP_PX = 30        # küçük maske (960x540) pikseli


class Packed(dict):
    """kare → bool maske, bellekte packbits ile 8× sıkıştırılmış (tam bölümde ~5000 işaretli kare
    × 960x540 bool ayrı ayrı ~2.5 GB tutuyordu; Haikyuu S4E9 render'ı bellek yetmeyince öldürüldü)."""

    def __init__(self, shape):
        super().__init__()
        self.shape = shape

    # packbits üstüne zlib: maskelerin çoğu boş, 10-50× daha küçülür. Gerçek modda 'kadin' seviyesi neredeyse her
    # kadını her karede işaretliyor; yalnız packbits'le GoT S01E01 render'ı yaymada 16 GB'ı aşıp oomd'ye gitti
    # (2026-11-26). Eski önbellekte (prop_groups.pkl) değerler düz packbits dizisi: ikisi de okunur.

    def __setitem__(self, k, m):
        super().__setitem__(k, zlib.compress(np.packbits(m).tobytes(), 1))

    def raw(self, k) -> bytes:
        """packbits baytları (önbellek anahtarı biçimden bağımsız kalsın)."""
        v = super().__getitem__(k)
        return zlib.decompress(v) if isinstance(v, bytes) else v.tobytes()

    def __getitem__(self, k):
        bits = np.frombuffer(self.raw(k), np.uint8)
        return np.unpackbits(bits)[:self.shape[0] * self.shape[1]].reshape(self.shape).astype(bool)

    def get(self, k, default=None):
        return self[k] if k in self else default


def _iou(a, b):
    u = (a | b).sum()
    return (a & b).sum() / u if u else 0.0


def _group_of(flagged: dict) -> dict:
    return {t: (v["reasons"][0].split(":")[1] if v.get("fragment") else t) for t, v in flagged.items()}


def groups_per_shot(analysis: dict, flagged: dict, masks, shots_keep=None) -> dict:
    """(sahne, grup) → {benzersiz kare: dedektör maskesi (küçük, bool)}. shots_keep: yalnız bu çekimler
    (odak render'da bölümün tüm maskelerini okumak sahne başına ~20 sn sürüyordu)."""
    group = _group_of(flagged)
    starts = [s[0] for s in analysis["shots"]]
    shape = tuple(analysis["mask_size"][::-1])
    out = defaultdict(lambda: Packed(shape))
    if shots_keep is None:
        idx = range(len(analysis["frames"]))
    else:
        idx = (i for n in sorted(shots_keep) for i in range(analysis["shots"][n][0], analysis["shots"][n][1] + 1))
    is_ = []
    for i in idx:
        f = analysis["frames"][i]
        if "dup" in f:
            continue
        labs = defaultdict(list)
        for k, c in enumerate(f.get("chars", [])):
            t = str(c["track"])
            if t in flagged:
                labs[group[t]].append(k + 1)
        if labs:
            is_.append((i, labs))
    # Maske PNG okuma tek thread'de BB tam bölümde ~40 sn × 2 çağrı (2 Ara profil); imread GIL bırakır. 256'lık parçalar:
    # tümünü birden kuyruğa koymak bütün maskeleri bellekte tutardı.
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(FILL_IS) as ex:
        for p0 in range(0, len(is_), 256):
            parca = is_[p0:p0 + 256]
            for (i, labs), m in zip(parca, ex.map(lambda x: masks(x[0]), parca)):
                shot = int(np.searchsorted(starts, i, side="right") - 1)
                for g, ls in labs.items():
                    out[(shot, g)][i] = np.isin(m, ls)
    return out


def anchors(det: dict) -> list[int]:
    """Çapa: alanı grubun medyanına yakın (0.5-1.5×) ve komşu tespitlerle en tutarlı maske."""
    ks = sorted(det)
    area = np.array([det[k].sum() for k in ks], float)
    med = np.median(area)
    score = []
    for n, k in enumerate(ks):
        if not (0.5 * med <= area[n] <= 1.5 * med):
            score.append(-1)
            continue
        nb = [det[ks[j]] for j in (n - 1, n + 1) if 0 <= j < len(ks)]
        score.append(np.mean([_iou(det[k], m) for m in nb]) if nb else 0)
    picks = []
    for c in range(0, len(ks), CHUNK):
        best = max(range(c, min(c + CHUNK, len(ks))), key=lambda n: score[n])
        if score[best] >= 0:
            picks.append(ks[best])
    return picks or [ks[int(np.argmax(area))]]


BUF_RAW = 1500   # yaymada bu kadar kareden sonrası PNG'li tutulur


class _LazyFrames:
    """buf'taki (ham ya da PNG'li) kareleri sırası gelince açan tembel dizi (CutiePropagator.propagate için)."""

    def __init__(self, buf, span):
        self.buf, self.span = buf, span

    def __len__(self):
        return len(self.span)

    def __getitem__(self, k):
        v = self.buf[self.span[k]]
        return v if v.ndim == 3 else cv2.imdecode(v, cv2.IMREAD_COLOR)


PROP_VERSION = "cutie-v1"
_CUTIE = None


def _cutie():
    """Süreç başına tek Cutie oturumu: her çağrıda yenisi açılınca GPU belleği birikip odak render'ı
    37. sahnede tükeniyordu (2026-11-17, BFCArena)."""
    global _CUTIE
    if _CUTIE is None:
        from .prop_cutie import CutiePropagator
        _CUTIE = CutiePropagator()
    return _CUTIE


def _job_key(shot: int, det: "Packed") -> str:
    """Yayma sonucu yalnız çekime ve dedektör maskelerine bağlı: içerik özeti önbellek anahtarıdır."""
    h = hashlib.sha256(f"{PROP_VERSION}|{SPAN_PAD}|{shot}".encode())
    for i in sorted(det):
        h.update(str(i).encode())
        h.update(det.raw(i))
    return h.hexdigest()[:24]


PENCERE = __import__("os").environ.get("KS_YAYMA_PENCERE", "1") == "1"   # 9 Ara: E03 3 uzun çekim 3.8x; fark GPU gürültüsü düzeyinde (pencere×2 en kötü IoU 0.9994, tam↔pencere 0.9998)


def _pencereler(span: list[int], ancs: list[int]) -> list[tuple[int, int]]:
    """Her çapa için span içinde [s0, s1) dilimi: yalnız o çapanın en yakın olduğu kareler (eşitlikte önceki
    çapa; propagate'deki `d < best` ile aynı). Cutie nedensel (kare çıktısı yalnız tohumdan o kareye kadarki
    karelere bağlı), bu yüzden dilimde yaymak tüm span'de yaymayla o karelerde birebir aynı sonucu verir; iş
    çapa sayısı × span'den ~span'e iner. PENCERE kapalıysa tüm span."""
    if not PENCERE:
        return [(0, len(span))] * len(ancs)
    sahip = [min(range(len(ancs)), key=lambda k: (abs(i - ancs[k]), k)) for i in span]
    out = []
    for k in range(len(ancs)):
        pos = [n for n, o in enumerate(sahip) if o == k]
        out.append((pos[0], pos[-1] + 1))
    return out


def propagate(analysis: dict, flagged: dict, masks, video: str, quiet: bool = False, shots_keep=None,
              cache: dict | None = None, save=None) -> dict:
    """(sahne, grup) → (Packed{kare: yayılan maske küçük bool}, {kare: güven}). Video bir kez sırayla okunur.
    cache: {içerik anahtarı: ({kare: paketli maske}, {kare: güven})}; bulunan grup yeniden hesaplanmaz,
    hesaplanan eklenir (yerinde)."""
    from .prop_cutie import CutiePropagator
    frames, shots = analysis["frames"], analysis["shots"]
    mw, mh = analysis["mask_size"]
    gps = groups_per_shot(analysis, flagged, masks, shots_keep)
    jobs = []  # (span, key)
    res = {}
    shape = tuple(analysis["mask_size"][::-1])
    ckeys = {}
    for (shot, g), det in gps.items():
        if shots_keep is not None and shot not in shots_keep:
            continue
        ck = ckeys[(shot, g)] = _job_key(shot, det)
        if cache is not None and ck in cache:
            pm = Packed(shape)
            dict.update(pm, cache[ck][0])
            res[(shot, g)] = (pm, dict(cache[ck][1]))
            continue
        a, b = shots[shot]
        uniq = [i for i in range(a, b + 1) if "dup" not in frames[i]]
        lo, hi = uniq.index(min(det)), uniq.index(max(det))
        jobs.append((uniq[max(0, lo - SPAN_PAD):hi + SPAN_PAD + 1], (shot, g)))
    jobs.sort(key=lambda j: j[0][0])
    if not quiet:
        print(f"  yayma: {len(res)} grup önbellekten, {len(jobs)} grup hesaplanacak", file=sys.stderr)
    if not jobs:
        return res
    P = _cutie()
    cap = cv2.VideoCapture(video)
    buf, pos = {}, -1   # kare → görüntü (yalnız henüz işlenmemiş işlerin ihtiyacı)
    if jobs and jobs[0][0][0] > 0:
        pos = jobs[0][0][0] - 1
        cap.set(cv2.CAP_PROP_POS_FRAMES, pos + 1)
    t0, done = time.time(), 0
    t_save = t0
    for n, (span, key) in enumerate(jobs):
        while pos < span[-1]:
            ok, img = cap.read()
            if not ok:
                break
            pos += 1
            if pos < span[0]:
                # İşler başlangıca göre sıralı: bu kareye artık hiçbir iş ihtiyaç duymaz. Saklanırsa odak
                # render'da (ilk iş bölümün ortasında) bölüm başından itibaren ~20 bin kare birikip bellek
                # taşıyordu (2026-11-16: 9 GB + 21 GB swap, oomd tüm oturumu öldürdü)
                continue
            # Cutie zaten kısa kenarı 480'e indiriyor; tam çözünürlük tutmak uzun sahnede GB'larca bellek
            h, w = img.shape[:2]
            img = cv2.resize(img, (round(w * 480 / h), 480), interpolation=cv2.INTER_AREA) if h > 480 else img
            # Uzun çekimde kayıpsız PNG (~2.5× küçük): GoT'ta 6672 karelik tek çekim ham 480p'de ~8 GB tutup
            # render'ı OOM'a götürüyordu (2026-11-26). JPEG q95 Cutie çıktısını belirgin değiştiriyordu (IoU 0.89);
            # PNG kodlaması kare başı ~23 ms, kısa çekimlerde ham kalır.
            buf[pos] = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 1])[1] if len(buf) > BUF_RAW else img
        need_from = min((j[0][0] for j in jobs[n + 1:]), default=None)
        span = [i for i in span if i in buf]
        det = gps[key]
        best, bm = {}, Packed(det.shape)
        ancs = [a for a in anchors(det) if a in span]
        for anc, (s0, s1) in zip(ancs, _pencereler(span, ancs)):
            sub = span[s0:s1]
            out = P.propagate(_LazyFrames(buf, sub), sub.index(anc), det[anc])
            for i, (m, conf) in zip(sub, out):
                d = abs(i - anc)
                if i not in best or d < best[i][0]:
                    bm[i] = cv2.resize(m.astype(np.uint8), (mw, mh), interpolation=cv2.INTER_NEAREST).astype(bool)
                    best[i] = (d, float(conf))
        res[key] = (bm, {i: c for i, (_, c) in best.items()})
        if cache is not None:
            cache[ckeys[key]] = ({i: dict.__getitem__(bm, i) for i in bm}, res[key][1])
        done += len(span)
        if need_from is None:
            buf.clear()
        else:
            for i in [i for i in buf if i < need_from]:
                del buf[i]
        if save is not None and time.time() - t_save > 600:
            save()   # çökerse (OOM) yapılan iş kaybolmasın
            t_save = time.time()
        if not quiet:
            print(f"\r  yayma {n + 1}/{len(jobs)} grup, {done} kare, {time.time() - t0:.0f} sn",
                  end="", file=sys.stderr)
    cap.release()
    if not quiet:
        print(file=sys.stderr)
    return res


def _genislet(m: np.ndarray, kernel: np.ndarray) -> np.ndarray:
    """cv2.dilate(m, kernel) ile birebir aynı, ama yalnız m'nin sınır kutusu + çekirdek yarıçapı üzerinde."""
    ys, xs = np.nonzero(m.any(1))[0], np.nonzero(m.any(0))[0]
    out = np.zeros(m.shape, bool)
    if not len(ys):
        return out
    r = kernel.shape[0] // 2
    y0, y1 = max(ys[0] - r, 0), min(ys[-1] + r + 1, m.shape[0])
    x0, x1 = max(xs[0] - r, 0), min(xs[-1] + r + 1, m.shape[1])
    out[y0:y1, x0:x1] = cv2.dilate(m[y0:y1, x0:x1].astype(np.uint8), kernel).astype(bool)
    return out


def fill_masks(analysis: dict, flagged: dict, masks, prop: dict, shots_keep=None) -> dict[int, np.ndarray]:
    """Benzersiz kare → dedektör bölgesine EKLENECEK yayılan maske (küçük, bool; kafalar render'da düşülür)."""
    frames = analysis["frames"]
    mw, mh = analysis["mask_size"]
    sx, sy = mw / analysis["width"], mh / analysis["height"]
    group = _group_of(flagged)
    gps = groups_per_shot(analysis, flagged, masks, shots_keep)
    heads_of = defaultdict(list)
    for i, f in enumerate(frames):
        for c in f.get("chars", []):
            if str(c["track"]) in flagged:
                heads_of[(i, group[str(c["track"])])] += [(x1 * sx, y1 * sy, x2 * sx, y2 * sy)
                                                          for x1, y1, x2, y2 in c["heads"]]
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * CLIP_PX + 1,) * 2)
    fused = Packed((mh, mw))

    def isle(key):
        """Tek (çekim, grup): [(kare, eklenecek maske)]. Gruplar bağımsız; cv2.dilate GIL'i bıraktığı için thread'lerle
        paralel (BB tam bölüm 401 sn'nin 218'i dilate, 2 Ara)."""
        pm, confs = prop[key]
        det = gps.get(key)
        sonuc = []
        if not det:
            return sonuc
        dk = sorted(det)
        zones = {}
        fv = flagged.get(key[1], {})
        for i, conf in confs.items():
            if fv.get("erkek_bas") and not fv["first"] <= i <= fv["last"]:
                # Kimlik kayması parçası (video._kimlik_kaymasi) yalnız kendi karelerinde: dışına yayılan maske erkeğin
                # başını örtüyordu (BB E04 27934)
                continue
            p = pm[i]
            near = sorted(dk, key=lambda k: abs(k - i))[:2]
            # Bölge yalnız en yakın iki tespit karesine bağlı; ardışık kareler aynı çifti paylaşıyor. Tam boy
            # dilate bölüm render'ının ilk 11 dk'sıydı (BB S01E01 profil, 2 Ara: 47k çağrı × 14 ms) → çift başına
            # bir kez ve yalnız birleşimin sınır kutusu (+CLIP_PX) üzerinde (sonuç birebir aynı).
            zk = tuple(near)
            zone = zones.get(zk)
            if zone is None:
                zone = _genislet(np.any([det[k] for k in near], 0), kernel)
                zones[zk] = zone
            p = p & zone
            d = det.get(i)
            if d is not None and d.any():
                if _iou(d, p) < MATCH_IOU:
                    continue
            else:
                if conf < PROP_CONF or p.sum() > AREA_MAX * max(det[k].sum() for k in near):
                    continue
                # Dedektör bu karede kişiyi işaretsiz başka bir iz olarak bulmuşsa karar ona aittir;
                # yayma onu (kafasıyla birlikte) karartmasın (KNY klip 8-24: arkası dönük kadın)
                # Öteki iz kişinin kendisi olmalı, birkaç kişinin birleşmiş maskesi değil: p o izin
                # anlamlı bir kısmını kaplamıyorsa segmenter kişiyi başkasıyla birleştirmiştir (Haikyuu
                # S4E9 16:55: kız Nishinoya'nın kare boyu maskesine katılınca sansür gidip geliyordu)
                lab = masks(i) if frames[i].get("chars") else None
                same = False
                for k, c in enumerate(frames[i].get("chars", [])):
                    if str(c["track"]) in flagged:
                        continue
                    om = lab == k + 1
                    ov = (p & om).sum()
                    if ov > 0.5 * p.sum() and ov >= OTHER_SAME * om.sum():
                        same = True
                        break
                if same:
                    continue
                # Kafa: en yakın KAFALI tespit karesindeki kafa, grubun kutusuna göre göreli konumuyla bu
                # karedeki yayılan maskenin kutusuna taşınır (kamera yaklaşıp uzaklaşınca mutlak kutu
                # yanlış yere düşüyordu; KNY klip 6-24: arkası dönük kadının kafası kararıyordu)
                with_head = [k for k in dk if heads_of[(k, key[1])]]
                ys, xs = np.nonzero(p)
                if with_head and len(xs):
                    k = min(with_head, key=lambda k: abs(k - i))
                    dy, dx = np.nonzero(det[k])
                    bx1, by1, bw, bh = dx.min(), dy.min(), max(dx.ptp(), 1), max(dy.ptp(), 1)
                    px1, py1, pw_, ph_ = xs.min(), ys.min(), max(xs.ptp(), 1), ys.ptp() + 1
                    sxr, syr = pw_ / bw, ph_ / bh
                    for x1, y1, x2, y2 in heads_of[(k, key[1])]:
                        hx1, hx2 = px1 + (x1 - bx1) * sxr, px1 + (x2 - bx1) * sxr
                        hy1, hy2 = py1 + (y1 - by1) * syr, py1 + (y2 - by1) * syr
                        pw, ph = (hx2 - hx1) * HEAD_PAD, (hy2 - hy1) * HEAD_PAD
                        p[int(max(hy1 - ph, 0)):int(min(hy2 + ph, mh)), int(max(hx1 - pw, 0)):int(min(hx2 + pw, mw))] = False
            sonuc.append((i, np.packbits(p)))   # sırayla teslim edilene dek biriken sonuçlar 8× küçük
        return sonuc

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(FILL_IS) as ex:
        for sonuc in ex.map(isle, list(prop.keys())):
            for i, pb in sonuc:
                p = np.unpackbits(pb)[:mh * mw].reshape(mh, mw).astype(bool)
                fused[i] = (fused[i] | p) if i in fused else p
    return fused


def cached_fill(analysis: dict, flagged: dict, masks, work: Path, level: str, quiet: bool = False,
                shots_keep=None) -> dict:
    """Yayma, (çekim, dedektör maskeleri) içerik anahtarıyla work/prop_groups.pkl'de önbelleklenir: kural
    değişince yalnız işareti değişen grupların takibi yeniden hesaplanır, odak render da önbelleğe yazar.
    Eskiden anahtar bölümdeki tüm işaretli izlerdi: tek iz değişince bütün bölüm yeniden yayılıyordu
    (51 sahnelik odak render ~1 saat sürdü, 2026-11-17)."""
    path = work / "prop_groups.pkl"
    cache = {}
    if path.exists():
        try:
            cache = pickle.loads(path.read_bytes())
        except Exception:
            cache = {}
    n0 = len(cache)

    def save():
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(pickle.dumps(cache))
        tmp.replace(path)
    prop = propagate(analysis, flagged, masks, analysis["source"], quiet, shots_keep, cache, save=save)
    if len(cache) != n0:
        save()
    return fill_masks(analysis, flagged, masks, prop, shots_keep)