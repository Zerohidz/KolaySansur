"""Avret şeridi (gerçek mod): göbek ile diz kapağı arasında teni açık kişide YALNIZ o bant karartılır.

Kural (kullanıcı, 2026-11-27): erkekte avret göbek deliği ile diz kapağı arası; peştamal/kısa etek, çıplak uyluk,
mayo, kısa şortta o bölge kararır, sahne atlanmaz, göğüs/kol/baldır açık kalır. "Bacaklar sansürlenmeli, ister erkek
ister kadın olsun": tamamen karartılmamış her kişiye uygulanır (tanınmayan/parçalı karartılan kadın dahil).

Akış
  1. hazirla(work, araliklar): her çekimde ADIM karede bir (yalnız kişi içeren kaynak kareler) poz çıkarılır
     (RTMO-m, CPU), kişiler etiket haritasındaki izlere bağlanır, iz başına anahtar noktalar ve şeritteki ten oranı
     work/avret.json'a yazılır (artımlı önbellek; çekim/iz içeriği değişince sıfırlanır — _imza, mtime tek başına yetmez).
  2. Serit(work, analysis).at(i): render her karede çağırır. İzin aynı çekimdeki örneklerinden ten kararı
     (kayan ortanca: tek kare titremesin) ve anahtar noktalar (iki yandaki örnekten doğrusal ara değer) alınır,
     şerit poligonu o karedeki iz maskesiyle kesiştirilir. Maske çözünürlüğünde (analysis mask_size) döner.

Poz: RTMO-m (OpenMMLab mmpose, Apache-2.0; body7 ile eğitilmiş tek aşamalı çok kişili poz), mmdeploy uçtan uca ONNX,
models/gercek/rtmo_m_body7_640.onnx. Ön işleme rtmlib RTMO ile aynı: BGR, normalizasyon yok, en uzun kenar 640,
sağ-alt 114 dolgusu. COCO-17: 5-6 omuz, 11-12 kalça, 13-14 diz, 15-16 ayak bileği. YALNIZ CPU (GPU başka işte).

Eşik ölçümü (2026-11-27, 2 fps'lik örneklerde elle bakılarak): The Boys 318-345 sn (pantolon/kot, sokak) giysi ölçümleri
41/41 tam 0.000; Spartacus klip 186 114-150 sn çıplak uyluklu gladyatörlerde ölçülen değerler 0.09-0.97 (peştamal
şeridin çoğunu kaplıyor, payı düşük olanlar dizden yukarı kısa uyluk). Diz boyu pantolonlu gladyatör (iz 243) 0.000-0.023.
→ TEN_ESIK 0.08. Renk (YCrCb) tek başına denendi: gölgedeki koyu ten 0.04-0.19, deri peştamal/kum sarısı ten sayılıyordu.
Giysi modeli bacak hizasındaki önkolu BACAK sayıyor: kol_maskesi ölçümden düşülür.
"""
from __future__ import annotations

import json
from collections import defaultdict
import os
import subprocess
import sys
import time
from pathlib import Path

import cv2
import numpy as np

from .models import DIR

POZ_MODEL = DIR / "rtmo_m_body7_640.onnx"

ADIM = 4              # poz örnekleme aralığı (kaynak kare); 24 fps'te ~6 örnek/sn
POZ_SKOR = 0.25       # kişi algılama eşiği; düşük skorlu poz yalnız iz maskesine ≥ 2 noktayla bağlanırsa kullanılır
                      # (yakın planda kalçası görünen kişi 0.28 alıyordu, Spartacus klip 186 3135)
KP_GUVEN = 0.3        # anahtar nokta görünür sayılır
# Göbek: kalça çizgisinden omuz-kalça mesafesinin GOBEK kadarı yukarı. COCO kalça noktası eklem (trokanter) hizasında,
# göbek deliği yetişkinde onun ~%20-25 gövde boyu üstünde; pay için 0.28.
GOBEK = 0.28
# Diz altı: diz noktasından ayak bileğine doğru DIZ_ALT kadar (diz kapağının alt kenarı dahil). Bilek yoksa kalça-diz
# boyunun DIZ_ALT_UYLUK kadarı uzatılır.
DIZ_ALT, DIZ_ALT_UYLUK = 0.15, 0.15
# Diz görünmezken gövde ekseninin dikey bileşeni bunun altındaysa (eğik/yatay gövde) uyluk dikey aşağı da çizilir. 0: kapalı
UYLUK_DIKEY = float(os.environ.get("KS_AVRET_UYLUK_DIKEY", "0.8"))
IC_GOR_ESIK = float(os.environ.get("KS_AVRET_IC_GOR", "0.25"))   # VLM "iç çamaşırı görünüyor mu" (vlm.IC_GOR_SORU); 0: kapalı. KABUL 2 Ara: BB 466 yakalanıyor, +12 çekim; korpus 14 klip %7 eşik üstü, fazla yalnız erkek bel bandı (tayt kostüm)
# İz düzeyi (vlm.ic_gor_iz_puanla, vlm_icgor.json): çekim eşiği geçince yalnız kişi kırpımı da "evet" diyen iz bant alır
# (5 kırpım maks). Kırpımı olmayan / sorulmamış iz çekim kararıyla kalır. 2 Ara ölçüm: 466/729/553 korunur (0.42-0.93),
# Endgame, hastane, SWAT, Jesse fazlaları düşer (≤0.08). 0: kapalı (eski davranış). Kaçan fazladan kötü: 0.4 değil 0.3.
IC_GOR_IZ_ESIK = float(os.environ.get("KS_AVRET_IC_GOR_IZ", "0.3"))
OMUZ_GOVDE = float(os.environ.get("KS_AVRET_OMUZ_GOVDE", "1.3"))   # kalçasız açık iz: omuzdan kalça (×omuz genişliği); 0 kapalı
OMUZ_ALT = 0.9   # tahmini kalça y ≥ bu × kare yüksekliği
UYLUK_DIZ_ZAYIF = 0.5   # bu güvenin altındaki diz de şüpheli (BB 2:00.8: gömlek üstünde diz 0.30)
# Uyluk dörtgeninin yarı genişliği (kalça-diz boyuna oranla): kalçada geniş, dizde dar. Poligon iz maskesiyle
# kesiştirildiği için cömert tutulur; dar tutulunca uyluğun dış kenarı açık kalıyordu.
YARI_KALCA, YARI_DIZ = 0.45, 0.30
# Bel bandı (göbek çizgisi → kalça çizgisi) yarı genişliği: kalça genişliğinin BEL_YARI katı (yandan duruşta kalça
# noktaları üst üste biner; alt sınır uyluk boyunun YARI_KALCA'sı).
BEL_YARI = 1.0
# Açıklık: şerit ∩ iz maskesinde giysi modelinin BACAK dediği piksel payı (payda: modelin kişi dediği pikseller).
TEN_ESIK = 0.08
TEN_MIN_PX = 150      # maske çözünürlüğünde (960x540) bundan küçük şerit ölçülmez (uzak figür: oran gürültülü)
ODAK_KAYIP = 4   # kare: karede bulunamayan odak izinin son maskesi bu kadar tutulur
ODAK_TUT = 2   # kare: odak maskesi son ODAK_TUT karenin ham maskeleriyle birleşir
ODAK_ESIK = 0.5      # kalça odağı (ass_focus) kayan ortanca eşiği; bkz. Serit.odak
ACIK_PAY = 1 / 3      # iz × çekim: ölçümlerin bu payı eşiği geçerse açık
BAGLAM_MIN, BAGLAM_PAY = 2, 0.6   # ölçümsüz iz: çekimde ≥ BAGLAM_MIN ölçülmüş izin bu payı açıksa açık
ARA_MAX = 3 * ADIM    # anahtar nokta ara değeri: örneğe bu kadar kareden uzaksa şerit çizilmez
TASI_MAX = 48         # poz yoksa izin en yakın açık örneği bu kadar kareye kadar maske kutusuyla taşınır
SURUM = 6
KOL_KALIN, KOL_EL = 0.6, 0.6   # kol maskesi kalınlığı ve bilekten ileri el payı (önkol boyuna oranla)

# Giysi ayrıştırma (Giysi sınıfı)
GIYSI_BOY = 448      # kırpımın uzun kenarı (model girişi)
GIYSI_EMIN = 0.3     # şeritte modelin kişi dediği pay bundan azsa model emin değil
# Etek (ATR 5) da açık sayılır: kullanıcı kuralı peştamal/kısa etek bandı ister; ayrıca model beyaz külotu "etek" diyor
# (BB 2784 sn Walt arkadan: şeritte etek 11617 px, üst giysi 7035, bacak 0 → oran 0, bantsız). Uzun etekli tanınmamış
# kadında fazla bant (zararsız). KS_AVRET_ETEK=0 eski davranış.
IC_ESIK = float(os.environ.get("KS_AVRET_IC", "0.4"))   # iz iç çamaşırı ortancası (0: kapalı)
KALCA_OLCEK = (0.6, 1.6)   # taşıma: kutu ölçeği bu aralıkta değilse taşıma yok
KALCA_TASI = os.environ.get("KS_AVRET_KALCA", "1") == "1"   # kalçasız karede çekimdeki kalçalı pozu taşı
ALT_ESIK = float(os.environ.get("KS_AVRET_ALT", "0.4"))   # pozsuz karede tüm maske: kalça/iç çamaşırı etiketi
ALT_ETIKET = ("ass", "underwear", "male_underwear", "briefs", "panties", "underwear_only")
OLCUMSUZ_ESIK = float(os.environ.get("KS_AVRET_OLCUMSUZ", "0"))   # RED 1 Ara: alev, silah, sandalyeye bant; hedefi de kapatmadı
OLCUMSUZ_ETIKET = ("nude", "completely_nude", "ass", "topless_male", "underwear", "male_underwear", "briefs", "panties")
IC_ETIKET = ("underwear", "male_underwear", "briefs", "boxers", "panties", "underwear_only")
BACAK = (12, 13)      # ATR: sol/sağ bacak (çıplak bacak derisi). 5 etek, 6 pantolon, 7 elbise.
ERKEK_TAM = os.environ.get("KS_ERKEK_TAM", "0") == "1"   # son çare, varsayılan kapalı
TAM_IC, TAM_KADIN = 0.5, 0.5
VLM_TEN_ESIK = float(os.environ.get("KS_AVRET_VLM_TEN", "0.08"))
ALT_MASKE = os.environ.get("KS_AVRET_ALT_MASKE", "1") == "1"
KIYAFET_SN = float(os.environ.get("KS_AVRET_KIYAFET_SN", "90"))   # iç çamaşırı sahnesi: tohumlar arası boşluk
KIYAFET_VLM, KIYAFET_IZ, KIYAFET_YELEK, KIYAFET_KOT = 0.5, 0.3, 0.2, 0.2   # yelek/kot gürültüsü 0.15 (BB 126 yeşil gömlek + çıplak bacak Walt), Jesse 0.22-0.32
KIYAFET_UC = 15.0
# Aralıkta en az bir çekimde VLM kanıtı (ic ya da ic_gor) bu kadar olmalı; yalnız JoyTag tohumlu aralık gürültü çıkıyor
# (BB E02 9:35-11:22 sınıf: 19 çekimde en yüksek 0.011, giyinik 100+ iz göğüsten aşağı kararıyordu). 0: kapalı. 10 Ara.
KIYAFET_KANIT = float(os.environ.get("KS_AVRET_KIYAFET_KANIT", "0.25"))
# Giyinik üst + görünen iç çamaşırı sahnesi (VLM ic_gor kümesi): art arda ≥ IC_SAHNE_N çekim, aralarında ≤ IC_SAHNE_SN, en az biri
# ≥ IC_SAHNE_EN. BB E01-E05 ölçümü: E01'in bilinen sahneleri, E04 banyo (15:55) ve sandık (34:53); E05'te hiç yok.
IC_SAHNE_SN = float(os.environ.get("KS_AVRET_IC_SAHNE", "20"))   # 0: kapalı
IC_SAHNE_N, IC_SAHNE_EN, IC_SAHNE_UC = 3, 0.5, 1.0
IC_SAHNE_ALT = 0.01
IC_SAHNE_YAKIN = 0.15   # maske kadrajın bu payından büyükse yakın plan (başsız): altı tümden kapanır
GIYINIK_MIN_ORNEK = 3
PANTOLON_VLM = float(os.environ.get("KS_AVRET_PANTOLON_VLM", "0.8"))   # vlm_pantolon.json kırpım eşiği
KIYAFET_PANTOLON = 0.4   # BB 2155 pantolonlu Walt 0.43 (v13 28:10); iç çamaşırlı Walt izleri ≤ 0.29
KIYAFET_KIRMIZI = 0.105   # Jesse 51 ortanca 0.1095, Walt parçası 92 0.102
GIYINIK_VETO = os.environ.get("KS_AVRET_GIYINIK_VETO", "1") == "1"
# Giyinik vetosunu delen doğrudan ölçüm: giysi modeli (ATR) çekimdeki ölçümlerin ≥ ATR_DEL_PAY'ında bacak derisi oranı
# ≥ ATR_DEL_ORAN görüyorsa o çekimde bant kalır. BB S01E03 20:47 klozetteki Walt: pantolon bilekte, JoyTag pants 0.5
# (giyinik imzası), ATR uyluk 0.55-0.85 → veto bandı tümden kapatıyordu. 0: kapalı.
ATR_DEL_ORAN = float(os.environ.get("KS_AVRET_ATR_DEL", "0.3"))
ATR_DEL_PAY, ATR_DEL_MIN = 0.4, 3
# İkinci bağımsız kanıt: JoyTag açık bacak etiketlerinin iz ortancası. ATR tek başına önlük/eldiven/torpidoyu deri sanıyor
# (BB E03 386 sn kimyasal önlük 0.76, E01 1512 sn araçta polis 0.83: JoyTag 0.0); klozetteki Walt 0.13.
ATR_DEL_JT = 0.08
ATR_DEL_ETIKET = ("bare_legs", "no_pants", "thighs", "underwear", "male_underwear", "boxers")
CEKIM_TAM = os.environ.get("KS_AVRET_CEKIM_TAM", "1") == "1"
CEKIM_KOMSU = os.environ.get("KS_AVRET_KOMSU", "1") == "1"
KOMSU_NUDE = float(os.environ.get("KS_AVRET_KOMSU_NUDE", "0.2"))
SERIT_KAYIP = int(os.environ.get("KS_AVRET_SERIT_KAYIP", "16"))   # kare: son çare izi çekim içinde kaybolunca bant taşınır
SERIT_TUT = int(os.environ.get("KS_AVRET_SERIT_TUT", "6"))   # boş şerit karesinde son şeridi tutma (kare)
KAFA_TUT = int(os.environ.get("KS_AVRET_KAFA_TUT", "0"))   # RED (2 Ara): tutulan kutu kişi hareket edince külota düşüyor (41:27, 50:02)
KAFA_UST_PAY = float(os.environ.get("KS_KAFA_UST", "0.3"))   # kafa kutusu hiç yoksa maske kutusunun üst payı
KAFA_UST_KENAR = 0.02
# Kafa dedektörü bu izde kutu vermediyse baş, önbellekteki pozun baş noktalarından (burun, göz, kulak) bulunur. BB E01:
# 5538 örneğin 399'unda erkek başı bant altındaydı, çoğu kutusuz (gaz maskesi, el kamerası); tools/bas_fazla.py
KAFA_POZ = os.environ.get("KS_KAFA_POZ", "1") == "1"
# Eşikler BB E01'de 62 elle etiketli açılmadan (13 yanlış: eğik gövde teni, kumaş, el, alev): yanlışlarda baş noktası ≤ 2,
# güven ≤ 0.63, baş omuz hizasında ya da poz 5+ kare ötedeydi. Açılmayan baş fazladır, yanlış açılma kaçandır: sıkı tutuldu.
KAFA_POZ_NOKTA, KAFA_POZ_KARE, KAFA_POZ_UST = 3, 4, 0.10
KAFA_POZ_GUVEN = float(os.environ.get("KS_KAFA_POZ_GUVEN", "0.65"))   # baş noktalarının ortalama güveni
KAFA_MIN_BOY = float(os.environ.get("KS_KAFA_MIN_BOY", "0.35"))  # küçük parça (bel/kenar kırıntısı) kesilmez
KAFA_DAR = float(os.environ.get("KS_KAFA_DAR", "0.6"))         # üst payın ortalama genişliği / maskenin en geniş satırı: baş omuzdan dar  # maskenin üstü kadrajın bu payından aşağıdaysa baş kadraj içinde sayılır
KAFA_MAKS_PAY = 0.6   # bundan büyük kafa kutusu sahte sayılır (kare alanı payı)
KOMSU_ADIM = int(os.environ.get("KS_AVRET_KOMSU_ADIM", "4"))
ALT_IZ_ESIK = float(os.environ.get("KS_AVRET_ALT_IZ", "0.4"))
# RED 2 Ara: BB'de 7 giyinik izi (36:04 Walt) temizliyor ama korpusta City of God 6449 iz 140 (pantolon düşük, bel/kalça
# çizgisi açık, pants 0.51) kaçana dönüyor; şerit ten oranı da ayırmıyor (külot ten sayılmıyor, hedef 3463 de 0). Kaçan > fazla.
ALT_PANTS = float(os.environ.get("KS_AVRET_ALT_PANTS", "0"))   # 0: kapalı; pants ortancası ≥ bu → 'ass' sayılmaz
CEKIM_YAY = os.environ.get("KS_AVRET_CEKIM", "1") == "1"
VLM_BANT = os.environ.get("KS_AVRET_VLM", "1") == "1"
ETEK = os.environ.get("KS_AVRET_ETEK", "1") == "1"
TEN_ETIKET = ("topless_male", "shirtless", "male_underwear", "briefs", "loincloth")   # underwear/nude/navel herkeste 0.1-0.2 gürültü
TEN_ETIKET_ESIK = float(os.environ.get("KS_AVRET_TEN_ETIKET", "0.1"))
GIYSI_ADIM = 8        # aynı izde giysi ayrıştırması en çok bu kadar karede bir (poz her ADIM'da)
# Poz + giysi modelleri varsayılan CPU'da (GPU analizle paylaşılmasın diye). Canlı mod (kolaysansur/canli.py) GPU'ya alır:
# kadin render'ında CPU'da kare başı 131 + 103 ms, 2 dk klipte render 255 sn'nin 148 sn'si (2026-12-05).
GPU = os.environ.get("KS_AVRET_GPU", "") == "1"


def _provs(path) -> list:
    if not GPU:
        return ["CPUExecutionProvider"]
    from .. import gpu
    return gpu.providers(str(path))


# ---------------------------------------------------------------- poz
class Poz:
    """RTMO-m çok kişili poz, CPU. __call__(bgr) → [(skor, kp (17,3): x, y piksel, güven)]."""

    def __init__(self, threads: int | None = None):
        import onnxruntime as ort
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads or int(os.environ.get("POZ_THREADS", "8"))
        so.log_severity_level = 3
        # GPU (KS_POZ_GPU=1, varsayılan): 1 Ara ölçümü BB 55 kare CPU 9.9 → GPU 81.8 kare/sn (8.3x), kişi sayıları aynı.
        # Render'ın son aşaması (avret pozu) GPU boşken CPU'da ~55 dk sürüyordu. Sağlayıcı yoksa CPU'ya düşer.
        if GPU or os.environ.get("KS_POZ_GPU", "1") == "1":
            from .. import gpu
            prov = gpu.providers(str(POZ_MODEL))
        else:
            prov = ["CPUExecutionProvider"]
        self.sess = ort.InferenceSession(str(POZ_MODEL), so, providers=prov)

    def __call__(self, bgr: np.ndarray, skor: float = POZ_SKOR, nms: float = 0.45) -> list:
        h, w = bgr.shape[:2]
        r = min(640 / h, 640 / w)
        nh, nw = int(h * r), int(w * r)
        pad = np.full((640, 640, 3), 114, np.uint8)
        pad[:nh, :nw] = cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        x = np.ascontiguousarray(pad.transpose(2, 0, 1), np.float32)[None]
        dets, kps = self.sess.run(None, {"input": x})
        boxes, sc = dets[0, :, :4] / r, dets[0, :, 4]
        kp = kps[0].copy()
        kp[..., :2] /= r
        keep = []
        for i in [i for i in np.argsort(-sc) if sc[i] >= skor]:   # açgözlü IoU NMS
            ok = True
            for j in keep:
                xa, ya = max(boxes[i, 0], boxes[j, 0]), max(boxes[i, 1], boxes[j, 1])
                xb, yb = min(boxes[i, 2], boxes[j, 2]), min(boxes[i, 3], boxes[j, 3])
                inter = max(0, xb - xa) * max(0, yb - ya)
                ua = ((boxes[i, 2] - boxes[i, 0]) * (boxes[i, 3] - boxes[i, 1]) +
                      (boxes[j, 2] - boxes[j, 0]) * (boxes[j, 3] - boxes[j, 1]) - inter)
                if inter / max(ua, 1e-6) > nms:
                    ok = False
                    break
            if ok:
                keep.append(i)
        return [(float(sc[i]), kp[i].astype(np.float32)) for i in keep[:12]]


# ---------------------------------------------------------------- geometri
def _gor(kp, i) -> bool:
    return kp[i, 2] >= KP_GUVEN


def serit_poligonlari(kp: np.ndarray) -> list[np.ndarray]:
    """Anahtar noktalardan avret bandını kapsayan dışbükey poligonlar (piksel). Boş liste: kalça görünmüyor.

    Bel bandı: göbek çizgisi (kalça merkezinden gövde ekseni boyunca GOBEK kadar yukarı) ile kalça çizgisi arası,
    gövde eksenine dik. Uyluk: her bacakta kalça → diz altı dörtgeni, bacak doğrultusunda (eğik/oturan pozda eksen
    hizalı kutu değil). Diz görünmüyorsa (kadraj dışı) uyluk gövde ekseni yönünde uzatılır; poligon iz maskesiyle
    ve kare sınırıyla kesişeceği için taşma zararsız."""
    kalca = [i for i in (11, 12) if _gor(kp, i)]
    if not kalca:
        return _yalniz_diz(kp)
    H = {i: kp[i, :2] for i in kalca}
    Hc = np.mean([H[i] for i in kalca], axis=0)
    omuz = [i for i in (5, 6) if _gor(kp, i)]
    diz = {i + 2: kp[i + 2, :2] for i in kalca if _gor(kp, i + 2)}
    # gövde ekseni (aşağı yön) ve boyu
    if omuz:
        Sc = np.mean([kp[i, :2] for i in omuz], axis=0)
        ax = Hc - Sc
        govde = float(np.linalg.norm(ax))
    else:
        govde = 0.0
    if govde < 1:
        if diz:
            ax = np.mean(list(diz.values()), axis=0) - Hc
            govde = float(np.linalg.norm(ax)) * 1.1
        if govde < 1:
            return []
    down = ax / max(np.linalg.norm(ax), 1e-6)
    perp = np.array([-down[1], down[0]])
    uyluk_boy = np.mean([np.linalg.norm(diz[i + 2] - H[i]) for i in kalca if i + 2 in diz]) if diz else govde
    uyluk_boy = max(float(uyluk_boy), 0.4 * govde)
    polys = []
    # bel bandı
    if len(kalca) == 2:
        yari = max(BEL_YARI * np.linalg.norm(H[11] - H[12]) / 2 + 0.25 * uyluk_boy, YARI_KALCA * uyluk_boy)
    else:
        yari = max(0.6 * govde, YARI_KALCA * uyluk_boy)
    G = Hc - down * GOBEK * govde
    alt = Hc + down * 0.15 * uyluk_boy
    polys.append(np.array([G - perp * yari, G + perp * yari, alt + perp * yari, alt - perp * yari]))
    # uyluklar
    for i in kalca:
        Hi = H[i]
        if i + 2 in diz:
            K = diz[i + 2]
            d = K - Hi
            L = float(np.linalg.norm(d))
            if L < 1:
                continue
            u = d / L
            if _gor(kp, i + 4):
                alt_ = K + DIZ_ALT * (kp[i + 4, :2] - K)
            else:
                alt_ = K + DIZ_ALT_UYLUK * d
        else:
            u, L = down, uyluk_boy
            alt_ = Hi + u * L * (1 + DIZ_ALT_UYLUK)
        p = np.array([-u[1], u[0]])
        polys.append(np.array([Hi - p * YARI_KALCA * L - u * 0.1 * L, Hi + p * YARI_KALCA * L - u * 0.1 * L,
                               alt_ + p * YARI_DIZ * L, alt_ - p * YARI_DIZ * L]))
        if UYLUK_DIKEY and (i + 2 not in diz or kp[i + 2, 2] < UYLUK_DIZ_ZAYIF) and down[1] < UYLUK_DIKEY:
            # Diz görünmüyor ve gövde eğik: uyluk gövde ekseni boyunca değil yere doğru iniyor (BB 2:00 Walt öne eğilmiş,
            # gömlek + külot; uyluk sol altta açık kalıyordu, v12 ic_sahne_tarama). Dikey aşağı ikinci dörtgen; iz
            # maskesiyle kesiştiği için yalnız kişinin kendi pikselleri.
            # Boy en az gövde boyu: zayıf diz yanlış yerdeyse (gömlek üstü) L kısa kalıyordu (BB 2:00.8)
            Lv = 1.6 * max(L, govde)   # 1.0: 2:00.8 sol altta uyluğun %43ü açık; 1.6: tamamı
            v_ = np.array([0.0, 1.0]); q_ = np.array([-1.0, 0.0]); a2 = Hi + v_ * Lv * (1 + DIZ_ALT_UYLUK)
            polys.append(np.array([Hi - q_ * YARI_KALCA * Lv - v_ * 0.1 * Lv, Hi + q_ * YARI_KALCA * Lv - v_ * 0.1 * Lv,
                                   a2 + q_ * YARI_DIZ * Lv, a2 - q_ * YARI_DIZ * Lv]))
    return polys


def _omuzdan_kalca(kp: np.ndarray) -> np.ndarray | None:
    """İki omuz görünür, kalça görünmez → kalça omuzlardan OMUZ_GOVDE × omuz genişliği aşağıda (omuz çizgisine dik).
    Sentetik kalça noktaları tam güvenle yazılır; dizler olduğu gibi kalır (yoksa uyluk gövde ekseninde uzatılır)."""
    if not (_gor(kp, 5) and _gor(kp, 6)) or _gor(kp, 11) or _gor(kp, 12):
        return None
    S5, S6 = kp[5, :2].astype(float), kp[6, :2].astype(float)
    w = float(np.linalg.norm(S6 - S5))
    if w < 8:
        return None
    u = (S6 - S5) / w
    down = np.array([-u[1], u[0]])
    if down[1] < 0:
        down = -down
    Sc = (S5 + S6) / 2
    Hc = Sc + down * OMUZ_GOVDE * w
    k2 = kp.astype(float).copy()
    k2[11, :2], k2[12, :2] = Hc + (S5 - Sc) * 0.8, Hc + (S6 - Sc) * 0.8
    k2[11, 2] = k2[12, 2] = 1.0
    return k2


def _yalniz_diz(kp: np.ndarray) -> list[np.ndarray]:
    """Kalça kadraj dışı (bacak yakın planı): dizden yukarı, baldır doğrultusunun tersine kare kenarına kadar uyluk.
    Diz de bilek de görünmüyorsa şerit yok."""
    polys = []
    for k in (13, 14):
        if not (_gor(kp, k) and _gor(kp, k + 2)):
            continue
        K, A = kp[k, :2], kp[k + 2, :2]
        d = K - A
        L = float(np.linalg.norm(d))
        if L < 1:
            continue
        u = d / L                      # bilekten dize, yani yukarı
        p = np.array([-u[1], u[0]])
        alt_ = K - DIZ_ALT * d
        ust = K + u * 3 * L            # kare dışına taşar, maske keser
        polys.append(np.array([alt_ - p * 0.45 * L, alt_ + p * 0.45 * L, ust + p * 0.7 * L, ust - p * 0.7 * L]))
    return polys


def kol_maskesi(kp: np.ndarray, shape: tuple) -> np.ndarray:
    """Kol ve el bölgesi (omuz-dirsek-bilek kalın çizgisi, bilekten ileri el payı). Giysi modeli bacak hizasına inen
    önkolu BACAK sayıyordu (The Boys 388 sn yukarıdan çekimde dizdeki eller, 218 sn tezgâha eğilen adam): ölçümden
    düşülür. Karartmadan düşülmez: açık şeritte kucaktaki el de kararır, zararsız."""
    m = np.zeros(shape, np.uint8)
    for s_, e, w_ in ((5, 7, 9), (6, 8, 10)):
        if not (_gor(kp, e) and _gor(kp, w_)):
            continue
        E, W_ = kp[e, :2], kp[w_, :2]
        L = float(np.linalg.norm(W_ - E))
        if L < 1:
            continue
        el = W_ + (W_ - E) * KOL_EL
        t = max(3, int(KOL_KALIN * L))
        cv2.line(m, tuple(np.round(E).astype(int)), tuple(np.round(el).astype(int)), 1, t)
        cv2.circle(m, tuple(np.round(el).astype(int)), t, 1, -1)
        if _gor(kp, s_):
            cv2.line(m, tuple(np.round(kp[s_, :2]).astype(int)), tuple(np.round(E).astype(int)), 1, t)
    return m.astype(bool)


def kiyafet_cekimleri(tohum: list, shots: list, fps: float, sn: float | None = None, uc: float | None = None) -> set:
    """Kıyafet (iç çamaşırı) sahnesi çekimleri. Ardışık tohumlar arası boşluk ≤ sn ise aradaki bütün çekimler girer.
    Aralık uçları uc sn genişler: sahne tohumdan sonra kısa süre sürüyor (BB 521 41:21 Walt külot yakın planı, son tohum
    519 41:24'te bitiyor; v13 36:23 anlık açılma). Tek tohum genişlemez (BB 125 oto yıkama gürültüsü).
    shots: [(bas_kare, son_kare), ...]."""
    sn = KIYAFET_SN if sn is None else sn
    uc = KIYAFET_UC if uc is None else uc
    out: set = set()
    for a, b in zip(tohum, tohum[1:]):
        if 0 < b - a and (shots[b][0] - shots[a][1]) / fps <= sn:
            out |= set(range(a, b + 1))
    ek = set()
    for sh in out:
        for d in (-1, 1):
            k = sh + d
            while 0 <= k < len(shots) and k not in out and \
                    (shots[k][0] - shots[sh][1] if d > 0 else shots[sh][0] - shots[k][1]) / fps <= uc:
                ek.add(k); k += d
    return out | ek


def kanitli_araliklar(cek: set, vlm: dict, esik: float) -> set:
    """cek'in kesintisiz parçalarından, hiçbir çekiminde max(ic, ic_gor) ≥ esik olmayanı atar. Çekimlerinden birinin VLM
    cevabı yoksa parça kalır (kanıt yokluğu değil, soru yokluğu)."""
    out: set = set()
    parca: list = []
    for sh in sorted(cek) + [None]:
        if parca and (sh is None or sh != parca[-1] + 1):
            v = [vlm.get(str(k)) for k in parca]
            if any(not isinstance(x, dict) or "ic_gor" not in x for x in v) or \
                    max(max(x.get("ic", 0), x["ic_gor"]) for x in v) >= esik:
                out |= set(parca)
            parca = []
        if sh is not None:
            parca.append(sh)
    return out


def ic_sahne_cekimleri(ic_gor: dict, shots: list, fps: float) -> set:
    """VLM'in "iç çamaşırı görünüyor" dediği çekim kümelerinin (aradakiler dahil) çekimleri. ic_gor: {çekim: skor}."""
    kume: list = []
    for s in sorted(k for k, v in ic_gor.items() if v >= IC_GOR_ESIK):
        if kume and (shots[s][0] - shots[kume[-1][-1]][1]) / fps <= IC_SAHNE_SN:
            kume[-1].append(s)
        else:
            kume.append([s])
    out: set = set()
    for k in kume:
        if len(k) >= IC_SAHNE_N and max(ic_gor[x] for x in k) >= IC_SAHNE_EN:
            out |= kiyafet_cekimleri(k, shots, fps, sn=IC_SAHNE_SN, uc=IC_SAHNE_UC)
    # Araya kurgulanan başka mekân / el yakın planı (BB E04 408-412 restoran 0.000-0.004); bacak yakın planları ≥ 0.04
    return {x for x in out if ic_gor.get(x, 0) >= IC_SAHNE_ALT}


def _giyinik(tr: dict) -> bool:
    """İzin JoyTag ortancalarında giyinik imzası: yelek / kot / kırmızı gömlek / pantolon. Denim değil: kot önlük
    (BB 2881 Walt önlük + külot, denim 0.16)."""
    m_ = lambda ks: float(np.median([max(x["tags"].get(k, 0) for k in ks) for x in tr["samples"]]))
    return (m_(("vest", "red_vest")) >= KIYAFET_YELEK or m_(("jeans",)) >= KIYAFET_KOT
            or m_(("red_shirt",)) >= KIYAFET_KIRMIZI or m_(("pants",)) >= KIYAFET_PANTOLON)


def _kaydir(m: np.ndarray, dx: int, dy: int) -> np.ndarray:
    """Maskeyi (dx, dy) kaydır, dışarı taşan kısım düşer."""
    h, w = m.shape
    out = np.zeros_like(m)
    xs, xd = (slice(0, w - dx), slice(dx, w)) if dx >= 0 else (slice(-dx, w), slice(0, w + dx))
    ys, yd = (slice(0, h - dy), slice(dy, h)) if dy >= 0 else (slice(-dy, h), slice(0, h + dy))
    if abs(dx) < w and abs(dy) < h:
        out[yd, xd] = m[ys, xs]
    return out


def serit_maskesi(kp: np.ndarray, shape: tuple) -> np.ndarray:
    m = np.zeros(shape, np.uint8)
    for poly in serit_poligonlari(kp):
        cv2.fillConvexPoly(m, np.round(poly).astype(np.int32), 1)
    return m.astype(bool)


class Giysi:
    """SegFormer-B2 giysi ayrıştırma (ATR 18 sınıf), CPU. Kişi kırpımında her piksele sınıf verir; şeritteki
    BACAK sınıfı (çıplak bacak derisi) payı açıklık ölçüsüdür. Renk eşiği karanlık/ters ışıklı teni bulamıyordu
    (Spartacus klip 186: gölgedeki koyu tenli gladyatörün uyluğu Y≈20, Cr≈130, Cb≈124 — deri peştamalla aynı),
    giysi modeli ise peştamal/etek ile bacağı ayırıyor."""
    MEAN = np.array([0.485, 0.456, 0.406], np.float32)
    STD = np.array([0.229, 0.224, 0.225], np.float32)

    def __init__(self, threads: int | None = None):
        import onnxruntime as ort
        from .models import fetch
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads or int(os.environ.get("POZ_THREADS", "8"))
        so.log_severity_level = 3
        self.sess = ort.InferenceSession(str(fetch("giysi")), so, providers=_provs(fetch("giysi")))

    def __call__(self, bgr: np.ndarray) -> np.ndarray:
        """BGR kırpım → sınıf haritası (kırpım boyunda). Uzun kenar GIYSI_BOY'a ölçeklenir (32'nin katı)."""
        h, w = bgr.shape[:2]
        r = GIYSI_BOY / max(h, w)
        nh, nw = max(32, int(round(h * r / 32)) * 32), max(32, int(round(w * r / 32)) * 32)
        x = cv2.resize(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB), (nw, nh), interpolation=cv2.INTER_LINEAR)
        x = ((x.astype(np.float32) / 255 - self.MEAN) / self.STD).transpose(2, 0, 1)[None]
        lg = self.sess.run(None, {"pixel_values": np.ascontiguousarray(x)})[0][0]
        return cv2.resize(lg.argmax(0).astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST)


# ---------------------------------------------------------------- iz eşleme
def eslestir(kisiler: list, labels: np.ndarray) -> dict[int, np.ndarray]:
    """Poz kişilerini etiket haritasındaki kişilere bağlar: gövde/bacak noktalarının (5-16) çevresindeki etiket oyu.
    → {etiket: kp}. Açgözlü: her etiket ve her poz bir kez."""
    h, w = labels.shape
    adaylar = []
    for n, (_, kp) in enumerate(kisiler):
        oy: dict[int, int] = {}
        for j in range(5, 17):
            if kp[j, 2] < KP_GUVEN:
                continue
            x, y = int(kp[j, 0]), int(kp[j, 1])
            if not (0 <= x < w and 0 <= y < h):
                continue
            pat = labels[max(0, y - 3):y + 4, max(0, x - 3):x + 4]
            vals, cnt = np.unique(pat[pat > 0], return_counts=True)
            if len(vals):
                lab = int(vals[np.argmax(cnt)])
                oy[lab] = oy.get(lab, 0) + 1
        for lab, v in oy.items():
            if v >= 2:
                adaylar.append((v, n, lab))
    out, kul = {}, set()
    for v, n, lab in sorted(adaylar, reverse=True):
        if lab in out or n in kul:
            continue
        out[lab] = kisiler[n][1]
        kul.add(n)
    return out


# ---------------------------------------------------------------- önbellek (analiz sonrası, CPU)
def _yol(work: Path) -> Path:
    return work / "avret.json"


def _anahtar(work: Path) -> list:
    return [SURUM, (work / "analysis.json").stat().st_mtime, ADIM, GOBEK, DIZ_ALT, YARI_KALCA, YARI_DIZ, BEL_YARI,
            GIYSI_BOY, GIYSI_ADIM, GIYSI_EMIN, KOL_KALIN, KOL_EL] + (["etek2"] if ETEK else [])


def _imza(analysis: dict) -> str:
    """Önbelleğin gerçekten bağlı olduğu içerik: çekimler + kare başına (kopya, iz kimlikleri). analysis.json'a renk
    histogramı gibi ek alan yazılınca mtime değişiyor ama poz/iz eşleşmesi aynı kalıyor (2 Ara: renk adımı BB ve 127
    korpus önbelleğini boşuna sildi)."""
    import hashlib
    h = hashlib.sha1(json.dumps(analysis["shots"]).encode())
    for f in analysis["frames"]:
        h.update(("d" if "dup" in f else "") .encode())
        # Kimlik kayması parçası (video._kimlik_kaymasi, kimlik + 3_000_000) render'da yazılır; imzayı değiştirip tüm
        # bölümün poz önbelleğini sildirmesin. Parça tamamen kararan kadın izi, avret bandına ihtiyacı yok.
        h.update(",".join(str(c["track"] % 3_000_000 if isinstance(c["track"], int) else c["track"])
                          for c in f.get("chars") or []).encode() + b";")
    return h.hexdigest()


def vlm_oku(work: str | Path) -> dict | None:
    """Serit'e verilecek VLM sözlüğü: vlm.json (çekim → cevaplar) + "_ic_gor_iz" (vlm_icgor.json, iz → [P])."""
    work = Path(work)
    if not (work / "vlm.json").exists():
        return None
    v = json.loads((work / "vlm.json").read_text())
    if (work / "vlm_icgor.json").exists():
        v["_ic_gor_iz"] = json.loads((work / "vlm_icgor.json").read_text())
    if (work / "vlm_pantolon.json").exists():
        v["_pantolon_iz"] = json.loads((work / "vlm_pantolon.json").read_text())
    return v


def oku(work: Path, analysis: dict | None = None) -> dict:
    """Önbellek: anahtar (sürüm + ayarlar + analysis.json mtime) eşitse doğrudan; yalnız mtime farklıysa içerik imzası
    (_imza) eşitse korunur ve anahtar güncellenir."""
    p = _yol(work)
    k = json.loads(json.dumps(_anahtar(work)))
    if p.exists():
        d = json.loads(p.read_text())
        a = d.get("anahtar") or []
        if a == k:
            return d
        if len(a) == len(k) and a[:1] + a[2:] == k[:1] + k[2:] and d.get("imza"):
            if analysis is None:
                analysis = json.loads((work / "analysis.json").read_text())
            if d["imza"] == _imza(analysis):
                d["anahtar"] = k
                d["_tazelendi"] = True   # _yaz diske işler; dosyaya girmez
                return d
    return {"anahtar": k, "kareler": {}}


def ornek_kareler(analysis: dict, araliklar: list | None = None) -> list[int]:
    """Poz çıkarılacak kaynak kareler: her çekimde ADIM karede bir, kişi içeren, kopya olmayan."""
    frames = analysis["frames"]
    out = []
    for a, b in analysis["shots"]:
        if araliklar and not any(a <= y and x <= b for x, y in araliklar):
            continue
        son = -10 ** 9
        for i in range(a, b + 1):
            if "dup" in frames[i] or not frames[i].get("chars"):
                continue
            if i - son >= ADIM:
                out.append(i)
                son = i
    if araliklar:
        out = [i for i in out if any(x - ARA_MAX <= i <= y + ARA_MAX for x, y in araliklar)]
    return out


def hazirla(work: str | Path, analysis: dict | None = None, araliklar: list | None = None, quiet: bool = False) -> dict:
    """Eksik örnek karelerde poz + giysi ölçümü (CPU). Kare tam çözünürlükte okunur: poz/geometri maske
    çözünürlüğünde, giysi kırpımı tam çözünürlükten (küçük figürde ayrıntı)."""
    work = Path(work)
    if analysis is None:
        analysis = json.loads((work / "analysis.json").read_text())
    d = oku(work, analysis)
    hedef = [i for i in ornek_kareler(analysis, araliklar) if str(i) not in d["kareler"]]
    if not hedef:
        return _yaz(work, d, analysis)
    fps = analysis["fps"]
    poz, giysi = Poz(), Giysi()
    son_giysi: dict[str, int] = {}
    for k in sorted(d["kareler"], key=int):
        for t, v in d["kareler"][k].items():
            if v[1] is not None:
                son_giysi[t] = int(k)
    t0 = time.time()
    hset = set(hedef)
    # Ardışık blokları tek ffmpeg okumasıyla geç (arama pahalı, kod çözme ucuz)
    bloklar, cur = [], [hedef[0], hedef[0]]
    for i in hedef[1:]:
        if i - cur[1] <= 120:
            cur[1] = i
        else:
            bloklar.append(cur)
            cur = [i, i]
    bloklar.append(cur)
    yapilan = 0
    for a, b in bloklar:
        cmd = ["ffmpeg", "-v", "error", "-ss", f"{a / fps:.4f}", "-i", analysis["source"], "-an", "-sn",
               "-frames:v", str(b - a + 1), "-f", "rawvideo", "-pix_fmt", "bgr24",
               "pipe:1"]
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE)
        W_, H_ = analysis["width"], analysis["height"]
        n = W_ * H_ * 3
        for i in range(a, b + 1):
            buf = p.stdout.read(n)
            if len(buf) < n:
                break
            if i not in hset:
                continue
            tam = np.frombuffer(buf, np.uint8).reshape(H_, W_, 3)
            d["kareler"][str(i)] = _kare(tam, poz, giysi, son_giysi, work, analysis, i)
            yapilan += 1
            if not quiet and yapilan % 50 == 0:
                print(f"\r  avret pozu {yapilan}/{len(hedef)} ({time.time() - t0:.0f} sn)", end="", file=sys.stderr)
        p.stdout.close()
        p.wait()
    if not quiet:
        print(f"\r  avret pozu {yapilan}/{len(hedef)} ({time.time() - t0:.0f} sn)", file=sys.stderr)
    return _yaz(work, d, analysis, zorla=True)


def _yaz(work: Path, d: dict, analysis: dict, zorla: bool = False) -> dict:
    """İmzayı ekleyip yaz: yeni kare eklendiyse, oku anahtarı tazelediyse ya da eski önbellekte imza yoksa."""
    tazelendi = d.pop("_tazelendi", False)
    if zorla or tazelendi or not d.get("imza"):
        d["imza"] = _imza(analysis)
        tmp = _yol(work).with_suffix(".part")
        tmp.write_text(json.dumps(d, separators=(",", ":")))
        tmp.replace(_yol(work))
    return d


def _kare(tam: np.ndarray, poz: Poz, giysi: Giysi, son_giysi: dict, work: Path, analysis: dict, i: int) -> dict:
    """→ {iz: [kp (17x3, yuvarlanmış), açıklık oranı | None, iz maskesi kutusu]}. Oran yalnız şerit yeterince büyükse
    ve izin son giysi ölçümü GIYSI_ADIM'dan eskiyse hesaplanır (CPU süresi)."""
    labels = cv2.imread(str(work / "masks" / f"{i:06d}.png"), cv2.IMREAD_GRAYSCALE)
    if labels is None:
        return {}
    H, W = labels.shape
    img = cv2.resize(tam, (W, H), interpolation=cv2.INTER_AREA)   # poz ve geometri maske çözünürlüğünde
    fx, fy = tam.shape[1] / W, tam.shape[0] / H                   # giysi kırpımı tam çözünürlükten (küçük figür)
    chars = analysis["frames"][i]["chars"]
    out = {}
    for lab, kp in eslestir(poz(img), labels).items():
        if not 1 <= lab <= len(chars):
            continue
        t = str(chars[lab - 1]["track"])
        m = labels == lab
        ys, xs = np.nonzero(m)
        kutu = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
        sm = serit_maskesi(kp, labels.shape) & m
        olc = sm & ~kol_maskesi(kp, labels.shape)   # ölçüm kolsuz şeritte
        oran = None
        if int(olc.sum()) >= TEN_MIN_PX and i - son_giysi.get(t, -10 ** 9) >= GIYSI_ADIM:
            x1, y1, x2, y2 = kutu
            px, py = int(0.1 * (x2 - x1)) + 4, int(0.1 * (y2 - y1)) + 4
            x1, y1, x2, y2 = max(0, x1 - px), max(0, y1 - py), min(W, x2 + px), min(H, y2 + py)
            cls = giysi(tam[int(y1 * fy):int(y2 * fy), int(x1 * fx):int(x2 * fx)])
            cls = cv2.resize(cls, (x2 - x1, y2 - y1), interpolation=cv2.INTER_NEAREST)[olc[y1:y2, x1:x2]]
            # Payda: modelin kişi dediği pikseller. Model emin olmadığı yeri arka plan sayıyor (uzak, bulanık figür);
            # o pikseller oranı sıfıra çekiyordu. Kişi payı GIYSI_EMIN'in altındaysa ölçüm yok sayılır. Renk (YCrCb ten
            # aralığı) yedeği denendi, kaldırıldı: The Boys 123 sn takım elbiseli adamda lazer ışığını ten saydı (0.97),
            # Spartacus yakın planında da fayda etmedi.
            kisi = cls > 0
            if kisi.mean() >= GIYSI_EMIN:
                oran = round(float(np.isin(cls[kisi], BACAK).mean()), 3)
                if ETEK:   # etek payı ayrı saklanır; Serit yalnız çıplak/iç çamaşırı etiketli izde ekler
                    oran = [oran, round(float((cls[kisi] == 5).mean()), 3)]
            son_giysi[t] = i
        out[t] = [np.round(kp, 1).tolist(), oran, kutu]
    return out


# ---------------------------------------------------------------- render tarafı
def _kutu(m: np.ndarray):
    ys, xs = np.nonzero(m)
    if not len(xs):
        return None
    return np.array([xs.min(), ys.min(), xs.max() + 1, ys.max() + 1], np.float32)


class Serit:
    """Kare → avret şeridi (maske çözünürlüğünde bool) ya da None. Tamamen karartılan izlerin bedeni zaten kapalı;
    birleşim zararsız, parçalı karartmada açık kalan uyluk böylece kapanır.

    Karar iz × çekim düzeyinde (aşağıda). Anahtar noktalar iki yandaki poz örneğinden
    doğrusal ara değerle; ARA_MAX içinde poz yoksa (yakın planda poz modeli kişiyi bulamıyor) izin TASI_MAX içindeki
    en yakın pozu iz maskesinin kutusuna göre taşınır."""

    def atr_delen(self, t: str) -> set:
        """Giyinik vetosunu delen çekimler: ATR ölçümlerinin ≥ ATR_DEL_PAY'ı bacak derisi ≥ ATR_DEL_ORAN."""
        if ATR_DEL_ORAN <= 0:
            return set()
        ss = self.iz_ornek_.get(t) or []
        if not ss or float(np.median([max(x["tags"].get(k, 0) for k in ATR_DEL_ETIKET) for x in ss])) < ATR_DEL_JT:
            return set()
        return {sh for (t_, sh), v in self._oran.items() if t_ == t and len(v) >= ATR_DEL_MIN
                and sum(o >= ATR_DEL_ORAN for o in v) >= ATR_DEL_PAY * len(v)}

    def __init__(self, analysis: dict, veri: dict, masks, vlm: dict | None = None):
        self.frames, self.masks = analysis["frames"], masks
        self.shape = tuple(analysis["mask_size"][::-1])
        shot = np.zeros(len(self.frames), int)
        for n, (a, b) in enumerate(analysis["shots"]):
            shot[a:b + 1] = n
        self.shot = shot
        # Etek payı yalnız JoyTag'in çıplak ten / iç çamaşırı gördüğü izde sayılır: tek başına parti/sınıf sahnesinde
        # giyinik kişilerin beline bant düşürüyordu (BB 53 yeni çekimin yarısı giyinik).
        ten_iz = {t for t, tr in analysis["tracks"].items() if tr.get("samples") and float(np.median(
            [max(x["tags"].get(k, 0) for k in TEN_ETIKET) for x in tr["samples"]])) >= TEN_ETIKET_ESIK}
        # SON ÇARE (kullanıcı 1 Ara: bant 18:00'e kadar güvenilir olmazsa): iç çamaşırlı erkek → baş hariç tüm beden.
        # İz ten_iz'de (çıplak gövdeli erkek etiketi) ve çekimin VLM sorusu "yalnız iç çamaşırı" (ic) evet, "kadın"
        # (ic_kadin) hayır. Baş (saç dahil) açık kalır: kullanıcı "erkekte saçı kapatmaya gerek yok".
        self.tam: set = set()
        # Son çare YEDEĞİ: bant çizilemeyen karede (poz yok / şerit boş) baş hariç tüm gövde. Her karede tüm gövde değil:
        # Spartacus 186'da peştamal bandı çalışırken tüm gladyatörleri siluet yapıyordu (1 Ara 18:45).
        self.tam_yedek: set = set()
        self._ham: dict = {}   # (iz, kare) → baş yedek kesiminden önceki maske (yalnız taşıma merkezi için)
        self.genis: set = set()   # yalnız şerit genişletme (tam siluet geri dönüşü yok)
        self._olcek = analysis["mask_size"][0] / max(analysis.get("width", analysis["mask_size"][0]), 1)
        if ERKEK_TAM and vlm:
            for t in ten_iz:
                r_ = vlm.get(str(analysis["tracks"][t]["shot"]), {})
                if r_.get("ic", 0) >= TAM_IC and (r_.get("ic_kadin") is None or r_["ic_kadin"] < TAM_KADIN):
                    self.tam.add(t)
        # VLM bandı: çıplak gövdeli erkek izi (ten_iz) + çekimin VLM "yalnız iç çamaşırı" cevabı evet → iz açık (bant).
        # Ters ışıkta giysi modeli ölçemiyor (BB 0:26 araba: oran hep None, dizler açık). ic_kadin'e bakılmaz: bant
        # kadında da zararsız (zaten karartılıyor), Qwen bu çekimde Walt'a "kadın" diyordu.
        self.vlm_ac: set = set()
        self._ten = ten_iz
        if VLM_BANT and vlm:
            # Eşik ten_iz'den düşük (0.08): aynı kişi çekimde ikinci ize bölününce JoyTag skoru düşüyor (BB 50:03 koridor)
            for t, tr in analysis["tracks"].items():
                if not tr.get("samples") or vlm.get(str(tr["shot"]), {}).get("ic", 0) < TAM_IC:
                    continue
                if float(np.median([max(x["tags"].get(k, 0) for k in TEN_ETIKET) for x in tr["samples"]])) >= VLM_TEN_ESIK:
                    self.vlm_ac.add(t)
            # Çekim düzeyi: kişi kısa izlere bölünüyor (BB 50:03 Walt 9 parça, çoğu 1-3 örnek, etiket skoru düşük) →
            # çekimde bir iz geçtiyse çekimin tüm izleri (fazla: aynı çekimdeki giyinik kişide bel bandı, zararsız)
            cek_ = {analysis["tracks"][t]["shot"] for t in self.vlm_ac}
            self.vlm_ac |= {t for t, tr in analysis["tracks"].items() if tr["shot"] in cek_}
        self.iz: dict[str, list] = {}       # iz → [(kare, kp, oran, çekim, kutu)]
        self._oran: dict[tuple, list] = {}  # (iz, çekim) → ham ATR bacak derisi oranları
        self.iz_ornek_ = {t: tr.get("samples", []) for t, tr in analysis["tracks"].items()}
        # Kimlik bölmesi (video._split_identity_switch, decide içinde, render'da Serit'ten ÖNCE): önbellek ebeveyn
        # kimliğiyle; bölünme noktasından sonraki kayıtlar yeni ize yönlenir (BB çekim 751: 3468 → 3517, bant düşüyordu)
        bolme_: dict[str, list] = {}
        for t_, tr_ in analysis["tracks"].items():
            if tr_.get("ust") is not None and os.environ.get("KS_AVRET_BOLME", "1") == "1":
                bolme_.setdefault(str(tr_["ust"]), []).append((tr_["first"], tr_["last"], t_))
        for f, kisiler in sorted(((int(k), v) for k, v in veri["kareler"].items())):
            for t, (kp, oran, kutu) in kisiler.items():
                for a_, b_, yeni_ in bolme_.get(t, ()):
                    if a_ <= f <= b_ and yeni_ not in kisiler:
                        t = yeni_
                        break
                if isinstance(oran, list):
                    oran = oran[0] + (oran[1] if t in ten_iz else 0.0)
                acik = None if oran is None else oran >= TEN_ESIK
                if oran is not None:
                    self._oran.setdefault((t, int(shot[f])), []).append(float(oran))
                self.iz.setdefault(t, []).append((f, np.array(kp, np.float32), acik, int(shot[f]),
                                                  np.array(kutu, np.float32)))
        # Karar iz × çekim düzeyinde: giysi kişi içinde çekim boyu değişmiyor; örnek örnek karar titriyordu (aynı
        # gladyatör 0.43 / 0 / 0.26: bacak bir kalkanın arkasında, bir kadraj dışında). Ölçümlerin en az ACIK_PAY'ı
        # eşiği geçerse iz o çekimde açık. Hiç ölçümü olmayan iz (uzak/bulanık: model emin değil) çekimde en az
        # BAGLAM_MIN ölçülmüş iz varsa ve onların BAGLAM_PAY'ı açıksa açık sayılır (gladyatör eğitimi, plaj).
        olc: dict[tuple, list] = {}
        for t, ss in self.iz.items():
            for x in ss:
                if x[2] is not None:
                    olc.setdefault((t, x[3]), []).append(x[2])
        iz_acik = {k: float(np.mean(v)) >= ACIK_PAY for k, v in olc.items()}
        for t in self.vlm_ac:
            for x in self.iz.get(t, []):
                iz_acik[(t, x[3])] = True
        # Çekim yayılımı: çekimde açık bir çıplak gövdeli erkek izi varsa çekimin diğer izleri de açık (kişi kısa izlere
        # bölünüyor: BB 2484 sn Walt iz 2760/2766 bantsız, ana iz 2754 açıktı). Pozsuz olanlar vlm_ac yoluna (maske − kafa).
        if CEKIM_YAY:
            # Yalnız alt gövde kanıtı olan çekimler (açık çıplak gövdeli izin o çekimdeki bir örneğinde kalça/iç çamaşırı
            # etiketi ≥ ALT_ESIK). JoyTag gürültüsü sınıf/parti kalabalığını da ten_iz yapıyordu (1 Ara A/B tablosu).
            def _alt_kanit(t, sh):
                return any(max(x["tags"].get(k, 0) for k in ALT_ETIKET) >= ALT_ESIK
                           for x in analysis["tracks"][t].get("samples", []) if self.shot[x["frame"]] == sh)
            cek_ = {sh for (t, sh), v in iz_acik.items() if v and t in ten_iz and _alt_kanit(t, sh)}
            # Komşu çekim (±1): aynı sahnenin devamı, etiketler örtülü (ateş/ot; BB 50:55 çekim 701, ten 0.06, önceki
            # çekim VLM ic 0.97). Komşuda ten_iz ya da nude ortancası ≥ KOMSU_NUDE olan izler de dahil.
            def _ciplak(t, tr):
                return bool(tr.get("samples")) and (t in ten_iz or float(np.median(
                    [x["tags"].get("nude", 0) for x in tr["samples"]])) >= KOMSU_NUDE)
            komsu_, komsu1_ = set(), set()
            if CEKIM_KOMSU:
                # Zincirleme (BB 0:30 çekim 7: kanıt çekim 5'te, sürücü Walt iki çekim ötede külotla, tek adım yetmedi):
                # komşu çekimde çıplak gövdeli iz varsa o çekim de tohum olur, en çok KOMSU_ADIM adım.
                iz_sh_ = {}
                for t, tr in analysis["tracks"].items():
                    iz_sh_.setdefault(tr["shot"], []).append((t, tr))
                gorulen_, uc_ = set(cek_), set(cek_)
                for adim_ in range(KOMSU_ADIM):
                    yeni_ = {sh + d for sh in uc_ for d in (-1, 1)} - gorulen_
                    komsu_ |= yeni_; gorulen_ |= yeni_
                    if adim_ == 0:
                        komsu1_ = set(yeni_)
                    uc_ = {sh for sh in yeni_ if any(_ciplak(t, tr) for t, tr in iz_sh_.get(sh, []))}
                    if not uc_:
                        break
            def _komsu_iz(t, tr):
                return tr["shot"] in komsu_ and _ciplak(t, tr)
            for t, tr in analysis["tracks"].items():
                # Yalnız kendisi de çıplak gövdeli görünen izler (giyinik kalabalık hariç: sınıf/parti çekimleri, 1 Ara)
                # ya da kendi örneğinde alt gövde etiketi olan iz (çıplak gövde etiketi yok ama iç çamaşırı yakın planı:
                # BB 41:27 iz 2767, v5 denetimi) → ten kümesine de alınır, ALT_MASKE yolundan maske − kafa
                uzak_ = tr["shot"] in komsu_ and tr["shot"] not in komsu1_
                if uzak_:
                    # Zincirin 2.+ adımı: kanıttan uzak, giyinik sahneye taşabiliyor (BB 25:03 baskın, 42:05 laboratuvar:
                    # tam siluet koca siyah leke) → yalnız çıplak gövdeli iz, yalnız bel-diz şeridi
                    if _ciplak(t, tr):
                        ten_iz.add(t)
                        self.genis.add(t)   # şerit genişletilir (oturan sürücü: dar şerit uylukta bitiyordu, BB 0:31)
                        for x in self.iz.get(t, []):
                            iz_acik[(t, x[3])] = True
                    continue
                if CEKIM_KOMSU and tr["shot"] in komsu_ and not _komsu_iz(t, tr):
                    # Komşu çekimde giyinik görünen iz de en az bel-diz bandı alır: gömlek + külot, kadraj belden kesik
                    # (BB 52:48 çekim 738, VLM ic 0.0002, ten etiketi yok; v1'den beri görünür) → yalnız şerit, tam değil
                    for x in self.iz.get(t, []):
                        iz_acik[(t, x[3])] = True
                    continue
                if (tr["shot"] in cek_ and (t in ten_iz or _alt_kanit(t, tr["shot"]))) or _komsu_iz(t, tr):
                    ten_iz.add(t)
                    # Son çare (kullanıcı 1 Ara: "18.00'a kadar güvenilir seviyede düzeltemediysek"): iç çamaşırı kanıtlı
                    # çekimde poz çoğu karede yok, şerit boş kalıyor (BB 41:27 iz 2767) → baş hariç tüm gövde
                    if CEKIM_TAM:
                        self.tam_yedek.add(t)
                    self.vlm_ac.add(t)
                    for x in self.iz.get(t, []):
                        iz_acik[(t, x[3])] = True
        # İç çamaşırı: giysi modelinde (ATR) iç çamaşırı sınıfı yok; külot şeridi kaplayınca ten oranı eşiğin altında
        # kalıyor, kişi giyinik sayılıyordu (BB S01E01 2471 sn: Walt önden beyaz külotla, oran 0.04-0.07 → bantsız).
        # İzin JoyTag iç çamaşırı etiketlerinin ortancası IC_ESIK'i geçerse iz o çekimde açık (fazla zararsız).
        # Ölçümsüz iz (şerit kadraj altında / giysi modeli emin değil: oran hep None): JoyTag çıplaklık/kalça/iç çamaşırı
        # ortancası OLCUMSUZ_ESIK'i geçerse açık (BB 2784 sn: Walt arkadan, külot lastiği kadrajın alt kenarında, bantsız).
        if OLCUMSUZ_ESIK > 0:
            for t, tr in analysis["tracks"].items():
                if t not in self.iz or not tr.get("samples") or any(x[2] is not None for x in self.iz[t]):
                    continue
                v_ = [max(x["tags"].get(k, 0) for k in OLCUMSUZ_ETIKET) for x in tr["samples"]]
                if float(np.median(v_)) >= OLCUMSUZ_ESIK:
                    for x in self.iz[t]:
                        iz_acik.setdefault((t, x[3]), True)
        if IC_ESIK > 0:
            for t, tr in analysis["tracks"].items():
                if t not in self.iz or not tr.get("samples"):
                    continue
                v_ = [max(x["tags"].get(k, 0) for k in IC_ETIKET) for x in tr["samples"]]
                if float(np.median(v_)) >= IC_ESIK:
                    for x in self.iz[t]:
                        iz_acik[(t, x[3])] = True
        if ALT_IZ_ESIK > 0:
            # Gömlek + külot (üst giyinik, ten etiketi yok): ten şartlı kuralların hepsi kaçırıyordu (BB 54:12-54:32 çekim
            # 749, gömlek önü açık, külot ve uyluklar; iz 3463 alt etiketi örneklerin çoğunda 0.3-0.56, hiçbiri tek başına
            # yetmiyordu). İzin alt gövde etiketlerinin %75'lik dilimi eşiği geçerse yalnız bel-diz şeridi.
            for t, tr in analysis["tracks"].items():
                sm_ = tr.get("samples") or []
                if t not in self.iz or len(sm_) < 3:
                    continue
                # 'ass' etiketi pantolonlu erkeğe arkadan da çıkıyor (BB 36:04 Walt 2341: ass 0.77, pants 0.63 → giyinik
                # bel-diz bandı, v11 taraması 2 Ara). Pantolon ortancası ALT_PANTS altındaysa sayılır.
                ek_ = ALT_ETIKET if (not ALT_PANTS or float(np.median([x["tags"].get("pants", 0) for x in sm_])) < ALT_PANTS) \
                    else tuple(k for k in ALT_ETIKET if k != "ass")
                if float(np.percentile([max(x["tags"].get(k, 0) for k in ek_) for x in sm_], 75)) >= ALT_IZ_ESIK:
                    for x in self.iz[t]:
                        iz_acik[(t, x[3])] = True
        if IC_GOR_ESIK > 0 and vlm:
            # Giyinirken/soyunurken görünen iç çamaşırı (BB 37:11 Walt Jr. kabinde kot giyiyor, kucağında boxer): JoyTag
            # ≤0.14, ten oranı 0 (boxer ten değil), "yalnız iç çamaşırı" sorusu tişörtlüye hayır. Çekimin VLM ic_gor
            # cevabı (1-3 kare maks) eşiği geçerse çekimin izleri bel-diz şeridi alır (giyinikte fazla: bel bandı).
            iz_p = vlm.get("_ic_gor_iz", {}) if IC_GOR_IZ_ESIK > 0 else {}
            for t, tr in analysis["tracks"].items():
                if t in self.iz and vlm.get(str(tr["shot"]), {}).get("ic_gor", 0) >= IC_GOR_ESIK:
                    if iz_p.get(t) and max(iz_p[t]) < IC_GOR_IZ_ESIK:
                        continue
                    for x in self.iz[t]:
                        iz_acik[(t, x[3])] = True
        if KIYAFET_SN > 0:
            # Kıyafet durumu karaktere × sahneye ait, çekime değil (kullanıcı v13 44:44-49:06: çölde iç çamaşırlı Walt
            # 50:01-57:12 boyunca; VLM ic çekimlerin çoğunda 0 — 714 sürerken uyluklar açık 0.05, 753 uzaktan 0.0005;
            # komşu zinciri ten etiketi isteyip kopuyordu). Tohum: VLM ic ≥ KIYAFET_VLM ya da izin iç çamaşırı ortancası
            # ≥ KIYAFET_IZ. Tohumlar arası boşluk ≤ KIYAFET_SN → aradaki çekimler iç çamaşırı sahnesi. Orada giyinik
            # imzası (yelek / kot) olmayan izler son çare yoluna (bel altı tamamı, pozsuzda maske − kafa).
            fps_, shots_ = analysis["fps"], analysis["shots"]
            tohum_ = sorted({int(sh) for sh, v in vlm.items() if str(sh).isdigit() and isinstance(v, dict)
                             and v.get("ic", 0) >= KIYAFET_VLM} if vlm else set())
            md_ = lambda tr, ks: float(np.median([max(x["tags"].get(k, 0) for k in ks) for x in tr["samples"]]))
            tohum_ = sorted(set(tohum_) | {tr["shot"] for tr in analysis["tracks"].values()
                                           if len(tr.get("samples") or []) >= 3 and md_(tr, ("underwear",)) >= KIYAFET_IZ})
            self.kiyafet: set = kiyafet_cekimleri(tohum_, shots_, fps_)
            if vlm and KIYAFET_KANIT > 0:
                self.kiyafet = kanitli_araliklar(self.kiyafet, vlm, KIYAFET_KANIT)
            for t, tr in analysis["tracks"].items():
                if tr["shot"] not in self.kiyafet or not tr.get("samples"):
                    continue
                if _giyinik(tr):
                    continue
                self.tam_yedek.add(t); self.vlm_ac.add(t)
                for x in self.iz.get(t, []):
                    iz_acik[(t, x[3])] = True
        # Gömlekli, pantolonu inik erkek (BB E04 15:53-16:26 banyo, uyluk yakın planı): "yalnız iç çamaşırı" sorusu hayır,
        # yakın planda kalça/omuz yok → poz şeridi boş, çekimler arası karar da yayılmıyordu; uyluk 20 sn açıktı.
        self.ic_sahne: set = set()
        if IC_SAHNE_SN > 0 and IC_GOR_ESIK > 0 and vlm:
            cek_ = ic_sahne_cekimleri({int(k): v.get("ic_gor", 0) for k, v in vlm.items()
                                       if str(k).isdigit() and isinstance(v, dict)}, analysis["shots"], analysis["fps"])
            for t, tr in analysis["tracks"].items():
                if tr["shot"] not in cek_ or t in self.tam_yedek:
                    continue
                self.ic_sahne.add(t); self.tam_yedek.add(t); self.vlm_ac.add(t)
                for x in self.iz.get(t, []):
                    iz_acik[(t, x[3])] = True
        self.giyinik: set = set()
        self.veto_delen: set = set()   # (iz, çekim): giyinik imzasına rağmen ATR uyluk derisi gördü
        if GIYINIK_VETO:
            # Giyinik imzası (yelek / kırmızı gömlek / kot) olan iz son çare yollarından (tam_yedek, vlm_ac, komşu zinciri)
            # bant almaz: kullanıcı v13 1:10/1:25 "Jesse'yi karartıyor, pantolonu var" — 51/65 topless_male 0.13 gürültüsüyle
            # ten_iz olup Walt'ın iç çamaşırı çekiminden zincirle tam bedene gidiyordu
            for t, tr in analysis["tracks"].items():
                iz_ig = (vlm or {}).get("_ic_gor_iz", {}).get(t) if IC_GOR_IZ_ESIK > 0 else None
                if vlm and vlm.get(str(tr["shot"]), {}).get("ic_gor", 0) >= IC_GOR_ESIK > 0 and (
                        not iz_ig or max(iz_ig) >= IC_GOR_IZ_ESIK):
                    continue    # giyinirken görünen iç çamaşırı (BB 466 kabinde kot + elde boxer): VLM kanıtı imzadan güçlü
                pv_ = (vlm or {}).get("_pantolon_iz", {}).get(t) if PANTOLON_VLM > 0 else None
                vlm_pant = (bool(pv_) and len(pv_) >= 3
                            and sum(p_ >= PANTOLON_VLM for p_ in pv_) >= 0.75 * len(pv_))
                # ≥ GIYINIK_MIN_ORNEK örnek: 1-2 örnekli izde imza gürültü. BB 51:07 ateşte koşan Walt (3344/3345/3347,
                # 1-2 örnek) alevden red_shirt 0.14-0.37 alıp bantsız kaldı; 3383/3384 karanlık RV ön camında VLM
                # 0.8 "pantolon" diyordu (Walt iç çamaşırıyla sürüyor). Kaçan > fazla.
                if len(tr.get("samples", [])) >= GIYINIK_MIN_ORNEK and (_giyinik(tr) or vlm_pant):
                    # Hiç bant yok: pantolonlu/yelekli kişide avret görünmüyor (çekim bağlamı ve _alt_govde yolu da kapalı)
                    self.tam_yedek.discard(t); self.vlm_ac.discard(t); self._ten.discard(t); self.genis.discard(t)
                    delen = self.atr_delen(t)
                    if not delen:
                        self.giyinik.add(t)
                    self.veto_delen |= {(t, sh) for sh in delen}
                    for x in self.iz.get(t, []):
                        iz_acik[(t, x[3])] = x[3] in delen
        for t in analysis.get("_elle_giyinik", ()):      # gözle onaylı giyinik (kolaysansur/elle.py): hiç bant yok
            for k_ in (self.tam, self.tam_yedek, self.vlm_ac, self._ten, self.genis, self.ic_sahne):
                k_.discard(t)
            self.giyinik.add(t)
            for x in self.iz.get(t, []):
                iz_acik[(t, x[3])] = False
        cekim: dict[int, list] = {}
        for (t, sh), v in iz_acik.items():
            cekim.setdefault(sh, []).append(v)
        baglam = {sh: len(v) >= BAGLAM_MIN and float(np.mean(v)) >= BAGLAM_PAY for sh, v in cekim.items()}
        self.acik: dict[str, list[bool]] = {}
        for t, ss in self.iz.items():
            self.acik[t] = [False] * len(ss) if t in self.giyinik else \
                [iz_acik[(t, x[3])] if (t, x[3]) in iz_acik else baglam.get(x[3], False) for x in ss]
        self.fr = {t: np.array([x[0] for x in ss]) for t, ss in self.iz.items()}
        # Açık izlerin JoyTag alt gövde skoru (örnek başına): poz bulunamayan yakın planda tüm maske için (_alt_govde)
        self._ornek: dict[str, list] = {}
        if ALT_ESIK > 0:
            for t, tr in analysis["tracks"].items():
                if t in self.acik and any(self.acik[t]):
                    self._ornek[t] = [(x["frame"], max(x["tags"].get(k, 0) for k in ALT_ETIKET))
                                      for x in tr.get("samples", [])]
        # Kalça odağı: giyinik de olsa arkadan kalça yakın planı (kullanıcı 2026-11-30, Batman #16 30 sn: "yürüyen adamın
        # kalça çizgisi görünüyor, karartılmalı"). Poz bu yakın planda güvensiz (tüm noktalar 0) → şerit yerine izin o
        # karedeki tüm maskesi. JoyTag ass_focus 3 örnek kayan ortancası ≥ ODAK_ESIK; GoT/Boys'ta işaretsiz izde
        # tek örnekli tetikler (asker sırtı, kalabalık) ortancada düşüyor.
        self.odak: dict[str, set] = {}       # iz → kalça odağı çekimleri
        self._serit_son: dict[str, tuple] = {}  # iz → (kare, çekim, son boş olmayan şerit)
        self._odak_son: dict[str, tuple] = {}  # iz → (kare, sağlam maske, çekim)
        self.iz_ornek = {t: tr.get("samples", []) for t, tr in analysis["tracks"].items()}
        self._kayip: dict[str, list] = {}      # son çare izi → [(kare, çekim, bant, cx, cy)] son birkaç kare (taşıma)
        self._odak_gec: dict[str, list] = {}   # iz → [(kare, çekim, ham maske)] son ODAK_TUT kare
        for t, tr in analysis["tracks"].items():
            ss = sorted(tr["samples"], key=lambda x: x["frame"])
            v = [x["tags"].get("ass_focus", 0) for x in ss]
            if sum(x >= ODAK_ESIK for x in v) < 3:     # 2 örnekli tetik: GoT 6968 yüz, Boys 685 ayakta adam
                continue
            med = [float(np.median(v[max(0, k - 1):k + 2])) >= ODAK_ESIK for k in range(len(v))]
            # Karar iz × çekim: JoyTag skoru adam yürüyüp uzaklaşınca 0.16-0.53'e düşüyor, karartma çekim ortasında
            # açılıp kapanıyordu (#16 680-710 kapalı, 660-670 ve 720-770 açık). Çekimde ≥ 2 odak örneği → tüm çekim.
            say = defaultdict(int)
            for x, m_ in zip(ss, med):
                if m_:
                    say[int(shot[x["frame"]])] += 1
            cek = {sh for sh, n_ in say.items() if n_ >= 2}
            if cek:
                self.odak[t] = cek

    def _kp(self, t: str, i: int, kutu_i):
        fr, ss = self.fr[t], self.iz[t]
        j = int(np.searchsorted(fr, i))
        cand = [k for k in (j - 1, j) if 0 <= k < len(fr) and abs(fr[k] - i) <= ARA_MAX and ss[k][3] == self.shot[i]]
        if cand:
            if not any(self.acik[t][k] for k in cand):
                return None
            if len(cand) == 2 and fr[cand[1]] != fr[cand[0]]:
                a, b = ss[cand[0]][1], ss[cand[1]][1]
                w_ = (i - fr[cand[0]]) / (fr[cand[1]] - fr[cand[0]])
                kp = a.copy()
                kp[:, :2] = a[:, :2] * (1 - w_) + b[:, :2] * w_
                kp[:, 2] = np.minimum(a[:, 2], b[:, 2])
                return kp
            return ss[cand[0]][1]
        # taşıma: aynı çekimde en yakın açık örnek, kutudan kutuya ölçek + öteleme
        best = None
        for k in (j - 1, j):
            if 0 <= k < len(fr) and abs(fr[k] - i) <= TASI_MAX and ss[k][3] == self.shot[i] and self.acik[t][k]:
                if best is None or abs(fr[k] - i) < abs(fr[best] - i):
                    best = k
        if best is None or kutu_i is None:
            return None
        k0 = ss[best][4]
        sx = (kutu_i[2] - kutu_i[0]) / max(k0[2] - k0[0], 1)
        sy = (kutu_i[3] - kutu_i[1]) / max(k0[3] - k0[1], 1)
        kp = ss[best][1].copy()
        kp[:, 0] = kutu_i[0] + (kp[:, 0] - k0[0]) * sx
        kp[:, 1] = kutu_i[1] + (kp[:, 1] - k0[1]) * sy
        return kp

    def _poz_basi(self, t: str, src: int, m: np.ndarray) -> np.ndarray | None:
        """Pozdan baş bölgesi (bool) ya da None. En yakın ölçülmüş poz (aynı çekim, ≤ ARA_MAX kare); iki yanda varsa ara
        değer. Göbek-diz şeridi asla açılmaz: yanlış baş noktası avreti göstermesin."""
        ad = [x for x in self.iz.get(t, []) if abs(x[0] - src) <= ARA_MAX and x[3] == self.shot[src]]
        on = max((x for x in ad if x[0] <= src), key=lambda x: x[0], default=None)
        so = min((x for x in ad if x[0] >= src), key=lambda x: x[0], default=None)
        olc = []                                     # [(kare, cx, cy, yarıçap)]
        yasak = np.zeros(m.shape, bool)
        sat = np.where(m.any(1))[0]
        boy = float(sat[-1] - sat[0] + 1) if len(sat) else 1.0
        for x in {id(v): v for v in (on, so) if v is not None}.values():
            kp = x[1]
            yasak |= serit_maskesi(kp, self.shape)
            g = [j for j in range(5) if kp[j, 2] >= KP_GUVEN]
            om = [j for j in (5, 6) if kp[j, 2] >= KP_GUVEN]
            if abs(x[0] - src) > KAFA_POZ_KARE or len(g) < KAFA_POZ_NOKTA or not om or \
                    float(kp[g, 2].mean()) < KAFA_POZ_GUVEN:
                continue
            if float(kp[om, 1].mean() - kp[g, 1].mean()) < KAFA_POZ_UST * boy:
                continue                              # baş omuzun belirgin üstünde değil (eğilmiş, yatay, arkadan)
            b = kp[g, :2]
            r = 1.1 * float(max(np.linalg.norm(p - q) for p in b for q in b))
            if len(om) == 2:
                r = max(r, 0.36 * float(np.linalg.norm(kp[5, :2] - kp[6, :2])))
            kal = [j for j in (11, 12) if kp[j, 2] >= KP_GUVEN]
            if kal:
                r = max(r, 0.30 * float(np.linalg.norm(kp[om, :2].mean(0) - kp[kal, :2].mean(0))))
            olc.append((x[0], *map(float, b.mean(0)), r))
        if not olc:
            return None
        if len(olc) == 2 and olc[1][0] != olc[0][0]:
            w = (src - olc[0][0]) / (olc[1][0] - olc[0][0])
            cx, cy, r = [(1 - w) * olc[0][k] + w * olc[1][k] for k in (1, 2, 3)]
        else:
            cx, cy, r = olc[0][1:]
        b = np.zeros(m.shape, np.uint8)
        cv2.ellipse(b, (int(cx), int(cy - 0.1 * r)), (max(1, int(r)), max(1, int(1.15 * r))), 0, 0, 360, 1, -1)
        b = (b > 0) & m & ~yasak
        return b if b.any() else None

    def _bassiz(self, m: np.ndarray, chars: list, t: str | None = None, src: int | None = None) -> np.ndarray:
        """Maskeden karedeki TÜM kafa kutularını (+%15, saç dahil) çıkarır: erkek başı/saçı karartılmaz (kullanıcı 1 Ara).
        Bölünmüş parçanın kendi kafası olmayabilir, komşu izin kafasının üstüne biner (BB 1:46 iz 54 / 53)."""
        o_ = self._olcek
        H_, W_ = m.shape
        alan_ = H_ * W_ / (o_ * o_)
        # Kare alanının KAFA_MAKS_PAY'ından büyük kutu sahte (bulanık yakın plan: BB 3:17 kutu 9,0-1279,714): bandı silerdi
        kutular = [h for c in chars for h in c.get("heads", []) if (h[2] - h[0]) * (h[3] - h[1]) <= KAFA_MAKS_PAY * alan_]
        if t is not None and src is not None and not any(
                c.get("heads") for c in chars if str(c["track"]) == t):
            # Yakın planda kafa dedektörü kare kare kaçırıyor (BB 50:27 iz 3302: 17 karenin 14'ünde kutu yok, ense
            # kararıyordu): aynı izin aynı çekimde ±KAFA_TUT karedeki en yakın kafa kutusu
            en_ = None
            for d_ in range(1, KAFA_TUT + 1):
                for f_ in (src - d_, src + d_):
                    if 0 <= f_ < len(self.frames) and self.shot[f_] == self.shot[src]:
                        for c_ in self.frames[f_].get("chars", []):
                            if str(c_["track"]) == t:
                                hs_ = [h for h in c_.get("heads", [])
                                       if (h[2] - h[0]) * (h[3] - h[1]) <= KAFA_MAKS_PAY * alan_]
                                if hs_:
                                    en_ = hs_[0]
                    if en_ is not None:
                        break
                if en_ is not None:
                    break
            pz_ = self._poz_basi(t, src, m) if en_ is None and KAFA_POZ else None
            if en_ is not None:
                kutular.append(en_)
            elif KAFA_UST_PAY > 0:
                # Kafa dedektörü bu izde hiç kutu vermiyor (gaz maskesi, el kamerası bulanıklığı: BB S01E01 0:42, 41:23,
                # 51:22 — Walt'ın başı tam maskeyle kararıyordu). Baş kadraj içindeyse (maske üstü kenardan aşağıda)
                # maske kutusunun üst KAFA_UST_PAY'ı çıkarılır: göbek boyun ~%38'inde, bant bu paya girmez. Maske üst
                # kenara dayanıyorsa (arkadan külot yakın planı) dokunulmaz.
                ys = np.where(m.any(1))[0]
                if len(ys) > 8 and ys[0] >= KAFA_UST_KENAR * H_ and ys[-1] - ys[0] >= KAFA_MIN_BOY * H_:
                    y_ = ys[0] + int(KAFA_UST_PAY * (ys[-1] - ys[0])) + 1
                    gen = m.sum(1)
                    # Yalnız üst kısım baş gibi daralıyorsa: bölünmüş bel parçasının (kendi kafası yok) üstü bandın
                    # kendisi (bant_regresyon 627 bel bandı / 703 alev geri açılıyordu)
                    if float(np.mean(gen[ys[0]:y_])) < KAFA_DAR * float(np.max(gen)):
                        # Taşıma hızı ağırlık merkezinden: kesilmiş maske merkezi kaydırıp taşınan bandı oynatıyordu
                        # (bant_regresyon 703 alev 0.94) → _kayit merkezi ham maskeden alır
                        self._ham[(t, src)] = m.copy()
                        m[:y_] = False
            if pz_ is not None:
                # Üst pay kuralına EK (yerine geçince önceden açık saç geri kapanıyordu, BB E01'de 238 kare)
                self._ham.setdefault((t, src), m.copy())
                m &= ~pz_
        for x1, y1, x2, y2 in kutular:
            px, py = 0.15 * (x2 - x1), 0.15 * (y2 - y1)
            m[max(0, int((y1 - py) * o_)):int((y2 + py) * o_) + 1, max(0, int((x1 - px) * o_)):int((x2 + px) * o_) + 1] = False
        return m

    def _alta_doldur(self, m: np.ndarray, t: str) -> np.ndarray:
        """ic_sahne yakın planı: her sütunda maskenin üstünden kadrajın altına kadar dolu. Segmentasyon elleri ve gömleği
        alıp alttaki uyluğu kişiye katmıyor (BB E04 16:07-16:10 tüp yakın planı)."""
        if t not in self.ic_sahne or m.mean() < IC_SAHNE_YAKIN:
            return m
        return np.logical_or.accumulate(m, axis=0)

    def _bas_gorunur(self, t: str, src: int) -> bool:
        """Kafa kutusu olmayan karede baş kadrajda mı: en yakın pozda ≥ 3 baş noktası ve omuz (BB E04 16:15 eğilmiş Walt)."""
        y = [x for x in self.iz.get(t, []) if x[3] == self.shot[src] and abs(x[0] - src) <= ARA_MAX]
        if not y:
            return False
        kp = min(y, key=lambda x: abs(x[0] - src))[1]
        g = kp[:5, 2] >= KP_GUVEN
        return bool(g.sum() >= KAFA_POZ_NOKTA and kp[5:7, 2].max() >= KP_GUVEN and kp[:5, 2][g].mean() >= KAFA_POZ_GUVEN)

    def _alt_govde(self, t: str, i: int) -> bool:
        ss = self._ornek.get(t)
        if not ss:
            return False
        sh = self.shot[i]
        c = [x for x in ss if self.shot[x[0]] == sh]
        if not c:
            return False
        # Tek örnek titriyor (59857 0.46 / 59863 0.30 / 59865 0.54): ARA_MAX içindeki örneklerin en büyüğü
        y = [x[1] for x in c if abs(x[0] - i) <= ARA_MAX] or [min(c, key=lambda x: abs(x[0] - i))[1]]
        return max(y) >= ALT_ESIK

    def _kalcali(self, t: str, i: int, kutu_i):
        """Aynı çekimde kalçası görünen (iki kalça da KP_GUVEN üstü) en yakın açık örnek, kutudan kutuya taşınmış."""
        if t not in self.iz or kutu_i is None:
            return None
        best = None
        for k, x in enumerate(self.iz[t]):
            if x[3] != self.shot[i] or not self.acik[t][k] or not (_gor(x[1], 11) and _gor(x[1], 12)):
                continue
            if best is None or abs(x[0] - i) < abs(self.iz[t][best][0] - i):
                best = k
        if best is None:
            return None
        x = self.iz[t][best]
        k0 = x[4]
        sx = (kutu_i[2] - kutu_i[0]) / max(k0[2] - k0[0], 1)
        sy = (kutu_i[3] - kutu_i[1]) / max(k0[3] - k0[1], 1)
        # Kadraj çok değiştiyse (boy çekiminden yüz yakın planına) taşınan bant yüze düşüyordu (BB 2489 sn)
        if not (KALCA_OLCEK[0] <= sx <= KALCA_OLCEK[1] and KALCA_OLCEK[0] <= sy <= KALCA_OLCEK[1]):
            return None
        kp = x[1].copy()
        kp[:, 0] = kutu_i[0] + (kp[:, 0] - k0[0]) * sx
        kp[:, 1] = kutu_i[1] + (kp[:, 1] - k0[1]) * sy
        return kp

    def _kayit(self, t: str, src: int, m: np.ndarray) -> None:
        """Taşıma için son bantlar (en çok 6 kare geçmiş; hız ilk-son ağırlık merkezinden)."""
        # Yalnız sağlam iz (≥ GIYINIK_MIN_ORNEK örnek): 1 örnekli alev/merdiven parçaları da tam_yedek'teydi,
        # taşınınca büyüyen siyah lekeler bırakıyordu (BB 3339/3340)
        if not m.any() or len(self.iz_ornek.get(t, ())) < GIYINIK_MIN_ORNEK:
            return
        ys, xs = np.nonzero(m | self._ham.pop((t, src), np.zeros_like(m)))
        g = [x for x in self._kayip.get(t, []) if 0 < src - x[0] <= 6 and x[1] == int(self.shot[src])]
        self._kayip[t] = g + [(src, int(self.shot[src]), m, float(xs.mean()), float(ys.mean()))]

    def at(self, i: int) -> np.ndarray | None:
        self._ham.clear()   # yalnız bu karenin _kayit'i için; birikirse tam maskelerle bellek şişer
        src = self.frames[i].get("dup", i)
        chars = self.frames[src].get("chars", [])
        out, labels = None, None
        for k, c in enumerate(chars):
            t = str(c["track"])
            # ic_sahne: başı görünen karede tüm beden yedeği yok (yüz yakın planında avret kadrajda değil), şerit yeter
            yedek = t in self.tam_yedek and not (t in self.ic_sahne and (c["heads"] or self._bas_gorunur(t, src)))
            if t in self.odak:
                if int(self.shot[src]) in self.odak[t]:
                    if labels is None:
                        labels = self.masks(src)
                        if labels is None:
                            return None
                    m = labels == k + 1
                    # Maske kare kare belden yukarısını kaybediyor (#16 30 sn, kullanıcı "gidip geliyor"). Tek karelik
                    # küçük düşüşler de (kişi ikinci bir ize bölünüyor, #16 13/23/25. kareler) titretiyordu:
                    # son ODAK_TUT karedeki ham maskelerle her zaman birleştirilir (hareket ederken kısa iz kalır).
                    sh_ = int(self.shot[src])
                    gec_ = [x for x in self._odak_gec.get(t, []) if 0 < src - x[0] <= ODAK_TUT and x[1] == sh_]
                    self._odak_gec[t] = gec_ + [(src, sh_, m)]
                    for x in gec_:
                        m = m | x[2]
                    self._odak_son[t] = (src, m, sh_)
                    out = m if out is None else out | m
                    continue
            if t in self.tam:
                if labels is None:
                    labels = self.masks(src)
                    if labels is None:
                        return None
                m = self._bassiz(labels == k + 1, chars, t, src)
                out = m if out is None else out | m
                continue
            if t not in self.iz:
                if (t in self.vlm_ac or t in self.tam_yedek) and (yedek or t not in self.ic_sahne):
                    # Pozsuz kısa parça (1-2 örnek; kişi bölünmüş) VLM iç çamaşırı çekiminde: parçanın tüm maskesi
                    if labels is None:
                        labels = self.masks(src)
                        if labels is None:
                            return None
                    m = self._alta_doldur(self._bassiz(labels == k + 1, chars, t, src), t)
                    self._kayit(t, src, m)
                    out = m if out is None else out | m
                continue
            if labels is None:
                labels = self.masks(src)
                if labels is None:
                    return None
            m = labels == k + 1
            kp = self._kp(t, src, None)
            if kp is None and t in self.fr and not any(abs(self.fr[t] - src) <= ARA_MAX):
                kp = self._kp(t, src, _kutu(m))
            if kp is None:
                if yedek:
                    m2 = self._alta_doldur(self._bassiz(m.copy(), chars, t, src), t)
                    out = m2 if out is None else out | m2
                continue
            if ALT_MASKE and t in self._ten and self._alt_govde(t, src):
                # Çıplak gövdeli erkek + yakın örnekte kalça/iç çamaşırı: şerit taşınan pozla kayıyor, külotun üstü açık
                # kalıyordu (BB 2495 sn arkadan yakın plan) → izin maskesi, kafalar hariç
                m2 = self._bassiz(m.copy(), chars, t, src)
                out = m2 if out is None else out | m2
                continue
            sm = serit_maskesi(kp, self.shape) & m
            if not sm.any() and KALCA_TASI:
                # Kalça güveni 0 (önlük, hareket bulanıklığı, arkadan): poligon boş, açık kişi bantsız kalıyordu
                # (BB S01E01 karavan içi 2481-2502 sn, Walt'ın 110 karesinin 61'i). Aynı çekimde kalçası görünen
                # en yakın açık örnek, iz maskesinin kutusuna ölçeklenip taşınır.
                kp2 = self._kalcali(t, src, _kutu(m))
                if kp2 is not None:
                    sm = serit_maskesi(kp2, self.shape) & m
            if not sm.any() and OMUZ_GOVDE:
                # Çekimin hiçbir karesinde kalça yok (bel hizasında kadraj): kalça omuzlardan tahmin edilir. BB 52:00 (çekim
                # 729) gömlek + külot, gömleğin alt açıklığından göbek altı görünüyor; KALCA_TASI'nın ödünç alacağı poz yok.
                kp3 = _omuzdan_kalca(kp)
                # Yalnız kalça kadrajın alt kenarına yakın/dışındaysa (kadraj belden kesiyor). Kalça kadraj içinde ama
                # görünmüyorsa (koltuk, masa, ön plandaki kişi arkası) tahmin giyinik kişiye bant koyuyordu (BB 164/207/301/302/675)
                if kp3 is not None and float(np.mean(kp3[[11, 12], 1])) >= OMUZ_ALT * self.shape[0]:
                    sm = serit_maskesi(kp3, self.shape) & m
            if not sm.any() and self._alt_govde(t, src):
                # Poz hiç yok ama en yakın JoyTag örneği kalça/iç çamaşırı görüyor (arkadan külot yakın planı,
                # BB 2496 sn): izin tüm maskesi (yakın planda kadrajın çoğu zaten avret bölgesi).
                sm = m
            if not sm.any() and yedek:
                sm = self._alta_doldur(self._bassiz(m.copy(), chars, t, src), t)
            elif sm.any() and (t in self.tam_yedek or t in self.genis):
                # Son çare izinde bant poz/segment hatasına karşı genişletilir (BB 3053.0: külot bandın solundan taşıyor)
                ys_, xs_ = np.where(m)
                kw = max(3, int(0.25 * (xs_.max() - xs_.min()))) | 1; kh = max(3, int(0.08 * (ys_.max() - ys_.min()))) | 1
                # Büyütmeden önceki üst kenar, sütun sütun (bant eğik olabilir); bandın olmadığı sütunda en üst satır
                ham_ust = np.where(sm.any(axis=0), sm.argmax(axis=0), np.where(sm.any(axis=1))[0].min())
                sm = cv2.dilate(sm.astype(np.uint8), np.ones((kh, kw), np.uint8)).astype(bool) & \
                    cv2.dilate(m.astype(np.uint8), np.ones((kh, kw), np.uint8)).astype(bool)
                if t in self.ic_sahne and not yedek:
                    # Yüz görünüyor: yukarı büyüyen bant çeneyi kesiyordu (BB E04 16:17)
                    ham_ust = cv2.erode(ham_ust.astype(np.float32)[None, :], np.ones((1, 9), np.uint8))[0]   # dar yarık kalmasın
                    alt_ = np.arange(sm.shape[0])[:, None] >= ham_ust[None, :]
                    sm = (sm | m) & alt_
                # Bel altı tamamı: oturan kişide uyluk kameraya uzanıyor, poz şeridi uylukta bitiyordu (BB 0:31 sürücü)
                ust_ = int(np.where(sm.any(axis=1))[0].min())
                if (yedek and kp[13:17, 2].max() <= UYLUK_DIZ_ZAYIF
                        and (ust_ - int(ys_.min())) > 0.40 * max(int(ys_.max() - ys_.min()), 1)):
                    # Eğilen/yakın plan son çare izi (BB 1:18 Walt): dizler yokken alt kenara sıkışan kısmi şerit
                    # tam_yedek'i engelleyip kalça/gövde üstünü açık bırakmasın
                    sm |= self._alta_doldur(self._bassiz(m.copy(), chars, t, src), t)
                elif t not in self.ic_sahne:             # ic_sahne'de bel altı yukarıda sütun sınırıyla dolduruldu
                    sm[ust_:] |= m[ust_:]
            if sm.any():
                self._serit_son[t] = (src, int(self.shot[src]), sm)
            else:
                # Şerit bu karede boş (segmentasyon alt gövdeyi tek karelik kaçırdı: BB 754 kokpit sürücü, maske 21k → 12k
                # px): aynı çekimde son SERIT_TUT karedeki şerit tutulur
                son_ = self._serit_son.get(t)
                if son_ is not None and son_[1] == int(self.shot[src]) and 0 < src - son_[0] <= SERIT_TUT:
                    sm = son_[2]
            if sm.any():
                if t in self.tam_yedek or t in self.vlm_ac:
                    self._kayit(t, src, sm)
                out = sm if out is None else out | sm
        # Son çare izi (kıyafet aralığı / VLM iç çamaşırı) çekim içinde kayboldu: dedektör kişiyi kaybetti ama kişi hâlâ
        # kadrajda olabilir. BB 51:07 (çekim 703) Walt alevlerin içinde koşuyor, 73488-73498 karede hiç tespit yok,
        # alevlerin arasından külot görünüyordu. Son bant son hızla kaydırılıp kayıp süresiyle büyüyerek taşınır.
        var_ = {str(c["track"]) for c in chars}
        sh_n = int(self.shot[src])
        for t_, gec_ in self._kayip.items():
            f_, s_, b_, cx_, cy_ = gec_[-1]
            d_ = src - f_
            if s_ != sh_n or not 0 < d_ <= SERIT_KAYIP or t_ in var_:
                continue
            vx = vy = 0.0
            if len(gec_) >= 2 and gec_[-1][0] > gec_[0][0]:
                vx = (cx_ - gec_[0][3]) / (gec_[-1][0] - gec_[0][0])
                vy = (cy_ - gec_[0][4]) / (gec_[-1][0] - gec_[0][0])
            m_ = _kaydir(b_, int(round(vx * d_)), int(round(vy * d_)))
            r_ = 1 + 2 * int(0.004 * self.shape[1] * d_)
            m_ = cv2.dilate(m_.astype(np.uint8), np.ones((r_, r_), np.uint8)).astype(bool)
            out = m_ if out is None else out | m_
        # Odak izi bu karede hiç bulunmadıysa (segmentasyon kaçırdı) aynı çekimde son ODAK_KAYIP karedeki maskesi kullanılır
        for t_, (f_, m_, sh_) in self._odak_son.items():
            if sh_ == int(self.shot[src]) and 0 <= src - f_ <= ODAK_KAYIP:
                if t_ not in var_ and f_ != src:
                    out = m_ if out is None else out | m_
        return out
