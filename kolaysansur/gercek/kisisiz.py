"""Kişisiz ten: hiçbir kişi maskesine ait olmayan çıplak bacak/kol derisi (ekran içi görüntü, poster, kırpık uzuv).

Neden (8 Ara 2026, BB S01E02 15:03, kullanıcı ekran görüntüsü): Skyler'in laptop ekranındaki profil fotoğrafında kadın
bacakları sansürsüz kaldı. Kişi dedektörü ekran içindeki kırpık bacakları insan saymıyor, iz yok → hiçbir karartma
kuralı devreye girmiyor. Giysi modeli (ATR) ekran kırpımında bacakları doğru buluyor; tam karede (uzun kenar 448'e
küçülünce) kaçırıyor → kare 2x2 örtüşen parçada da taranır.

İki aşama (CPU, önbellek work/kisisiz.json):
  1. Her çekimden TARAMA_KARE örnek kare → aday çekimler.
  2. Aday çekimlerde her ADIM karede bir → kare başına kutular. Render arada kalan karede iki komşu ölçümün kutularını
     birleştirir ve PAY kadar büyütür (el kamerasında ekran kayıyor; dikeyde PAY_Y).
Doğrulama: ATR tek başına kepçeyi/şişeyi/çekmeceyi deri sanıyor (E02'de 79 adayın 73'ü nesne; ATR olasılığı ayırmıyor,
çekmece 0.85, bacak 0.9). Kutu %50 bağlamla kırpılıp SigLIP2 sıfır atışla puanlanır: max(ten istemleri) − max(nesne
istemleri) ≥ ESIK. E02 ölçümü: gerçek bacaklar 0.055-0.076, 73 yanlış aday ≤ 0.022 → 0.035; E01 96 adayında torpido/köprü 0.037, maskesi kaçmış kol 0.040 → ESIK 0.045 (gerçek en düşük 0.055).
Cinsiyet sorulmaz (ekrandaki kırpık uzuvda bilinemez; kaçan > fazla).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import cv2
import numpy as np

SURUM = 2
TEN = tuple(int(x) for x in os.environ.get("KS_KISISIZ_TEN", "12,13,14,15").split(","))   # ATR: 12/13 bacak, 14/15 kol
ALAN = float(os.environ.get("KS_KISISIZ_ALAN", "0.002"))     # kare alanına oran (1280x720'de ~1840 px)
GENIS = 0.03                    # kişi maskesi genişletme (kare kısa kenarına oran)
TARAMA_KARE = 3
ADIM = 4
# Kutu payı: ATR yalnız açıkta kalan parçayı buluyor; BB E02'de bacakların alt yarısı yarı saydam yazının arkasında
# devam ediyordu (0.25 payla görünür kaldı). Uzuv dikeyde uzandığı için dikey pay kutu boyu kadar.
PAY, PAY_Y = 0.5, 1.0
YAKIN = 48                      # kare: bu kadar ileriye atlamak yerine sırayla çöz
ESIK = float(os.environ.get("KS_KISISIZ_ESIK", "0.045"))
BAGLAM = 0.5
METIN = Path(__file__).with_name("siglip2_kisisiz_metin.npz")


class Dogrula:
    """SigLIP2 görüntü kulesi, yalnız CPU (GPU başka işte olabilir). kutu → ten skoru."""

    def __init__(self):
        import onnxruntime as ort
        from .models import fetch
        so = ort.SessionOptions()
        so.intra_op_num_threads = int(os.environ.get("POZ_THREADS", "8"))
        self.sess = ort.InferenceSession(str(fetch("siglip2_vision")), so, providers=["CPUExecutionProvider"])
        t = np.load(METIN)
        self.pos, self.neg = t["pos"].astype(np.float32), t["neg"].astype(np.float32)

    def skor(self, im: np.ndarray, kutu) -> float:
        from .gender import BodyGender
        H, W = im.shape[:2]
        x0, y0, x1, y1 = kutu[:4]
        mx, my = (x1 - x0) * BAGLAM, (y1 - y0) * BAGLAM
        c = im[int(max(0, y0 - my)):int(min(H, y1 + my)), int(max(0, x0 - mx)):int(min(W, x1 + mx))]
        e = self.sess.run(["pooler_output"], {"pixel_values": BodyGender._prep(c)[None]})[0][0].astype(np.float32)
        e /= np.linalg.norm(e) + 1e-9
        return float((e @ self.pos.T).max() - (e @ self.neg.T).max())

    def suz(self, im: np.ndarray, kutular: list) -> list:
        return [k for k in kutular if self.skor(im, k) >= ESIK]


def parcali(g, im: np.ndarray, ten=None, orten: float = 0.2) -> np.ndarray:
    """Tam kare + 2x2 örtüşen parça; her pikselde ilk bulunan ten sınıfı kalır (birleşim: ten kaçırmamak için)."""
    ten = TEN if ten is None else ten
    H, W = im.shape[:2]
    out = g(im)
    out[~np.isin(out, ten)] = 0
    ph, pw = int(H * (0.5 + orten / 2)), int(W * (0.5 + orten / 2))
    for y0 in (0, H - ph):
        for x0 in (0, W - pw):
            s = g(im[y0:y0 + ph, x0:x0 + pw])
            bol = out[y0:y0 + ph, x0:x0 + pw]
            yeni = np.isin(s, ten) & (bol == 0)
            bol[yeni] = s[yeni]
    return out


def sahipsiz(ten: np.ndarray, kisi: np.ndarray, alan: float = ALAN, genis: float = GENIS) -> list[tuple]:
    """Ten haritası + kişi birleşim maskesi → [(x0, y0, x1, y1, piksel)] kişi maskesine değmeyen ten bileşenleri."""
    H, W = ten.shape
    r = max(1, int(genis * min(H, W)))
    k = cv2.dilate(kisi.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))) > 0
    n, lab, st, _ = cv2.connectedComponentsWithStats((ten > 0).astype(np.uint8), connectivity=8)
    out = []
    for j in range(1, n):
        x, y, w, h, a = st[j]
        if a < alan * H * W:
            continue
        if (k & (lab == j)).any():
            continue
        out.append((int(x), int(y), int(x + w), int(y + h), int(a)))
    return out


def kisi_maskesi(masks, src: int, shape) -> np.ndarray:
    lab = masks(src)
    if lab is None:
        return np.zeros(shape[:2], bool)
    return cv2.resize((lab > 0).astype(np.uint8), (shape[1], shape[0]), interpolation=cv2.INTER_NEAREST) > 0


def _anahtar(analysis: dict) -> list:
    return [SURUM, list(TEN), ALAN, GENIS, TARAMA_KARE, ADIM, ESIK, BAGLAM, analysis["source"], len(analysis["frames"])]


def hazirla(work: Path, analysis: dict, masks, only=None, quiet: bool = False) -> dict[int, list]:
    """→ {kare: [(x0, y0, x1, y1)]} yoğun ölçümler (yalnız aday çekimler). Önbellek: work/kisisiz.json."""
    from .avret import Giysi
    work = Path(work)
    yol = work / "kisisiz.json"
    on = json.loads(yol.read_text()) if yol.exists() else {}
    if on.get("anahtar") != _anahtar(analysis):
        on = {"anahtar": _anahtar(analysis), "tarama": {}, "yogun": {}}
    shots = analysis["shots"]
    frames = analysis["frames"]
    hedef = [si for si, (b, e) in enumerate(shots)
             if only is None or any(b <= y and x <= e for x, y in only)]
    eksik = [si for si in hedef if str(si) not in on["tarama"] or
             (on["tarama"][str(si)] and str(si) not in on["yogun"])]
    if eksik:
        g = Giysi()
        dg = Dogrula()
        cap = cv2.VideoCapture(analysis["source"])
        konum = [-1]                              # son okunan kare

        def oku(i):
            # Yakın ileri kare sırayla geçilir: 1080p HEVC'de bir atlama 0.37 sn, sıralı çözme ~130 kare/sn (BB E04)
            if 0 < i - konum[0] <= YAKIN:
                for _ in range(i - konum[0] - 1):
                    cap.grab()
            else:
                cap.set(cv2.CAP_PROP_POS_FRAMES, i)
            konum[0] = i
            return cap.read()
        for n, si in enumerate(eksik):
            b, e = shots[si]
            if str(si) not in on["tarama"]:
                bul = []
                for i in sorted({int(b + (e - b) * (k + 1) / (TARAMA_KARE + 1)) for k in range(TARAMA_KARE)}):
                    ok, im = oku(i)
                    if ok:
                        bul += [list(k[:4]) for k in dg.suz(im, sahipsiz(parcali(g, im),
                                                                    kisi_maskesi(masks, frames[i].get("dup", i), im.shape)))]
                on["tarama"][str(si)] = len(bul)
            if on["tarama"][str(si)]:
                yog = {}
                for i in range(b, e + 1, ADIM):
                    ok, im = oku(i)
                    if ok:
                        yog[i] = [list(k[:4]) for k in dg.suz(im, sahipsiz(parcali(g, im),
                                                                     kisi_maskesi(masks, frames[i].get("dup", i), im.shape)))]
                on["yogun"][str(si)] = yog
            if not quiet and n % 25 == 0:
                print(f"\r  kişisiz ten %{100 * (n + 1) / len(eksik):5.1f}", end="", file=sys.stderr)
            if n % 50 == 0:
                yol.write_text(json.dumps(on))
        yol.write_text(json.dumps(on))
        if not quiet:
            print(file=sys.stderr)
    out: dict[int, list] = {}
    for si, yog in on["yogun"].items():
        for i, k in yog.items():
            out[int(i)] = k
    return out


class Kutular:
    """Render: kare → kişisiz ten kutularının tam çözünürlük maskesi (ya da None)."""

    def __init__(self, olcum: dict[int, list], analysis: dict, w: int, h: int, sw: int, sh: int):
        self.olc = olcum
        self.shot = np.zeros(len(analysis["frames"]), np.int32)
        for si, (b, e) in enumerate(analysis["shots"]):
            self.shot[b:e + 1] = si
        self.w, self.h = w, h
        self.sx, self.sy = w / sw, h / sh        # ölçüm (kaynak kare) → render boyutu

    def at(self, i: int) -> np.ndarray | None:
        if not self.olc:
            return None
        kut = []
        for j in range(i - ADIM + 1, i + ADIM):
            if j in self.olc and self.shot[min(j, len(self.shot) - 1)] == self.shot[i]:
                kut += self.olc[j]
        if not kut:
            return None
        m = np.zeros((self.h, self.w), bool)
        for x0, y0, x1, y1 in kut:
            px, py = PAY * (x1 - x0), PAY_Y * (y1 - y0)
            m[max(0, int((y0 - py) * self.sy)):int((y1 + py) * self.sy) + 1,
              max(0, int((x0 - px) * self.sx)):int((x1 + px) * self.sx) + 1] = True
        return m
