"""Gerçek mod karar öncesi etiket düzeltmesi (video.decide çağırır, yalnız 'tüm kadınlar' seviyesinde).

Anime kuralları kişiyi ve cinsiyeti etiketleyiciden okuyor; canlı çekimde arkadan görünen kişide bu tutmuyor
(Mentalist klibi, kullanıcı 2026-11-26: 0:18 Lisbon arkadan, 0:49 kalabalıkta sırtı dönük kadınlar, 2:43
kısmi sırt, 3:11):
- JoyTag sırttan kırpıma no_humans 0.3-0.44 diyor → kişi elendi. Kişiyi RTMDet zaten buldu: no_humans atılır.
- Yüzsüz örnekte JoyTag kadına sık 1boy diyor (yüzü görülen izlerde ölçüm: kadınların yüzsüz örneklerinin
  %18'i erkek sayılıyordu). Tesettürde belirsiz kişi kadın sayılır; erkek için ya izde yüzden kesin erkek
  (genderage ≥ 0.85) ya da yüzsüzde belirgin JoyTag erkek sinyali (1boy ≥ MALE_TAG ve 1girl'den MALE_GAP fazla:
  kadın örneklerinin %3'ü, erkeklerin %43'ü bunu geçiyor) gerekir. Analizde bedenden kadın skoru varsa
  (gender.py, SigLIP2; eski analize tools/gercek_cinsiyet.py ekler) JoyTag yerine o kullanılır.
- İzde yüz kesin bir cinsiyet gösterdiyse izin yüzsüz örnekleri de o cinsiyettir.
"""
from __future__ import annotations

import numpy as np

from ..rules import WOMAN_MIN
from .gender import KADIN_ESIK

FACE_SURE = 0.85
FACE_MIN_N, FACE_MEAN_SURE = 1, 0.3
YUZ_OY = __import__("os").environ.get("KS_YUZ_OY", "0") == "1"   # belirsiz ortalamada emin yüzler arası oy (A/B)
YUZ_OY_GUVEN = 0.5
# Çocuk: genderage yaşı çocukta işe yaramıyor (GoT Bran/Arya 24-34). gender.py cocuk_skor, YALNIZ yüzü görünen
# örneklerin ortancası ≥ COCUK_ESIK (≥ COCUK_MIN_N örnek) → 'child' (decide: tesettürden muaf). Arkadan saç/sırt
# kırpımında yetişkin kadın da +0.012..+0.019 alıyor (Mentalist 2, 201, 470) → yüzsüz örnek sayılmaz.
# 2026-11-30: 0.016 → 0.03 (iz ve kimlik). Yetişkin/ergen kadınlar 0.017-0.029'da çocuk sayılıp açık kalıyordu (Amadeus #13
# 12 sn peruklu kadınlar 0.021/0.027, City of God genç kızlar 0.022, Coraline Öteki Anne); küçük çocuk 0.035-0.05 muaf kalır.
# Bedeli: 0.017-0.029 bandındaki birkaç çocuk (Allied kız 0.021) kararır — kaçan > fazla.
COCUK_ESIK, COCUK_MIN_N = 0.03, 2
COCUK_BEDEN_ESIK, COCUK_BEDEN_MIN = 0.035, 5   # yüzsüz izde beden çocuk skoru
# Kimlik düzeyinde çocuk (_identity_child): iz tek başına gürültülü (GoT Arya izleri 0.003..0.035, Sansa 0.001..0.015
# → Arya sahne sahne açık/kapalı, Sansa bir sahnede muaf). ArcFace iz ortalamaları ortalama bağlantıyla kümelenir
# (kosinüs uzaklığı < KIMLIK_ESIK); GoT'ta Arya, Bran, Sansa kümeleri temiz. Küme ≥ KIMLIK_MIN_N yüz örneği
# taşıyorsa çocuk kararı kümenin ortancasıyla verilir: Sansa −0.008, Arya 0.011, Bran 0.035.
# Ergenlik eşiği kullanıcı kararı (Arya kapansın mı): KIMLIK_COCUK_ESIK.
KIMLIK_ESIK, KIMLIK_MIN_N = 0.5, 20
KIMLIK_COCUK_ESIK = 0.03   # 2026-11-30: 0.02 → 0.03 (bkz. COCUK_ESIK). 2026-11-29: 0.005 → 0.02. Ergen (Lorraine 17: 0.0085, Arya ~11: 0.011) kapanır; küçük çocuk 0.035-0.05 muaf
MALE_TAG, MALE_GAP = 0.6, 0.2
# Yüz "erkek" ama beden belirgin kadın: GoT'ta yüz modeli loş ışıkta kadın yüzünü sık erkek sanıyor ve kırpıma komşunun
# yüzü girebiliyor (25:09 Catelyn ↔ Ned). Yüzü erkek, beden ortancası ≥ 0.02 olan 129 iz: elle bakılan 36'nın neredeyse
# hepsi kadın (Sansa, Catelyn, Arya, hizmetçiler). Mentalist'te bu durumda 1 iz.
BODY_OVER_FACE = 0.02
KADIN_VLM = float(__import__("os").environ.get("KS_KADIN_VLM", "0.70"))
# Kafalı-yüzsüz aşama (vlm.kafali_adaylari): 0.75/%75 ile GoT'ta 8 izden 6'sı erkek/kalabalıktı (ense, yaşlı adam);
# 0.85/%60 Boys 3/3 kadın + Annihilation 39'u tutup GoT'u 2'ye indiriyor (2026-11-30)
KAFALI_VLM, KAFALI_PAY = 0.85, 0.5   # %60 Annihilation #30 sırt çantalı kadını (2/4) kaçırıyordu; %50 GoT +2 (biri kalabalık)
ERKEK_YUZ = __import__("os").environ.get("KS_ERKEK_YUZ", "0") == "1"   # yüzü belirsiz zayıf kadın izine ters yön (vlm_iz "erkek_yuz", A/B)
YUZ_ZAYIF = __import__("os").environ.get("KS_YUZ_ZAYIF", "0") == "1"   # 1-2 yüz örnekli kadın kararına ters yön (A/B)
ERKEK_VLM = 0.25   # ters yön: yüzsüz zayıf kadın izi, kırpımların ≥ %75'i ≤ ERKEK_VLM → erkek (vlm_iz "erkek")
IKI_ESIK, IKI_MIN = 0.5, 2   # vlm_iz.json: ≥ IKI_MIN kırpım ≥ IKI_ESIK → çift izi, kadın gibi karartılır (çift dönerken
                             # kırpım bazen tek kişi: After Hours 5 kırpımın 4ü 0.77-0.93, 3 kırpımda ortanca 0.22)
FACE_SPLIT_BODY = True   # yüz oyları bölünmüş izde beden ≥ BODY_OVER_FACE → kadın (aşağıda)
FEW_FACES = 3
FEW_FACES_BODY = 0.015   # beden bu değerin altındaysa az yüzlü 'erkek' kararı korunur (GoT 855 infaz: tek erkek yüz, beden 0.011)
FEW_FACES_MALE_BODY, FEW_FACES_DISAGREE = -0.008, 0.1   # az yüzlü "kadın": beden bunun altında ve bir yüz örneği < 0.1
# Erkek kafası altındaki gövde (_under_male_head): örneklerin bu oranında. Kendi beden skoru ≥ BODY_OVER_FACE olan iz
# (belirgin kadın bedeni) muaf: kadının kendi kafası ayrı iz olup yüzü 'erkek' sanılabiliyor (GoT 2539, 2585).
UNDER_HEAD_SHARE = 0.3
OWN_HEAD_MAX = 0.25
HEAD_ONLY_H = 1.6        # erkek izinin maske yüksekliği ≤ bu × kafa kutusu: yalnız-kafa parçası (ilk sürüm bu şartsızdı:
                         # 32 açılanın ~3-4ü kadındı, Mentalist 460)
# Küçük figür: anime eşiği 0.15 (kadraj yüksekliği) kalabalıkta arkadan saçı görünen kadınları atıyordu (Mentalist
# 0:31 375, 410; 0:49 202, 516). 0.10'da Mentalist +16 iz: ~10 kadın, ~4 erkek/bulanık parça (küçük leke).
MIN_CHAR_H = 0.10
KAFALI_YUZSUZ_ESIK = 0.005
# Kafası hiç görülmeyen iz (gender.py kisi_skor / sirt_skor; Mentalist 422 kafasız iz, 2026-11-26). Kullanıcı:
# "kişi olmayan parçalar != kafası olmayan parçalar. arkası dönük kadın da sansürlenmeli".
# - kisi < KISI_ESIK: el, kamera, çiçek, ağaç, nesne → kadın sayılmaz.
# - kişiyse: sırttan kadın skoru ≥ SIRT_ESIK ya da genel kadın skoru belirgin (≥ HEADLESS_WOMAN) → kadın.
#   Genel kadın skoru yalnız saç görünen kırpımda yanılıyor (arkadan uzun sarı saç −0.016); sırt cümleleri
#   uçlarda net, ortada (−0.005..+0.006) karışık: tesettürde kaçırmamak için alt uç.
KISI_ESIK = 0.0
SIRT_ESIK = float(__import__("os").environ.get("KS_SIRT_ESIK", "-0.005"))
HEADLESS_WOMAN = 0.02
# Omuz üstü çekim (_omuz_ustu): kadrajı boydan kaplayan yüzsüz sırt, karşı çekimdeki yüzün cinsiyetini alır.
OMUZ = __import__("os").environ.get("KS_OMUZ", "1") == "1"   # KABUL 2 Ara 05:5x: korpus 39 iz, atlama 0
OMUZ_KURULUM, OMUZ_RENK, OMUZ_DX = 10, 0.75, 0.15
OMUZ_RENK_SORUSUZ = 0.85
OMUZ_VLM = float(__import__("os").environ.get("KS_OMUZ_VLM", "0.65"))   # 0: kapalı
ONPLAN_H = float(__import__("os").environ.get("KS_ONPLAN_H", "0"))       # 0 = kapalı; aday 0.95 (A/B)
ONPLAN_SIRT = -0.015
SIRT_KAFALI = 0.01   # kafalı-yüzsüz izde sırt skoru bunun üstündeyse kadın (genel skor eşiğin altında kalsa da)
# Skorlar kafasız izde iyi/kötüyü tek başına ayırmıyor (Mentalist'te elle bakılan 48 iz: kişi/sırt skorları
# örtüşüyor). Ayıran iz uzunluğu: yanlışların çoğu 1-3 örneklik (<1 sn) bulanık bacak/yürüyüş/kâğıt parçası,
# sırtı dönük gerçek kadınlar ≥ 5 örnek. Kısa yanlış kararma ekranda çakan siyah leke olarak görünüyordu.
HEADLESS_MIN_SAMPLES = 5
# Yalnız el/kol/bacak görünen iz (kişi skoru düşük ama uzuv): kullanıcı "kadın kolunu da sansürlesek iyi olur ...
# ayırt edemiyrosak sorun değil; bacak kesin sansürlenmeli". uzuv_kadin: Mentalist 5:04 kadının yüzüklü elleri
# +0.041, polis/muhabir kolları −0.05..−0.01. Kadın+erkek eli tek parça (3:13 el tutma) −0.009: kaçar.
UZUV_MIN = 0.09
UZUV_KADIN = 0.009   # 0.015 → 0.009 (2 Ara, kullanıcı v13 4:34 Skyler saatli kolu 0.010): BB yalnız 155 eklendi
UZUV_MIN_SAMPLES = 2
# Kullanıcı: "kadının sadece eli gözüküyorsa sansüre gerek yok. kolu önemli" → kırpım ağırlıkla el ise (el_skor > EL_ESIK)
# uzuv kuralı uygulanmaz. el_skor yoksa (eski analiz) eski davranış.
EL_ESIK = 0.0


def vlm_erkek(p: list | None) -> bool:
    """İz kırpımlarına "kadın mı" VLM cevapları: ≥ 3 kırpım ve ≥ %75'i ≤ ERKEK_VLM → erkek (vlm_iz "erkek", "yuzlu")."""
    return bool(p) and len(p) >= 3 and sum(x <= ERKEK_VLM for x in p) >= 0.75 * len(p)


# Yüzü hiç görülmeyen, erkek sayılan iz (vlm.yuzsuz_puanla): düz kırpım + kişi dışı gri kırpım, ikisi de "kadın" demeli.
# Ön plandaki bulanık sırtı iki soru da ayıramıyor (BB E02 37:54 Walt 0.92/0.74, E03 1:16 Jesse 0.83/0.85) → alan sınırı;
# büyük iz ancak çok emin cevapla. 10 Ara 2026, ön kayıt GECE_PLANI.
YUZSUZ = __import__("os").environ.get("KS_YUZSUZ", "1") == "1"
# Alt sınır: uzak plandaki küçücük figürde cevap rastgele (BB E01 2:07 Walt, alan 0.004, 0.95/0.90).
YUZSUZ_N, YUZSUZ_HAM, YUZSUZ_MASKE, YUZSUZ_ALT, YUZSUZ_ALAN = 5, 0.80, 0.70, 0.02, 0.09
YUZSUZ_EMIN_N, YUZSUZ_EMIN_HAM, YUZSUZ_EMIN_MASKE = 3, 0.90, 0.80


def yuzsuz_kadin(ham: list | None, maske: list | None, alan: float | None, n: int) -> bool:
    if not ham or not maske or len(ham) < 3 or len(maske) < 3 or alan is None or alan < YUZSUZ_ALT:
        return False
    h, m = float(np.median(ham)), float(np.median(maske))
    return ((n >= YUZSUZ_N and h >= YUZSUZ_HAM and m >= YUZSUZ_MASKE and alan < YUZSUZ_ALAN)
            or (n >= YUZSUZ_EMIN_N and h >= YUZSUZ_EMIN_HAM and m >= YUZSUZ_EMIN_MASKE))


# Ters yönün maskeli sorusu (vlm.erkek_maske_puanla → "erkek_m"): komşu kadın kırpıma girince düz soru erkeğe "kadın" diyor
# (BB E04 4:40 Hank 0.97 → maskeli 0.02; masada Walt'ın sırtı 0.35 → 0.13). Karartma AÇAR: ön kayıt + korpus sınavı GECE_PLANI.
ERKEK_MASKE = __import__("os").environ.get("KS_ERKEK_MASKE", "1") == "1"
ERKEK_MASKE_ORT = 0.10


def maske_erkek(p: list | None) -> bool:
    # Yalnız medyan ≤ 0.25 korpusta kadın açtı (Annihilation 151: 0.57..0.14; Princess Bride 67: 0.36..0.09) → kararsız iz geçmez
    return bool(p) and len(p) >= 3 and float(np.median(p)) <= ERKEK_MASKE_ORT and max(p) <= ERKEK_VLM


def _face_gender(samples) -> str | None:
    """İz düzeyinde yüz cinsiyeti: yüz örneklerinde (1girl − 1boy) ortalaması. Tek tek "kesin" kare yanılabiliyor
    (GoT 27:30 uzun saçlı Bran: çoğu kare erkek, bir kare genderage 'kesin kadın' → izin tamamı kadın sayılıyordu).
    En az FACE_MIN_N yüz örneği ve |ortalama| ≥ FACE_MEAN_SURE gerekir; yoksa None (beden skoruna kalır)."""
    d = [s["tags"].get("1girl", 0) - s["tags"].get("1boy", 0) for s in samples if "yas" in s["tags"]]
    if len(d) < FACE_MIN_N:
        return None
    m = float(np.mean(d))
    if abs(m) < FACE_MEAN_SURE:
        return yuz_oyu(d) if YUZ_OY else None
    return "female" if m > 0 else "male"


def yuz_oyu(d: list) -> str | None:
    """Ortalama belirsizken kendinden emin yüz örnekleri (|d| ≥ YUZ_OY_GUVEN) arasında oy: ≥ 3 emin örnek ve ≥ %75'i aynı
    yönde. Video demografik tahminindeki "en iyi kareleri seç + çoğunluk oyu" deseni (ICPR 2020). Düz ortalama belirsiz
    örneklerle sulanıyordu: BB 5:30 iz 130, 5 kadın yüzü 0.80-0.95 + 5 belirsiz (-0.46..0.04) → ort 0.27-0.34, fp16
    gürültüsü eşiği aşıp kadını açıkta bırakıyordu (3 Ara). Bran tek "kesin kadın" karesi: emin örnek < 3 → değişmez."""
    e = [x for x in d if abs(x) >= YUZ_OY_GUVEN]
    if len(e) < 3:
        return None
    k = sum(x > 0 for x in e)
    if k >= 0.75 * len(e):
        return "female"
    if len(e) - k >= 0.75 * len(e):
        return "male"
    return None


def _set(t: dict, g: str) -> None:
    girl, boy = t.get("1girl", 0), t.get("1boy", 0)
    if g == "male":
        t["1boy"] = max(boy, 0.8)
        t["1girl"] = min(girl, 0.2)
    else:
        t["1girl"] = max(girl, WOMAN_MIN + 0.05)
        t["1boy"] = min(boy, 0.3)
        t.pop("multiple_boys", None)


def _under_male_head(analysis: dict, tid: str, masks_, male: set) -> bool:
    """Kafasız iz, örneklerinin çoğunda kesin erkek bir izin kafa kutusunun hemen altında mı (o adamın gövdesi)?
    GoT 26:08: arkası dönük adam kafa+saç (2724, erkek yüz) ve kürk pelerinli gövde (2731, kafasız) diye bölünmüştü;
    gövde 'sırtı dönük kadın' kuralına uyup kararıyordu (kürk beden skorunu +0.012'ye çekiyor)."""
    frames, W, H = analysis["frames"], analysis["width"], analysis["height"]
    n = votes = own = 0
    for x in analysis["tracks"][tid]["samples"]:
        fu = frames[x["frame"]].get("dup", x["frame"])
        chars = frames[fu].get("chars", [])
        k = [i for i, c in enumerate(chars) if str(c["track"]) == tid]
        # Maske özeti (video._Masks.ozet, kalıcı önbellek): etiket başına ymin, ymax, üst bant x aralığı
        r_ = masks_.ozet(fu) if k else None
        if r_ is None:
            continue
        mh, mw, oz = r_
        o_ = oz[k[0]] if k[0] < len(oz) else None
        if o_ is None:
            continue
        sx, sy = W / mw, H / mh
        # Kafa, gövdenin ÜST bandının (yüksekliğin üst %15'i) üstünde olmalı, kutusunun herhangi bir yerinde değil:
        # GoT 3814 Cersei (arkadan, kendi kafası maskede) yanındaki Jaime'nin kafası kutusunun x aralığındaydı.
        x1, x2, y1 = o_[2] * sx, (o_[3] + 1) * sx, o_[0] * sy
        n += 1
        if chars[k[0]]["heads"]:
            own += 1
        for j, c in enumerate(chars):
            if str(c["track"]) not in male:
                continue
            hbs = [hb for hb in c["heads"] if x1 <= (hb[0] + hb[2]) / 2 <= x2 and hb[1] <= y1 <= hb[3] + 0.3 * (hb[3] - hb[1])]
            if not hbs:
                continue
            # Yalnız-kafa izi: segmentasyon adamı kafa + gövde diye bölmüşse erkek izinin maskesi kafa kutusundan pek
            # uzun değildir. Önünde kadın duran adamın izi kendi gövdesini de taşır (Mentalist 460) → oy yok.
            oj = oz[j] if j < len(oz) else None
            hh = max(hb[3] - hb[1] for hb in hbs)
            if oj is not None and (oj[1] + 1 - oj[0]) * sy <= HEAD_ONLY_H * hh:
                votes += 1
                break
    # Kendi kafası örneklerin ≥ OWN_HEAD_MAX'ında görünen iz bir kişinin tamamıdır, gövde parçası değil (3814 Cersei 2/4;
    # 2731 gövdesine adamın kafası 1/11 kez yanlış atanmış)
    # Az örnekli iz (< HEADLESS_MIN_SAMPLES) için kanıt zayıf: GoT 7372 (1 örnek) Daenerys'in omzuydu
    return n >= HEADLESS_MIN_SAMPLES and votes >= UNDER_HEAD_SHARE * n and own < OWN_HEAD_MAX * n


# Karşılıklı çekim (_reverse_shot): yüzü hiç görülmeyen iz, yakın çekimlerdeki yüzü kesin izlere renk benzerliğiyle
# (tools/gercek_renk.py, histogram kesişimi) bağlanır; yüzsüz izler üzerinden zincirlenebilir (en geniş yol).
RS_SHOTS, RS_SEC = 4, 30.0     # ±çekim ve ±saniye penceresi
RS_MIN, RS_MARGIN = 0.5, 0.1   # en iyi yol benzerliği ve karşı cinsiyete göre fark
RS_FACES = 3                   # 'yüzü kesin' iz: en az bu kadar yüz örneği
RS_DEBUG = None
RS_DARK = 0.6                  # histogram kütlesinin bu kadarı en karanlık V diliminde → karanlık iz


def _reverse_shot(analysis: dict) -> dict:
    """iz → 'male'/'female' (yalnız yüzü hiç görülmeyen, renk histogramı olan izler)."""
    tracks, fps = analysis["tracks"], analysis.get("fps", 24.0)
    nodes = {t: tr for t, tr in tracks.items() if "renk" in tr and tr["samples"]}
    if not nodes:
        return {}
    known, unknown = {}, []
    for t, tr in nodes.items():
        # Karanlık iz: histogramın çoğu en düşük parlaklık diliminde → her karanlık şey birbirine benziyor (GoT açılışı
        # karlı orman gecesi: ~40 korucu parçası kadın yüzlü ize bağlanıyordu). Eşleşmeye girmez.
        h = np.asarray(tr["renk"], np.float32).reshape(12, 4, 4)
        if float(h[:, :, 0].sum()) > RS_DARK:
            continue
        nf = sum("yas" in x["tags"] for x in tr["samples"])
        if nf >= RS_FACES:
            g = _face_gender(tr["samples"])
            cs = [x["tags"]["cocuk_skor"] for x in tr["samples"] if "cocuk_skor" in x["tags"] and "yas" in x["tags"]]
            if g and not (g == "female" and cs and float(np.median(cs)) >= COCUK_ESIK):   # kız çocuk kapatma kaynağı değil
                known[t] = g
        elif nf == 0:
            unknown.append(t)
    order = sorted(nodes, key=lambda t: nodes[t]["first"])
    firsts = np.array([nodes[t]["first"] for t in order])
    H = {t: np.asarray(nodes[t]["renk"], np.float32) for t in order}
    out = {}
    for u in unknown:
        tu = nodes[u]
        lo = np.searchsorted(firsts, tu["first"] - RS_SEC * fps)
        hi = np.searchsorted(firsts, tu["last"] + RS_SEC * fps, side="right")
        win = [t for t in order[lo:hi] if abs(nodes[t]["shot"] - tu["shot"]) <= RS_SHOTS and (t in known or t in unknown)]
        # en geniş yol: score[g][v] = u'dan v'ye yolun en zayıf kenarı (aynı çekimdeki iki iz ayrı kişidir: kenar yok)
        best = {"male": 0.0, "female": 0.0}
        if not any(t in known for t in win):
            continue
        W = np.stack([H[t] for t in win])
        shots = np.array([nodes[t]["shot"] for t in win])
        isk = np.array([t in known for t in win])
        sim = np.minimum(W[:, None, :], W[None, :, :]).sum(2)          # pencere içi histogram kesişimi
        sim[shots[:, None] == shots[None, :]] = 0.0
        iu = win.index(u) if u in win else None
        if iu is None:
            continue
        reach = np.zeros(len(win), np.float32)
        reach[iu] = 1.0
        for _ in range(3):
            src = reach.copy()
            src[isk] = 0.0                                               # bilinen izden yol devam etmez
            reach = np.maximum(reach, np.minimum(src[:, None], sim).max(0))
        reach = {t: float(r) for t, r in zip(win, reach) if r > 0}
        for v, sv in reach.items():
            if v in known:
                best[known[v]] = max(best[known[v]], sv)
        g = max(best, key=best.get)
        o = "female" if g == "male" else "male"
        if RS_DEBUG is not None:
            RS_DEBUG[u] = (round(best["male"], 3), round(best["female"], 3))
        # Yalnız kadın yönü: erkek yönünde Mentalist'te 4 kadının saçı (sarı ve koyu) Jane'in saçı/takımı kadar
        # benzedi (0.67-0.68 ↔ Jane 0.65); histogram saç ile koyu takımı ayırmıyor. Kapatma yönü güvenli taraf.
        if g == "female" and best[g] >= RS_MIN and best[g] - best[o] >= RS_MARGIN:
            out[u] = g
    return out


RSM_MIN, RSM_MARGIN = 0.93, 0.06   # erkek yönü (gömme). 0.85 GoT'ta kızıl/sarı saçlı kadın sırtlarını açtı (erkek aday çok: max şişiyor; kadın payı 0.07-0.15, erkek 0.06-0.09). ≥ 0.93 ≈ aynı kişi
RSM_H, RSM_N = 0.8, 3             # yalnız ön plandaki büyük iz (boy ≥ kadrajın %80'i), en az 3 örnek


def _reverse_shot_male(analysis: dict, gomme: dict | None) -> set:
    """Yüzü hiç görülmeyen izler: yakın çekimlerdeki yüzü kesin erkek izine SigLIP2 gömmesiyle (tools/gercek_gomme.py,
    maskeli kırpım) belirgin biçimde daha çok benziyorsa erkek. Mentalist 4:30 Jane'in sırtı: erkek 0.86-0.94, kadın
    0.77-0.82; kadınların sırtı/saçı: fark ≤ 0 (179 0.846/0.847). Yalnız doğrudan eşleşme, zincir yok."""
    if not gomme:
        return set()
    tracks, fps = analysis["tracks"], analysis.get("fps", 24.0)
    known = {}
    for t, tr in tracks.items():
        if t in gomme and sum("yas" in x["tags"] for x in tr["samples"]) >= RS_FACES:
            g = _face_gender(tr["samples"])
            if g:
                known[t] = g
    if not known:
        return set()
    kt = sorted(known, key=lambda t: tracks[t]["first"])
    kf = np.array([tracks[t]["first"] for t in kt])
    KE = np.stack([gomme[t] for t in kt])
    out = set()
    for u, tr in tracks.items():
        if u not in gomme or u in known or any("yas" in x["tags"] for x in tr["samples"]):
            continue
        # Yalnız omuz üstü ön plan: kalabalıkta gömme benzerliği kimliği değil sahneyi/ölçeği taşıyor (Mentalist 273
        # kalabalıktaki kadın ↔ yürüyen adam 207: 0.948). Jane'in sırtı kadrajın tamamı (h 0.99).
        if float(np.median([x.get("h", 0) for x in tr["samples"]])) < RSM_H or len(tr["samples"]) < RSM_N:
            continue
        lo = np.searchsorted(kf, tr["first"] - RS_SEC * fps)
        hi = np.searchsorted(kf, tr["last"] + RS_SEC * fps, side="right")
        idx = [i for i in range(lo, hi) if tracks[kt[i]]["shot"] != tr["shot"]
               and abs(tracks[kt[i]]["shot"] - tr["shot"]) <= RS_SHOTS]
        if not idx:
            continue
        sims = KE[idx] @ gomme[u]
        bm = max((float(s) for i, s in zip(idx, sims) if known[kt[i]] == "male"), default=0.0)
        bf = max((float(s) for i, s in zip(idx, sims) if known[kt[i]] == "female"), default=0.0)
        if bm >= RSM_MIN and bm - bf >= RSM_MARGIN:
            out.add(u)
    return out


def _identity_child(analysis: dict, ccip) -> dict:
    """iz → kimlik kümesinin çocuk kararı (True/False); kümesi yetersiz izler yok."""
    if ccip is None or not len(ccip):
        return {}
    from scipy.cluster.hierarchy import fcluster, linkage
    tids, emb = [], []
    for t, tr in analysis["tracks"].items():
        # Yalnız yüz örneği olan (yas) kimlikler: kimlik kırpımdaki en büyük yüzden alınır, komşunun yüzü olabilir
        # (GoT 2422 Sansa'nın sırtı, kırpımda Arya'nın yüzü → Arya kümesi → çocuk sayılıp açılıyordu)
        ix = [x["ccip"] for x in tr["samples"] if "ccip" in x and "yas" in x["tags"]]
        if not ix:
            continue
        e = np.asarray(ccip[ix], np.float32)
        e /= np.linalg.norm(e, axis=1, keepdims=True) + 1e-9
        m = e.mean(0)
        tids.append(t)
        emb.append(m / (np.linalg.norm(m) + 1e-9))
    if len(tids) < 2:
        return {}
    lab = fcluster(linkage(np.array(emb), "average", metric="cosine"), KIMLIK_ESIK, "distance")
    scores: dict = {}
    for t, l in zip(tids, lab):
        scores.setdefault(l, []).extend(x["tags"]["cocuk_skor"] for x in analysis["tracks"][t]["samples"]
                                        if "cocuk_skor" in x["tags"] and "yas" in x["tags"])
    return {t: float(np.median(scores[l])) >= KIMLIK_COCUK_ESIK
            for t, l in zip(tids, lab) if len(scores[l]) >= KIMLIK_MIN_N}


def _omuz_ustu(analysis: dict, masks_=None) -> set[str]:
    """Omuz üstü (karşılıklı) çekimde ön plandaki odak dışı sırt → kadın. Yüzsüz, ≥ HEADLESS_MIN_SAMPLES örnekli, kişi,
    sırt skoru belirsiz bantta [ONPLAN_SIRT, SIRT_ESIK), kadrajı boydan kaplayan (h ortancası ≥ 0.95) iz; cinsiyet
    komşu çekimlerin yüzlerinden: (A) bu çekimde tek cins yüz, ±1 çekimde yalnız karşı cins; (B) bu çekimde yalnız erkek
    yüz, ±2 çekimde kadın yüz; (C) bu çekimde yüz yok, ±2 çekimde yalnız kadın yüz. Yalnız kadın yönü.
    BB 6:07-6:36 Skyler arkadan (186/200/204) ve 10:44 sarışın 946: sırt skoru ve renk (karanlık) ayırmıyordu. Korpus
    (2 Ara): 181 aday, A/B/C ile ~41 iz kadın; kırpımda ~%40 kadın (çıplak bacak About Time, dansçı Flash Gordon, uzun saç),
    geri kalanı 1-3 sn erkek ensesi. Yalnız sırt+boy kuralı (ONPLAN_H) 218 izde ~%10 kadındı (RED)."""
    yuz: dict[int, set] = {}
    for tr in analysis["tracks"].values():
        if sum("yas" in x["tags"] for x in tr["samples"]) >= 3:
            g = _face_gender(tr["samples"])
            if g:
                yuz.setdefault(tr["shot"], set()).add(g)
    md = lambda ss, k: float(np.median([x["tags"][k] for x in ss if k in x["tags"]] or [np.nan]))
    out, aday = set(), []
    for t, tr in analysis["tracks"].items():
        ss = tr["samples"]
        if len(ss) < HEADLESS_MIN_SAMPLES or any("yas" in x["tags"] for x in ss):
            continue
        if not (md(ss, "kisi_skor") >= KISI_ESIK and ONPLAN_SIRT <= md(ss, "sirt_skor") < SIRT_ESIK
                and float(np.median([x.get("h", 0) for x in ss])) >= 0.95):
            continue
        aday.append(t)
        s = tr["shot"]
        bu = yuz.get(s, set())
        k1 = yuz.get(s - 1, set()) | yuz.get(s + 1, set())
        k2 = k1 | yuz.get(s - 2, set()) | yuz.get(s + 2, set())
        if ((len(bu) == 1 and k1 == {"female"} and bu == {"male"}) or (bu == {"male"} and "female" in k2)
                or (not bu and k2 == {"female"})):
            out.add(t)
    # (D) Aynı kamera kurulumu: çözülmemiş aday, ±OMUZ_KURULUM çekimdeki kadın adaya renk histogramı (≥ OMUZ_RENK) ve
    # kadraj konumu (|Δx| ≤ OMUZ_DX) ile bağlanır. BB 6:07 Skyler 186 (çekim 73: yüz yok, komşularda iki cins) ↔ 200/204
    # (çekim 81/83) renk 0.85, x 0.18/0.16; aynı sahnedeki erkek ense 1140/1155 renk 0.13-0.18, x 0.94.
    T = analysis["tracks"]
    if masks_ is not None and out and any("renk" in T[t] for t in aday):
        def cx(t):
            xs = []
            for x in T[t]["samples"][::2]:
                i = x["frame"]; ch = analysis["frames"][i].get("chars", [])
                k = [n for n, c in enumerate(ch) if str(c["track"]) == t]
                lab = masks_(i) if k else None
                if lab is not None:
                    xx = np.nonzero(lab == k[0] + 1)[1]
                    if len(xx):
                        xs.append(xx.mean() / lab.shape[1])
            return float(np.median(xs)) if xs else None
        X = {t: cx(t) for t in aday}
        for t in aday:
            if t in out or "renk" not in T[t] or X[t] is None:
                continue
            for f in list(out):
                if ("renk" in T[f] and X.get(f) is not None and abs(T[f]["shot"] - T[t]["shot"]) <= OMUZ_KURULUM
                        and float(np.minimum(np.asarray(T[t]["renk"]), np.asarray(T[f]["renk"])).sum()) >= OMUZ_RENK
                        and abs(X[f] - X[t]) <= OMUZ_DX):
                    out.add(t)
                    break
    return out


def _omuz_vlm(analysis: dict, vlm_iz: dict) -> set[str]:
    """İki zayıf kanıt birlikte: yüzü hiç görülmeyen iz, çekimde kadın yüzü yok ve ±1 çekimde yalnız kadın yüz
    + düz ve maskeli "kadın mı" ortancası ≥ OMUZ_VLM. BB E05 32:06 Skyler'in ön plandaki saçı: 3-6 örnek, VLM 0.70/0.68;
    _omuz_ustu 5 örnek ve sırt bandı, yuzsuz_kadin 0.90/0.80 istiyor. 10 Ara 2026, ön kayıt GECE_PLANI."""
    yuz: dict[int, set] = {}
    for tr in analysis["tracks"].values():
        if sum("yas" in x["tags"] for x in tr["samples"]) >= 3:
            g = _face_gender(tr["samples"])
            if g:
                yuz.setdefault(tr["shot"], set()).add(g)
    ort = lambda k, t: float(np.median(vlm_iz.get(k, {}).get(t) or [0.0]))
    T = analysis["tracks"]
    aday = [t for t, tr in T.items()
            if len(tr["samples"]) >= 3 and not any("yas" in x["tags"] for x in tr["samples"])
            and min(ort("yuzsuz", t), ort("yuzsuz_m", t)) >= OMUZ_VLM
            # Boydan kaplayan büyük sırt: bu şart yokken 46 izin çoğu uzak figür/nesneydi (BB E03 14:19 polisler)
            and float(np.median([x.get("h", 0) for x in tr["samples"]])) >= 0.95
            and (vlm_iz.get("yuzsuz_alan", {}).get(t) or 0) >= YUZSUZ_ALAN]
    # Bu çekimde kadın yüzü yok (erkek ya da kararsız: ergen Walt Jr.'ın oyları çelişiyor, BB E01 6:35), komşularda yalnız kadın
    out = {t for t in aday if yuz.get(T[t]["shot"], set()) <= {"male"}
           and yuz.get(T[t]["shot"] - 1, set()) | yuz.get(T[t]["shot"] + 1, set()) == {"female"}}
    # Aynı kurulum (_omuz_ustu D gibi), kabul edilmişe ≤ OMUZ_KURULUM çekim ve renkle bağlanır: yüz oyları çelişen çekimdeki aday
    # (BB E05 3170, renk 0.88) ve VLM'e hiç sorulmamış kısa örnekli iz, daha sıkı renkle (3159: 85 karede maske, 1 örnek, 0.89).
    renk = lambda a, b: float(np.minimum(np.asarray(T[a]["renk"]), np.asarray(T[b]["renk"])).sum()) \
        if "renk" in T[a] and "renk" in T[b] else 0.0
    sorulmamis = [t for t, tr in T.items() if tr["samples"] and t not in vlm_iz.get("yuzsuz", {})
                  and not any("yas" in x["tags"] for x in tr["samples"])
                  and float(np.median([x.get("h", 0) for x in tr["samples"]])) >= 0.95]
    return out | {t for adaylar, esik in ((aday, OMUZ_RENK), (sorulmamis, OMUZ_RENK_SORUSUZ)) for t in adaylar
                  if any(abs(T[t]["shot"] - T[f]["shot"]) <= OMUZ_KURULUM and renk(t, f) >= esik for f in out)}


def prep_tesettur(analysis: dict, masks_=None, ccip=None, gomme: dict | None = None) -> None:
    """analysis içinde (yerinde, bir kez) örnek etiketlerini düzeltir. masks_: kare → etiket haritası (video._Masks);
    varsa kafasız gövde parçası üstündeki erkek kafasına bağlanır."""
    if analysis.get("_prep_tesettur"):
        return
    analysis["_prep_tesettur"] = True
    vlm_iz = analysis.get("_vlm_iz", {})
    headed = {str(c["track"]) for f in analysis["frames"] for c in f.get("chars", []) if c["heads"]}
    id_child = _identity_child(analysis, ccip)
    rs = _reverse_shot(analysis) if RS_MIN <= 1 else {}
    rs_male = _reverse_shot_male(analysis, gomme) if RSM_MIN <= 1 else set()
    omuz = _omuz_ustu(analysis, masks_) if OMUZ else set()
    if OMUZ_VLM > 0:
        omuz |= _omuz_vlm(analysis, vlm_iz)
    male_face = {t for t, tr in analysis["tracks"].items() if _face_gender(tr["samples"]) == "male"
                 and float(np.median([x["tags"].get("kadin_skor", -1) for x in tr["samples"]])) < BODY_OVER_FACE}
    for tid, tr in analysis["tracks"].items():
        fg = _face_gender(tr["samples"])
        # Bedenden cinsiyet (gender.py, SigLIP2): izin yüzsüz örneklerinin ortancası; örnek tek tek gürültülü
        bs = [x["tags"]["kadin_skor"] for x in tr["samples"] if "kadin_skor" in x["tags"] and "yas" not in x["tags"]]
        bs = bs or [x["tags"]["kadin_skor"] for x in tr["samples"] if "kadin_skor" in x["tags"]]
        # Kafası görülen ama yüzü hiç görülmeyen iz: beden eşiği KAFALI_YUZSUZ_ESIK. 0..0.005 bandında rastgele 9 izin
        # 1'i kadındı (kalabalık); geri kalanı erkek/kişi olmayan parça (GoT 13:00 infaz: firarinin bedeni 0.000-0.006).
        esik = KAFALI_YUZSUZ_ESIK if tid in headed and not any("yas" in x["tags"] for x in tr["samples"]) else KADIN_ESIK
        bodyg = None if not bs else ("female" if float(np.median(bs)) >= esik else "male")
        if bodyg == "male" and esik == KAFALI_YUZSUZ_ESIK and len(tr["samples"]) >= HEADLESS_MIN_SAMPLES:
            # Kafası görülen ama yüzü hiç görülmeyen arkası dönük kadın: genel skor saçta yanılıyor (About Time 3:18
            # at kuyruklu sarışın 0.0016), sırt skoru net (0.019). GoT/Boys'ta yalnız 4 iz döner: 2 kadın, 1 karışık,
            # 1 çocuk (güvenli yönde). 2026-11-28 karartma seti.
            _m = lambda k: float(np.median([x["tags"][k] for x in tr["samples"] if k in x["tags"]] or [np.nan]))
            if _m("sirt_skor") >= SIRT_KAFALI and _m("kisi_skor") >= KISI_ESIK:
                bodyg = "female"
            # Odak dışı ön plan sırt (aşağıdaki kafasız dalla aynı kural): BB 10:44 sarışın kadın 946 (bir karede kafa
            # kutusu, yüz yok, sırt −0.0125, h 0.99) arkadan saçı açıktı (2 Ara)
            elif (ONPLAN_H and _m("kisi_skor") >= KISI_ESIK and _m("sirt_skor") >= ONPLAN_SIRT
                  and float(np.median([x.get("h", 0) for x in tr["samples"]])) >= ONPLAN_H):
                bodyg = "female"
        kf = vlm_iz.get("kafali", {}).get(tid)
        if bodyg == "male" and kf and len(kf) >= 3 and sum(p_ >= KAFALI_VLM for p_ in kf) >= KAFALI_PAY * len(kf):
            bodyg = "female"    # kırpımda "kadın mı": arkası dönük kadın saçı (Annihilation #6 14 sn, 2026-11-30)
        ball = [x["tags"]["kadin_skor"] for x in tr["samples"] if "kadin_skor" in x["tags"]]
        if fg == "male" and ball and float(np.median(ball)) >= BODY_OVER_FACE:
            fg = "female"
        # Yüz oyları bölünmüş (ortalama |m| < 0.3) ama beden açıkça kadın: kısa saçlı/üniformalı kadın yüzü kimi karede
        # kesin erkek okunuyor (Annihilation Lena: +0.85 ×5, −0.77 ×8). fg None iken "kesin" yüz örnekleri kendi
        # etiketini koruyordu → o kareler açık. GoT/Boys'ta 240 iz; 16 kırpımda 13 kadın, 1 karışık, 2 belirsiz. 2026-11-29.
        if (FACE_SPLIT_BODY and fg is None and ball and float(np.median(ball)) >= BODY_OVER_FACE
                and any("yas" in x["tags"] for x in tr["samples"])):
            fg = "female"
        # Az yüz örneği (< FEW_FACES) erkek diyor ama beden erkek demiyor: yüz komşunun olabilir (Mentalist 0:31 iz 377:
        # muhabir kadın, tek yüz örneği arkadaki adamın yüzü −0.85, beden +0.001). Yalnız erkek yönü (tesettürde güvenli).
        nface = sum("yas" in x["tags"] for x in tr["samples"])
        if fg == "male" and nface < FEW_FACES and ball and float(np.median(ball)) >= FEW_FACES_BODY:
            fg = None
        # Tersi: az yüz örneği kadın diyor ama örnekler çelişiyor (biri kadın değil) ve beden açıkça erkek: miğferli
        # asker (GoT G7 2717: yüz −0.08 / +0.75, beden −0.011; kullanıcı "askerlerden birini sansürlüyor").
        # Çelişki şartı olmadan 21 izden belirsiz kadın yüzleri de açılıyordu (6877, 2608).
        if fg == "female" and nface < FEW_FACES and ball and float(np.median(ball)) <= FEW_FACES_MALE_BODY:
            dd = [x["tags"].get("1girl", 0) - x["tags"].get("1boy", 0) for x in tr["samples"] if "yas" in x["tags"]]
            if min(dd) < FEW_FACES_DISAGREE:
                fg = None
        if tid in omuz:
            fg = "female"       # omuz üstü çekimde karşı çekimdeki kadının sırtı (_omuz_ustu; yüzsüz iz, yukarıdaki yüz dalları boş)
        # Çift izi: takip sarılan/dans eden iki kişiyi tek iz yapmış (vlm.iz_puanla kırpım sorusu). İzin tamamı
        # karartılır — erkek de kararır (fazla) ama kadın açık kalmaz. After Hours 2026-11-29.
        iz_p = vlm_iz.get("iki", {}).get(tid)
        if iz_p and sum(p_ >= IKI_ESIK for p_ in iz_p) >= IKI_MIN:
            fg = "female"
        # Belirsiz bant (yüz zayıf erkek, beden 0..0.02): kırpıma "kadın mı" sorusu, kırpımların ≥ %75'i ≥ KADIN_VLM.
        # Alien Ripley 0.77/0.94/0.81 (yüz −0.34..−0.55, kısa saç); GoT 19 izde geçen 2 (ikisinde de kırpımda kadın),
        # Bran 0.70, atlı korucu 0.72 geçmez. 2026-11-29.
        kz = vlm_iz.get("kadin", {}).get(tid)
        if fg == "male" and kz and len(kz) >= 3 and sum(p_ >= KADIN_VLM for p_ in kz) >= 0.75 * len(kz):
            fg = "female"
        if fg is None and tid not in headed:
            med = lambda k: float(np.median([x["tags"][k] for x in tr["samples"] if k in x["tags"]] or [np.nan]))
            kisi, sirt = med("kisi_skor"), med("sirt_skor")
            if np.isnan(kisi):          # eski analiz (yalnız kadin_skor): kafasız ve zayıf skorlu iz kadın sayılmaz
                woman = bool(bs) and float(np.median(bs)) >= HEADLESS_WOMAN
            else:
                woman = kisi >= KISI_ESIK and (sirt >= SIRT_ESIK or (bool(bs) and float(np.median(bs)) >= HEADLESS_WOMAN))
            # Beden bölmesinin kadın parçası (video._split_identity_switch): bölme kendisi kanıt, kısa parça da sayılır
            # (BB 3520: Walt'ın izine giren Skyler saçı, 4 örnek)
            woman = woman and len(tr["samples"]) >= (3 if tr.get("govde_kadin") else HEADLESS_MIN_SAMPLES)
            kk = vlm_iz.get("kisa", {}).get(tid)
            if not woman and kk and len(kk) >= 3 and sum(p_ >= KADIN_VLM for p_ in kk) >= 0.75 * len(kk):
                woman = True    # kısa yüzsüz iz, kırpımda "kadın mı" (About Time #3 0 sn, 2026-11-30)
            # (vlm_iz "kafasiz" puanları bu sınıfı ayırmadı: BB Skyler 0.65 ortanca, koltuk/bacak 0.74-0.76 → kullanılmıyor)
            # Odak dışı ön plan sırt: omuz üstü çekimde kadrajı boydan kaplayan kafasız/yüzsüz iz, sırt belirsiz bantta.
            # BB 6:07-6:36 Skyler (186/200/204, sırt −0.008/−0.0055, h 0.99) saç+omuz açıktı. Kaçan > fazla (2 Ara).
            if (not woman and ONPLAN_H and len(tr["samples"]) >= HEADLESS_MIN_SAMPLES and not np.isnan(kisi)
                    and kisi >= KISI_ESIK and ONPLAN_SIRT <= sirt < SIRT_ESIK
                    and float(np.median([x.get("h", 0) for x in tr["samples"]])) >= ONPLAN_H):
                woman = True
            uzuv, uzk = med("uzuv_skor"), med("uzuv_kadin")
            el = med("el_skor")
            if (not woman and not np.isnan(uzk) and uzuv >= UZUV_MIN and uzk >= UZUV_KADIN
                    and len(tr["samples"]) >= UZUV_MIN_SAMPLES and not (el > EL_ESIK)):
                woman = True        # kadın eli/kolu/bacağı
            bodyg = "female" if woman else "male"   # male: kadına özgü sebepler yine çalışır
        if (fg is None and bodyg == "female" and masks_ is not None and ball
                and float(np.median(ball)) < BODY_OVER_FACE and _under_male_head(analysis, tid, masks_, male_face)):
            bodyg = "male"
        if fg is None and tid in rs:
            bodyg = rs[tid]
        elif fg is None and tid in rs_male:
            bodyg = "male"
        ez = vlm_iz.get("erkek", {}).get(tid)
        if fg is None and bodyg != "male" and (vlm_erkek(ez) or (ERKEK_YUZ and vlm_erkek(vlm_iz.get("erkek_yuz", {}).get(tid)))):
            bodyg = "male"      # kırpımda "kadın mı" ≤ 0.25: A United Kingdom adam 472, GoT 7051/7647 (2026-11-29)
        if (YUZSUZ and fg is None and bodyg == "male" and tid not in rs_male
                and yuzsuz_kadin(vlm_iz.get("yuzsuz", {}).get(tid), vlm_iz.get("yuzsuz_m", {}).get(tid),
                                 vlm_iz.get("yuzsuz_alan", {}).get(tid), len(tr["samples"]))):
            bodyg = "female"
        yz = vlm_iz.get("yuzlu", {}).get(tid)
        if fg is None and vlm_erkek(yz):
            fg = "male"         # yüz kareleri çelişince bu cevap hiç kullanılmıyordu (BB E04 4:33 Hank 251, beş kırpım 0.00)
        if ERKEK_MASKE and maske_erkek(vlm_iz.get("erkek_m", {}).get(tid)):
            fg = bodyg = "male"
        if tid in analysis.get("_elle_erkek", ()):
            fg = bodyg = "male"     # gözle onaylı (kolaysansur/elle.py)
        if fg == "female" and (vlm_erkek(yz) or (YUZ_ZAYIF and vlm_erkek(vlm_iz.get("yuz_zayif", {}).get(tid)))):
            fg = "male"         # genderage karanlık yüzde erkeğe kadın diyor (BB 30:02 Jesse 2122, 0.05; v13 26:28 "bıyığı var")
        cs = [x["tags"]["cocuk_skor"] for x in tr["samples"] if "cocuk_skor" in x["tags"] and "yas" in x["tags"]]
        child = id_child[tid] if tid in id_child else (len(cs) >= COCUK_MIN_N and float(np.median(cs)) >= COCUK_ESIK)
        if not child and not cs and tid not in id_child:
            # Yüzsüz iz: beden çocuk skoru (yastıkta yüzü görünmeyen çocuk, Avengers #11 0.042; Bran 0.037-0.039).
            # GoT 834 yüzsüz kararan izde ≥ 0.035 yalnız 2 (ikisi Bran), ergen kız 0.033 altında kalıyor (2026-11-30)
            cb = [x["tags"]["cocuk_skor"] for x in tr["samples"] if "cocuk_skor" in x["tags"]]
            child = len(cb) >= COCUK_BEDEN_MIN and float(np.median(cb)) >= COCUK_BEDEN_ESIK
        if tid in analysis.get("_elle_kadin", ()):
            fg, bodyg, child = "female", "female", False    # gözle onaylı (kolaysansur/elle.py)
            # Boy süzgecinden de muaf: onaylıların çoğu kare boyunun %10'undan küçük figür, kişi sayılmayıp açık kalıyordu
            # (BB E01/E04/E05 12 Ara: 25 onaylı iz, h 0.03-0.10)
            for s in tr["samples"]:
                s["h"] = max(s.get("h", 1.0), MIN_CHAR_H)
        analysis.setdefault("_fg", {})[tid] = fg      # decide: yüzle kesin kadın iz kalabalık kırpım filtresinden muaf
        for s in tr["samples"]:
            # Ham kare cinsiyeti: aşağıda iz geneli yüz kararı her örneğe yazılıyor; kimlik kayması (video._kimlik_kaymasi)
            # tek karede kadın görünen erkek izini arıyor, o iz kararıyla siliniyordu (BB E04 19:24, 9 Ara)
            s.setdefault("ham_cins", [s["tags"].get("1girl", 0), s["tags"].get("1boy", 0)])
            t = s["tags"] = dict(s["tags"])
            t.pop("no_humans", None)
            if child:
                t["child"] = max(t.get("child", 0), 0.9)
            if "yas" in t and max(t.get("1boy", 0), t.get("1girl", 0)) >= FACE_SURE and fg is None:
                continue            # bu karede yüz kesin, izde yüz çoğunluğu yok
            if fg is not None:
                _set(t, fg)
            elif bodyg is not None:
                _set(t, bodyg)
            elif not (t.get("1boy", 0) >= MALE_TAG and t.get("1boy", 0) >= t.get("1girl", 0) + MALE_GAP):
                _set(t, "female")
