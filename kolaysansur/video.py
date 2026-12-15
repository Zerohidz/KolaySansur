"""Bölüm işleme: analyze (modeller, bir kez) → render (seviyeye göre karar + video, ucuz).

work/ klasörü:
  analysis.json        meta, sahneler (shot), sahne örnekleri, karakter izleri (track), kare listesi
  masks/NNNNNN.png     karakter etiket haritası (0 = boş, k = o karedeki k. karakter), küçültülmüş

Karar mantığı (gençlere yönelik: kaçırmak, fazla sansürden kötü):
  - Karakter izi, örneklerinden BİRİNDE bile sakıncalıysa tüm izi boyunca karartılır.
  - Sahne, örneklerinden birinde bile tetiklenirse sahnenin tamamına kategori aksiyonu uygulanır.
  - Segmentasyonun bir iki karede karakteri kaçırması sızıntı olmasın diye, işaretli izin kısa
    boşlukları son maskesiyle doldurulur.
"""
from __future__ import annotations

import json
import re
import queue
import shutil
import threading
import subprocess
import sys
import time
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path

import cv2
import numpy as np

from . import mod as _mod

from . import keyframe as _kf
from .analyze import Analyzer, Character
from .decide import (FEMALE_SPECIFIC, LEG_EVIDENCE, LEG_EVIDENCE_MIN, KISS_STRONG, character_reasons, mixed_crop,
                     size_shaped, gender, is_person, pair_signal, scene_action, scene_reasons)
from .render import SOFT_BASE, SOFT_FOCUS, black_out, blur_frame, body_mask, elips_dilate, soften
from .rules import FEMALE as _FEMALE_RULES, CHILD_MIN, SCENE_CATEGORY, SCENE_NUDITY, MALE_NUDITY_TAGS, NUDITY_RATIO, NUDITY_REPEAT, NUDITY_STRONG, NUDITY_TAGS, get_level

SHOT_CUT = 28.0       # 64x36 gri karede ortalama mutlak fark; üstü = yeni sahne
DUP_BLOK = float(__import__("os").environ.get("KS_DUP_BLOK", "2"))   # >0: yerel blok farkı bu kadarsa kopya değil
DUP_EPS = 0.6         # altı = aynı çizim (anime'de 2-3 kare tekrar)
MASK_MAX = 960        # maskeler bu uzun kenara küçültülerek saklanır
TRACK_IOU = 0.3
FALSE_CUT_HIST = 0.7  # yanlış kesme: renk histogramı korelasyonu en az
FALSE_CUT_IOU = 0.3   # ...bir karakterin maskesi önceki karedekiyle en az bu kadar örtüşmeli
FALSE_CUT_CCIP = 0.15 # ...ve CCIP farkı en fazla (varsayılan eşik 0.178; temkinli)
WEAK_MAX_GAP = 12     # kaybolan iz, bu kadar kare içinde zayıf adayla sürdürülebilir
WEAK_BOX_IOU = 0.3    # zayıf adayın kutusu izin son kutusuyla bu kadar örtüşmeli (maske hesabından önce eleme)
HEAD_FILL = 2         # kafa dedektörünün kaçırdığı kare: ±bu kadar karedeki kafa kullanılır
FACE_PAD_X, FACE_PAD_UP, FACE_PAD_DOWN = 0.15, 0.35, 0.05   # yüz kutusu payı (alın/saç üstü)
HEAD_TOP_SHARE = 0.85   # yüz bulunamazsa doğrulanmış kafa kutusunun üstten bu kadarı açılır
HEAD_EXPOSE_CLS = {"boob", "sideb", "ass", "butt", "nopan", "sprd", "vsprd"}   # kafa kutusuna giremeyecek bölgeler
FACE_IN_HEAD = 0.3      # yüz kutusunun bu kadarı kafa kutusundaysa o kafanın yüzü sayılır
HEAD_VERIFY_WIN = 24   # kare: kafa doğrulamasında bakılan örnek penceresi
HEAD_EXPOSE_OV = 0.15   # booru kutusunun bu kadarı kafa kutusunda ise kafa doğrulanmamış
GAP_FILL = 8          # işaretli izde bu kadar karelik boşluk son maskeyle doldurulur
# Segmentasyon bazen tek karakteri birkaç kareliğine parçalara böler; parçalar yeni (işaretsiz) iz
# olur ve kapalı bölge bir anlığına açılır. İki önlem:
FRAG_WINDOW = 12      # parça yutma: işaretli izin ±bu kadar karede kapladığı alan referans
FRAG_INSIDE = 0.6     # işaretsiz izin bu oranı sahibinin komşu karelerdeki alanının içindeyse
SHRINK_RATIO_FRAG = 0.8   # ve sahibin maskesi o karede komşulardaki en büyüğünün bu oranından küçükse
SMOOTH_NEIGHBORS = 2  # titreme önleme: izin her iki yanındaki bu kadar farklı maske karesiyle oylama
SMOOTH_MAX_GAP = 12   # komşu maske karesi en fazla bu kadar kare uzakta
SHRINK_RATIO = 0.7    # alan < komşu medyanı × bu → ani küçülme
GROW_RATIO = 1.4      # alan > komşu medyanı × bu → ani büyüme
GROW_KEEP = 25        # ani büyümede komşu maskelerin bu kadar (küçük maske pikseli) yakınındaki kısım kalır
CLEAN_OPEN = 5        # küçük maskede bu boyutta açma: tek piksellik seyrek halkalar (üst üste binen iz sınırı) silinir
CLEAN_MIN_AREA = 150  # bundan küçük kırıntı bileşenleri silinir (küçük maske pikseli)
KOPUK = __import__("os").environ.get("KS_KOPUK", "1") == "1"   # kopuk_parca
KOPUK_ALAN, KOPUK_TEMAS = 0.0015, 0.4
TEMPORAL_WIN = 2      # sınır yumuşatma: aynı sahnede ±bu kadar kare
HOLD_MAX = 8          # çizim düzeyi doldurma: önceki/sonraki farklı çizim en fazla bu kadar kare ötede
OSC_SAME = 0.9        # salınım: bu IoU ve üstü aynı şekil sayılır
OSC_SWITCHES = 3      # iki şekil arasında en az bu kadar geçiş = salınım
OSC_NEST = 0.95       # ...ve küçük şeklin en az bu kadarı büyüğün içinde
OSC_PAY = 0.5        # salınım birleşimi: şeklin karelerinin en az bu payında kapalı piksel
OSC_KISI = 0.5       # salınım eki parçasının en az bu payı o karede tespitli bir kişinin maskesinde olmalı
OSC_HEAD_PAD = 0.5    # salınım birleşimi kafa kutusunun bu oranda genişletilmişine eklenmez
BRIDGE = 0            # KAPALI. Çekim içi kısa düşüş köprüsü (_Regions): bölge düzeyinde yüz deliklerini de kapatıp yürüyen kişinin
                      # izini bıraktı (kisa_v6/v7 G3 Catelyn yüzü karardı, Ned yanına taştı; 16 ve 24 kare, pay şartlı da). İz bazında
                      # (yalnız o izin maskesi, yüzü hariç) yapılmalı. Mentalist 4:33 saç tutamı ~15 kare açık kalıyor (bilinen).
BRIDGE_SHARE = 1 / 3  # köprü: iki yanda da pencerenin en az bu kadarında kapalı
TEMPORAL_MIN = 2      # pencerede en az bu kadar karede kapalı olan piksel kapalı (kapatma yönlü oylama)
BATH_LINK = 10.0    # sn
DEVAM_SIM: float | None = 0.93   # sahne devamı köprüsü (karşılıklı çekim), decide içinde. A/B 2026-11-27: HotD 3/4→4/4, kaçan 70→28, fazla +3; GoT/Boys/Spartacus aynı
DEVAM_K, DEVAM_MAX = 3, float(__import__("os").environ.get("KS_DEVAM_MAX", "60"))
_dc = __import__("os").environ.get("KS_DEVAM_CAPA", "")
DEVAM_CAPA: float | None = float(_dc) if _dc else None   # A/B
DEVAM_TOL_SN = float(__import__("os").environ.get("KS_DEVAM_TOL_SN", "1e9"))   # uyumsuz geçilen çekimin en uzun süresi
DEVAM_SUR = __import__("os").environ.get("KS_DEVAM_SUR", "1") == "1"
_dy = __import__("os").environ.get("KS_DEVAM_CAPA_YETER", "0.90")   # A/B 30 Kas: +SUR kaçan 2402→2343 (About Time sergi −57), uzak +34 (Amadeus flört)
DEVAM_CAPA_YETER: float | None = float(_dy) if _dy else None
DEVAM_TOL = int(__import__("os").environ.get("KS_DEVAM_TOL", "1"))   # 2: RED (GECE_PLANI 06:29, As Good As It Gets 40 sn temiz atlama)
SOZLU = __import__("os").environ.get("KS_SOZLU", "1") == "1"   # sözlü içerik süzgeci (A/B 1 Ara: kaçan −19, uzak +6 → KABUL; sozlu.json yoksa etkisiz)
SOZLU_HAFIF = __import__("os").environ.get("KS_SOZLU_HAFIF", "0") == "1"
VLM_OPUS: float | None = float(__import__("os").environ.get("KS_VLM_OPUS", "0.5"))   # vlm.json öpüşme eşiği. A/B 2026-11-27: GoT 4/6→5/6, kaçan 19→10, fazla +3 (şölen öpüşmesi); 0.3 yalnız +Ned-Catelyn sarılma
IC_SEKSI = __import__("os").environ.get("KS_IC_SEKSI", "1") == "1"   # "iç çamaşırlı seksi sahneleri atla" ayarı
IC_SEKSI_KADIN = __import__("os").environ.get("KS_IC_SEKSI_KADIN", "0") == "1"   # ic_seksi yalnız kadın izli çekimde (A/B)
_ick = __import__("os").environ.get("KS_IC_KADIN", "0.5")
IC_KADIN: float | None = float(_ick) if _ick else None   # vlm ic_kadin eşiği (A/B 1 Ara: kaçan 0, fazla −12, uzak −12 → KABUL; cevapsız çekimde kapı açık)
IC_SEKSI_VLM = float(__import__("os").environ.get("KS_IC_SEKSI_VLM", "0.5"))   # çekimde VLM iç çamaşırı/mayo puanı
IC_SEKSI_TOHUM = __import__("os").environ.get("KS_IC_SEKSI_TOHUM", "0") == "1"
IC_SEKSI_TAG = float(__import__("os").environ.get("KS_IC_SEKSI_TAG", "0.45"))   # ...ve açık iç çamaşırı etiketi (JoyTag)
IC_SEKSI_ETIKET = {"panties", "bra", "lingerie", "bikini", "underwear_only", "thong", "negligee", "string_bikini",
                   "micro_bikini", "strapless_bra", "sideboob", "black_panties", "white_panties", "lace_bra",
                   "garter_belt", "garter_straps", "babydoll"}
VLM_IC: float | None = (float(__import__("os").environ["KS_VLM_IC"]) if "KS_VLM_IC" in __import__("os").environ
                       else None)   # iç çamaşırı/mayo eşiği; kullanıcı kararı bekliyor (kapalı). KS_VLM_IC: A/B
# Yatak/örtülü yakınlaşma sorusu (2026-11-28, tools/gercek_vlm_soru.py, 603 korpus çekimi): AUC 0.78; ≥0.3'te poz %15,
# neg %0.6; sistemin kaçırdığı 30 liste çekiminden 4'ünü ekler (A Beautiful Life örtülü ilişki 0.44), 2 yeni fazla.
VLM_KULUP: float | None = (None if __import__("os").environ.get("KS_VLM_KULUP", "0.5") == "-"
                           else float(__import__("os").environ.get("KS_VLM_KULUP", "0.5")))   # kulüp sahnesi tohumu ("-" kapalı)
KULUP_RENK, KULUP_TOL, KULUP_MAX = 0.55, 3, 300.0
SAMIMI: float | None = (None if __import__("os").environ.get("KS_SAMIMI", "-") == "-"
                        else float(__import__("os").environ["KS_SAMIMI"]))   # yatak atlamasına samimiyet kapısı ("-" kapalı)
VLM_YATAK: float | None = float(__import__("os").environ.get("KS_VLM_YATAK", "0.2"))   # 0.3→0.2 (30 Kas, 35 film): kaçan −56, uzak fazla +26; öpüşme 0.4 red (kaçan −13, uzak +55)
# Mekân yayılımı (2026-11-28, Beverly Hills Cop striptiz kulübü 257 sn: çıplak dansçı 2 çekimde, kalan 50 çekim aynı
# kulüpte arka plan): çıplaklık tohumlarının ortalama SigLIP2 gömmesine ≥ MEKAN_SIM benzeyen komşu çekimler, en çok
# MEKAN_TOL uyumsuz çekim atlayarak, her yöne MEKAN_MAX sn. None: kapalı. A/B: research/gercek/ciplaklik-gece.md
MEKAN_SIM: float | None = None
SES_SIM: float | None = None     # aynı yayılım CLAP ses gömmesiyle (WORK/ses.npz); A/B 2026-11-28: kapalı
YAY_BIRLIKTE: tuple | None = None   # (görsel eşik, ses eşik): ikisi birden geçmeli
MEKAN_TOL, MEKAN_MAX, MEKAN_MIN_TOHUM = 2, 300.0, 2
DEVAM_KOPRU = True   # yalnız iki atlama arasını köprüle (serbest uzatma GoT'ta temiz sahneye taşıyordu)
GUCLU_GAP = float(__import__("os").environ.get("KS_GUCLU_GAP", "90"))   # A/B 30 Kas 37 film: kaçan 2343→2267 (BR2049 −76), fazla 0
GUCLU_N, GUCLU_SKOR = 5, 0.95
SEQ_GAP = 30.0      # sn: aynı banyo/çıplaklık sekansı sayılacak en uzun boşluk
OWNERLESS_MIN, OWNERLESS_STRONG = 0.7, 0.85
# Gerçek mod: sahipsiz iç çamaşırının sahibi karedeki erkekse atlanmaz, bel-diz bandı zaten kapatır (erkek_ic_sahibi; BB E01 3:32 Walt).
ERKEK_SAHIP = __import__("os").environ.get("KS_ERKEK_SAHIP", "1") == "1"
ERKEK_SAHIP_IC, ERKEK_SAHIP_VLM = 0.5, 0.10
LONE_KEEP = 0.9        # tek örneklik kanıt bu skorun üstündeyse erkek odaklı çekimde de sayılır
LONE_RATIO = 0.1        # erkek odaklı çekimde kanıtlı örneklerin payı bunun altındaysa seyrek sayılır
LONE_MALE_FOCUS = 0.3   # çekim örneklerinin male_focus medyanı: bunun üstünde tek örneklik çıplaklık/teşhir sayılmaz
BIG_FOCUS = {"ass_focus", "breast_focus", "dar_popo", "ass", "butt", "boob", "sideb", "huge_ass", "huge_breasts"}
BIG_FOCUS_MIN = 0.7   # beden odaklı sebebin en düşük skoru
BIG_AREA = 0.5        # karartmanın kare içindeki payı (çekimdeki örneklerin medyanı)
YAKIN_SUPPORT = 0.3   # yakınlaşma desteği sayılan en düşük skor
YAKIN_EVENT = 5.0     # sn: destek aranan olay penceresi
# sn: yakınlaşma↔çıplaklık arası köprü. Korpus 2026-11-30: 0 → 90 kaçan 2908→2561 sn (+9 olay), fazla 2776→3390;
# eklenen 1014 sn'nin 1003'ü liste olayına ≤ 30 sn (öpüşme girişi, duvardaki çıplak fotoğraf, sahne girişi)
_ya = __import__("os").environ.get("KS_YATAK_ART", "0.05")   # A/B 30 Kas 37 film: 0.05 kaçan 2485→2402, fazla +76 (uzak +29); 0.02 daha gürültülü
YATAK_ART: float | None = float(_ya) if _ya else None   # göreli yatak eşiği (A/B); None: kapalı
YATAK_ART_SN = float(__import__("os").environ.get("KS_YATAK_ART_SN", "60"))
YATAK_ART_GUCLU = 0.5
YATAK_ART_ONCE = __import__("os").environ.get("KS_YATAK_ART_ONCE", "0") == "1"   # güçlü yataktan ÖNCE de (A/B)
_oa = __import__("os").environ.get("KS_OPUS_ART", "0.2")   # A/B 30 Kas 37 film: kaçan 2267→2195, fazla +46 (uzak 0); 0.3: −55/+26
OPUS_ART: float | None = float(_oa) if _oa else None   # A/B
OPUS_ART_GUCLU = 0.9
# Göreli iç çamaşırı eşiği: güçlü yatak/öpüşme çekiminin ±YATAK_ART_SN içinde ic ≥ IC_ART (BR2049 92:00 Mariette
# sevişme sonrası giyiniyor: ic 0.21/0.26, sahne atlanıyor ama ardı kaçıyor). A/B; boş: kapalı
_ia = __import__("os").environ.get("KS_IC_ART", "")   # 0.2 kullanıcı kararını bekliyor (ic_ard kartı: "izlet, karar vereyim"); gömleksiz erkek çekimlerini de atlıyor
IC_ART: float | None = float(_ia) if _ia else None
IC_ART_KADIN = __import__("os").environ.get("KS_IC_ART_KADIN", "0") == "1"   # yalnız kadın görülen çekimde (RED 30 Kas: gerçek kadın çekimlerini düşürüp erkekleri bırakıyor)
IC_ART_ZINCIR = __import__("os").environ.get("KS_IC_ART_ZINCIR", "0") == "1"   # ic_ard çekimi sekans/karma tohumu olsun mu
ZAYIF_YOGUN = int(__import__("os").environ.get("KS_ZAYIF_YOGUN", "0"))   # 0: kapalı (A/B)
ZAYIF_YOGUN_SN = 60.0
KARMA_GAP = float(__import__("os").environ.get("KS_KARMA_GAP", "90"))
YAKIN_GAP = float(__import__("os").environ.get("KS_YAKIN_GAP", "30"))   # 10→30 (30 Kas, 37 film): kaçan 2195→2063, uzak +33    # sn: yakınlaşma (öpüşme/elleme) atlamaları arasında kalan boşluk da atlanır
SCENE_PAD = 0.25      # sahne aksiyonları başa/sona bu kadar saniye taşar
# Gerçek mod: fotoğraf modelleriyle 2 fps tarama (tools/gercek_tara.py → tara.npz). JoyTag (anime etiketleyici) canlı
# çekimde çıplaklığı kaçırıyordu; GoT S01E01 referansında (research/gercek/gt) NudeNet açık sınıfları AUC 0.80,
# Freepik medium+high ≥ 0.85 temiz bölgede yalnız 1 çekimde ateşledi (research/gercek/ciplaklik-gece.md).
TARA_NN, TARA_NN_K = 0.6, 2       # NudeNet açık bölge güveni; çekimde en az bu kadar kare
# Uzun çekimde yalnız tara kanıtı varsa çekimin tamamı değil isabetlerin ±TARA_SPAN_PAD sn çevresi atlanır: kesme
# dedektörü aynı paletli çekimleri birleştiriyor (The Boys 43:26-43:53 toplantı, 55 örnekte 2 isabet → 27 sn fazla).
# Oran şartı denendi: GoT kaçanı 15 → 41 sn (reddedildi).
TARA_LONG, TARA_SPAN_PAD = 10.0, 3.0
# Uzun çekimde çıplaklık atlaması kanıtlı izlerin kendi süresine (±TARA_SPAN_PAD) kırpılır. Cyberpunk S02E09 16:08: karanlık
# geniş planda kapıdan giren figürün TEK örneği (iz 448, topless 0.97) kesme dedektörünün tek çekim saydığı 52 sn'lik yüz
# yakın çekimini atlatıyordu (D-Avida konuşması kayboldu, 12 Ara). 0: kapalı.
CIPLAK_KIRP = __import__("os").environ.get("KS_CIPLAK_KIRP", "1") == "1"   # A/B 37 film: kaçan 1889→1889, fazla 4168→4159
# Uzun çekimde isabet aralığı, SigLIP2 gömmesi isabet ortalamasına ≥ TARA_SPAN_SIM benzeyen bitişik örneklere uzar.
# Pratikte: görüntüce tutarlı tek çekimde kırpma geri alınır, kırpma yalnız kesme dedektörünün birleştirdiği (içerik
# değişen) çekimde kalır. 4 bölüm toplamı +44 sn olay içi, +25 sn olay dışı (HotD 23:21-24:02 41 sn'lik çekim).
TARA_SPAN_SIM = 0.85
# Cinsiyet kapısı (yalnız FEMALE_BREAST ve Freepik; genital/kalça kapısız): isabet karesinin SigLIP2 gömmesi kadın
# çıplaklık istemlerine genel "gömleksiz erkek" istemlerinden daha yakın değilse isabet sayılmaz. NudeNet kaslı erkek
# göğsünü FEMALE_BREAST sanıyor (Spartacus gladyatörleri: olay dışı 105 kare). 4 bölüm tara-only: kaçan değişmedi,
# fazla GoT 61→44, Spartacus 555→170. Bölüme göre (yüzdelik) eşik daha kötü. İstemler siglip2_ciplak_cinsiyet_metin.npz.
TARA_SEX_NN, TARA_SEX_FP = 0.0, 0.0
TARA_SEX_REL = None
TARA_SEX_TEXT = Path(__file__).with_name("gercek") / "siglip2_ciplak_cinsiyet_metin.npz"
# Aynı kapı JoyTag çıplaklık etiketlerine: kaslı erkek göğsüne 'nude/nipples' (Spartacus 5:00-5:40 gladyatör
# eğitimi, 26:02-27:02 koğuş). Yalnız erkek gövdesiyle karışan etiketler; bottomless/havlu/genital kapısız. None: kapalı.
JOY_SEX_GATE: float | None = None   # REDDEDİLDİ 2026-11-27: GoT kaçan 19→67 sn, Spartacus fazla yalnız 98→81
JOY_SEX_TAGS = {"nipples", "nude", "completely_nude", "topless", "breasts_out", "nipple_slip", "areola_slip",
                "kare_nude"}
# Erkek kaynaklı JoyTag çıplaklığı kapısı (2026-11-27 öğlen, A/B'de). İsabet kaynağına göre: (1) erkek izinin
# 'nude' etiketi, NudeNet çekimde genital/kalça (kadın göğsü hariç) görmüyorsa (< JOY_MALE_NN) sayılmaz; (2) kare
# bütünü 'nude' (kare_nude), karede kadın izi yoksa ve NudeNet çekimde hiçbir açıklık görmüyorsa sayılmaz.
# "Çekimde herkes erkek" sürümü Spartacus'ta işlemedi: gladyatör kalabalığında kadın gladyatörler var.
JOY_MALE_KORU = __import__("os").environ.get("KS_JOY_MALE_KORU", "1") == "1"   # kadınlı çekimdeki düşen atlamayı geri ekle
JOY_MALE_SHOT = __import__("os").environ.get("KS_JOY_MALE_SHOT", "1") == "1"   # 27 Kas: Spartacus ölçüsünü değiştirmedi; 1 Ara BB Walt külot/gömleksiz için yeniden A/B
JOY_MALE_NN = 0.3
NUD_SMALL_H: float | None = None
NUD_SMALL_MIN = 0.6
FP_ERKEK_GOVDE = True   # kafasız erkek gövdesi Freepik kapısı (2026-11-27, Princess Bride), A/B'de
FP_ERKEK_NN = 0.3       # çekimde NudeNet kadın açıklığı bunun altındaysa
TARA_FP, TARA_FP_K = 0.85, 1      # Freepik medium+high; çekimde en az bu kadar kare ve çekimde kadın
TARA_EXPOSED = ("FEMALE_BREAST_EXPOSED", "BUTTOCKS_EXPOSED", "FEMALE_GENITALIA_EXPOSED", "MALE_GENITALIA_EXPOSED",
                "ANUS_EXPOSED")
# Komşu çekim: atlanan çekimin önceki/sonraki KOMSU_K kısa çekimi de atlanır (kullanıcı: kötü çekimin komşusu da
# kötü olabilir, algılanmamış olabilir). Uzun komşu (sohbet çekimi) alınmaz: GoT'ta ±2 sınırsız → fazla 224 sn.
KOMSU_K, KOMSU_MAXDUR = 2, 4.0   # GoT: K=1 kaçan 22/fazla 54, K=2 15/65, K=3 11/99 sn


def _blok_fark(a: np.ndarray, b: np.ndarray, k: int = 8) -> float:
    """En çok değişen k×k bloğun ortalama farkı. Ortalama fark (DUP_EPS) durağan karanlık kadrajda yerel hareketi
    görmüyor: #15 Black Bag'de kadın doğrulurken 1.3 sn (31 kare) kopya sayıldı, maske eski yerde kaldı (baş taşması)."""
    d = np.abs(a - b)
    h, w = d.shape[0] // k * k, d.shape[1] // k * k
    return float(d[:h, :w].reshape(h // k, k, w // k, k).mean(axis=(1, 3)).max())


def _small(img: np.ndarray) -> np.ndarray:
    return cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (64, 36), interpolation=cv2.INTER_AREA).astype(np.float32)


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    # count_nonzero: bool.sum() ile aynı sayı, ~10 kat hızlı (iz eşleştirme her karede tüm izlerle)
    inter = np.count_nonzero(a & b)
    return float(inter / (np.count_nonzero(a | b) + 1e-6))


def _color_hist(img: np.ndarray) -> np.ndarray:
    hsv = cv2.cvtColor(cv2.resize(img, (160, 90), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV)
    h = cv2.calcHist([hsv], [0, 1], None, [30, 16], [0, 180, 0, 256])
    return cv2.normalize(h, h).flatten()


def _false_cut(prev, img, smalls, chars, be=None) -> bool:
    """Kesme dedektörü hızlı harekette yanılıyor (KNY S3E04 07:13 dövüşte her 2 karede bir 'kesme').
    Kesme yok sayılır: renk dağılımı benzer VE bir karakter aynı yerde VE CCIP aynı kişi diyor.
    Klipte ölçüldü: farklı karakterler arası gerçek kesmeler CCIP 0.23 (Tengen→yaşlı adam,
    Tanjiro→Tengen), yanlış kesmeler çoğunlukla < 0.1."""
    p_img, p_chars, p_smalls = prev
    if not p_chars or not chars:
        return False
    if cv2.compareHist(_color_hist(p_img), _color_hist(img), cv2.HISTCMP_CORREL) < FALSE_CUT_HIST:
        return False
    best, pair = FALSE_CUT_IOU, None
    for a, sa in enumerate(smalls):
        for b, sb in enumerate(p_smalls):
            v = _iou(sa, sb)
            if v >= best:
                best, pair = v, (a, b)
    if pair is None:
        return False
    a, b = pair
    be = be or _mod.backend("anime")
    fa = be.identity(Analyzer.character_crop(None, img, chars[a]))
    fb = be.identity(Analyzer.character_crop(None, p_img, p_chars[b]))
    if fa is None or fb is None:
        return False
    return be.identity_diff(fa, fb) <= getattr(be, "FALSE_CUT", FALSE_CUT_CCIP)


def _weak_heads(ch, weak, strong) -> list:
    """Zayıf karaktere, güçlü karakterlere atanmamış ve maskesiyle en az %20 örtüşen kafalar."""
    taken = [hb for c in strong for hb in c.heads]
    out = []
    for hb in getattr(weak, "heads", []):
        if hb in taken:
            continue
        x1, y1, x2, y2 = (int(round(v)) for v in hb)
        sub = ch.mask[max(y1, 0):max(y2, 0), max(x1, 0):max(x2, 0)]
        if sub.size and sub.mean() > 0.2:
            out.append(hb)
    return out


def _overlap_box(a, b) -> float:
    """a kutusunun ne kadarı b'nin içinde."""
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    area = max(1e-6, (a[2] - a[0]) * (a[3] - a[1]))
    return ix * iy / area


def _box_iou(a, b) -> float:
    x1, y1, x2, y2 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    i = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    u = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - i
    return i / u if u > 0 else 0.0


def _log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _progress(label: str, done: int, total: int, t0: float, extra: str = "") -> None:
    """Tek satırda güncellenen ilerleme: yüzde, hız, kalan süre."""
    el = time.time() - t0
    rate = done / el if el > 0 else 0
    left = (total - done) / rate if rate > 0 else 0
    eta = f"{int(left // 3600)}:{int(left % 3600 // 60):02d}:{int(left % 60):02d}"
    pct = 100 * done / max(total, 1)
    print(f"\r  {label} %{pct:5.1f}  {done}/{total} kare  {rate:4.1f} kare/sn  kalan {eta}  {extra}   ",
          end="", file=sys.stderr, flush=True)


# ============================================================================ analyze
_CUT_P = 0.5     # TransNetV2 kesme olasılığı eşiği (orijinal predictions_to_scenes)


def _segment_stream(cap, analyzer: Analyzer, mw: int, mh: int, depth: int = 6, cuts=None, keyframe: bool = False):
    """Kare okuma + sahne kesimi + segmentasyonu ayrı iş parçacığında yürütür: ana döngü bir karenin
    karakterlerini etiketlerken (GPU) sıradaki kareler segmentlenir. Sonuç sırası ve içeriği seri
    çalışmayla aynıdır. Yield: (img, new_shot, dup, chars, smalls, weak, is_key).

    keyframe=True (gerçek zamanlı Faz 3, kolaysansur/keyframe.py): segmentasyon + kafa tespiti yalnız anahtar karelerde;
    aradaki kareler iki uçtan güvenli yönlü doldurulur (karakterin mask'ı None, küçük maskesi _small'da; tam boy maske
    gerektiğinde _full_mask ile). Çekim kesmesinde kesmeden önceki son kare de anahtar kare olur: doldurma kesmeyi aşmaz.
    Doldurulan karede zayıf aday yok."""
    q: queue.Queue = queue.Queue(maxsize=depth + (2 * _kf.K_MAX if keyframe else 0))
    stop = threading.Event()
    no_weak = None

    def seg_key(img):
        chars, weak = analyzer.segment_ex(img)
        if weak is not None:
            weak.heads = getattr(analyzer, "last_heads", [])
        smalls = [cv2.resize(c.mask.astype(np.uint8), (mw, mh), interpolation=cv2.INTER_NEAREST)
                  .astype(bool) for c in chars]
        return chars, weak, smalls

    def work():
        nonlocal no_weak
        prev_small, uniq_small, have_unique = None, None, False
        sel = _kf.Selector()
        gm: dict = {}             # kare → önceki farklı kareye göre genel kayma (maske pikseli), anahtar kare doldurması
        prev_g = None
        buf: list = []            # son anahtar kareden sonraki kareler: (n, img) ya da (n, None) = kopya
        last_key = None           # (kare no, [keyframe.Inst])
        sx = sy = None

        def as_inst(chars, smalls):
            return [_kf.Inst(sm, np.array([c.box[0] * sx, c.box[1] * sy, c.box[2] * sx, c.box[3] * sy], np.float32),
                             c.score, [np.array([hb[0] * sx, hb[1] * sy, hb[2] * sx, hb[3] * sy], np.float32)
                                       for hb in c.heads]) for c, sm in zip(chars, smalls)]

        def emit_key(n, img, new_shot):
            """n anahtar kare: aradaki tampon kareleri doldurup sırayla, sonra anahtar kareyi kuyruğa koyar."""
            nonlocal last_key, buf, no_weak
            chars, weak, smalls = seg_key(img)
            if no_weak is None and weak is not None:
                no_weak = type(weak)(np.zeros((0, 4)), np.zeros(0), [])
            pend, buf = buf, []
            pl = None
            if pend:
                pl = _kf.plan(last_key[1], as_inst(chars, smalls)) if last_key is not None and not new_shot else None
                k0 = last_key[0] if last_key is not None else n
                for t, im in pend:
                    if im is None:
                        q.put((None, False, True, None, None, None, False))
                        continue
                    cs, ss = [], []
                    if pl is not None:
                        a_ = (t - k0) / max(n - k0, 1)
                        ga = sum((gm[k_][1] for k_ in range(k0 + 1, t + 1) if k_ in gm), np.zeros(2))
                        gb = sum((gm[k_][1] for k_ in range(t + 1, n + 1) if k_ in gm), np.zeros(2))
                        for inst, kind, i_, j_ in _kf.fill(pl, a_, ga, gb):
                            b = inst.box
                            ch = Character(box=[float(b[0] / sx), float(b[1] / sy), float(b[2] / sx), float(b[3] / sy)],
                                           score=float(inst.score), mask=None,
                                           heads=[[float(h[0] / sx), float(h[1] / sy), float(h[2] / sx), float(h[3] / sy)]
                                                  for h in inst.heads])
                            ch._small = inst.mask
                            ch._core = inst.core     # sınıflama kırpımı için (genişletilmemiş)
                            ch._pair = (i_, j_)      # iz kimliği anahtar kare eşleşmesinden (analyze_video)
                            cs.append(ch)
                            # İz eşleştirmesi (IoU) çekirdek maskeyle: genişletilmiş birleşim komşu kişilerle örtüşüp
                            # farklı kişileri aynı ize bağlıyordu. Karartma maskesi (diske yazılan) ch._small.
                            ss.append(inst.core if inst.core is not None and inst.core.any() else inst.mask)
                    q.put((im, False, False, cs, ss, no_weak, False))
            if pend and pl is not None:
                bmap = {j_: i_ for i_, j_, *_ in pl.pairs}
                for j_, ch in enumerate(chars):
                    ch._pair = (bmap.get(j_), j_)
            q.put((img, new_shot, False, chars, smalls, weak, True))
            last_key = (n, as_inst(chars, smalls))
            for k_ in [k_ for k_ in gm if k_ < n]:
                del gm[k_]
        # Gerçek mod: göreli kesme (gercek/backend.py CUT_*); anime eşiği aynı paletli karşılıklı çekimleri kaçırıyordu
        be_ = getattr(analyzer, "backend", None)
        cut_rel = getattr(be_, "CUT_RATIO", None)
        hist: list[float] = []
        n = -1
        try:
            while not stop.is_set():
                ok, img = cap.read()
                if not ok:
                    break
                n += 1
                if sx is None:
                    sx, sy = mw / img.shape[1], mh / img.shape[0]
                small = _small(img)
                diff = 255.0 if prev_small is None else float(np.abs(small - prev_small).mean())
                prev_small = small
                if cuts is not None:        # gerçek mod: TransNetV2 (gercek/transnet.py)
                    # yüksek olasılık önceki çekimin son karesinde: yeni çekim eşik üstü koşunun bittiği karede başlar
                    # (geçiş içi kareler önceki çekime kalır; orijinal predictions_to_scenes ile aynı)
                    c_ = lambda k: bool(cuts[min(k, len(cuts) - 1)] > _CUT_P)
                    new_shot = n == 0 or (c_(n - 1) and not c_(n))
                else:
                    new_shot = diff > SHOT_CUT
                    if cut_rel and not new_shot and diff >= be_.CUT_MIN:
                        new_shot = diff >= cut_rel * max(float(np.median(hist[-be_.CUT_WIN:])) if hist else 1.0, 1.0)
                hist.append(diff)
                # Kopya kararı son BENZERSİZ kareye göre: önceki kareye göre verilince yavaş kaydırmada her adım
                # eşiğin altında kalıyor, kayma birikip maske saniyelerce eski yerde duruyordu (Haikyuu S4E9 17:52)
                d_uniq = 255.0 if uniq_small is None else float(np.abs(small - uniq_small).mean())
                if not new_shot and d_uniq < DUP_EPS and have_unique and not (
                        DUP_BLOK > 0 and _blok_fark(small, uniq_small) >= DUP_BLOK):
                    if keyframe:
                        buf.append((n, None))
                    else:
                        q.put((None, False, True, None, None, None, True))
                    continue
                have_unique, uniq_small = True, small
                if not keyframe:
                    chars, weak, smalls = seg_key(img)
                    q.put((img, new_shot, False, chars, smalls, weak, True))
                    continue
                if new_shot and any(im is not None for _, im in buf):
                    # Çekimin son farklı karesi geriye dönük anahtar kare (doldurma kesmeyi aşmasın)
                    j = max(i for i, (_, im) in enumerate(buf) if im is not None)
                    tail, (tn, timg) = buf[j + 1:], buf[j]
                    buf = buf[:j]
                    emit_key(tn, timg, False)
                    for _ in tail:
                        q.put((None, False, True, None, None, None, False))
                g_ = cv2.resize(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY), (160, 90), interpolation=cv2.INTER_AREA)
                d_ = _kf.global_shift(prev_g, g_) if not new_shot else (0.0, 0.0)
                prev_g = g_
                gm[n] = (n, np.array([d_[0] * mw / 160, d_[1] * mh / 90]))
                if sel.push(0.0 if new_shot else diff, new_shot):
                    emit_key(n, img, new_shot)
                else:
                    buf.append((n, img))
            if keyframe and buf:
                j = max((i for i, (_, im) in enumerate(buf) if im is not None), default=None)
                tail = buf
                if j is not None:
                    tail, (tn, timg) = buf[j + 1:], buf[j]
                    buf = buf[:j]
                    emit_key(tn, timg, False)
                for _ in tail:
                    q.put((None, False, True, None, None, None, False))
        except BaseException as e:   # hata ana iş parçacığında yeniden fırlatılır
            q.put(e)
            return
        q.put(None)

    th = threading.Thread(target=work, daemon=True)
    th.start()
    try:
        while True:
            item = q.get()
            if item is None:
                break
            if isinstance(item, BaseException):
                raise item
            yield item
    finally:
        stop.set()
        while th.is_alive():          # üreticiyi kuyruktan boşaltarak serbest bırak
            try:
                q.get(timeout=0.1)
            except queue.Empty:
                pass


def _full_mask(chars, w: int, h: int) -> None:
    """Doldurulmuş (anahtar kare dışı) karakterlerin tam boy maskesini küçük maskeden üretir (yalnız gerektiğinde)."""
    for ch in chars or ():
        if ch.mask is None:
            ch.mask = cv2.resize(ch._small.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)


def _cls_view(chars, w: int, h: int) -> list:
    """Sınıflama için karakterler: doldurulmuş karakterde çekirdek maske + onun kutusu (genişletilmiş birleşim komşunun
    gövdesini kırpıma sokup cinsiyeti kaydırıyordu); anahtar karede karakterin kendisi."""
    out = []
    for ch in chars:
        core = getattr(ch, "_core", None)
        if core is None or not core.any():
            out.append(ch)
            continue
        m = cv2.resize(core.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)
        ys, xs = np.nonzero(m.any(1))[0], np.nonzero(m.any(0))[0]
        if not len(ys):
            out.append(ch)
            continue
        out.append(Character(box=[float(xs[0]), float(ys[0]), float(xs[-1] + 1), float(ys[-1] + 1)], score=ch.score,
                             mask=m, heads=ch.heads))
    return out


# Anahtar kare + yayma (kolaysansur/keyframe.py). None: KS_ANAHTAR ortam değişkeni ("1" açık), yoksa kapalı.
KEYFRAME: bool | None = None
KF_SAMPLE_ON_KEY = False


def analyze_video(src: str | Path, work: str | Path, analyzer: Analyzer, sample_every: int = 6,
                  keyframe: bool | None = None, track_resample: int | None = None) -> dict:
    src, work = Path(src), Path(work)
    (work / "masks").mkdir(parents=True, exist_ok=True)
    cap = cv2.VideoCapture(str(src))
    if not cap.isOpened():
        raise RuntimeError(f"Video açılamadı: {src}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    ms = min(1.0, MASK_MAX / max(w, h))
    mw, mh = int(round(w * ms)), int(round(h * ms))

    shots: list[list[int]] = []
    scene_samples: list[dict] = []
    tracks: dict[int, dict] = {}
    frames: list[dict] = []
    ccips: list[np.ndarray] = []                   # örnek["ccip"] → bu listedeki indeks (ccip.npy)
    active: list[tuple[int, np.ndarray]] = []      # (track id, küçük maske)
    last_unique, last_classified = -1, -10**9
    next_tid, t0, idx = 0, time.time(), -1
    best_h: dict[int, float] = {}                  # iz → CCIP alınmış en büyük boy

    last_seen: dict[int, tuple[int, list]] = {}   # iz → (son görüldüğü kare, kutusu)
    n_weak = n_false_cut = 0
    prev_unique = None                              # (görüntü, karakterler, küçük maskeler) son farklı kare
    cuts = None
    if getattr(getattr(analyzer, "backend", None), "TRANSNET", False):
        from .gercek import transnet as _tn
        print("  çekim sınırları (TransNetV2)", flush=True)
        cuts = _tn.olasilik(src, work)
    if keyframe is None:
        import os
        keyframe = KEYFRAME if KEYFRAME is not None else os.environ.get("KS_ANAHTAR", "") == "1"
    n_key = 0
    pending_sample = False
    last_smp: dict[int, int] = {}
    key_tids: list[int] = []                       # son anahtar karenin karakter sırası → iz
    b_tids: dict[int, int] = {}                    # sonraki anahtar karede beklenen (giren) kişi → iz
    for img, new_shot, dup, chars, smalls, weak, is_key in _segment_stream(cap, analyzer, mw, mh, cuts=cuts,
                                                                           keyframe=keyframe):
        idx += 1
        n_key += bool(is_key and not dup)
        if cuts is None and new_shot and not dup and prev_unique is not None:
            _full_mask(prev_unique[1], w, h)
        if (cuts is None and new_shot and not dup and prev_unique is not None
                and _false_cut(prev_unique, img, smalls, chars, getattr(analyzer, "backend", None))):
            new_shot = False          # hızlı hareket: kesme dedektörü yanıldı, takip sürsün
            n_false_cut += 1
        if new_shot:
            if shots:
                shots[-1][1] = idx - 1
            shots.append([idx, idx])
            active = []
        shots[-1][1] = idx
        shot_no = len(shots) - 1

        if dup:
            frames.append({"dup": last_unique})
            continue
        last_unique = idx

        # İz eşleştirme: aynı sahnede önceki karedeki maskelerle IoU (açgözlü)
        # Anahtar kare modunda iz kimliği önce eşleşmeden gelir (ch._pair: önceki/sonraki anahtar karedeki sıra):
        # doldurulmuş maske genişletilmiş birleşim, IoU ile anahtar kareye bağlanamayıp iz bölünüyordu.
        ids, used = [], set()
        for sm, ch in zip(smalls, chars):
            best, best_iou = None, TRACK_IOU
            pr = getattr(ch, "_pair", None)
            if pr is not None and not new_shot:
                i_, j_ = pr
                f_ = key_tids[i_] if i_ is not None and i_ < len(key_tids) else b_tids.get(j_)
                if f_ is not None and f_ not in used and f_ in tracks and tracks[f_]["shot"] == shot_no:
                    best = f_
            if best is None:
                for tid, prev in active:
                    if tid in used:
                        continue
                    v = _iou(sm, prev)
                    if v > best_iou:
                        best, best_iou = tid, v
            if best is None:
                best = next_tid
                next_tid += 1
                tracks[best] = {"shot": shot_no, "first": idx, "last": idx, "samples": []}
            if pr is not None and not is_key and pr[0] is None and pr[1] is not None:
                b_tids[pr[1]] = best
            used.add(best)
            tracks[best]["last"] = idx
            ids.append(best)
        # Kaybolan izi zayıf adayla sürdür (ByteTrack fikri): kuşakla parçalanan / örtülen karakteri
        # model düşük skorla görmeye devam ediyor (KNY S3E04 07:13 Daki 0.05-0.12). Zayıf aday tek
        # başına kabul edilmez; yalnız aynı sahnede az önce görülen izin maskesiyle örtüşürse.
        weak_chars, weak_ids, weak_smalls = [], [], []
        lost = [(t, m) for t, m in active if t not in used and idx - last_seen[t][0] <= WEAK_MAX_GAP]
        if lost and weak is not None and len(weak.scores):
            taken = np.zeros((mh, mw), bool)
            for sm in smalls:
                taken |= sm
            for t, prev in lost:
                cand = [j for j in range(len(weak.scores)) if _box_iou(weak.boxes[j], last_seen[t][1]) >= WEAK_BOX_IOU]
                if not cand:
                    continue
                best, best_iou = None, TRACK_IOU
                for j, m in zip(cand, weak.masks(cand)):
                    sm = cv2.resize(m.astype(np.uint8), (mw, mh), interpolation=cv2.INTER_NEAREST).astype(bool) & ~taken
                    v = _iou(sm, prev)
                    if v > best_iou:
                        best, best_iou = (j, m, sm), v
                if best is None:
                    continue
                j, m, sm = best
                taken |= sm
                weak_chars.append(Character(box=weak.boxes[j].tolist(), score=float(weak.scores[j]), mask=m))
                weak_ids.append(t)
                weak_smalls.append(sm)
                tracks[t]["last"] = idx
                n_weak += 1
        if is_key:
            key_tids, b_tids = list(ids), {}
        for t, ch in zip(ids + weak_ids, chars + weak_chars):
            last_seen[t] = (idx, ch.box)
        active = (list(zip(ids, smalls)) + list(zip(weak_ids, weak_smalls))
                  + [(t, m) for t, m in active if t not in used and t not in weak_ids])

        new_track = any(tracks[t]["first"] == idx for t in ids)
        # KF_SAMPLE_ON_KEY: dönemsel örnek anahtar kareye ertelenir (doldurulmuş maske genişletilmiş birleşim, kırpım arka
        # plan taşır). Kapalı (varsayılan): örnek ızgarası çevrimdışıyla aynı. Ertelemek örnek sayısını %22 azaltıp sınırda
        # (1girl ≈ 1boy) izlerin "örneklerin çoğu kadın" kararını değiştiriyordu (Ocean's 2 dk, kadin seviyesi).
        periodic = idx - last_classified >= sample_every or pending_sample
        if periodic and not is_key and KF_SAMPLE_ON_KEY:
            pending_sample, periodic = True, False
        if new_shot or new_track or periodic:
            last_classified = idx
            pending_sample = False
            _full_mask(chars, w, h)
            # CCIP yalnız iz kadrajda şimdiye dek görülenden büyükse (karar o kareyi kullanır)
            # Canlı mod (track_resample): izin son örneği bu kadar kare yakınsa kişi kırpımı yeniden sınıflanmaz
            # (kalabalıkta kare başı 10+ kırpım); sahne skorları her örnekte alınır.
            pick = [k for k, tid in enumerate(ids) if track_resample is None or tracks[tid]["first"] == idx
                    or idx - last_smp.get(tid, -10**9) >= track_resample]
            c_ids, c_chars = [ids[k] for k in pick], [chars[k] for k in pick]
            want = []
            for tid, ch in zip(c_ids, c_chars):
                rh = (ch.box[3] - ch.box[1]) / h
                want.append(bool(ch.heads) and rh > best_h.get(tid, -1.0))
                if want[-1]:
                    best_h[tid] = rh
                last_smp[tid] = idx
            view = _cls_view(c_chars, w, h)
            scene = analyzer.classify(img, view, want)
            for ch, v_ in zip(c_chars, view):
                if v_ is not ch:
                    ch.tags, ch.booru, ch.ccip, ch._hbox = v_.tags, v_.booru, v_.ccip, v_.box
            scene_samples.append({"frame": idx, "shot": shot_no, "rating": scene.rating, "tags": scene.tags})
            for tid, ch in zip(c_ids, c_chars):
                hb_ = getattr(ch, "_hbox", ch.box)
                smp = {"frame": idx, "tags": ch.tags, "booru": ch.booru, "h": round((hb_[3] - hb_[1]) / h, 3)}
                if ch.ccip is not None:
                    smp["ccip"] = len(ccips)
                    ccips.append(ch.ccip.astype(np.float16))
                tracks[tid]["samples"].append(smp)

        entry = {"chars": [{"track": tid, "heads": [[round(v, 1) for v in hb] for hb in ch.heads]}
                           for tid, ch in zip(ids, chars)]
                          + [{"track": tid, "heads": [[round(v, 1) for v in hb] for hb in _weak_heads(ch, weak, chars)],
                              "weak": True} for tid, ch in zip(weak_ids, weak_chars)]}
        if chars or weak_chars:
            label = np.zeros((mh, mw), np.uint8)
            # Anahtar kare modunda doldurulmuş karakterin karartma maskesi genişletilmiş (ch._small): önce onlar, sonra
            # çekirdekler yazılır; komşunun genişletme payı bir kişinin kendi gövde piksellerini ezmesin.
            for k, ch in enumerate(chars):
                if getattr(ch, "_small", None) is not None:
                    label[ch._small] = k + 1
            for k, sm in enumerate(smalls + weak_smalls):
                label[sm] = k + 1
            cv2.imwrite(str(work / "masks" / f"{idx:06d}.png"), label)
        frames.append(entry)
        prev_unique = (img, chars, smalls)

        if idx % 25 == 0:
            _progress("analiz", idx, total, t0, f"sahne {len(shots)}  karakter izi {len(tracks)}  zayıf {n_weak}  yanlış kesme {n_false_cut}")

    cap.release()
    analysis = {
        "version": 2,   # 2: tüm etiketler + ccip.npy
        "mod": getattr(getattr(analyzer, "backend", None), "name", "anime"),   # kolaysansur/mod.py
        "source": str(src.resolve()),
        "fps": fps, "frames_total": len(frames), "width": w, "height": h, "mask_size": [mw, mh],
        "sample_every": sample_every, "keyframe": bool(keyframe), "keyframes": n_key,
        "shots": shots, "scene_samples": scene_samples,
        "tracks": {str(k): v for k, v in tracks.items()},
        "frames": frames,
    }
    np.save(work / "ccip.npy", np.stack(ccips) if ccips else np.zeros((0, 768), np.float16))
    (work / "analysis.json").write_text(json.dumps(analysis, ensure_ascii=False))
    _progress("analiz", len(frames), len(frames), t0, f"sahne {len(shots)}  karakter izi {len(tracks)}")
    print(file=sys.stderr)
    _log(f"  Analiz bitti: {len(frames)} kare, {len(shots)} sahne, {len(tracks)} karakter izi, "
         f"{time.time() - t0:.0f} sn" + (f", anahtar kare {n_key}" if keyframe else ""))
    return analysis


# ============================================================================ decide
def _dedupe(reasons) -> list[str]:
    """'etiket:skor' listesini etiket başına en yüksek skora indirger, skora göre sıralar."""
    best: dict[str, float] = {}
    for r in reasons:
        key, score = r.rsplit(":", 1)
        best[key] = max(best.get(key, 0.0), float(score))
    return [f"{k}:{v:.2f}" for k, v in sorted(best.items(), key=lambda x: -x[1])]


BODY_FOCUS = ("breast_focus", "ass_focus", "hip_focus")
BODY_FOCUS_MIN = 0.4
BODY_FOCUS_HOF = 0.5   # head_out_of_frame


def _drop_body_heads(analysis: dict) -> None:
    """Vücut yakın planında kafa dedektörünün 'kafa' dediği kutuyu siler (yerinde, tekrar güvenli).
    Haikyuu S4E9 18:34: göğüs yakın planında kutu tüm kareyi kapladı (1125x719); yüz koruması
    göğsü açık bıraktı. İzin en yakın örneği kafa kadraj dışında + göğüs/kalça odaklı diyorsa o
    karedeki kafa sahte sayılır. Gerçek yüz yakın planlarında (MHA S3E02 10:22) breast_focus 0."""
    frames = analysis["frames"]
    for tid, tr in analysis["tracks"].items():
        smp = sorted(tr["samples"], key=lambda s: s["frame"])
        if not any(s["tags"].get("head_out_of_frame", 0) >= BODY_FOCUS_HOF
                   and max(s["tags"].get(t, 0) for t in BODY_FOCUS) >= BODY_FOCUS_MIN for s in smp):
            continue
        keys = [s["frame"] for s in smp]
        for f in range(tr["first"], tr["last"] + 1):
            j = bisect_right(keys, f)
            near = min(smp[max(0, j - 1):j + 1], key=lambda s: abs(s["frame"] - f))["tags"]
            if near.get("head_out_of_frame", 0) < BODY_FOCUS_HOF or max(near.get(t, 0) for t in BODY_FOCUS) < BODY_FOCUS_MIN:
                continue
            for c in frames[f].get("chars", []):
                if c["track"] == int(tid):
                    c["heads"] = []
                    c["body_focus"] = True   # render'daki canlı kafa araması da yeniden bulmasın


SIT_STRETCH = 1.45
HEAD_BODY_LEGS = 0.28   # kafa yüksekliği / karakter yüksekliği bunun altındaysa diz ya da tam boy çekim (bel üstü ~0.35+)
FEET_BOTTOM = 0.96   # maskenin en alt satırı kare yüksekliğinin bu oranından yukarıdaysa ayaklar kadrajda


def _feet_in_frame(analysis: dict, masks: "_Masks", f: int, tid: int, h_rel: float = 1.0, sitting: float = 0) -> bool:
    """Bacaklar kadrajda mı: kafa bedene göre küçükse (diz/tam boy çekim) ya da maske kare altına değmiyorsa."""
    chars = analysis["frames"][f].get("chars", [])
    k = next((i + 1 for i, c in enumerate(chars) if c["track"] == tid), None)
    if k is not None:
        hh = [hb[3] - hb[1] for hb in chars[k - 1]["heads"]]
        # Oturan karakter kısalır: tam boy oturuşta oran ~0.3 (MHA S1E1 13:40 doktorda anne 0.31, CSM E5 0:44 yatakta Power 0.38)
        lim = HEAD_BODY_LEGS * (SIT_STRETCH if sitting >= 0.5 else 1.0)
        if len(hh) == 1 and hh[0] <= lim * h_rel * analysis["height"]:
            return True
    if masks is None or k is None:
        return False
    if hasattr(masks, "ozet"):
        r_ = masks.ozet(f)
        if r_ is None:
            return False
        h_, _, oz = r_
        return k <= len(oz) and oz[k - 1] is not None and oz[k - 1][1] < FEET_BOTTOM * h_
    lab = masks(f)
    if lab is None:
        return False
    rows = np.flatnonzero((lab == k).any(1))
    return bool(len(rows)) and rows[-1] < FEET_BOTTOM * lab.shape[0]


SWITCH_SURE, SWITCH_OTHER, SWITCH_RUN = 0.8, 0.3, 2
SPLIT_SAME = 0.12        # iki parçanın CCIP farkı bunun altındaysa aynı kişi: bölünmez


# Sahipsiz teşhir: en açık kıyafet listesi (rules.FEMALE['hafif']); havlu/sarashi gibi bağlamlı etiketler hariç
# ve unisex kostüm/durum etiketleri (Deku'nun kostüm sırtı 'bodysuit 0.98', yırtık kol); 'breast_focus' karanlık
# karede ve yüz yakın planında gürültü (MHA S6E5 526 sn, KNY klip 21 sn)
OWNERLESS_TAGS = set(_FEMALE_RULES["hafif"]) - {"towel", "sarashi", "kisa_etek", "bodysuit", "skin_tight", "tight_clothes",
                                                "torn_clothes", "breast_focus", "latex", "impossible_clothes"}


def _sure_gender(tags: dict) -> str | None:
    girl = max(tags.get("1girl", 0), tags.get("multiple_girls", 0))
    boy = max(tags.get("1boy", 0), tags.get("multiple_boys", 0), tags.get("male_focus", 0))
    return "f" if girl >= SWITCH_SURE and boy < SWITCH_OTHER else "m" if boy >= SWITCH_SURE and girl < SWITCH_OTHER else None


# Gerçek mod beden bölmesi (2 Ara, kullanıcı v13 3:34 / 4:34-4:41): takip Skyler'i ve Walt'ı aynı ize bağlıyordu
# (BB 136: ilk 15 örnek kadin_skor +0.035..+0.05, 200 kare boşluktan sonra Walt −0.01..−0.04; 156: Walt'ın eli +
# sonradan giren Skyler saçı). JoyTag gerçek görüntüde 0.8'e çıkmadığı için yukarıdaki bölme hiç tetiklenmiyordu; iz
# ortancası erkek → Skyler açık. YALNIZ güvenli yön: iz ortancası negatifken başta/sonda ≥ GOVDE_BOL_N örnekli kadın
# parçası (ortanca ≥ GOVDE_BOL_KADIN, örneklerin ≥ %75'i ≥ 0) ayrılır; erkek yarısı zaten erkek sayılıyordu.
GOVDE_BOL = __import__("os").environ.get("KS_GOVDE_BOL", "1") == "1"
GOVDE_BOL_N, GOVDE_BOL_KADIN, GOVDE_BOL_ERKEK = 3, 0.015, -0.01
GOVDE_BOL_SAC, GOVDE_BOL_GUCLU = 0.08, 0.03


DISREF_SOZLU = __import__("os").environ.get("KS_DISREF_SOZLU", "0") == "1"
ORTU_TAMAMLA = __import__("os").environ.get("KS_ORTU_TAMAMLA", "1") == "1"
ORTU_DAR, ORTU_MIN_KARE, ORTU_DAR_KARE = 0.5, 8, 5


def _ortu_tamamla(analysis: dict, flagged: dict, masks_, fill: dict) -> dict:
    """Örtü arkasından çıkan/örtüye giren işaretli kişi: kafes, kapı, perde arkasında segmentasyon yalnız görünen şeridi
    buluyor, deliklerden görünen gövde açık kalıyordu (kullanıcı v13 4:41 "ızgara arkasında olunca algılayamıyor, büyük
    sorun"; BB iz 165 7703-7735 maske 50-120 px, tam görünürken 300-550 px). İzin çekimdeki kareleri başta (giriş) ya
    da sonda (çıkış) tam genişliğinin ORTU_DAR'ından darsa eksik taraf (girişte hareketin tersi, çıkışta hareket yönü)
    beklenen genişlik × yükseklikte kutuyla doldurulur. Kadraj kenarından giriş/çıkışta kutu kadraj dışına düşer (zararsız)."""
    frames = analysis["frames"]
    out = dict(fill)
    for tid, fv in flagged.items():
        tr = analysis["tracks"].get(tid)
        if not tr or tr["last"] - tr["first"] + 1 < ORTU_MIN_KARE:
            continue
        if not str(fv.get("reasons", [""])[0]).startswith("kadin"):
            continue    # yalnız kendi kanıtıyla kadın (devam/parça izleri ekranın ortasına kutu bırakıyordu, BB 23:53 araba)
        kut = {}
        for f in range(tr["first"], tr["last"] + 1):
            fu = frames[f].get("dup", f)
            ks = [k + 1 for k, c in enumerate(frames[fu].get("chars", [])) if str(c["track"]) == tid]
            if not ks:
                continue
            lab = masks_(fu)
            if lab is None:
                continue
            ys, xs = np.nonzero(np.isin(lab, ks))
            if len(xs):
                kut[f] = (int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max()), lab.shape)
        if len(kut) < ORTU_MIN_KARE:
            continue
        fs = sorted(kut)
        gen = np.array([kut[f][2] - kut[f][0] + 1 for f in fs])
        W = float(np.percentile(gen, 75))
        dar = gen < ORTU_DAR * W
        if not dar.any() or dar.all():
            continue
        tam = [f for f, d in zip(fs, dar) if not d]
        y1_ = int(np.percentile([kut[f][1] for f in tam], 25)); y2_ = int(np.percentile([kut[f][3] for f in tam], 75))
        merk = lambda f: (kut[f][0] + kut[f][2]) / 2
        # Yalnız baştaki ve sondaki dar kareler (ortadaki dar kare başka sebepten: eğilme, kol)
        bas = 0
        while bas < len(fs) and dar[bas]:
            bas += 1
        son = len(fs)
        while son > 0 and dar[son - 1]:
            son -= 1
        if bas >= son:
            continue
        if 0 < bas < ORTU_DAR_KARE:
            bas = 0
        if 0 < len(fs) - son < ORTU_DAR_KARE:
            son = len(fs)
        yon = merk(fs[son - 1]) - merk(fs[bas])     # tam görünür kısımdaki hareket (+ sağa)
        for i in list(range(bas)) + list(range(son, len(fs))):
            f = fs[i]
            x1, y1, x2, y2, shp = kut[f]
            if x1 <= 2 or x2 >= shp[1] - 3:
                continue    # kadraj kenarı: eksik kısım kadraj dışında
            giris = i < bas
            sag = (yon < 0) if giris else (yon > 0)    # eksik taraf sağda mı
            if abs(yon) < 0.25 * W:
                continue                                 # yön belirsiz: tahmin etme
            a_, b_ = (x1, int(x1 + W)) if sag else (int(x2 - W), x2)
            m = np.zeros(shp, bool)
            m[max(0, min(y1, y1_)):max(y2, y2_) + 1, max(0, a_):min(shp[1], b_ + 1)] = True
            fu = frames[f].get("dup", f)
            out[fu] = (out[fu] | m) if fu in out else m
    return out


DISREF_KISA_SUZ = __import__("os").environ.get("KS_DISREF_KISA", "1") == "1"


def disref_suz(araliklar: list, haric: list, sozlu: bool | None = None,
               sig=None, vlm: dict | None = None, shots: list | None = None, fps: float = 24.0,
               pad: float = 1.0) -> list:
    """VideoSkip aralıklarından atlanacak olanlar. Düşenler:
    - kullanıcı istisnasıyla örtüşenler (WORK/disref_haric.json [[bas_sn, son_sn, "neden"], ...]),
    - yalnız sözlü işaretler ("sex 2 (verbal)"): görüntüde bir şey yok, sözlü içerik kendi hattında (sozlu.py, yalnız
      saf_erotik atlanır). BB 32:43 Walt/Jesse bahçe diyaloğu 101 sn atlanıyordu (v13 29:09). KS_DISREF_SOZLU=1 eski davranış.
    - kısa (ham ≤ 5 sn) ve notunda çıplaklık/öpüşme/sex 3 olmayan aralıklarda tara.npz ve vlm.json ikisi de sinyalsizse
      (< 0.05): giyinik şaka/jest yanlış pozitifleri (BB 21:17 kasık hareketi, 2.4 sn, tara 0.012, vlm 0.005)."""
    import re
    sozlu = DISREF_SOZLU if sozlu is None else sozlu
    out = []
    for a, b, k in araliklar:
        if any(a < h[1] and b > h[0] for h in haric):
            continue
        if not sozlu and "verbal" in str(k).lower():
            continue
        if DISREF_KISA_SUZ and (b - a - 2 * pad) <= 5.0 and not re.search(
                r"nud|naked|topless|breast|penis|genital|sex\s*3|kiss", str(k), re.I):
            s_max = float(sig[max(0, int(a)):min(len(sig), int(b) + 1)].max()) if sig is not None and len(sig) else 1.0
            v_max = 0.0
            if vlm and shots:
                for i, (f0, f1) in enumerate(shots):
                    if f1 / fps >= a and f0 / fps <= b:
                        r = vlm.get(str(i), {})
                        if isinstance(r, dict):
                            v_max = max(v_max, r.get("opus", 0), r.get("yatak", 0), r.get("ic", 0),
                                        r.get("ic_gor", 0), r.get("kulup", 0))
            if s_max < 0.05 and (not vlm or v_max < 0.05):
                continue
        out.append((a, b, k))
    return out


def _ortu_onbellek(analysis: dict, flagged: dict, work: Path, fill: dict) -> dict:
    """_ortu_tamamla WORK/ortu.pkl'de önbelleklenir (BB 83 sn; odak render her parçada yeniden hesaplıyordu). Anahtar:
    kadın işaretli izler + aralıkları + analysis.json/maske klasörü mtime."""
    import hashlib
    import pickle
    work = Path(work)
    kad = sorted((t, analysis["tracks"][t]["first"], analysis["tracks"][t]["last"]) for t, v in flagged.items()
                 if t in analysis["tracks"] and str(v.get("reasons", [""])[0]).startswith("kadin"))
    st = [(work / n).stat().st_mtime_ns for n in ("analysis.json", "masks") if (work / n).exists()]
    key = hashlib.sha1(json.dumps([kad, st, ORTU_DAR, ORTU_MIN_KARE, ORTU_DAR_KARE]).encode()).hexdigest()
    p_ = work / "ortu.pkl"
    ek = None
    if p_.exists():
        try:
            k_, ek = pickle.loads(p_.read_bytes())
            ek = ek if k_ == key else None
        except Exception:
            ek = None
    if ek is None:
        ek = _ortu_tamamla(analysis, flagged, _Masks(work), {})
        tmp = p_.with_suffix(".tmp")
        tmp.write_bytes(pickle.dumps((key, ek)))
        tmp.replace(p_)
    for f, m in ek.items():         # yerinde: fill stabilize.Packed olabilir (dict() kopyası paketli baytları verir)
        fill[f] = (fill[f] | m) if f in fill else m
    return fill


def _govde_kesim(ss: list) -> int | None:
    k = [x["tags"].get("kadin_skor") for x in ss]
    sac = [x["tags"].get("long_hair", 0) for x in ss]
    if len(k) < 2 * GOVDE_BOL_N or any(v is None for v in k) or float(np.median(k)) >= 0:
        return None
    best = None
    for i in range(GOVDE_BOL_N, len(k) - GOVDE_BOL_N + 1):
        for kad, erk, sk in ((k[:i], k[i:], sac[:i]), (k[i:], k[:i], sac[i:])):
            mk, me = float(np.median(kad)), float(np.median(erk))
            # Kadın parçasında uzun saç izi ya da güçlü beden skoru: eğilen gömlekli Walt (749, 0.016, saç 0.0)
            # ve el/kol parçası bölünmesin; kırmızılı kadın 2961 (0.016) saç 0.29 ile geçer
            if not (float(np.median(sk)) >= GOVDE_BOL_SAC or mk >= GOVDE_BOL_GUCLU):
                continue
            uyum = sum(v >= 0 for v in kad) + sum(v < 0 for v in erk)     # işareti tutan örnek: en uzun doğru parça
            if (mk >= GOVDE_BOL_KADIN and me <= GOVDE_BOL_ERKEK and sum(v >= 0 for v in kad) >= 0.75 * len(kad)
                    and (best is None or uyum > best[0])):
                best = (uyum, i)
    return None if best is None else best[1]


SPLIT_BODY_SURE = 9.0   # kapalı: bölmeyi engellemek kadın+erkek birleşik izi erkeğe çekiyordu; çözüm prep.py BODY_OVER_FACE


def _split_identity_switch(analysis: dict, ccip: np.ndarray | None = None) -> None:
    """İz takibi kişi değiştirince izi böl (yerinde): örnekler kesin bir cinsiyetten (art arda SWITCH_RUN örnek)
    kesin öbürüne geçiyorsa bu iki kişidir. MHA S6E5 13:17: iz önce bodysuit'li Uraraka (1girl 0.98), maske
    öndeki Deku'ya (1boy 0.98) atladı; Uraraka'nın sebebi Deku'yu karartıyordu. Yeni iz yeni numara alır."""
    tracks, frames = analysis["tracks"], analysis["frames"]
    nxt = max(map(int, tracks)) + 1 if tracks else 0
    # İkinci geçiş (beden bölmesi) ilk geçişin numaralarından SONRA numara alır: vlm_iz / vlm_icgor / avret önbellekleri
    # ilk geçişin kimlikleriyle yazılmış, araya girince kayıyordu (3468 → 3517 iken 3543 oldu)
    gecisler = (0, 1) if GOVDE_BOL and analysis.get("mod") == "gercek" else (0,)
    for gecis_, tid in ((g_, t_) for g_ in gecisler for t_ in list(tracks)):   # list(tracks) geçiş başında alınır
        tr = tracks[tid]
        ss = tr["samples"]
        lab = [_sure_gender(x["tags"]) for x in ss] if gecis_ == 0 else []
        cut = None
        for i in range(SWITCH_RUN, len(ss) - SWITCH_RUN + 1) if gecis_ == 0 else ():
            before = [g for g in lab[:i] if g][-SWITCH_RUN:]
            after = [g for g in lab[i:] if g][:SWITCH_RUN]
            if (len(before) == SWITCH_RUN == len(after) and len(set(before)) == 1 and len(set(after)) == 1
                    and before[0] != after[0] and lab[i] == after[0]):
                cut = i
                break
        govde_ = False
        if cut is None and gecis_ == 1:
            cut = _govde_kesim(ss)
            govde_ = cut is not None
        if cut is None:
            continue
        # Kimlik teyidi: iki parçanın yüz vektörü aynı kişi diyorsa bölme (etiketleyici aynı kişiyi arkadan
        # görünüşte ters cinsiyet sanabiliyor; FF 1107↔1618 fark 0.007)
        if ccip is not None and len(ccip):
            a_ = [x["ccip"] for x in ss[:cut] if "ccip" in x][-3:]
            b_ = [x["ccip"] for x in ss[cut:] if "ccip" in x][:3]
            if a_ and b_:
                d_ = _mod.of(analysis).identity_batch([ccip[i].astype(np.float32) for i in a_ + b_])
                if d_[:len(a_), len(a_):].min() < getattr(_mod.of(analysis), "SPLIT_SAME", SPLIT_SAME):
                    continue
        # Gerçek mod: yüz örneği komşunun yüzü olabiliyor (GoT 25:09 Catelyn önünde durduğu Ned'in yüzünü alıyordu, iz
        # bölündü, ikinci yarısı erkek sayılıp açık kaldı). Bedenden kadın skoru iki yanda aynı yönde belirginse aynı kişi.
        kb = [x["tags"]["kadin_skor"] for x in ss[:cut] if "kadin_skor" in x["tags"]]
        ka = [x["tags"]["kadin_skor"] for x in ss[cut:] if "kadin_skor" in x["tags"]]
        if kb and ka and not govde_:
            mb, ma = float(np.median(kb)), float(np.median(ka))
            if mb * ma > 0 and min(abs(mb), abs(ma)) >= SPLIT_BODY_SURE:
                continue
        split = (ss[cut - 1]["frame"] + ss[cut]["frame"]) // 2 + 1
        new = nxt
        nxt += 1
        last_old = tr["first"]
        for f in range(tr["first"], tr["last"] + 1):
            for c in frames[f].get("chars", []):
                if c["track"] == int(tid):
                    if f >= split:
                        c["track"] = new
                    else:
                        last_old = f
        # "ust": ebeveyn iz. Önbellekler (avret poz/giysi) ebeveyn kimliğiyle tutuluyor; yeni kimlik orada yok, bant
        # düşüyordu (BB 54:46-54:57 çekim 751: Walt'ın izi 3468 → 3517, render'da külot bantsız, 1 Ara 21:55)
        tracks[str(new)] = {**tr, "first": split, "samples": ss[cut:], "ust": tid}
        tr["samples"], tr["last"] = ss[:cut], last_old
        if govde_:
            # Beden bölmesi: iki parça ayrı kişi (_link_continuation bunları "devam" diye yeniden bağlamasın: BB 3519 Walt
            # 136 Skyler'in devamı sayılıp kararıyordu); kadın parçası prep'te az örnekle de kadın sayılır
            kb_ = float(np.median([x["tags"]["kadin_skor"] for x in tr["samples"]]))
            ka_ = float(np.median([x["tags"]["kadin_skor"] for x in tracks[str(new)]["samples"]]))
            (tr if kb_ > ka_ else tracks[str(new)])["govde_kadin"] = True
            tr["govde_kardes"], tracks[str(new)]["govde_kardes"] = str(new), tid


def _tara_seeds(analysis: dict, path: Path, shot_genders: dict,
                erkek_govde: set | None = None) -> tuple[dict[int, list], dict[int, tuple]]:
    """tara.npz → ({çekim: [sebep]}, {çekim: (ilk isabet karesi, son isabet karesi)}): NudeNet açık bölge ya da
    Freepik medium+high tekrar eden çekimler."""
    z = np.load(path)
    cls = list(z["nn_classes"])
    nc = z["nn_conf"].astype(np.float32)
    fbi = cls.index("FEMALE_BREAST_EXPOSED")
    fb = nc[:, fbi]
    other = nc[:, [cls.index(c) for c in TARA_EXPOSED if c != "FEMALE_BREAST_EXPOSED"]].max(1)
    fp = z["freepik"].astype(np.float32)
    mh = fp[:, 2] + fp[:, 3]
    if "emb" in z.files and TARA_SEX_TEXT.exists():
        # Kapı yalnız erkek gövdesiyle karışan sinyallere (kadın göğsü, Freepik); erkek/kadın genital ve kalçaya değil
        T = np.load(TARA_SEX_TEXT)
        Eg = z["emb"].astype(np.float32)
        Eg /= np.linalg.norm(Eg, axis=1, keepdims=True) + 1e-8
        sx = (Eg @ T["kadin"].T).max(1) - (Eg @ T["erkek"].T).max(1)
        tn, tf = TARA_SEX_NN, TARA_SEX_FP
        if TARA_SEX_REL is not None:   # bölüme göre: bölümün kendi sx yüzdeliği (bölümler arası kayma)
            tn = tf = float(np.quantile(sx, TARA_SEX_REL))
        fb = np.where(sx > tn, fb, 0.0)
        mh = np.where(sx > tf, mh, 0.0)
    nn = np.maximum(fb, other)
    starts = [a for a, _ in analysis["shots"]]
    nn_hits: dict[int, list] = defaultdict(list)
    fp_hits: dict[int, list] = defaultdict(list)
    hit_frames: dict[int, list] = defaultdict(list)
    fb_shot: dict[int, float] = defaultdict(float)   # çekimde ham kadın açıklığı (göğüs/genital/kalça)
    fem = nc[:, [cls.index(c) for c in ("FEMALE_BREAST_EXPOSED", "FEMALE_GENITALIA_EXPOSED", "BUTTOCKS_EXPOSED")]].max(1)
    for f, x in zip(z["frame"].tolist(), fem.tolist()):
        n = bisect_right(starts, f) - 1
        fb_shot[n] = max(fb_shot[n], x)
    for f, a, b in zip(z["frame"].tolist(), nn.tolist(), mh.tolist()):
        n = bisect_right(starts, f) - 1
        if a >= TARA_NN:
            nn_hits[n].append(a)
            hit_frames[n].append(f)
        if b >= TARA_FP:
            fp_hits[n].append(b)
            hit_frames[n].append(f)
    out: dict[int, list] = defaultdict(list)
    for n, v in nn_hits.items():
        if len(v) >= TARA_NN_K:
            out[n].append(f"nudenet_x{len(v)}:{max(v):.2f}")
    for n, v in fp_hits.items():
        g = shot_genders.get(n, [])
        # Yalnız erkek görünen çekim düşer (çıplak gövdeli erkek, GoT 23:06). "Kadın var" şartı fazla dardı: kafası
        # bulunmayan (arkadan çekilen) kadın shot_genders'a girmiyor → kule sahnesi kaçıyordu (red-team 2026-11-27).
        if erkek_govde and n in erkek_govde and fb_shot.get(n, 0.0) < FP_ERKEK_NN:
            continue
        if len(v) >= TARA_FP_K and not (g and all(x == "male" for x in g)):
            out[n].append(f"freepik_x{len(v)}:{max(v):.2f}")
    span = {n: (min(hit_frames[n]), max(hit_frames[n])) for n in out}
    if "emb" in z.files and out:
        fr = z["frame"]
        E = z["emb"].astype(np.float32)
        E /= np.linalg.norm(E, axis=1, keepdims=True) + 1e-8
        sh = np.searchsorted(np.asarray(starts), fr, side="right") - 1
        for n, (lo, hi) in span.items():
            idx = np.where(sh == n)[0]
            hit = idx[(fr[idx] >= lo) & (fr[idx] <= hi)]
            if not len(hit):
                continue
            ref = E[hit].mean(0)
            ref /= np.linalg.norm(ref) + 1e-8
            i, j = hit[0], hit[-1]
            while i - 1 >= idx[0] and E[i - 1] @ ref >= TARA_SPAN_SIM:
                i -= 1
            while j + 1 <= idx[-1] and E[j + 1] @ ref >= TARA_SPAN_SIM:
                j += 1
            span[n] = (int(fr[i]), int(fr[j]))
    return out, span


def erkek_ic_sahibi(analysis: dict, s: dict) -> str | None:
    """Sahne örneğindeki iç çamaşırının sahibi olan erkek izi ya da None. İç çamaşırı dışında OWNERLESS_MIN'i geçen etiket varsa
    sahip aranmaz. İz: kadın değil, AYNI karedeki kırpımında iç çamaşırı ≥ ERKEK_SAHIP_IC, sorulmuş her VLM sorusunda kadın ortancası
    ≤ ERKEK_SAHIP_VLM (en az biri ≥ 3 kırpım); hiç sorulmamışsa yüzü ≥ 3 örnekte
    görülmüş ve erkek. vlm_iz yoksa (anime dahil) None."""
    from .gercek.avret import IC_ETIKET
    from .gercek.prep import _face_gender
    vlm = analysis.get("_vlm_iz")
    if not vlm or any(v >= OWNERLESS_MIN for k, v in s["tags"].items() if k in OWNERLESS_TAGS and k not in IC_ETIKET):
        return None
    f = analysis["frames"][s["frame"]].get("dup", s["frame"])
    for c in analysis["frames"][f].get("chars") or []:
        t = str(c["track"])
        if analysis.get("_fg", {}).get(t) == "female":
            continue
        if not any(x["frame"] in (f, s["frame"]) and max(x["tags"].get(k, 0) for k in IC_ETIKET) >= ERKEK_SAHIP_IC
                   for x in analysis["tracks"].get(t, {}).get("samples", [])):
            continue
        cev = [v for q in ("yuzsuz", "yuzsuz_m", "yuzlu", "erkek", "erkek_m", "kadin") if len(v := vlm.get(q, {}).get(t) or []) >= 3]
        orn = analysis["tracks"][t]["samples"]
        yuz = sum("yas" in x["tags"] for x in orn) >= 3 and _face_gender(orn) == "male"    # yüzü görünen erkeğe VLM sorulmuyor
        if (cev or yuz) and all(float(np.median(v)) <= ERKEK_SAHIP_VLM for v in cev):
            return t
    return None


# Erkek olduğu yüzünden belli iz yalnız çıplaklık etiketiyle işaretliyse bedeni kapanır, başı açık kalır (BB E04 2:03 diş fırçalayan Walt,
# 'yolo:nopan' 0.72 → başörtülü gibi kararıyordu). Beyaz liste: kadin/devam/parca/ayni_karakter sebebi olan iz buraya girmez.
ERKEK_BAS_ACIK = __import__("os").environ.get("KS_ERKEK_BAS", "1") == "1"
ERKEK_BAS_SEBEP = {"yolo", "nude", "topless", "nipples", "kare_nude", "bottomless", "completely_nude", "underwear", "nudenet"}


def erkek_bas_izleri(analysis: dict, flagged: dict) -> list[str]:
    from .gercek.prep import _face_gender
    out = []
    for t, v in flagged.items():
        S = analysis["tracks"].get(t, {}).get("samples", [])
        if (v["reasons"] and all(r.split(":")[0] in ERKEK_BAS_SEBEP for r in v["reasons"]) and analysis.get("_fg", {}).get(t) == "male"
                and sum("yas" in x["tags"] for x in S) >= 3 and _face_gender(S) == "male"):
            out.append(t)
    return out


# Gözle onaylı istisna bile bunları düşüremez: yalnız etiket gürültüsünden (nude, nipples, nudenet, bathtub...) ve ona bağlı kayıtlar düşer.
HARIC_ZAYIF = re.compile(r"^(sahipsiz:)?(ic_seksi:[a-z_]+|nude|nipples|topless|bottomless|kare_nude|underwear_only|bathtub|nudenet(_x\d+)?):|^(komsu|devam)_|^(sekans|karma):")

HARIC_EK = {"vlm_yatak", "freepik_x1"}


def atlama_haric(scenes: list, work: str | Path) -> list:
    """WORK/atlama_haric.json [[bas_sn, son_sn, "neden"], ...]: kareleri gözle görülüp onaylanmış gereksiz atlamalar. Tümüyle aralıkta kalan
    ve bütün sebepleri HARIC_ZAYIF olan atlama düşer; güçlü sebepli (freepik, kiss, vlm_*, disref, sozlu...) kayıt kalır;
    tek istisna, aralığın dördüncü alanında adı yazılan HARIC_EK sebepleri."""
    p = Path(work) / "atlama_haric.json"
    if not p.exists():
        return scenes
    ham = json.loads(p.read_text())
    ar = [(float(x[0]), float(x[1])) for x in ham]
    # Dördüncü alan: yalnız o aralıkta düşebilecek ek sebepler, tek tek adıyla (BB E05 15:25 davet çıkışı: "freepik_x1").
    # Öpüşme, sözlü, dış liste ve derecelendirme adıyla yazılsa bile düşmez.
    ek = [(float(x[0]), float(x[1]), {e for e in x[3] if e in HARIC_EK}) for x in ham if len(x) > 3]
    ekli = lambda s: any(a <= s["start"] and s["end"] <= b and all(HARIC_ZAYIF.match(r) or r.split(":")[0] in e for r in s["reasons"])  # noqa: E731
                         for a, b, e in ek)
    out = []
    for s in scenes:
        if s["action"] == "skip" and s["reasons"] and ekli(s):
            continue
        if s["action"] != "skip" or not s["reasons"] or not all(HARIC_ZAYIF.match(r) for r in s["reasons"]):
            out.append(s)
        elif any(a <= s["start"] and s["end"] <= b for a, b in ar):
            continue
        elif (c := next(((a, b) for a, b in ar if s["start"] < a < s["end"] <= b), None)) and s.get("shot") is None \
                and all(r.startswith(("karma:", "sekans:")) for r in s["reasons"]):
            # Uzun köprü kaydının (BB E05 41:30-42:53) yalnız onaylı SON kısmı kırpılır; baş kısmı atlanmaya devam eder
            fps = (s["end_frame"] - s["start_frame"]) / max(s["end"] - s["start"], 1e-6)
            out.append({**s, "end": c[0], "end_frame": s["start_frame"] + int(round((c[0] - s["start"]) * fps))})
        else:
            out.append(s)
    return out


def erkek_ic_dus(analysis: dict, scenes: list, flagged: dict) -> list:
    """Yalnız ic_seksi ile atlanan çekimde kadın işareti yoksa ve iç çamaşırı örneklerinin ≥ 3'ü ve ≥ %75'inin sahibi erkekse
    (erkek_ic_sahibi) atlama ve ona bağlı komşular düşer. Tek karede sahip bulunamaması (BB E01 43: 6 örneğin 1'i) bozmaz."""
    from .gercek.avret import IC_ETIKET
    kadin = {analysis["tracks"][t]["shot"] for t in flagged if t in analysis["tracks"]}
    dus = set()
    for s_ in scenes:
        n = s_.get("shot")
        if n is None or n in kadin or s_["categories"] != ["ic_camasiri"] or not all(r.startswith("ic_seksi:") for r in s_["reasons"]):
            continue
        orn = {x["frame"]: x for x in analysis["scene_samples"] if x["shot"] == n
               and max(x["tags"].get(k, 0) for k in IC_ETIKET) >= IC_SEKSI_TAG}
        var = sum(erkek_ic_sahibi(analysis, x) is not None for x in orn.values())
        if var >= 3 and var >= 0.75 * len(orn):
            dus.add(n)
    bag = {f"komsu_{n}" for n in dus}
    return [s_ for s_ in scenes if not (s_.get("shot") in dus and s_["categories"] == ["ic_camasiri"])
            and not (s_["categories"] == ["komsu"] and all(r.split(":")[0] in bag for r in s_["reasons"]))]


def decide(analysis: dict, level_name: str, ccip: np.ndarray | None = None, work: str | Path | None = None) -> dict:
    """Erkek çekim kapısı (JOY_MALE_SHOT) korumalı: kapının düşürdüğü bir atlama, kapsadığı çekimlerden birinde kapısız
    kararın işaretli (kadın) izi varsa geri eklenir. CHL 321-395 sn: gömleksiz mahkûm tohumunun komşu zinciri araya
    kurgulanmış Lucille çekimlerini de kapatıyordu; kapı zinciri kırınca kadın açıkta kalıyordu (A/B kaçan +9)."""
    global JOY_MALE_SHOT
    if not (JOY_MALE_SHOT and JOY_MALE_KORU):
        return _decide(analysis, level_name, ccip, work)
    acik = _decide(analysis, level_name, ccip, work)
    if not _KAPI_ETKI[0]:
        return acik          # kapı bu çağrıda hiçbir örneği düşürmedi: kapısız karar birebir aynı, ikinci geçiş gereksiz
    JOY_MALE_SHOT = False
    try:
        kapali = _decide(analysis, level_name, ccip, work)
    finally:
        JOY_MALE_SHOT = True
    starts_ = [a_ for a_, _ in analysis["shots"]]
    kadin_ = {analysis["tracks"][t]["shot"] for t in kapali["flagged_tracks"] if t in analysis["tracks"]}
    var_ = {(s_["start_frame"], s_["end_frame"]) for s_ in acik["scenes"] if s_["action"] == "skip"}
    for s_ in kapali["scenes"]:
        if s_["action"] != "skip" or (s_["start_frame"], s_["end_frame"]) in var_:
            continue
        cek_ = range(bisect_right(starts_, s_["start_frame"]) - 1, bisect_right(starts_, s_["end_frame"]))
        if any(c_ in kadin_ for c_ in cek_):
            acik["scenes"].append({**s_, "reasons": s_["reasons"] + ["erkek_kapi_koru"]})
    acik["scenes"].sort(key=lambda s_: s_["start"])
    return acik


# Erkek çekim kapısının son _decide çağrısında bir örneği gerçekten düşürüp düşürmediği. Düşürmediyse decide'ın kapısız
# ikinci geçişi aynı kararı verir; canlı modda adım başına decide'ı iki katına çıkarıyordu (karar birikimi 6,9 sn, 2026-12-05).
_KAPI_ETKI = [False]


def _decide(analysis: dict, level_name: str, ccip: np.ndarray | None = None, work: str | Path | None = None) -> dict:
    """ccip: analiz klasöründeki ccip.npy (örnek["ccip"] indeksleri); varsa aynı karakter hatırlanır.
    work: analiz klasörü; varsa maskeler bacak görünürlüğü için okunur."""
    _KAPI_ETKI[0] = False
    masks_ = _Masks(Path(work)) if work is not None and (Path(work) / "masks").exists() else None
    _drop_body_heads(analysis)
    _split_identity_switch(analysis, ccip)
    level = get_level(level_name)
    fps = analysis["fps"]
    # Gerçek modda tesettür: sırtı dönük kişi kadın sayılır, kafa dedektörü sırttan kafayı kaçırdığı için kafasız
    # iz elemesi yok (kolaysansur/gercek/prep.py)
    head_ok = level.all_women and getattr(_mod.of(analysis), "name", "") == "gercek"
    if head_ok:
        from dataclasses import replace as _replace
        from .gercek.prep import MIN_CHAR_H, prep_tesettur
        gp = Path(work) / "iz_gomme.npz" if work is not None else None
        gomme = None
        if gp is not None and gp.exists():
            z = np.load(gp)
            gomme = {str(t): e.astype(np.float32) for t, e in zip(z["tids"], z["emb"])}
        vp_ = Path(work) / "vlm_iz.json" if work is not None else None
        if vp_ is not None and vp_.exists():
            analysis["_vlm_iz"] = json.loads(vp_.read_text())
        if work is not None:
            from .elle import erkek_izleri, kadin_izleri
            analysis["_elle_erkek"] = sorted(erkek_izleri(analysis, masks_ or _Masks(Path(work)), work))
            analysis["_elle_giyinik"] = sorted(erkek_izleri(analysis, masks_ or _Masks(Path(work)), work, giyinik=True))
            analysis["_elle_kadin"] = sorted(kadin_izleri(analysis, masks_ or _Masks(Path(work)), work))
        prep_tesettur(analysis, masks_, ccip, gomme)
        level = _replace(level, min_char_height=min(level.min_char_height, MIN_CHAR_H))

    # Sahne kararları
    frame_genders: dict[int, list] = defaultdict(list)     # örnek kare → karakter cinsiyetleri
    for tr in analysis["tracks"].values():
        for smp in tr["samples"]:
            if smp.get("h", 1.0) >= level.min_char_height and is_person(smp["tags"], level):
                frame_genders[smp["frame"]].append(gender(smp["tags"]))
    # Kafası görünmeyen 'karakter' (yakın plan el, segmentasyon hatası) rating'i taşımasın:
    # yalnız kafası bulunan karakterlerin cinsiyeti sayılır.
    for f in list(frame_genders):
        tids = {c["track"] for c in analysis["frames"][f].get("chars", []) if c["heads"]}
        frame_genders[f] = [gender(smp["tags"]) for tid in tids
                            for smp in analysis["tracks"][str(tid)]["samples"] if smp["frame"] == f
                            if smp.get("h", 1.0) >= level.min_char_height and is_person(smp["tags"], level)]
    # Kadın varlığı sahne (shot) bazında: banyo çekiminde kafasız ayak planı da, kafalı plan da
    # aynı sahnenin parçası.
    shot_genders: dict[int, list] = defaultdict(list)
    for s in analysis["scene_samples"]:
        shot_genders[s["shot"]] += frame_genders.get(s["frame"], [])
    # Sahnedeki farklı insan (iz) sayısı ve iki kişilik kırpım — yakınlaşma için (decide.pair_signal)
    shot_people: dict[int, set] = defaultdict(set)
    shot_pair: dict[int, bool] = defaultdict(bool)
    starts_ = [a for a, _ in analysis["shots"]]
    for tid, tr in analysis["tracks"].items():
        for smp in tr["samples"]:
            if not (smp.get("h", 1.0) >= level.min_char_height and is_person(smp["tags"], level)):
                continue
            n_ = bisect_right(starts_, smp["frame"]) - 1
            shot_people[n_].add(tid)
            shot_pair[n_] |= pair_signal(smp["tags"])
    shot_cats: dict[int, list] = defaultdict(list)
    bath_only: dict[int, list] = defaultdict(list)    # kadın görünmediği için düşen banyo adayları
    per_sample: dict[int, list] = defaultdict(list)   # çekim → [(sebepler, None)]
    for s in analysis["scene_samples"]:
        per_sample[s["shot"]].append((scene_reasons(s["rating"], s["tags"], level, shot_genders[s["shot"]],
                                                    len(shot_people[s["shot"]]) >= 2 or shot_pair[s["shot"]]), None))

    # Gerçek modda tek örneklik sahne kanıtı gürültü: fotoğraf modelleri geçiş/bulanık karede sapıtıyor
    # (Mentalist 3:40 geçiş karesi explicit 0.91, komşuları 0.02; 6:48 iki erkeğin ensesi kiss 0.63 tek örnek).
    # Her kategori çekimde ve ±YAKIN_EVENT sn komşuluğunda en az SCENE_MIN_HITS örnekte görülmeli.
    min_hits = getattr(_mod.of(analysis), "SCENE_MIN_HITS", 1)
    if min_hits > 1:
        cat_frames: dict[str, list] = defaultdict(list)
        # örnek sırası per_sample ile aynı: yeniden say
        idx_ = defaultdict(int)
        for s_ in analysis["scene_samples"]:
            r_ = per_sample[s_["shot"]][idx_[s_["shot"]]][0]
            idx_[s_["shot"]] += 1
            for c_ in {c for c, _ in r_}:
                cat_frames[c_].append(s_["frame"])
        for n_, lst in per_sample.items():
            a_, b_ = analysis["shots"][n_]
            lo, hi = a_ - YAKIN_EVENT * fps, b_ + YAKIN_EVENT * fps
            ok_ = {c for c, fs in cat_frames.items() if sum(lo <= f <= hi for f in fs) >= min_hits}
            lst[:] = [([x for x in r if x[0] in ok_], t) for r, t in lst]

    yak_weak = lambda x: any(v >= YAKIN_SUPPORT and SCENE_CATEGORY.get(k) == "yakinlasma"  # noqa: E731
                             for k, v in x["tags"].items())
    for n_, lst in per_sample.items():
        # Kanıt gücü = skor × tekrar: yakınlaşma tek güçlü örnekle (≥ KISS_STRONG) ya da olay içinde (±YAKIN_EVENT sn,
        # komşu çekimler dahil) en az iki örnekte zayıf da olsa görünmekle kabul edilir. Tek örneklik orta skor
        # gürültü: CSM E5 14:04 fısıltıda 'kiss 0.65' (komşu 0.23), S1E1 10:12 kalabalıkta 'kiss 0.67'.
        # Gerçek olay sürer: CSM 15:33 'öpmek üzere' 0.64, 0.40, 0.32.
        hits = [float(x[1].rsplit(":", 1)[1]) for r, _ in lst for x in r if x[0] == "yakinlasma"]
        if hits and max(hits) < KISS_STRONG:
            a_, b_ = analysis["shots"][n_]
            lo, hi = a_ - YAKIN_EVENT * fps, b_ + YAKIN_EVENT * fps
            support = sum(yak_weak(x) for x in analysis["scene_samples"] if lo <= x["frame"] <= hi)
            if support < 2:
                lst[:] = [([x for x in r if x[0] != "yakinlasma"], t) for r, t in lst]
        for r, _ in lst:
            shot_cats[n_] += r
    # Kanıt var, sahibi yok: tam karede açık teşhir etiketi var ama segmentasyon karede kimseyi bulamadı (ters
    # ışıkta silüet, kare kenarı). Karartılacak maske olmadığından çekim atlanır. MHA S6E5 0:10-0:22: leotard
    # 0.74-0.95, 0 karakter, 8 sn açık kalıyordu. Tek örnekte çok güçlü ya da en az iki örnekte.
    own_hits: dict[int, list] = defaultdict(list)
    for s in analysis["scene_samples"]:
        f_ = s["frame"]
        # Sahibi yok: karede karakter yok ya da çekimde kadın bulunmuyor (kenarda kalan kadını segmentasyon
        # bulamadı, yalnız erkek bulundu: MHA S6E5 10:26 Fat Gum + kare kenarında Mt. Lady, ass_focus 0.93)
        if (analysis["frames"][analysis["frames"][f_].get("dup", f_)].get("chars")
                and "female" in shot_genders[s["shot"]]):
            continue
        t_ = s["tags"]
        if max(t_.get("1girl", 0), t_.get("multiple_girls", 0)) < 0.5 or t_.get("no_humans", 0) >= 0.3:
            continue
        top_ = max(((k, v) for k, v in t_.items() if k in OWNERLESS_TAGS), key=lambda kv: kv[1], default=(None, 0))
        if top_[1] >= OWNERLESS_MIN and not (ERKEK_SAHIP and erkek_ic_sahibi(analysis, s)):
            own_hits[s["shot"]].append(f"sahipsiz:{top_[0]}:{top_[1]:.2f}")
    # Tek örneklik kanıt erkek odaklı çekimde gürültüdür: çekimin geri kalanı erkek odaklı (male_focus medyanı) ve
    # yalnız bir örnek çıplaklık/teşhir diyorsa kabul edilmez. Haikyuu S1E1 0:19 bulanık uzanan kollar 'nude 0.85'
    # (5 örnekten 1), S1E5 3:11 eşofmanlı erkekler 'kare_nude 0.82' (37 örnekten 1), 12 sn atlanıyordu.
    shot_male: dict[int, list] = defaultdict(list)
    for s in analysis["scene_samples"]:
        shot_male[s["shot"]].append(s["tags"].get("male_focus", 0))
    # Çok güçlü tek örnek yine sayılır (CSM E5 19:42 çıplak şeytan, tek örnek 0.91, çekim erkek odaklı).
    # Seyrek kanıt da öyle: S1E5'te 37+ örnekli çekimde 2 örnek (0.82, 0.63).
    def lone_in_male_shot(n_: int, scores: list, total: int | None = None) -> bool:
        m_ = shot_male.get(n_, [])
        total = total or len(m_)
        sparse = len(scores) <= 1 or len(scores) / max(total, 1) < LONE_RATIO
        return (sparse and max(scores, default=0) < LONE_KEEP and len(m_) >= 3
                and float(np.median(m_)) >= LONE_MALE_FOCUS)
    for n_, hs in own_hits.items():
        if lone_in_male_shot(n_, [float(h.rsplit(":", 1)[1]) for h in hs]):
            continue
        if len(hs) >= 2 or max(float(h.rsplit(":", 1)[1]) for h in hs) >= OWNERLESS_STRONG:
            shot_cats[n_] += [("sahipsiz", h) for h in hs]
    for s in analysis["scene_samples"]:
        bath_only[s["shot"]] += [x for x in scene_reasons({}, s["tags"], level, None) if x[0] == "banyo"]
    # Banyo sahnesi çoğu kez kafasız ayak/küvet planlarıyla bölünür: onaylı bir banyo sahnesine
    # BATH_LINK saniye yakın düşen adaylar da sahneye dahil edilir.
    confirmed = [analysis["shots"][n] for n, c in shot_cats.items() if any(k == "banyo" for k, _ in c)]
    for n, cands in bath_only.items():
        if not cands or any(k == "banyo" for k, _ in shot_cats[n]):
            continue
        a, b = analysis["shots"][n]
        if any(a - cb <= BATH_LINK * fps and ca - b <= BATH_LINK * fps for ca, cb in confirmed):
            shot_cats[n] += cands
    # Çıplaklık: karakter örneklerinden çekim bazında. Tek örnekte yüksek skor ya da normal
    # eşikte tekrar eden tahmin (gürültü tek tük çıkar, gerçek çıplaklık çekim boyunca sürer).
    starts = [a for a, _ in analysis["shots"]]
    sx_at = None
    if (JOY_SEX_GATE is not None and getattr(_mod.of(analysis), "name", "") == "gercek" and work is not None
            and (Path(work) / "tara.npz").exists() and TARA_SEX_TEXT.exists()):
        z_ = np.load(Path(work) / "tara.npz")
        if "emb" in z_.files:
            T_ = np.load(TARA_SEX_TEXT)
            E_ = z_["emb"].astype(np.float32)
            E_ /= np.linalg.norm(E_, axis=1, keepdims=True) + 1e-8
            sx_ = (E_ @ T_["kadin"].T).max(1) - (E_ @ T_["erkek"].T).max(1)
            fr_ = z_["frame"]
            sx_at = lambda f: float(sx_[min(np.searchsorted(fr_, f), len(fr_) - 1)])  # noqa: E731

    def joy_gate(f: int, r: list) -> list:
        if sx_at is None or sx_at(f) > JOY_SEX_GATE:
            return r
        return [x for x in r if x.split(":")[0] not in JOY_SEX_TAGS]
    # Erkek çekim kapısı: çekim başına NudeNet en yüksek açıklık (tümü / kadın göğsü hariç)
    nn_shot: dict[int, float] = {}
    nn_shot_m: dict[int, float] = {}
    if (JOY_MALE_SHOT and getattr(_mod.of(analysis), "name", "") == "gercek" and work is not None
            and (Path(work) / "tara.npz").exists()):
        z_ = np.load(Path(work) / "tara.npz")
        cl_ = list(z_["nn_classes"])
        c_ = z_["nn_conf"].astype(np.float32)
        v_ = c_[:, [cl_.index(c) for c in TARA_EXPOSED]].max(1)
        vm_ = c_[:, [cl_.index(c) for c in TARA_EXPOSED if c != "FEMALE_BREAST_EXPOSED"]].max(1)
        for f_, x_, y_ in zip(z_["frame"].tolist(), v_.tolist(), vm_.tolist()):
            k_ = bisect_right(starts, f_) - 1
            nn_shot[k_] = max(nn_shot.get(k_, 0.0), x_)
            nn_shot_m[k_] = max(nn_shot_m.get(k_, 0.0), y_)
    gate_on = bool(nn_shot)
    nud: dict[int, list] = defaultdict(list)          # çekim → [(skor, sebep)] çıplak örnekler
    nsamples: dict[int, int] = defaultdict(int)       # çekim → karakter örneği sayısı
    nud_span: dict[int, tuple] = {}                   # çekim → çıplaklık kanıtlı izlerin (ilk, son) karesi
    for tid, tr in analysis["tracks"].items():
        for smp in tr["samples"]:
            shot_no = bisect_right(starts, smp["frame"]) - 1
            nsamples[shot_no] += 1
            head = any(c["heads"] for c in analysis["frames"][smp["frame"]].get("chars", [])
                       if c["track"] == int(tid))
            male_ = gender(smp["tags"]) == "male"
            tags_ = MALE_NUDITY_TAGS if male_ else NUDITY_TAGS
            r = [x for x in character_reasons(smp["tags"], smp["booru"], level, smp.get("h", 1.0), head, False)
                 if x.split(":")[0] in tags_]
            r = joy_gate(smp["frame"], r)
            # Erkek izinde JoyTag 'nude' kaslı çıplak gövdeye de çıkıyor (Spartacus gladyatörleri): NudeNet çekimde
            # genital/kalça görmüyorsa sayılmaz
            if gate_on and male_ and nn_shot_m.get(shot_no, 0.0) < JOY_MALE_NN:
                r_ = [x for x in r if x.split(":")[0] not in JOY_SEX_TAGS]
                if len(r_) != len(r):
                    _KAPI_ETKI[0] = True
                r = r_
            # Küçük/bulanık figürde JoyTag'in zayıf çıplaklık tahmini gürültü (Spartacus 6:36 kalabalıkta %22 boyunda
            # figüre nipples 0.54): NUD_SMALL_H altındaki boyda NUD_SMALL_MIN altı skor sayılmaz. None: kapalı.
            if NUD_SMALL_H is not None and smp.get("h", 1.0) < NUD_SMALL_H:
                r = [x for x in r if float(x.rsplit(":", 1)[1]) >= NUD_SMALL_MIN]
            if r:
                nud[shot_no].append((max(float(x.rsplit(":", 1)[1]) for x in r), r))
                fs_ = [x["frame"] for x in tr["samples"]]
                o_ = nud_span.get(shot_no, (min(fs_), max(fs_)))
                nud_span[shot_no] = (min(o_[0], min(fs_)), max(o_[1], max(fs_)))
    for s in analysis["scene_samples"]:
        v = max(s["tags"].get("nude", 0), s["tags"].get("completely_nude", 0))
        if (gate_on and nn_shot.get(s["shot"], 0.0) < JOY_MALE_NN
                and not any(g == "female" for g in frame_genders.get(s["frame"], []))):
            if v >= SCENE_NUDITY:
                _KAPI_ETKI[0] = True
            continue        # kare bütünü 'nude' ama karede kadın yok ve NudeNet açıklık görmüyor
        if v >= SCENE_NUDITY and shot_people[s["shot"]] and joy_gate(s["frame"], ["kare_nude:0"]):
            nud[s["shot"]].append((v, [f"kare_nude:{v:.2f}"]))
            o_ = nud_span.get(s["shot"], (s["frame"], s["frame"]))
            nud_span[s["shot"]] = (min(o_[0], s["frame"]), max(o_[1], s["frame"]))
            nsamples[s["shot"]] += 1
    for shot_no, hits in nud.items():
        if lone_in_male_shot(shot_no, [v for v, _ in hits], nsamples[shot_no]):
            continue
        strong = max(s for s, _ in hits) >= NUDITY_STRONG
        repeat = len(hits) >= NUDITY_REPEAT or len(hits) / nsamples[shot_no] >= NUDITY_RATIO
        if strong or repeat:
            shot_cats[shot_no] += [("ciplaklik", x) for _, r in hits for x in r]

    tara_span: dict[int, tuple] = {}
    if (getattr(_mod.of(analysis), "name", "") == "gercek" and work is not None
            and not (Path(work) / "tara.npz").exists()):
        print(f"UYARI: {work}/tara.npz yok — çıplaklık atlaması yalnız JoyTag'a dayanıyor (zayıf). "
              f"Önce: python tools/gercek_tara.py {work}", file=sys.stderr)
    if getattr(_mod.of(analysis), "name", "") == "gercek" and work is not None and (Path(work) / "tara.npz").exists():
        eg_ = None
        if FP_ERKEK_GOVDE:
            # Kafası bulunmayan (kayışlı/maskeli/yatan) çıplak gövdeli erkek: shot_genders boş kalır, cinsiyet kapısı
            # çalışmaz (Princess Bride 57:47-67:10 işkence masasında Westley, freepik 0.98). Çekimde kafalı kişi yoksa
            # ve çıplaklık etiketli her iz erkek gövdesi etiketi taşıyorsa çekim "erkek gövdesi" sayılır.
            ciplak_ = {"nipples", "nude", "topless", "completely_nude"}
            eg_ = set()
            for n_, (b_, e_) in enumerate(analysis["shots"]):
                if shot_genders.get(n_):
                    continue
                izler = [[x for x in t_["samples"] if b_ <= x["frame"] <= e_] for t_ in analysis["tracks"].values()]
                izler = [ss for ss in izler if ss and any(ciplak_ & set(x["tags"]) for x in ss)]
                if izler and all(any({"topless_male", "male_focus"} & set(x["tags"]) for x in ss) for ss in izler):
                    eg_.add(n_)
        tara_r, tara_span = _tara_seeds(analysis, Path(work) / "tara.npz", shot_genders, eg_)
        for n_, r_ in tara_r.items():
            shot_cats[n_] += [("ciplaklik", x) for x in r_]
        skip_shots = [n_ for n_, c_ in shot_cats.items()
                      if (a_ := scene_action(c for c, _ in c_)) and a_[0] == "skip"]
        nshots = len(analysis["shots"])
        for n_ in skip_shots:
            for d_ in range(1, KOMSU_K + 1):
                for j_ in (n_ - d_, n_ + d_):
                    if 0 <= j_ < nshots:
                        a_, b_ = analysis["shots"][j_]
                        if (b_ + 1 - a_) / fps <= KOMSU_MAXDUR:
                            # Kendi kategorisi: çıplaklık sayılsaydı SEQ_GAP (30 sn) birleştirmesine girip yakınlaşmanın
                            # dar penceresini aşıyordu (red-team 2026-11-27). Skor 0: sebep sıralamasında öne çıkmasın.
                            shot_cats[j_] += [("komsu", f"komsu_{n_}:0")]

    scenes = []
    for shot_no, cats in sorted(shot_cats.items()):
        act = scene_action(c for c, _ in cats)
        if act is None:
            continue
        a, b = analysis["shots"][shot_no]
        if (shot_no in tara_span and (b + 1 - a) / fps > TARA_LONG
                and all(c == "ciplaklik" and x.split("_x")[0] in ("nudenet", "freepik") for c, x in cats)):
            pad_ = int(TARA_SPAN_PAD * fps)
            a, b = max(a, tara_span[shot_no][0] - pad_), min(b, tara_span[shot_no][1] + pad_)
        elif (CIPLAK_KIRP and shot_no in nud_span and (b + 1 - a) / fps > TARA_LONG
                and all(c == "ciplaklik" and not x.split("_x")[0].startswith(("nudenet", "freepik")) for c, x in cats)):
            pad_ = int(TARA_SPAN_PAD * fps)
            a, b = max(a, nud_span[shot_no][0] - pad_), min(b, nud_span[shot_no][1] + pad_)
        scenes.append({
            "shot": shot_no, "start_frame": a, "end_frame": b,
            "start": round(max(0.0, a / fps - SCENE_PAD), 3), "end": round((b + 1) / fps + SCENE_PAD, 3),
            "action": act[0], "mute": act[1],
            "categories": sorted({c for c, _ in cats}), "reasons": _dedupe(r for _, r in cats),
        })

    # VLM tohumu (Qwen3-VL-2B evet/hayır, WORK/vlm.json: {çekim: {t, opus, cins, ic}}): dedektörlerin göremediği
    # giyinik öpüşme/ilişki ve iç çamaşırı/mayo. 2026-11-27 tam bölüm: opus Boys öpüşme 0.89 (temiz maks 0.22),
    # GoT kule (giyinik ilişki) 0.92, şölen kalabalığında öpüşen çiftler 0.77. None: kapalı.
    if work is not None and (Path(work) / "vlm.json").exists() and (VLM_OPUS is not None or VLM_IC is not None or IC_SEKSI
                                                                    or VLM_YATAK is not None):
        kapli = {sc["shot"] for sc in scenes if sc["action"] == "skip"}
        vj_ = json.loads((Path(work) / "vlm.json").read_text())
        guclu_ = [r_.get("t", 0) for k_, r_ in vj_.items() if k_.isdigit()
                  and (r_.get("opus", 0) >= YATAK_ART_GUCLU
                       or (r_.get("yatak", 0) >= YATAK_ART_GUCLU and (SAMIMI is None or r_.get("samimi", 1.0) >= SAMIMI)))]
        opus_g_ = [r_.get("t", 0) for k_, r_ in vj_.items() if k_.isdigit() and r_.get("opus", 0) >= OPUS_ART_GUCLU]
        seksi_: dict[int, tuple] = {}
        if IC_SEKSI:
            # Tam kare ve kişi kırpımı örnekleri (uzak figürde tam kare zayıf: Black Bag #15 tam kare 0.42, kırpım 0.48)
            ornek_ = [(s_["shot"], s_["tags"]) for s_ in analysis["scene_samples"]]
            for tr_ in analysis["tracks"].values():
                ornek_ += [(tr_["shot"], x_["tags"]) for x_ in tr_["samples"]]
            for sh_, tg_ in ornek_:
                k2_, v2_ = max(((k, v) for k, v in tg_.items() if k in IC_SEKSI_ETIKET), key=lambda kv: kv[1],
                               default=("", 0))
                if v2_ > seksi_.get(sh_, (0, ""))[0]:
                    seksi_[sh_] = (v2_, k2_)
        for k_, r_ in vj_.items():
            if not k_.isdigit():
                continue
            n_ = int(k_)
            if n_ in kapli or n_ >= len(analysis["shots"]):
                continue
            neden = []
            if VLM_OPUS is not None and r_.get("opus", 0) >= VLM_OPUS:
                neden.append(f"vlm_opus:{r_['opus']:.2f}")
            if VLM_IC is not None and r_.get("ic", 0) >= VLM_IC:
                neden.append(f"vlm_ic:{r_['ic']:.2f}")
            elif (IC_SEKSI and r_.get("ic", 0) >= IC_SEKSI_VLM and seksi_.get(n_, (0, ""))[0] >= IC_SEKSI_TAG
                  and (IC_KADIN is None or r_.get("ic_kadin", 1.0) >= IC_KADIN)):
                # İç çamaşırı açıklığa göre (kullanıcı 30 Kas sabah, #15): bikini/külot/sütyen/dantel gibi göğüs-kalça
                # yarı açıksa atla; atlet + uzun şort gibi kapalıysa karartma yeter. Genel ayar: KS_IC_SEKSI.
                neden.append(f"ic_seksi:{seksi_[n_][1]}:{seksi_[n_][0]:.2f}")
            # Samimiyet kapısı (kullanıcı kararı yatak_sarili "atlanmasın"): giyinik çift yan yana yatıyorsa yatak tek
            # başına atlatmaz; samimi puanı yoksa (eski vlm.json) kapı açık sayılır.
            samimi_ok = SAMIMI is None or r_.get("samimi", 1.0) >= SAMIMI
            if VLM_YATAK is not None and r_.get("yatak", 0) >= VLM_YATAK and samimi_ok:
                neden.append(f"vlm_yatak:{r_['yatak']:.2f}")
            if not neden and OPUS_ART is not None and r_.get("opus", 0) >= OPUS_ART:
                # Göreli öpüşme eşiği: güçlü öpüşmenin ±YATAK_ART_SN içinde (Flash Gordon 45:30 roket öpüşmesi: 0.93/0.98
                # arasında 0.35/0.42 sarılma-öpüşme çekimleri)
                t_ = r_.get("t", 0)
                if any(0 < abs(t_ - g_) <= YATAK_ART_SN for g_ in opus_g_):
                    neden.append(f"vlm_opus_ard:{r_['opus']:.2f}")
            # Kadın kapısı: "ic" sorusu "any person" — Flash Gordon'da 9 eklemenin 6'sı çıplak gövdeli erkekti (SINIR: atlanmaz)
            if not neden and IC_ART is not None and r_.get("ic", 0) >= IC_ART and (
                    not IC_ART_KADIN or "female" in shot_genders.get(n_, [])):
                t_ = r_.get("t", 0)
                # Çapa: güçlü VLM yatak/öpüşme çekimi ya da dedektörün çıplaklık/yakınlaşma atlaması (kenarına uzaklık)
                capa_ = [(g_, g_) for g_ in guclu_] + [(sc["start"], sc["end"]) for sc in scenes if sc["action"] == "skip"
                                                       and {"ciplaklik", "yakinlasma"} & set(sc["categories"])]
                if any(max(c0_ - t_, t_ - c1_) <= YATAK_ART_SN and not (c0_ <= t_ <= c1_) for c0_, c1_ in capa_):
                    neden.append(f"vlm_ic_ard:{r_['ic']:.2f}")
            if not neden and YATAK_ART is not None and r_.get("yatak", 0) >= YATAK_ART and samimi_ok:
                # Göreli yatak eşiği: güçlü yatak/öpüşme çekiminden sonraki YATAK_ART_SN içinde yatak ≥ YATAK_ART
                # (Crash 38:30 sevişme sonrası yatakta sohbet: 0.02-0.06, temiz çekimler 0.0001-0.003).
                t_ = r_.get("t", 0)
                if any((0 < t_ - g_ <= YATAK_ART_SN) or (YATAK_ART_ONCE and 0 < g_ - t_ <= YATAK_ART_SN) for g_ in guclu_):
                    neden.append(f"vlm_yatak_ard:{r_['yatak']:.2f}")
            if not neden:
                continue
            a_, b_ = analysis["shots"][n_]
            scenes.append({
                "shot": n_, "start_frame": a_, "end_frame": b_,
                "start": round(max(0.0, a_ / fps - SCENE_PAD), 3), "end": round((b_ + 1) / fps + SCENE_PAD, 3),
                # Yalnız iç çamaşırı sebebiyle atlanan çekim zincir (sekans/karma) tohumu olmaz: A/B'de karma ile 84 sn'ye
                # kadar büyüyordu (City of God 305-397, About Time plaj 75-102); kendi çekimi atlanır (2026-11-30)
                "action": "skip", "mute": False,
                "categories": ["ic_camasiri"] if all((x.startswith("ic_seksi:") and not IC_SEKSI_TOHUM)
                                                     or (x.startswith("vlm_ic_ard:") and not IC_ART_ZINCIR) for x in neden)
                else ["yakinlasma"], "reasons": neden,
            })

    # Sahne devamı: atlanan banyo/çıplaklık çekiminin ardından (ve öncesinden) gelen çekimler, sahnenin son DEVAM_K
    # çekiminden birine SigLIP2 gömmesiyle ≥ DEVAM_SIM benziyorsa aynı sahnedir (karşılıklı çekim: HotD 14:50-15:31
    # küvetteki kraliçenin yüz yakın planı ↔ Viserys; i ile i−2 0.95-0.99, ardışık 0.82-0.88). Her yöne en çok
    # DEVAM_MAX sn. None: kapalı.
    if (DEVAM_SIM is not None and getattr(_mod.of(analysis), "name", "") == "gercek" and work is not None
            and (Path(work) / "tara.npz").exists()):
        z_ = np.load(Path(work) / "tara.npz")
        if "emb" in z_.files:
            E_ = z_["emb"].astype(np.float32)
            E_ /= np.linalg.norm(E_, axis=1, keepdims=True) + 1e-8
            sh_ = np.searchsorted(np.asarray(starts), z_["frame"], side="right") - 1
            M_ = {}
            for n_ in np.unique(sh_).tolist():
                m_ = E_[sh_ == n_].mean(0)
                M_[n_] = m_ / (np.linalg.norm(m_) + 1e-8)
            tohum = {sc["shot"] for sc in scenes if sc["action"] == "skip" and sc["shot"] is not None
                     and {"banyo", "ciplaklik"} & set(sc["categories"])}
            kapsam = {sc["shot"] for sc in scenes if sc["action"] == "skip" and sc["shot"] is not None}
            ekle: dict[int, int] = {}
            for t_ in sorted(tohum):
                for yon in ((1, -1) if not DEVAM_KOPRU else (1,)):
                    zincir, j_, sure_, aday, kacik = [t_], t_ + yon, 0.0, [], 0
                    while 0 <= j_ < len(analysis["shots"]) and j_ in M_:
                        if j_ in kapsam:
                            if DEVAM_KOPRU and aday:   # boşluğu geçip öbür atlamaya ulaştı: aynı sahne
                                for k in aday:
                                    ekle.setdefault(k, t_)
                                if not DEVAM_SUR:
                                    break
                                # Sürdür: köprü kurulan atlamadan sonra da aynı sahne sürüyorsa bir sonraki atlamaya
                                # (About Time sergi: 77 tohum → 97 komşu → 158 komşu, aradaki 58 sn galeri)
                                aday, kacik, sure_ = [], 0, 0.0
                            zincir.append(j_)
                            j_ += yon
                            continue
                        son = [M_[k] for k in zincir[-DEVAM_K:] if k in M_]
                        # Çapa: zincir sahne değiştirince yeni sahnenin kendi içinde benzeşmesiyle sürmesin (As Good As
                        # It Gets: banyo → bar konuşması). Tohum çekimine de en az DEVAM_CAPA benzemeli.
                        capa_ = float(M_[j_] @ M_[t_]) if t_ in M_ else 1.0
                        capa_ok = DEVAM_CAPA is None or capa_ >= DEVAM_CAPA
                        # Karşılıklı çekim sırası ardışık benzerliği 0.90-0.92'ye düşürür; tohuma çok benziyorsa geçer
                        yeter_ = DEVAM_CAPA_YETER is not None and capa_ >= DEVAM_CAPA_YETER
                        if not son or (max(float(M_[j_] @ m) for m in son) < DEVAM_SIM and not yeter_) or not capa_ok:
                            # köprüde tek uyumsuz çekime (geniş plan: HotD 15:28 oda) izin; zincire eklenmez
                            a_, b_ = analysis["shots"][j_]
                            if not DEVAM_KOPRU or kacik >= DEVAM_TOL or (b_ + 1 - a_) / fps > DEVAM_TOL_SN:
                                break
                            kacik += 1
                            sure_ += (b_ + 1 - a_) / fps
                            aday.append(j_)
                            j_ += yon
                            continue
                        a_, b_ = analysis["shots"][j_]
                        sure_ += (b_ + 1 - a_) / fps
                        if sure_ > DEVAM_MAX:
                            break
                        if DEVAM_KOPRU:
                            aday.append(j_)
                        else:
                            ekle.setdefault(j_, t_)
                        zincir.append(j_)
                        j_ += yon
            def _yay(V_, esik, etiket, V2_=None, esik2=None):
                """Çıplaklık tohum kümelerinden (≤120 sn aralıklı, ≥ MEKAN_MIN_TOHUM çekim) V_ gömmesi kümenin
                ortalamasına ≥ esik benzeyen komşu çekimlere yayar (MEKAN_TOL uyumsuz, her yöne MEKAN_MAX sn)."""
                def gec(j, C, C2):
                    return float(V_[j] @ C) >= esik and (V2_ is None or (j in V2_ and float(V2_[j] @ C2) >= esik2))

                ts_ = sorted(t for t in tohum if t in V_ and (V2_ is None or t in V2_))
                kume, kumeler = [], []
                for t in ts_:
                    if kume and analysis["shots"][t][0] / fps - analysis["shots"][kume[-1]][1] / fps > 120:
                        kumeler.append(kume)
                        kume = []
                    kume.append(t)
                if kume:
                    kumeler.append(kume)
                for kume in kumeler:
                    if len(kume) < MEKAN_MIN_TOHUM:
                        continue
                    C_ = np.mean([V_[t] for t in kume], 0)
                    C_ /= np.linalg.norm(C_) + 1e-8
                    C2_ = None
                    if V2_ is not None:
                        C2_ = np.mean([V2_[t] for t in kume], 0)
                        C2_ /= np.linalg.norm(C2_) + 1e-8
                    for yon, bas in ((1, kume[-1]), (-1, kume[0])):
                        j_, sure_, kacik, aday = bas + yon, 0.0, 0, []
                        while 0 <= j_ < len(analysis["shots"]) and j_ in V_:
                            a_, b_ = analysis["shots"][j_]
                            sure_ += (b_ + 1 - a_) / fps
                            if sure_ > MEKAN_MAX:
                                break
                            if gec(j_, C_, C2_) or j_ in kapsam:
                                for k in aday:
                                    ekle.setdefault(k, kume[0])
                                aday, kacik = [], 0
                                if j_ not in kapsam:
                                    ekle.setdefault(j_, kume[0])
                            else:
                                kacik += 1
                                if kacik > MEKAN_TOL:
                                    break
                                aday.append(j_)
                            j_ += yon
                    for j_ in range(kume[0] + 1, kume[-1]):
                        if j_ in V_ and j_ not in kapsam and gec(j_, C_, C2_):
                            ekle.setdefault(j_, kume[0])

            if MEKAN_SIM is not None:
                _yay(M_, MEKAN_SIM, "mekan")
            # Ses sürekliliği (2026-11-28, araştırma ajanı önerisi): kulüp müziği gibi mekânı ses taşır. BHC kulübü
            # CLAP benzerliği içeride 0.62-0.96, dışarıda 0.19-0.42 (SigLIP'te 0.76-0.90 / 0.68-0.78).
            if (SES_SIM is not None or YAY_BIRLIKTE is not None) and (Path(work) / "ses.npz").exists():
                zs_ = np.load(Path(work) / "ses.npz")
                st_ = np.searchsorted(np.asarray(starts), (zs_["t"] * fps).astype(int), side="right") - 1
                A_ = {}
                for n_ in np.unique(st_).tolist():
                    m_ = zs_["emb"][st_ == n_].astype(np.float32).mean(0)
                    A_[n_] = m_ / (np.linalg.norm(m_) + 1e-8)
                if YAY_BIRLIKTE is not None:      # görsel VE ses birlikte (ikisi de eşik üstü)
                    _yay(M_, YAY_BIRLIKTE[0], "mekan+ses", A_, YAY_BIRLIKTE[1])
                else:
                    _yay(A_, SES_SIM, "ses")
            for j_, t_ in sorted(ekle.items()):
                a_, b_ = analysis["shots"][j_]
                scenes.append({
                    "shot": j_, "start_frame": a_, "end_frame": b_,
                    "start": round(max(0.0, a_ / fps - SCENE_PAD), 3), "end": round((b_ + 1) / fps + SCENE_PAD, 3),
                    "action": "skip", "mute": False, "categories": ["devam"], "reasons": [f"devam_{t_}:0"],
                })

    # Dış referans (insan yapımı VideoSkip listesi, WORK/disref/*.skp ya da <video>.skp): listedeki her cinsellik/
    # çıplaklık aralığı atlanır; kayma tarama sinyaliyle bulunur (kolaysansur/gercek/disref.py). Dedektörün kör
    # kaldığı giyinik/karanlık sahneleri kapatır (Boys 29:44 kulüp, GoT 59:22 kule).
    disref_bilgi: list = []
    if getattr(_mod.of(analysis), "name", "") == "gercek" and work is not None:
        from .gercek import disref as _disref
        dr_, disref_bilgi = _disref.araliklar(work, analysis.get("source"))
        hp_ = Path(work) / "disref_haric.json"
        tp_, vp_ = Path(work) / "tara.npz", Path(work) / "vlm.json"
        sig_ = _disref.sinyal(tp_) if tp_.exists() else None
        vlm_ = json.loads(vp_.read_text()) if vp_.exists() else None
        for a_s, b_s, k_ in disref_suz(dr_, json.loads(hp_.read_text()) if hp_.exists() else [],
                                       sig=sig_, vlm=vlm_, shots=analysis.get("shots"), fps=fps, pad=_disref.PAD):
            scenes.append({
                "shot": None, "start_frame": int(a_s * fps), "end_frame": int(b_s * fps),
                "start": round(a_s, 3), "end": round(b_s, 3), "action": "skip", "mute": False,
                "categories": ["disref"], "reasons": [f"disref:{k_}"],
            })

    # Sözlü içerik (kolaysansur/sozlu.py, WORK/sozlu.json): görüntüde bir şey yokken cinsel konuşma. Yalnız saf_erotik/
    # hayal_ettiren atlanır (kullanıcı kuralı); ima_hafif SOZLU_HAFIF açıksa. Ayrı kategori: sekans birleştirmeye girmez.
    if SOZLU and work is not None:
        from . import sozlu as _sozlu
        for a_s, b_s, an_ in _sozlu.atlanacak(work, hafif=SOZLU_HAFIF):
            scenes.append({
                "shot": None, "start_frame": int(a_s * fps), "end_frame": int(b_s * fps),
                "start": round(max(0.0, a_s - 0.3), 3), "end": round(b_s + 0.3, 3), "action": "skip", "mute": False,
                "categories": ["sozlu"], "reasons": ["sozlu"], "anlatim": an_,
            })

    # Kulüp sahnesi (kullanıcı kararı 30 Kas, kulup_arka: "tüm sahne atlansın"): VLM kulüp tohumundan çekim çekim iki
    # yöne büyür; renk dağılımı tohumlarınkinden üst üste KULUP_TOL çekim ayrışınca (Bhattacharyya > KULUP_RENK) ya da
    # tohumdan KULUP_MAX sn uzaklaşınca durur. BHC: tohum 81/84/98/278 sn, sahne 79-330 (araba 0.71, karakol 0.57-0.70).
    if VLM_KULUP is not None and work is not None and (Path(work) / "vlm.json").exists():
        vk_ = json.loads((Path(work) / "vlm.json").read_text())
        tohum_ = sorted(int(k_) for k_, r_ in vk_.items() if k_.isdigit() and r_.get("kulup", 0) >= VLM_KULUP
                        and int(k_) < len(analysis["shots"]))
        if tohum_:
            for a_k, b_k, n_k in _kulup_sahneleri(analysis, tohum_):
                scenes.append({
                    "shot": None, "start_frame": a_k, "end_frame": b_k,
                    "start": round(a_k / fps, 3), "end": round((b_k + 1) / fps, 3), "action": "skip", "mute": False,
                    "categories": ["kulup"], "reasons": [f"kulup:{n_k}_tohum"],
                })

    # Sekans birleştirme: banyo/çıplaklık atlamaları arasında SEQ_GAP'ten kısa boşluk kalırsa o da
    # atlanır. Kesme dedektörü sekansı onlarca kısa çekime böler; arada tek tük temiz görünen çekim
    # (MHA S3E02 16:10–16:37 Mineta duvarda) sekansı delik deşik bırakmasın.
    _sk = [s for s in scenes if s["action"] == "skip" and {"banyo", "ciplaklik", "disref", "devam"} & set(s["categories"])]
    _zs = [s for s in scenes if s["action"] == "skip" and ZAYIF_YOGUN > 0 and all(_ZAYIF.match(r) for r in s["reasons"])]
    _zt = [s["start"] for s in _zs]
    # Zayıf tohum yoğunsa (ZAYIF_YOGUN_SN içinde ≥ ZAYIF_YOGUN atlama) sekansa girer: teşhir sahnesi (Cool Hand Luke
    # araba yıkama: kadın çekimleri rating/freepik ile, araya erkek tepki çekimleri). A/B.
    _yog = lambda s: ZAYIF_YOGUN > 0 and sum(abs(t - s["start"]) <= ZAYIF_YOGUN_SN / 2 for t in _zt) >= ZAYIF_YOGUN
    seq = sorted([s for s in _sk if not _zayif_tohum(s)] + [s for s in _zs if _yog(s)], key=lambda s: s["start"])
    for prev, nxt in zip(seq, seq[1:]):
        bos_ = nxt["start"] - prev["end"]
        # Güçlü uçlar: iki yanda da çok karede kesin çıplaklık varsa daha uzun boşluk aynı sahnedir (Blade Runner 2049
        # 39:00 Wallace'ın yeni doğan replikantı: 140-188 ve 265-379 atlanıyor, aradaki 77 sn'de kadın hâlâ çıplak).
        if 0 < bos_ <= SEQ_GAP or (GUCLU_GAP > 0 and 0 < bos_ <= GUCLU_GAP and _guclu_cip(prev) and _guclu_cip(nxt)):
            scenes.append({
                "shot": None, "start_frame": prev["end_frame"] + 1, "end_frame": nxt["start_frame"] - 1,
                "start": prev["end"], "end": nxt["start"], "action": "skip", "mute": False,
                "categories": ["sekans"], "reasons": [f"sekans:{prev['start']:.0f}-{nxt['end']:.0f}sn"],
            })
    # Yakınlaşma da aynı: elleme/öpüşme sahnesi kesik kesik atlanınca aradaki birkaç saniye bağlamı
    # veriyor (CSM E5 0:45-0:49, 4 sn'lik "çok iyi hissettiriyor" arası). Daha kısa pencere: sohbet sahnesi yutulmasın.
    seq = sorted((s for s in scenes if s["action"] == "skip" and "yakinlasma" in s["categories"]), key=lambda s: s["start"])
    for prev, nxt in zip(seq, seq[1:]):
        if 0 < nxt["start"] - prev["end"] <= YAKIN_GAP:
            scenes.append({
                "shot": None, "start_frame": prev["end_frame"] + 1, "end_frame": nxt["start_frame"] - 1,
                "start": prev["end"], "end": nxt["start"], "action": "skip", "mute": False,
                "categories": ["sekans"], "reasons": [f"sekans:{prev['start']:.0f}-{nxt['end']:.0f}sn"],
            })
    if KARMA_GAP > 0:
        # Karma köprü: yakınlaşma atlaması ile çıplaklık atlaması arası (Blade Runner 2049 1:29-1:31: öpüşme → çıplak
        # omuz/yatak çekimleri → giyinme; iki uç yakalanıyor, 76 sn orta kaçıyordu).
        yak = lambda s: "yakinlasma" in s["categories"]
        cip = lambda s: bool({"banyo", "ciplaklik"} & set(s["categories"])) and not _zayif_tohum(s)
        seq = sorted((s for s in scenes if s["action"] == "skip" and (yak(s) or cip(s))), key=lambda s: s["start"])
        for prev, nxt in zip(seq, seq[1:]):
            if 0 < nxt["start"] - prev["end"] <= KARMA_GAP and ((yak(prev) and cip(nxt)) or (cip(prev) and yak(nxt))):
                scenes.append({
                    "shot": None, "start_frame": prev["end_frame"] + 1, "end_frame": nxt["start_frame"] - 1,
                    "start": prev["end"], "end": nxt["start"], "action": "skip", "mute": False,
                    "categories": ["sekans"], "reasons": [f"karma:{prev['start']:.0f}-{nxt['end']:.0f}sn"],
                })
    scenes.sort(key=lambda s: s["start"])

    # Karakter kararları
    flagged = {}
    frames_ = analysis["frames"]
    track_long = _track_long(analysis)
    for tid, tr in analysis["tracks"].items():
        raw, genders, hits, hits_other, sample_genders = [], set(), 0, 0, []
        never_head = not any(c["heads"] for f in range(tr["first"], tr["last"] + 1) if "dup" not in frames_[f]
                             for c in frames_[f]["chars"] if c["track"] == int(tid))
        never_head = never_head and not head_ok
        per = []
        for smp in tr["samples"]:
            head = head_ok or any(c["heads"] for c in analysis["frames"][smp["frame"]].get("chars", [])
                                  if c["track"] == int(tid))
            feet = lambda f=smp["frame"], t=int(tid), h_=smp.get("h", 1.0), st=smp["tags"].get("sitting", 0): _feet_in_frame(analysis, masks_, f, t, h_, st)
            r = character_reasons(smp["tags"], smp["booru"], level, smp.get("h", 1.0), head, never_head, feet)
            nheads = sum(len(c["heads"]) for c in analysis["frames"][smp["frame"]].get("chars", []) if c["track"] == int(tid))
            if mixed_crop(smp["tags"], nheads) and analysis.get("_fg", {}).get(tid) != "female":
                # Gerçek mod: cinsiyet izin kendi yüzünden (prep _fg); kalabalıkta kırpıma başka baş girse de
                # 'kadin' düşmez (Amadeus #13 16 sn: 46 yüzün hepsi kadın, 44 kırpım karışık → açık kalıyordu)
                # Kırpımda birden çok kişi: sebebin sahibi belli değil, yalnız kadına özgü giysi sayılır
                # (decide.FEMALE_SPECIFIC). Bakugo + arkasındakiler 'bodysuit 0.54' (S6E5 12:18) düşer,
                # anne + çocuk kırpımında annenin eteği (S1E1 13:31) kalır.
                r = [x for x in r if x.rsplit(":", 1)[0] in FEMALE_SPECIFIC]
            per.append((r, gender(smp["tags"], head)))
        if never_head and len(tr["samples"]) >= 2:
            # Kafası hiç bulunamayan iz (uzak, hızlı hareket): tek örnekte zayıf sebep gürültü, ama aynı sebep
            # örneklerin yarısında tekrar ediyor ve iz kesin kadınsa gerçek (MHA S6E5 0:05 Mirko tekmesi:
            # 4 örneğin 3'ünde thighhighs 0.53-0.77, 1girl 0.94-0.99; 0.9 kafasız eşiğine takılıyordu)
            girl_ = np.median([s_["tags"].get("1girl", 0) for s_ in tr["samples"]])
            boy_ = np.median([s_["tags"].get("1boy", 0) for s_ in tr["samples"]])
            if girl_ >= HEADLESS_REPEAT_GIRL and boy_ < 0.3:
                alt = [character_reasons(s_["tags"], s_["booru"], level, 1.0, True, False) for s_ in tr["samples"]]
                cnt = Counter(x.rsplit(":", 1)[0] for r in alt for x in set(r))
                rep = {k for k, c in cnt.items() if c >= max(2, len(alt) / 2)}
                per = [(r + [x for x in a_ if x.rsplit(":", 1)[0] in rep and x not in r], g)
                       for (r, g), a_ in zip(per, alt)]
        if track_long[tid] >= TRACK_LONG_SKIRT:
            # Etek iz içinde kısalmaz: bir karede (ya da çekimin tam karesinde) net uzun görünüyorsa diğer
            # karelerdeki 'kısa etek' / çorap etiketleyici gürültüsüdür (Haikyuu S4E9 Shimizu: aynı izde
            # long_skirt 0 ile 0.83 arasında gidip geliyor; 3:40 uzun paltonun altındaki çorap)
            per = [([x for x in r if x.split(":")[0] not in LEG_REASONS], g) for r, g in per]
        if sum(g == "male" for _, g in per) * 2 > len(per):
            # Çoğunluğu erkek iz: belirsiz örneklere uygulanan kadın kuralları (kolsuz, etek) sayılmaz
            # (Haikyuu S4E9: forma giyen erkek oyuncu 44 erkek / 5 kadın örnekle 'sleeveless' aldı,
            # kimlikle tüm takıma yayıldı)
            per = [(r if g == "male" else [], g) for r, g in per]
        for r, g in per:
            raw += r
            hits += bool(r)
            hits_other += any(not x.startswith("kadin:") for x in r)
            genders.add(g)
            sample_genders.append(g)
        # Uzun izde tek örneklik tetik çoğu kez gürültü (bir karede 'nude:0.3'); iz örneklerinin
        # en az dörtte biri ya da 3 örnek tetiklemeli. Kısa izlerde (1-3 örnek) tek örnek yeter.
        n = len(tr["samples"])
        female_share = sum(g == "female" for g in sample_genders) / max(n, 1)
        if level.all_women and raw and female_share < FEMALE_SHARE_MIN:
            # Kırpıma kız giren erkek izi (Deku + Pixie-Bob) tek tük 'kadin' alır: iz çoğunlukla kadın olmalı
            raw = [r for r in raw if not r.startswith("kadin:")]
            hits = hits_other
        if level.all_women and raw:
            # Çocuk mu: tek kare gürültülü (komşu çocuğun kafası kırpıma girer) → iz medyanı
            child = float(np.median([s["tags"].get("child", 0) for s in tr["samples"]]))
            if child >= CHILD_MIN:   # çocuksa yalnız normal orta kuralları geçerli
                # Gerçek mod: çocukta giyim cinsiyeti/kumaşı açıklık değil. Uzun saçlı oğlan (GoT Bran) yüz modelinde kız,
                # taytı 'pantyhose' sayılıp karartılıyordu; kullanıcı: çocukta açık bacak/çıplaklık sansürlenir.
                drop = ("kadin:",) + (("pantyhose:",) if head_ok else ())
                raw = [r for r in raw if not r.startswith(drop)]
                hits = hits_other
        if raw and ERKEK_BANT and genders == {"male"} and analysis.get("mod") == "gercek" and level.all_women:
            # Gerçek mod: iç çamaşırlı/peştamallı erkeğin avreti göbek-diz bandıyla örtülüyor (gercek/avret.py);
            # anime kuralı onu baştan aşağı karartıyordu (Cool Hand Luke koğuş, kullanıcı 30 Kas sabah).
            # Tamamen çıplak erkek (nude/bottomless/groin) tamamen kararmaya devam eder.
            # JoyTag gömleksiz/külotlu erkeğe 'nude' 0.5-0.7 diyor (korpusta erkek nude izlerinin 141/148'i bu
            # bantta; Cool Hand Luke koğuş 0.52); çıplak erkek ≥ ERKEK_NUDE
            raw = [r for r in raw if r.split(":")[0] not in ERKEK_BANT_ETIKET
                   and not (r.split(":")[0] in ("nude", "completely_nude") and _skor(r) < ERKEK_NUDE)]
        if raw and (hits >= HITS_MIN or hits / max(n, 1) >= HITS_RATIO):
            reasons = _dedupe(raw)
            flagged[tid] = {"reasons": reasons, "gender": "/".join(sorted(genders)),
                            "first": tr["first"], "last": tr["last"]}
    if ccip is not None and len(ccip):
        skips = [(x["start_frame"], x["end_frame"]) for x in scenes if x["action"] == "skip"]
        _propagate_identity(analysis, flagged, ccip, skips)
    if masks_ is not None:
        _link_continuation(analysis, flagged, masks_)
    if head_ok:
        _link_head_trail(analysis, flagged)
    # Kareyi dolduran beden odağı: karartma kareyi büyük ölçüde kaplıyor ve sebep beden odaklı teşhirse çekim atlanır.
    # Kare zaten izlenemez, maske bir an kaçınca da açılma oluyordu (MHA S1E1 5:36 dev Mt. Lady, Haikyuu S4E9 16:55).
    if masks_ is not None:
        have = {(x["start_frame"], x["end_frame"]) for x in scenes if x["action"] == "skip"}
        for tid, v in flagged.items():
            foc = [r for r in v["reasons"] if r.rsplit(":", 1)[0].removeprefix("yolo:") in BIG_FOCUS
                   and float(r.rsplit(":", 1)[1]) >= BIG_FOCUS_MIN]
            if not foc or tid not in analysis["tracks"]:
                continue
            per_shot = defaultdict(list)
            for smp in analysis["tracks"][tid]["samples"]:
                f_ = smp["frame"]
                fu = frames_[f_].get("dup", f_)
                ks = [k + 1 for k, c in enumerate(frames_[fu].get("chars", [])) if str(c["track"]) == tid]
                if ks:
                    per_shot[bisect_right(starts, f_) - 1].append(float(np.isin(masks_(fu), ks).mean()))
            for shot_no, areas in per_shot.items():
                a_, b_ = analysis["shots"][shot_no]
                if np.median(areas) < BIG_AREA or (a_, b_) in have:
                    continue
                have.add((a_, b_))
                scenes.append({
                    "shot": shot_no, "start_frame": a_, "end_frame": b_,
                    "start": round(max(0.0, a_ / fps - SCENE_PAD), 3), "end": round((b_ + 1) / fps + SCENE_PAD, 3),
                    "action": "skip", "mute": False, "categories": ["buyuk_odak"],
                    "reasons": [f"buyuk_odak:{tid}:{np.median(areas):.2f}"] + foc[:2],
                })
        scenes.sort(key=lambda s: s["start"])
    # İç çamaşırı atlaması yalnız kadın için (kullanıcı kuralı: erkekte göbek-diz bandı karartılır, atlanmaz). ic_seksi
    # tohumu karar anında cinsiyet bilmiyor; çekimde işaretli (kadın) iz yoksa düşer, ona bağlı komşu atlamalar da.
    # Breaking Bad 1x01: Walt'ın beyaz külotu JoyTag'de 'panties' 0.51-0.69 → açılış ve çöl sahneleri (~80 sn) atlanıyordu.
    if IC_SEKSI_KADIN:
        kadin_cekim_ = {analysis["tracks"][t]["shot"] for t in flagged if t in analysis["tracks"]}
        dus_ = {s_["shot"] for s_ in scenes if s_["categories"] == ["ic_camasiri"] and s_.get("shot") is not None
                and s_["shot"] not in kadin_cekim_ and all(r.startswith("ic_seksi:") for r in s_["reasons"])}
        scenes = [s_ for s_ in scenes if not (s_.get("shot") in dus_ and s_["categories"] == ["ic_camasiri"])
                  and not (s_["categories"] == ["komsu"] and any(r.split(":")[0] in {f"komsu_{d}" for d in dus_}
                                                                 for r in s_["reasons"]))]
    if ERKEK_SAHIP and analysis.get("_vlm_iz"):
        scenes = erkek_ic_dus(analysis, scenes, flagged)
    if ERKEK_BAS_ACIK and analysis.get("_vlm_iz"):
        for t_ in erkek_bas_izleri(analysis, flagged):
            flagged[t_]["erkek_bas"] = True
    if work is not None:
        scenes = atlama_haric(scenes, work)
    out_ = {"level": level_name, "scenes": scenes, "flagged_tracks": flagged}
    if disref_bilgi:
        out_["disref"] = disref_bilgi
    if masks_ is not None:
        masks_.alt_kaydet()
    return out_


# İz kararı: sebep en az HITS_MIN örnekte ya da örneklerin HITS_RATIO payında görülmeli; 'kadin' sebebi için izin örneklerinin
# en az FEMALE_SHARE_MIN'i kadın olmalı. Canlı mod bunları değiştirmez; yalnız ekleyen toleranslar kolaysansur/canli.py içinde.
HITS_MIN, HITS_RATIO, FEMALE_SHARE_MIN = 3, 0.25, 0.5
HEADLESS_REPEAT_GIRL = 0.9   # kafasız izde tekrar eden sebep kuralı: örnek medyanı 1girl
CONT_GAP = 8          # kare: aynı çekimde iz bitip bu kadar kare içinde aynı yerde yenisi başlarsa aynı karakter
CONT_OVERLAP = 0.3    # sınır karelerindeki maskelerin örtüşmesi (IoU; kaynak maske biraz genişletilmiş)
CONT_RATIO = (0.4, 2.5)   # yeni izin alanı / kaynağın alanı


def _link_continuation(analysis: dict, flagged: dict, masks_) -> None:
    """Aynı çekimde izi kopan karakter: işaretli iz bitip birkaç kare içinde aynı yerde yeni iz başlıyorsa
    (hızlı hareket, kafa kaybı, kalabalığa girme) yeni iz de işaretlenir. CCIP kafasız/küçük izi
    eşleştiremiyordu (MHA S6E5 0:05 Mirko tekmesi: iz 5 tek kare, devamı iz 8 kafasız 19 kare).
    Kesin erkek iz (kafalı örneklerin çoğu erkek) devam sayılmaz."""
    frames, tracks = analysis["frames"], analysis["tracks"]
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))

    def edge_mask(tid, last):
        tr = tracks[tid]
        rng = range(tr["last"], tr["first"] - 1, -1) if last else range(tr["first"], tr["last"] + 1)
        for f in rng:
            fu = frames[f].get("dup", f)
            ks = [k + 1 for k, c in enumerate(frames[fu].get("chars", [])) if str(c["track"]) == tid]
            if ks:
                return np.isin(masks_(fu), ks)
        return None

    pres = defaultdict(list)          # iz → bulunduğu kareler (dup çözülmüş)
    for f in range(len(frames)):
        for c in frames[frames[f].get("dup", f)].get("chars", []):
            pres[str(c["track"])].append(f)

    def mask_at(tid, f):
        fu = frames[f].get("dup", f)
        ks = [k + 1 for k, c in enumerate(frames[fu].get("chars", [])) if str(c["track"]) == tid]
        return np.isin(masks_(fu), ks) if ks else None

    def male(tid):
        gs = [gender(x["tags"], any(c["heads"] for c in frames[x["frame"]].get("chars", [])
                                    if c["track"] == int(tid))) for x in tracks[tid]["samples"]]
        return gs.count("male") * 2 > len(gs)

    def person(tid):
        return np.median([max(x["tags"].get(k, 0) for k in ("1girl", "1boy", "solo")) for x in tracks[tid]["samples"]]) >= 0.5

    by_shot = defaultdict(list)
    for tid, tr in tracks.items():
        by_shot[tr["shot"]].append(tid)
    changed = True
    while changed:
        changed = False
        for shot, tids in by_shot.items():
            # Yalnız kendi kanıtıyla işaretli iz kaynak olur: devam/parça/kimlik zinciri kalabalıkta yürüyordu (Haikyuu S4E9 20:34)
            src = [t for t in tids if t in flagged and not flagged[t]["reasons"][0].startswith(("devam:", "parca:", "ayni_karakter:"))]
            for t in tids:
                if t in flagged or male(t) or not person(t):
                    continue
                tr = tracks[t]
                tp = pres[t]
                for F in src:
                    fr = tracks[F]
                    if tr.get("govde_kardes") == F:
                        continue        # beden bölmesinin öbür yarısı: ayrı kişi (_split_identity_switch)
                    if 1 <= tr["first"] - fr["last"] <= CONT_GAP:
                        a_, b_ = edge_mask(F, True), edge_mask(t, False)
                    elif 1 <= fr["first"] - tr["last"] <= CONT_GAP:
                        a_, b_ = edge_mask(F, False), edge_mask(t, True)
                    elif tp and fr["first"] < tp[0] and tp[-1] < fr["last"] and not set(tp) & set(pres[F]):
                        # İz içi boşluk: kaynak birkaç kare kaybolmuş, boşluğu kısa bir parça iz doldurmuş, sonra kaynak aynı
                        # yerde sürüyor (BTTF #10 52 sn: garson 131 1236-1252 yok, 153 1246-1252, 131 1253'te geri)
                        fp = pres[F]
                        once = max((x for x in fp if x < tp[0]), default=None)
                        sonra = min((x for x in fp if x > tp[-1]), default=None)
                        if once is not None and tp[0] - once <= CONT_GAP:
                            a_, b_ = mask_at(F, once), mask_at(t, tp[0])
                        elif sonra is not None and sonra - tp[-1] <= CONT_GAP:
                            a_, b_ = mask_at(F, sonra), mask_at(t, tp[-1])
                        else:
                            continue
                    else:
                        continue
                    if a_ is None or b_ is None or not a_.any() or not b_.any():
                        continue
                    # Benzer büyüklükte ve büyük ölçüde aynı yerde: kalabalıkta komşu kişi ya da iri karakterin
                    # yanındaki parça devam sayılmasın (ilk deneme MHA S1E1 kalabalığında 31 yanlış bağ)
                    ratio = b_.sum() / a_.sum()
                    da = cv2.dilate(a_.astype(np.uint8), kernel).astype(bool)
                    ov = (da & b_).sum() / (da | b_).sum()
                    if CONT_RATIO[0] <= ratio <= CONT_RATIO[1] and ov >= CONT_OVERLAP:
                        base = [r for r in flagged[F]["reasons"] if not r.startswith(("devam:", "parca:", "oran:"))]
                        flagged[t] = {"reasons": [f"devam:{F}:{ov:.2f}"] + base[:3], "gender": flagged[F]["gender"],
                                      "first": tr["first"], "last": tr["last"]}
                        changed = True
                        break


HEAD_TRAIL_IOU = 0.3      # gerçek mod kafa izi devamı (_link_head_trail)
HEAD_TRAIL_WEAK = 0.01    # hedef izin beden skoru (kadin_skor ortancası) bu mutlak değerden küçükse 'zayıf kanıt'


def _link_head_trail(analysis: dict, flagged: dict) -> None:
    """Gerçek mod: işaretli izin kafası kalabalıkta başka bir ize 'ikinci kafa' olarak geçip birkaç kare sonra yeni bir
    izde sürüyorsa yeni iz de işaretlenir. Mentalist 0:31: muhabir kadın 361 (işaretli) 755'te bitti, kafası 752-755
    öndeki adamın izinde ikinci kafa, 756'da iz 377; 377'nin tek yüz örneği adamın yüzü (erkek), beden nötr. Maske
    geometrisi _link_continuation'a uymuyordu (alan oranı 3.2). Yalnız zayıf kanıtlı hedef (< 3 yüz örneği, beden
    |skor| < HEAD_TRAIL_WEAK): kendi yüzü/bedeni belli olan kişi devam sayılmaz."""
    frames, tracks = analysis["frames"], analysis["tracks"]
    heads_at = lambda f: frames[frames[f].get("dup", f)].get("chars", [])  # noqa: E731
    changed = True
    while changed:
        changed = False
        for t, tr in tracks.items():
            if t in flagged or not tr["samples"]:
                continue
            nface = sum("yas" in x["tags"] for x in tr["samples"])
            ks = [x["tags"]["kadin_skor"] for x in tr["samples"] if "kadin_skor" in x["tags"]]
            if nface >= 3 or not ks or abs(float(np.median(ks))) >= HEAD_TRAIL_WEAK:
                continue
            f0 = tr["first"]
            first_head = next((h for c in heads_at(f0) if str(c["track"]) == t for h in c["heads"]), None)
            if first_head is None:
                continue
            for F, v in list(flagged.items()):
                trF = tracks.get(F)
                if trF is None or trF["shot"] != tr["shot"] or not (0 <= f0 - trF["last"] <= CONT_GAP):
                    continue
                cand = []
                for f in range(max(trF["first"], f0 - CONT_GAP), f0):
                    for c in heads_at(f):
                        if str(c["track"]) == F:
                            cand += c["heads"]
                        elif f > trF["last"] - CONT_GAP and len(c["heads"]) > 1:
                            cand += c["heads"][1:]          # başka ize geçmiş fazladan kafa
                best = max((_box_iou(first_head, h) for h in cand), default=0.0)
                if best >= HEAD_TRAIL_IOU:
                    base = [r for r in v["reasons"] if not r.startswith(("devam:", "parca:", "oran:"))]
                    flagged[t] = {"reasons": [f"kafa_izi:{F}:{best:.2f}"] + base[:3], "gender": v["gender"],
                                  "first": tr["first"], "last": tr["last"]}
                    changed = True
                    break


TRACK_LONG_SKIRT = 0.5   # izin herhangi bir örneğinde uzun etek/elbise bu skoru geçerse iz 'kisa_etek' almaz
LEG_REASONS = {"kisa_etek", "pantyhose", "thighhighs"}   # uzun etek altında görünmez
LONG_NEAR = 120          # sn: aynı karakterin uzun etekli izi bu kadar yakındaysa bacak sebepleri düşer


def _long(tags: dict) -> float:
    return max(tags.get("long_skirt", 0), tags.get("long_dress", 0))


def _track_long(analysis: dict) -> dict[str, float]:
    """İz → etek uzunluğu kanıtı: izin örnekleri ve çekiminin tam kare örnekleri (kişi kırpımı alttan
    kesik olunca etek boyu yalnız tam karede görünür)."""
    starts = [a for a, _ in analysis["shots"]]
    shot_long = defaultdict(float)
    for s in analysis["scene_samples"]:
        shot_long[s["shot"]] = max(shot_long[s["shot"]], _long(s["tags"]))
    out = {}
    for tid, tr in analysis["tracks"].items():
        own = max((_long(s["tags"]) for s in tr["samples"]), default=0)
        out[tid] = max(own, shot_long[bisect_right(starts, tr["first"]) - 1])
    return out


IDENTITY_MIN_TRACKS = 2   # karakter en az bu kadar ayrı izde sansürlendiyse diğer izleri de karartılır
# Küçük/bulanık kırpımın CCIP vektörü herkese benziyor (MHA klibi: 21-28 px kafalı uzak öğrenciler
# Jirou/Mandalay ile eşleşti, fark 0.15-0.18 — doğru eşleşmelerle aynı aralık).
IDENTITY_MIN_HEAD = 0.08  # kafa yüksekliği / kare yüksekliği (720p'de ~58 px)
IDENTITY_MIN_H = 0.3      # karakter yüksekliği / kare yüksekliği
IDENTITY_SPREAD = 20      # sn: kaynak izlerin ilki ile sonuncusu arası en az bu kadar


def _propagate_identity(analysis: dict, flagged: dict, ccip: np.ndarray, skips=()) -> None:
    """Aynı karakteri sahneler arası hatırla (CCIP): yakın planda vücudu görünmediği için temiz
    kalan izler, o karakter başka izlerde sansürlendiyse karartılır. Kıyafet bölüm içinde nadiren
    değişir (kullanıcı, 2026-11-13); yanlış eşleşmeye karşı en az IDENTITY_MIN_TRACKS ayrı iz şartı."""
    be = _mod.of(analysis)
    H = analysis["height"]
    rep: dict[str, int] = {}          # iz → temsilci örneğin ccip indeksi (kadrajda en büyük göründüğü kare)
    major: dict[str, str] = {}        # iz → örneklerin çoğunluk cinsiyeti
    for tid, tr in analysis["tracks"].items():
        def head_ok(s):
            heads = [hb for c in analysis["frames"][s["frame"]].get("chars", []) if c["track"] == int(tid)
                     for hb in c["heads"]]
            return heads and max(hb[3] - hb[1] for hb in heads) / H >= IDENTITY_MIN_HEAD
        cands = [s for s in tr["samples"] if "ccip" in s and s.get("h", 0) >= IDENTITY_MIN_H and head_ok(s)]
        # Tek renkli kırpım (fansub kartındaki gri siluetler): CCIP rengi kullanır, eşleşme güvenilmez
        # (Haikyuu S4E9 0:00 kartı, renkli karakterlerin 53 izini işaretliyordu)
        if cands and np.median([s["tags"].get("monochrome", 0) for s in tr["samples"]]) < 0.5:
            rep[tid] = max(cands, key=lambda s: s.get("h", 0))["ccip"]
            g = [gender(s["tags"]) for s in tr["samples"]]
            major[tid] = "female" if g.count("female") * 2 >= len(g) else "male"
    tids = list(rep)
    if not tids or not any(t in flagged for t in tids):
        return
    feats = [ccip[rep[t]].astype(np.float32) for t in tids]
    diff = be.identity_batch(feats)
    same = diff < be.identity_threshold()
    # Atlanan sahnedeki iz kaynak olamaz: banyodaki çıplaklık kıyafet değil, bölüm boyu sürmez
    # (Haikyuu S4E9: banyodaki çıplak erkek, giyinik takım arkadaşlarını karartıyordu). Sahne zaten atlanıyor.
    def in_skip(t):
        tr = analysis["tracks"][t]
        return any(a <= tr["first"] and tr["last"] <= b for a, b in skips)
    # Yalnız bacak sebebiyle işaretli iz, aynı karakter yakında net uzun etekle görülüyorsa yanlış alarm
    # (Haikyuu S4E9 Shimizu: uzun etek kırpımı alttan kesik izlerde 'kısa etek' sanılıyordu)
    fps, track_long = analysis["fps"], _track_long(analysis)
    for i, tid in enumerate(tids):
        v = flagged.get(tid)
        if not v or v.get("fragment") or not all(r.split(":")[0] in LEG_REASONS for r in v["reasons"]):
            continue
        tr = analysis["tracks"][tid]
        for j in np.flatnonzero(same[i]):
            o = analysis["tracks"][tids[j]]
            if (major[tids[j]] == major[tid] and track_long[tids[j]] >= TRACK_LONG_SKIRT
                    and abs(o["first"] - tr["first"]) <= LONG_NEAR * fps):
                del flagged[tid]
                break
    is_flag = np.array([t in flagged and not in_skip(t) for t in tids])
    # Hedefin etek boyu: kendisi ya da aynı karakterin LONG_NEAR içindeki izleri. Belden yukarı çekimde
    # etek görünmez, aynı sahnede birkaç saniye önce uzun etekle görülmüştür (Haikyuu S4E9 4:17-6:07 Shimizu)
    near_long = {}
    for i, tid in enumerate(tids):
        f0 = analysis["tracks"][tid]["first"]
        near_long[tid] = max([track_long[tid]] + [track_long[tids[j]] for j in np.flatnonzero(same[i])
                              if major[tids[j]] == major[tid]
                              and abs(analysis["tracks"][tids[j]]["first"] - f0) <= LONG_NEAR * fps])
    for i, tid in enumerate(tids):
        if is_flag[i]:
            continue
        # Cinsiyet uyuşmalı: sarışın erkek öğrenci Pixie-Bob ile eşleşti (fark 0.177)
        matches = [tids[j] for j in np.flatnonzero(same[i] & is_flag) if major[tids[j]] == major[tid]]
        # Kaynaklar bağımsız kanıt olmalı: aynı birkaç saniyedeki izler (aynı kart/sahne) tek kanıttır
        # (Haikyuu S4E9 0:00 fansub kartındaki siluetler, montlu Saeko'yu bölüm boyu karartıyordu)
        firsts = sorted(analysis["tracks"][t]["first"] for t in matches)
        spread = firsts[-1] - firsts[0] >= IDENTITY_SPREAD * analysis["fps"] if firsts else False
        if len(matches) < IDENTITY_MIN_TRACKS or not spread:
            continue
        # Kıyafet sebebi, hedef izin kendi kıyafeti onu yalanlıyorsa taşınmaz: yayma vücudu görünmeyen
        # yakın planlar içindir, görünen uzun kol/etek doğrudan gözlemdir. Her kaynak ayrı tartılır
        # (CCIP farklı kişileri karıştırınca sebepleri birleştirmek başkasının göğsünü taşır). Haikyuu
        # S4E9: montlu, uzun etekli Shimizu kolsuz Niiyama oyuncularıyla eşleşip karartılıyordu.
        tr = analysis["tracks"][tid]
        person = np.median([max(x["tags"].get("1girl", 0), x["tags"].get("1boy", 0)) for x in tr["samples"]])
        if person < PERSON_SURE:
            continue
        support = {m: r for m in matches if (r := _uncontradicted(tr, near_long[tid], flagged[m]["reasons"]))}
        firsts = sorted(analysis["tracks"][t]["first"] for t in support)
        if len(support) < IDENTITY_MIN_TRACKS or firsts[-1] - firsts[0] < IDENTITY_SPREAD * analysis["fps"]:
            continue
        src_id = next(iter(support))
        flagged[tid] = {"reasons": [f"ayni_karakter:{','.join(list(support)[:3])}"] + support[src_id][:2],
                        "gender": flagged[src_id]["gender"], "first": tr["first"], "last": tr["last"],
                        "propagated": True}


UPPER_REASONS = {"sleeveless", "bare_shoulders", "bare_arms", "clothing_cutout", "bodysuit", "strapless",
                 "off_shoulder", "tank_top", "crop_top", "midriff", "navel"}
# Gömlek + kravatlı okul üniforması da üst gövdeyi örter (MHA S3E02 5:10 otobüs: üniformalı kızlara
# eşofmanlı sahneden 'bodysuit', başka kızdan 'sleeveless' taşınıyordu)
UPPER_COVER = ("long_sleeves", "jacket", "coat", "sweater", "cardigan", "blazer", "track_jacket",
               "school_uniform", "necktie", "collared_shirt")
LEG_COVER = ("pants", "track_suit", "suit", "business_suit", "pant_suit", "formal")   # takım elbise (CSM E5 17:22 Power)
LEG_HIDDEN = {"short_shorts", "panties", "bare_legs", "thighs", "pantyshot"}   # uzun etek/pantolon altında görünmez
COVER_MIN = 0.5
TORSO_SHOT = ("upper_body", "cowboy_shot", "full_body")
SIZE_REASONS = {"large_breasts", "huge_breasts"}
SIZE_ABSENT = 0.2
# Kanıt izi: yayılan kıyafet sebebi, hedefin kendi örneklerinde aynı gruptan en az zayıf bir etiket
# (≥ HINT_MIN; 0.1 altı zaten saklanmıyor) yoksa taşınmaz. CCIP yanlış kişiyi eşleştirince gömlekli
# anneye leotard, karanlıktaki All Might'a etek taşınıyordu (MHA S1E1 4:14, 12:14, 12:46; CSM E5 8:38).
HINT_GROUPS = [
    {"leotard", "highleg_leotard", "highleg", "bodysuit", "skin_tight", "latex", "playboy_bunny", "bodystocking",
     "impossible_clothes", "tight_clothes", "swimsuit", "one-piece_swimsuit", "bikini", "covered_navel"},
    {"cleavage", "sideboob", "underboob", "cleavage_cutout", "plunging_neckline"},
    {"midriff", "navel", "crop_top", "stomach", "midriff_peek", "navel_cutout", "stomach_cutout", "tube_top"},
    {"bare_shoulders", "sleeveless", "off_shoulder", "strapless", "tank_top", "bare_arms", "single_bare_shoulder",
     "backless_outfit", "bare_back"},
]
# Bacak sebeplerinde ipucu giysinin kendisi: şortlu Power'ın kısa eteği takım elbiseli Power'a taşınıyordu (CSM E5 17:22)
LEG_HINT = {"skirt", "pleated_skirt", "miniskirt", "dress", "shorts", "short_shorts", "denim_shorts", "pantyhose",
            "thighhighs", "kneehighs", "bare_legs", "thighs", "zettai_ryouiki"}
HINT_MIN = 0.2   # 0.1 saklama tabanı: her saklanan iz kanıt sayılıyordu (CSM 49 sn tank_top 0.13)
# Kimlik kalıcı kıyafeti taşır, anı değil: kaynağın o anki durumu (külot görünmesi, ıslak, yırtık, poz) taşınmaz
TRANSIENT = {"panties", "pantyshot", "panty_peek", "underwear", "wardrobe_malfunction", "skirt_lift", "dress_lift",
             "shirt_lift", "clothes_lift", "wet_clothes", "wet_shirt", "torn_clothes", "spread_legs", "ass_focus",
             "breast_focus", "hip_focus", "upskirt", "cameltoe", "wedgie", "strap_slip", "sexually_suggestive", "nude",
             "completely_nude", "topless", "nipples", "kadin", "kisa_havlu", "dar_popo", "towel", "naked_towel"}
PERSON_SURE = 0.5          # hedef izin kişi güveni (örnek medyanı): etiketleyici kişi diyemiyorsa CCIP de güvenilmez
TORSO_SEEN = ("upper_body", "cowboy_shot", "full_body", "breasts", "large_breasts", "cleavage", "collarbone")
SEEN_MIN = 0.35


def _uncontradicted(tr: dict, long_: float, reasons: list[str]) -> list[str]:
    """Kaynak sebeplerinden hedef izin kendi örneklerinin yalanlamadıkları (en yüksek skorlu önce, tekil)."""
    top = lambda keys: max((s["tags"].get(k, 0) for s in tr["samples"] for k in keys), default=0)
    upper_cov = top(UPPER_COVER) >= COVER_MIN
    leg_cov = long_ >= TRACK_LONG_SKIRT or top(LEG_COVER) >= COVER_MIN
    # Göğüs ölçüsü kıyafetle değişmez ama görünürlüğü değişir: hedefin kendi üst gövdesi görünüyor ve
    # etiketleyici orada iri göğüs görmüyorsa taşınmaz (Haikyuu S4E9 10:23 eşofmanlı Shimizu, CCIP'te
    # iri göğüslü Niiyama oyuncusuyla eşleşmişti)
    torso = top(TORSO_SHOT) >= COVER_MIN
    # Görünmeyen yer karartılmaz: yayılan bacak/göğüs sebebi ancak hedefte o bölgenin göründüğüne dair
    # pozitif kanıt varsa taşınır (kullanıcı, 2026-11-16: "sadece yüzü gözüküyorsa sansürlemeyiz";
    # MHA S3E02 5:10 otobüste oturan kızlar, 6:13 yüz+kol yakın planı tüm kareyi karartıyordu)
    legs_seen = top(LEG_EVIDENCE) >= LEG_EVIDENCE_MIN   # doğrudan yolla aynı kanıt (decide.LEG_EVIDENCE)
    torso_seen = top(TORSO_SEEN) >= SEEN_MIN
    best: dict[str, str] = {}
    for r in reasons:
        name = r.rsplit(":", 1)[0]
        if name in ("ayni_karakter", "parca", "oran") or name in TRANSIENT or name.startswith("yolo"):
            continue
        if (upper_cov and name in UPPER_REASONS) or (leg_cov and name in LEG_REASONS | LEG_HIDDEN):
            continue
        if torso and name in SIZE_REASONS and top((name,)) < SIZE_ABSENT:
            continue
        # Ölçü tek başına yetmez (decide.size_shaped): hedefin kendi örneğinde hat kanıtı olmalı
        if name in SIZE_REASONS and not any(size_shaped(x["tags"]) for x in tr["samples"]):
            continue
        if (name in LEG_REASONS | LEG_HIDDEN and not legs_seen) or (name in SIZE_REASONS and not torso_seen):
            continue
        if name in LEG_REASONS | LEG_HIDDEN:
            group = LEG_HINT
        elif name in SIZE_REASONS:
            group = None
        else:
            group = next((g for g in HINT_GROUPS if name in g), {name})
        if group and top(group) < HINT_MIN:
            continue
        if name not in best or float(r.rsplit(":", 1)[1]) > float(best[name].rsplit(":", 1)[1]):
            best[name] = r
    return sorted(best.values(), key=lambda r: -float(r.rsplit(":", 1)[1]))


def to_guvenli_izle(decision: dict) -> list[dict]:
    """GuvenliIzle sansür kayıtları (orijinal videonun zaman çizelgesine göre)."""
    out = []
    for i, s in enumerate(decision["scenes"]):
        out.append({
            "id": f"ks{i:04d}", "start": s["start"], "end": s["end"], "action": s["action"],
            "mute": s["mute"] if s["action"] != "skip" else False, "region": None, "blur": 60,
            "note": f"KolaySansur ({decision['level']}): {', '.join(s['categories'])} — "
                    f"{', '.join(s['reasons'][:4])}"[:200],
        })
    return out


# ============================================================================ render
OWN_HEAD_KERNEL = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))   # 15→7 (2026-11-30 #7 Airplane 31 sn: öndeki pilotun kafası kadının saçını açıyordu)


def _etiket(masks, f: int, w: int, h: int) -> np.ndarray:
    """Kare f'nin etiket haritası (w×h). Kişi bulunmayan karede maske dosyası yazılmaz → sıfır harita (arka plan). Yüz
    açıklığı dalı maskesiz karede yüz bulunca çöküyordu (fp16 A/B BB 3:00-7:00 kesiti, 3 Ara)."""
    m = masks(f)
    if m is None:
        return np.zeros((h, w), np.uint8)
    return cv2.resize(m, (w, h), interpolation=cv2.INTER_NEAREST)


class _Masks:
    """Küçük etiket haritaları, önbellekli."""
    def __init__(self, work: Path):
        self.work, self.cache = work, {}
        self._kilit = threading.Lock()

    def __call__(self, f: int) -> np.ndarray:
        v = self.cache.get(f)
        if v is None:
            # Okuma kilitsiz (imread GIL bırakır, stabilize thread'lerle çağırıyor), önbelleğe yazma kilitli.
            # Eskiden 256'yı aşınca önbellek TAMAMEN siliniyordu: render döngüsünde komşu kare maskeleri tekrar tekrar
            # okunuyordu (BB 2000 kare: imread 22 sn, 2 Ara profil) → en eski kayıt çıkar (ekleme sırası).
            yol = self.work / "masks" / f"{f:06d}.png"
            # Kişisiz karede maske dosyası yok (kişisiz ten taraması bunları da soruyor): uyarısız None
            v = cv2.imread(str(yol), cv2.IMREAD_GRAYSCALE) if yol.exists() else None
            with self._kilit:
                self.cache[f] = v
                while len(self.cache) > 256:          # ~0.5 MB/kare
                    self.cache.pop(next(iter(self.cache)))
        return v

    def ozet(self, f: int) -> tuple[int, int, list] | None:
        """(yükseklik, genişlik, etiket başına [ymin, ymax, bx1, bx2] ya da None). bx: üst bant (ymin + 0.15·boy) piksellerinin
        x aralığı (prep._under_male_head). Kalıcı önbellek WORK/maske_ozet.json, dosyanın mtime+boyutuyla doğrulanır.
        decide her render'da (--only dahil) örnek karelerin maskelerini bacak kadrajı ve 'erkek kafası altında mı' için
        açıyordu: decide'ın ~%45'i (BB, 2 Ara örnekleyici). Kaydetme: alt_kaydet()."""
        if not hasattr(self, "_alt"):
            p = self.work / "maske_ozet.json"
            try:
                self._alt = json.loads(p.read_text()) if p.exists() else {}
            except ValueError:
                self._alt = {}
            self._alt_kirli = False
        fp = self.work / "masks" / f"{f:06d}.png"
        try:
            st = fp.stat()
        except OSError:
            return None
        k = str(f)
        v = self._alt.get(k)
        if v is not None and v[0] == st.st_mtime_ns and v[1] == st.st_size:
            return v[2], v[3], v[4]
        lab = self(f)
        if lab is None:
            return None
        n = int(lab.max())
        oz: list = [None] * n
        for e in np.flatnonzero(np.bincount(lab.ravel(), minlength=n + 1)[1:]) + 1:
            ys, xs = np.nonzero(lab == e)
            band = ys <= ys.min() + 0.15 * (ys.max() - ys.min() + 1)
            oz[e - 1] = [int(ys.min()), int(ys.max()), int(xs[band].min()), int(xs[band].max())]
        self._alt[k] = [st.st_mtime_ns, st.st_size, int(lab.shape[0]), int(lab.shape[1]), oz]
        self._alt_kirli = True
        return lab.shape[0], lab.shape[1], oz

    def alt_kaydet(self) -> None:
        if getattr(self, "_alt_kirli", False):
            p = self.work / "maske_ozet.json"
            t = p.with_suffix(".part")
            t.write_text(json.dumps(self._alt))
            t.replace(p)
            self._alt_kirli = False


# Kimlik kayması (BB S01E04 19:24, 9 Ara): sarılmada erkeğin izi birkaç kare kadının üstüne geçiyor, kadının işaretli izi
# o karelerde yok, kadın saçıyla açık kalıyordu. İmza: çoğunluğu erkek işaretsiz izin bir örneği net kadın (1girl ≥ KIZ,
# 1boy < ERKEK) VE o karede aynı çekimin yaşayan işaretli kadın izi kayıp. Örnek eşiği 0.5'te E01-E04'te 60 olay, yanlış
# kişi (kırpıma giren komşu kadın, E04 23:42) dahil; 0.6 gerçek olayı tutuyor. Bedeli: erkek izi ≤ 2×YARICAP kare kararır.
KIMLIK_KAYMA = __import__("os").environ.get("KS_KIMLIK_KAYMA", "1") == "1"
KAYMA_KIZ, KAYMA_ERKEK, KAYMA_YARICAP = 0.6, 0.5, 12
KAYMA_ORTUS = 0.5
KAYMA_OFF = 3_000_000   # ayrılan parça izi: özgün iz + KAYMA_OFF (canli.OFF 1e6 ile çakışmaz)


def _kayma_ortus(frames, masks, t: str, k: str, i: int) -> float:
    """Kadın izi k'nin i'ye en yakın (±2×YARICAP) göründüğü karedeki maskesinin, erkek izi t'nin i'deki maskesine düşen payı."""
    def etiket(j, iz):
        for n, c in enumerate(frames[j].get("chars", [])):
            if str(c["track"]) == iz:
                return n + 1
    lt = etiket(i, t)
    if lt is None:
        return 0.0
    for d in range(1, 2 * KAYMA_YARICAP + 1):
        for j in (i - d, i + d):
            if 0 <= j < len(frames) and "dup" not in frames[j]:
                lk = etiket(j, k)
                if lk is not None:
                    mk, mt = masks(j), masks(i)
                    if mk is None or mt is None:
                        return 0.0
                    kad = mk == lk
                    return float((kad & (mt == lt)).sum()) / max(1, int(kad.sum()))
    return 0.0


def _kimlik_kaymasi(analysis: dict, flagged: dict, masks=None) -> list:
    """Kayma karelerinde erkek izini ayrı bir işaretli parçaya böler (analysis ve flagged yerinde). → [(iz, ilk, son)]
    masks verilirse kayan kadın izinin en yakın görüldüğü karedeki maskesinin ≥ KAYMA_ORTUS'ü erkek izinin o karedeki
    maskesi içinde olmalı (kadın erkeğin maskesine "girmiş"). E02'de bu koşul olmadan tahta başındaki Walt (sınıftaki
    kızlar kayıp) ve ultrasondaki Walt kararıyordu."""
    if not KIMLIK_KAYMA:
        return []
    frames, tracks = analysis["frames"], analysis["tracks"]
    kad = defaultdict(list)
    for t in flagged:
        if t in tracks:
            kad[tracks[t]["shot"]].append(t)
    olay = []
    for t, tr in list(tracks.items()):
        S = tr.get("samples") or []
        if t in flagged or not S or not kad.get(tr.get("shot")):
            continue
        # Ham kare etiketleri (prep iz kararını her örneğe yazar, ham hâli "ham_cins"te)
        cins = lambda x: x.get("ham_cins") or [x["tags"].get("1girl", 0), x["tags"].get("1boy", 0)]  # noqa: E731
        if sum(cins(x)[1] >= 0.5 for x in S) < 0.6 * len(S):
            continue
        for x in S:
            if cins(x)[0] < KAYMA_KIZ or cins(x)[1] >= KAYMA_ERKEK:
                continue
            i = x["frame"]
            ici = lambda j: {str(c["track"]) for c in frames[j].get("chars", [])}
            kayan = [k for k in kad[tr["shot"]] if flagged[k]["first"] <= i <= flagged[k]["last"] and k not in ici(i)]
            if not kayan or t not in ici(i):
                continue
            if masks is not None:
                kayan = [k for k in kayan if _kayma_ortus(frames, masks, t, k, i) >= KAYMA_ORTUS]
                if not kayan:
                    continue
            uygun = lambda j: t in ici(j) and not any(k in ici(j) for k in kayan)
            a = b = i
            while a - 1 >= max(tr["first"], i - KAYMA_YARICAP) and uygun(a - 1):
                a -= 1
            while b + 1 <= min(tr["last"], i + KAYMA_YARICAP) and uygun(b + 1):
                b += 1
            yid = int(t) + KAYMA_OFF
            for j in range(a, b + 1):
                for c in frames[j].get("chars", []):
                    if str(c["track"]) == t:
                        c["track"] = yid
            y = tracks.setdefault(str(yid), {"shot": tr["shot"], "first": a, "last": b, "samples": []})
            y["first"], y["last"] = min(y["first"], a), max(y["last"], b)
            y["samples"].append(x)
            flagged[str(yid)] = {"reasons": [f"kimlik_kaymasi:{t}"], "gender": "female", "erkek_bas": True,
                                 "first": y["first"], "last": y["last"]}
            olay.append((t, a, b))
    analysis["_kayma"] = [(a, b) for _, a, b in olay]
    return olay


def _absorb_fragments(analysis: dict, flagged: dict, work: Path) -> None:
    """İşaretli karakterin parçası olan işaretsiz izleri de işaretler (flagged'ı yerinde değiştirir).

    Parça sayılmak için bir karede: (1) iz, sahibinin komşu (parçasız) karelerde kapladığı alanın
    içinde; (2) sahibinin maskesi o anda küçülmüş; (3) izin alanı sahibin kaybettiği alandan çok
    büyük değil; (4) ikisinin de aynı anda kafası yok. Öne geçen / yanında duran başka karakter
    (2)-(4)'e takılır. Karelerinin çoğunda sağlanırsa iz parçadır.
    """
    frames, tracks = analysis["frames"], analysis["tracks"]
    masks = _Masks(work)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (15, 15))
    starts = [s[0] for s in analysis["shots"]]
    by_shot: dict[int, list[int]] = defaultdict(list)
    for i, f in enumerate(frames):
        if "dup" not in f and f["chars"]:
            by_shot[bisect_right(starts, i) - 1].append(i)
    for shot in {tracks[t]["shot"] for t in flagged}:
        uniq = by_shot.get(shot, [])
        chars = {i: {str(c["track"]): (k + 1, bool(c["heads"])) for k, c in enumerate(frames[i]["chars"])}
                 for i in uniq}
        owners = sorted({t for i in uniq for t in chars[i] if t in flagged}, key=int)
        cand = sorted({t for i in uniq for t in chars[i] if t not in flagged}, key=int)
        area: dict[tuple[int, str], int] = {}

        def own(i, t):
            m = masks(i) == chars[i][t][0]
            area[i, t] = int(m.sum())
            return m

        def major(t):
            gs = [gender(x["tags"]) for x in tracks[t]["samples"]]
            return max(set(gs), key=gs.count) if gs else None

        for t in cand:
            best = None
            for F in owners:
                if major(t) not in (None, major(F)):   # öne geçen karşı cins karakter (Inosuke) parça değil
                    continue
                ok, n_frames = 0, 0
                for n, i in enumerate(uniq):
                    if t not in chars[i]:
                        continue
                    n_frames += 1
                    window = [g for g in uniq[max(0, n - FRAG_WINDOW):n + FRAG_WINDOW + 1]
                              if abs(g - i) <= 2 * FRAG_WINDOW and F in chars[g] and t not in chars[g]]
                    if not window:
                        continue
                    ref = np.zeros(masks(i).shape, bool)
                    for g in window:
                        ref |= own(g, F)
                    ref_area = max(area[g, F] for g in window)
                    mt = own(i, t)
                    a_t = area[i, t]
                    a_f = int((masks(i) == chars[i][F][0]).sum()) if F in chars[i] else 0
                    lost = ref_area - a_f
                    inside = (mt & cv2.dilate(ref.astype(np.uint8), kernel).astype(bool)).sum() / max(a_t, 1)
                    two_heads = F in chars[i] and chars[i][F][1] and chars[i][t][1]
                    if (inside >= FRAG_INSIDE and a_f < SHRINK_RATIO_FRAG * ref_area
                            and a_t <= 1.3 * lost + 0.02 * ref_area and not two_heads):
                        ok += 1
                if n_frames and ok / n_frames >= 0.5 and (best is None or ok / n_frames > best[1]):
                    best = (F, ok / n_frames)
            if best:
                F = best[0]
                flagged[t] = {"reasons": [f"parca:{F}", f"oran:{best[1]:.2f}"], "gender": flagged[F]["gender"],
                              "first": tracks[t]["first"], "last": tracks[t]["last"], "fragment": True}


def _frame_plan(analysis: dict, flagged: dict, work: Path) -> dict[int, list[tuple]]:
    """kare → [(mod, kendi, komşular, kafalar)] işaretli karakterler için; kendi/komşu = (maske karesi, etiketler).

    Segmentasyon kareden kareye titrer; izleyiciye yansımasın diye karakterin maskesi komşu
    (farklı) maske kareleriyle karşılaştırılır. Parça izleri (parca:F) sahibiyle tek karakter sayılır.
      - "one":    yalnız kendi maskesi
      - "shrink": alan komşu medyanına göre ani küçüldü → kendi ∪ komşuların çoğunluğu
      - "grow":   ani büyüdü → kendi ∩ (komşu karelerdeki herhangi bir işaretli maske, genişletilmiş):
                  hiçbir komşuda olmayan anlık ek (eşya, arka plan) düşer, beden kalır
    """
    frames = analysis["frames"]
    resolve = lambda i: frames[i]["dup"] if "dup" in frames[i] else i  # noqa: E731
    masks = _Masks(work)
    group = {t: (v["reasons"][0].split(":")[1] if v.get("fragment") else t) for t, v in flagged.items()}
    seen: dict[str, dict[int, tuple[int, list, list]]] = defaultdict(dict)   # grup → kare → (maske karesi, etiketler, kafalar)
    for i in range(len(frames)):
        src = resolve(i)
        for k, ch in enumerate(frames[src]["chars"]):
            t = str(ch["track"])
            if t in flagged:
                _, labs, heads = seen[group[t]].setdefault(i, (src, [], []))
                labs.append(k + 1)
                heads += ch["heads"]
    allflag: dict[int, tuple] = {}                 # maske karesi → tüm işaretli etiketler
    for occ in seen.values():
        for src, labs, _ in occ.values():
            allflag[src] = tuple(sorted(set(allflag.get(src, ())) | set(labs)))
    plan: dict[int, list] = defaultdict(list)
    uniqs = {}
    for g_, occ in seen.items():
        uniq: list[tuple[int, tuple]] = []
        for _, (src, labs, _) in sorted(occ.items()):
            if not uniq or uniq[-1][0] != src:
                uniq.append((src, tuple(labs)))
        uniqs[g_] = uniq
    # Alanlar için bölümün tüm maske PNG'leri okunuyordu (BB tam bölüm ~45 sn, --only render'da da; 2 Ara profil):
    # imread/isin GIL bırakır → thread'ler, kare sırasıyla 256'lık parçalar (_Masks önbelleği komşu kareleri tutsun)
    from concurrent.futures import ThreadPoolExecutor
    hepsi_ = sorted({u for uq in uniqs.values() for u in uq})
    area_hep: dict = {}
    with ThreadPoolExecutor(8) as ex_:
        for p0 in range(0, len(hepsi_), 256):
            parca = hepsi_[p0:p0 + 256]
            for u, v in zip(parca, ex_.map(lambda u: int(np.isin(masks(u[0]), u[1]).sum()), parca)):
                area_hep[u] = v
    for g_, occ in seen.items():
        items = sorted(occ.items())
        uniq = uniqs[g_]
        pos = {u[0]: n for n, u in enumerate(uniq)}
        area = area_hep
        for j, (i, (src, labs, heads)) in enumerate(items):
            cur = (src, tuple(labs))
            n = pos[src]
            nb = [u for u in uniq[max(0, n - SMOOTH_NEIGHBORS):n] + uniq[n + 1:n + 1 + SMOOTH_NEIGHBORS]
                  if abs(u[0] - src) <= SMOOTH_MAX_GAP]
            mode = "one"
            if len(nb) >= 2:
                med = float(np.median([area[u] for u in nb]))
                if area[cur] < SHRINK_RATIO * med:
                    mode = "shrink"
                elif area[cur] > GROW_RATIO * med:
                    mode = "grow"
            if mode == "grow":    # referans: komşu karelerdeki tüm işaretli maskeler (ayrı izdeki parça da)
                nb = [(u[0], allflag[u[0]]) for u in nb]
            plan[i].append((mode, cur, nb if mode != "one" else [], heads))
            nxt = items[j + 1][0] if j + 1 < len(items) else None
            if nxt is not None and 1 < nxt - i <= GAP_FILL:
                for g in range(i + 1, nxt):
                    plan[g].append(("one", cur, [], heads))
    return plan


def _plan_mask(masks: "_Masks", mode: str, cur: tuple, nb: list) -> np.ndarray:
    m = np.isin(masks(cur[0]), cur[1])
    if mode == "shrink":
        votes = sum(np.isin(masks(s), l).astype(np.uint8) for s, l in nb)
        m |= votes >= len(nb) // 2 + 1
    elif mode == "grow":
        anyn = np.zeros_like(m)
        for s, l in nb:
            anyn |= np.isin(masks(s), l)
        m &= cv2.dilate(anyn.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (GROW_KEEP, GROW_KEEP))).astype(bool)
    return m


def _clean(m: np.ndarray) -> np.ndarray:
    """Seyrek piksel ve kırıntı temizliği. İki iz üst üste binince etiket haritasında alttaki ize kenar
    boyunca tek piksellik seyrek bir halka kalıyor; render'daki genişletme bunu noktalı dış hatta
    çeviriyordu (KNY odak 00:13 kuşak)."""
    if not m.any():
        return m
    k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (CLEAN_OPEN, CLEAN_OPEN))
    m = cv2.morphologyEx(m.astype(np.uint8), cv2.MORPH_OPEN, k)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m, connectivity=8)
    keep = np.zeros(n, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= CLEAN_MIN_AREA
    return keep[lab]


def kopuk_parca(lab: np.ndarray, kadin: list, erkek: dict, kadin_bas: list = ()) -> np.ndarray | None:
    """Erkek izine yazılmış ama ana gövdesinden ayrık, kadın maskesine bitişik parçalar (öndeki kadının bacağı, gövdesi).
    lab: etiket haritası; kadin: işaretli etiketler; erkek: {etiket: [kafa merkezi (x, y), ...]} maske pikselinde.
    kadin_bas: işaretli kişilerin kafa kutuları (x1, y1, x2, y2), maske pikselinde. İzin kafası bu karede hiç bulunmadıysa parça
    ancak bir kadın başının altındaysa kapanır: yoksa adamın yüzü kapanıyordu (Cinema Paradiso 2720, Black Bag).
    BB E05 31:26 koltukta kadının gövdesi, E03 20:03 bacağı açıktı. 10 Ara 2026, ön kayıt GECE_PLANI."""
    if not kadin or not erkek:
        return None
    k = np.ones((5, 5), np.uint8)
    kad, out = None, None
    for n, kafalar in erkek.items():
        m = (lab == n).astype(np.uint8)
        c, cc, st, _ = cv2.connectedComponentsWithStats(m)
        if c < 3:
            continue
        if kad is None:
            kad = cv2.dilate(np.isin(lab, kadin).astype(np.uint8), k) > 0
        ana = 1 + int(st[1:, 4].argmax())
        for q in range(1, c):
            if q == ana or st[q, 4] < KOPUK_ALAN * m.size:
                continue
            p = cc == q
            if any(0 <= y < p.shape[0] and 0 <= x < p.shape[1] and p[y, x] for x, y in kafalar):
                continue
            x0, y0, gen, _ = st[q, :4]
            if not kafalar and not any(y0 >= (b1 + b2) / 2 and x0 < a2 and x0 + gen > a1 for a1, b1, a2, b2 in kadin_bas):
                continue
            cevre = (cv2.dilate(p.astype(np.uint8), k) > 0) & ~p
            if (cevre & kad).sum() >= KOPUK_TEMAS * max(1, cevre.sum()):
                out = p if out is None else out | p
    return out


class _Regions:
    """Kare → karartılacak bölge (küçük maske çözünürlüğünde, kafalar düşülmeden).
    ham(i): plan maskeleri ∪ yayma, temizlenmiş. at(i): sınır yumuşatma — aynı sahnede ±TEMPORAL_WIN
    karede en az TEMPORAL_MIN kez kapalı olan piksel kapalı. Tek karelik taşma (1 oy) düşer, tek karelik
    açılma (komşularda kapalı) kapanır; segmenter sınırı kareden kareye oynadığında kenar sabitlenir."""

    def __init__(self, analysis, plan, fill, masks, temporal=True, kadin=None):
        self.frames, self.plan, self.fill, self.masks = analysis["frames"], plan, fill, masks
        self.kadin = kadin if KOPUK and analysis.get("mod") == "gercek" else None      # kopuk_parca için işaretli izler
        self.shape = tuple(analysis["mask_size"][::-1])
        self.shot = np.zeros(len(self.frames), int)
        for n, (a, b) in enumerate(analysis["shots"]):
            self.shot[a:b + 1] = n
        # Kimlik kayması aralıkları ayrı "sahne": zaman oylaması sınırı geçmez, yoksa erkek izinin kayma
        # karelerindeki maskesi sonraki karelerde erkeğin başını oyla örtüyordu (BB E04 27934)
        self.oy = self.shot.copy()
        for n, (a, b) in enumerate(analysis.get("_kayma", []), 1):
            self.oy[a:b + 1] += n * 1_000_000
        self.temporal = temporal
        self.shots = analysis["shots"]
        self.size = (analysis["width"], analysis["height"])
        self._raw = {}
        self._osc = {}
        # Köprü (yalnız gerçek mod): çekim içinde önceki VE sonraki BRIDGE karenin birinde kapalı olan piksel burada da
        # kapalı. Cutie saç tutamını ~15 kare bırakıyordu (Mentalist 4:33, kullanıcı "geçici açılmış"); çoğunluk oylaması
        # (±TEMPORAL_WIN) bu uzunlukta düşüşü kapatmıyor. Anime'de çizimler zaten _other_drawing ile köprüleniyor.
        self.bridge = BRIDGE if analysis.get("mod") == "gercek" else 0

    def raw(self, i):
        if i not in self._raw:
            if len(self._raw) > 64 + 2 * self.bridge:
                for k in [k for k in self._raw if k < i - 2 * TEMPORAL_WIN - self.bridge]:
                    del self._raw[k]
            src = self.frames[i].get("dup", i)
            r = np.zeros(self.shape, bool)
            for mode, cur, nb, _ in self.plan.get(i, []):
                r |= _plan_mask(self.masks, mode, cur, nb)
            if src in self.fill:
                r |= self.fill[src]
            ch = self.frames[src].get("chars", []) if self.kadin else []
            if len(ch) > 1 and r.any():
                sx, sy = self.shape[1] / self.size[0], self.shape[0] / self.size[1]
                ek = kopuk_parca(self.masks(src), [n + 1 for n, c in enumerate(ch) if str(c["track"]) in self.kadin],
                                 {n + 1: [(int((x1 + x2) / 2 * sx), int((y1 + y2) / 2 * sy)) for x1, y1, x2, y2 in c["heads"]]
                                  for n, c in enumerate(ch) if str(c["track"]) not in self.kadin},
                                 [(x1 * sx, y1 * sy, x2 * sx, y2 * sy) for c in ch if str(c["track"]) in self.kadin
                                  for x1, y1, x2, y2 in c["heads"]])
                if ek is not None:
                    r |= ek
            self._raw[i] = _clean(r)
        return self._raw[i]

    def at(self, i):
        if not self.temporal:
            return self.raw(i)
        win = [j for j in range(i - TEMPORAL_WIN, i + TEMPORAL_WIN + 1)
               if 0 <= j < len(self.frames) and self.oy[j] == self.oy[i]]
        if len(win) < TEMPORAL_MIN:
            return self.raw(i)
        votes = sum(self.raw(j).astype(np.uint8) for j in win)
        out = votes >= TEMPORAL_MIN
        # Çizim düzeyi boşluk doldurma: animede bir çizim 2-6 kare sürer, ±TEMPORAL_WIN aynı çizimin
        # içinde kalır. Önceki ve sonraki FARKLI çizimde kapalı olan piksel burada da kapalı: A-B-A
        # dönüşümünde segmenter B'de bir parçayı yanındaki işaretsiz karaktere verince karartma yarım
        # saniyede bir gidip geliyordu (MHA S3E02 3:56, Deku el sallarken Uraraka ve arkadaki kişi)
        prev, nxt = self._other_drawing(i, -1), self._other_drawing(i, 1)
        if prev is not None and nxt is not None:
            out |= self.raw(prev) & self.raw(nxt)
        if self.bridge:
            side = lambda r: [j for j in r if 0 <= j < len(self.frames) and self.oy[j] == self.oy[i]]  # noqa: E731
            before, after = side(range(i - self.bridge, i)), side(range(i + 1, i + self.bridge + 1))
            if before and after:
                # "herhangi birinde" değil, iki yanda da karelerin en az BRIDGE_SHARE'inde kapalı: birleşim yürüyen
                # kişinin süpürdüğü alanı da kapatıyordu (GoT G3 Catelyn Ned'in yüzüne taştı, kullanıcı kisa_v6)
                cb = sum(self.raw(j).astype(np.uint8) for j in before)
                ca = sum(self.raw(j).astype(np.uint8) for j in after)
                out |= (cb >= BRIDGE_SHARE * len(before)) & (ca >= BRIDGE_SHARE * len(after))
        # Salınım: çekimde karartma aynı iki (ya da daha çok) şekil arasında tekrar tekrar gidip
        # geliyorsa (segmenter A çiziminde bir parçayı bu karaktere, B çiziminde yanındakine veriyor;
        # döngüsel el sallama) o şekillerin birleşimi karartılır (kullanıcı, 2026-11-15: "aynı kişi bi
        # üçgen bi kare sansür olup duruyorsa orda bi sıkıntı vardır"; MHA S3E02 3:56 Uraraka)
        src = self.frames[i].get("dup", i)
        extra = self._oscillation(self.shot[i]).get(src)
        if extra is not None:
            # Birleşim yüz çevresine leke taşımasın: segmenter saç kenarında kafa kutusunun dışına
            # kırpıntı bırakıyor, birleşim onu kalıcı yapıyordu (Haikyuu S4E9 17:27 Kanoka)
            extra = extra & ~self.raw(i)
            if extra.any():
                # Ek parça bu karede de segmenterin bulduğu bir kişinin üstünde olmalı: salınımda parça bir karede bu
                # karaktere, öbüründe yanındakine veriliyor (MHA S3E02 3:56 arkadaki kişi, kopuk ama tespitli).
                # Hiçbir kişiye düşmeyen parça kadrajdan çıkmış birinin izidir (About Time #3: sütun kenarında şerit)
                kisi = (self.masks(src) > 0) if self.frames[src].get("chars") else np.zeros(self.shape, bool)
                n_, lab_ = cv2.connectedComponents(extra.astype(np.uint8), connectivity=8)
                top = np.bincount(lab_.ravel(), minlength=n_)
                ust = np.bincount(lab_[kisi], minlength=n_)
                tut = np.nonzero(ust >= OSC_KISI * top)[0]
                extra = np.isin(lab_, tut[tut > 0])
            sx, sy = self.shape[1] / self.size[0], self.shape[0] / self.size[1]
            for c in self.frames[src].get("chars", []):
                for x1, y1, x2, y2 in c["heads"]:
                    pw, ph = (x2 - x1) * OSC_HEAD_PAD, (y2 - y1) * OSC_HEAD_PAD
                    extra[max(0, int((y1 - ph) * sy)):int((y2 + ph) * sy) + 1,
                          max(0, int((x1 - pw) * sx)):int((x2 + pw) * sx) + 1] = False
            out |= extra
        return _clean(out)   # oylama kenarda yeni seyrek pikseller bırakabiliyor

    def _oscillation(self, sh):
        """Çekim → {çizim kaynağı: eklenecek birleşim maskesi} (salınan şekil grupları için)."""
        if sh in self._osc:
            return self._osc[sh]
        if len(self._osc) > 4:
            self._osc.clear()
        a, b = self.shots[sh]
        srcs = [i for i in range(a, b + 1) if "dup" not in self.frames[i]]
        protos, labels = [], []
        for i in srcs:
            r = self.raw(i)[::4, ::4]
            k = -1
            if r.any():   # yalnız son birkaç şekle bakılır: salınım yereldir, uzun çekimde O(n²) olmasın
                k = next((n for n in range(len(protos) - 1, max(-1, len(protos) - 7), -1)
                          if _iou(r, protos[n]) >= OSC_SAME), None)
                if k is None:
                    protos.append(r)
                    k = len(protos) - 1
            labels.append(k)
        seq = [x for n, x in enumerate(labels) if n == 0 or x != labels[n - 1]]
        switches = defaultdict(int)
        for x, y in zip(seq, seq[1:]):
            if x >= 0 and y >= 0:
                switches[frozenset((x, y))] += 1
        parent = {}
        def root(x):
            while parent.get(x, x) != x:
                x = parent[x]
            return x
        # Yalnız iç içe şekiller: küçüğü büyüğün içinde (segmenter bir parçayı bazen veriyor bazen
        # vermiyor). Konuşma/baş sallama gibi gerçek döngüsel harekette her şeklin kendine ait kısmı
        # olur; birleşim karakterin öbür konumunu da karartıp saç/yüz kenarına leke bırakıyordu
        # (Haikyuu S4E9 17:27 Kanoka)
        def nested(x, y):
            p, q = protos[x], protos[y]
            small = min(p.sum(), q.sum())
            return small > 0 and (p & q).sum() / small >= OSC_NEST
        osc = {pr for pr, n in switches.items() if n >= OSC_SWITCHES and nested(*tuple(pr))}
        for pr in osc:
            x, y = tuple(pr)
            parent[root(x)] = root(y)
        members_of = {z for pr in osc for z in pr}
        out = {}
        groups = defaultdict(list)
        for i, k in zip(srcs, labels):
            if k in members_of:
                groups[root(k)].append((i, k))
        for members in groups.values():
            # Birleşim her şeklin çoğunluk maskesinden kurulur, karelerin ham maskesinden değil: "aynı şekil" IoU
            # toleransı kadrajdan çıkan küçük bir kişiyi de içeri alıyor, ham birleşim onu çekim sonuna kadar
            # taşıyordu (About Time #3 1 sn: kadın çıktıktan sonra 24 kare sütun kenarında siyah şerit)
            u = np.zeros(self.shape, bool)
            for k in {k for _, k in members}:
                fr_ = [i for i, k_ in members if k_ == k]
                u |= sum(self.raw(i).astype(np.uint16) for i in fr_) >= OSC_PAY * len(fr_)
            for i, _ in members:
                out[i] = u
        self._osc[sh] = out
        return out

    def _other_drawing(self, i, step):
        src = self.frames[i].get("dup", i)
        for j in range(i + step, i + step * (HOLD_MAX + 1), step):
            if not 0 <= j < len(self.frames) or self.oy[j] != self.oy[i]:
                return None
            if self.frames[j].get("dup", j) != src:
                return j
        return None


_ZAYIF = __import__("re").compile(r"^(freepik_x1|rating:|komsu)")
SEKANS_GUCLU = __import__("os").environ.get("KS_SEKANS_GUCLU", "1") == "1"   # A/B 35 film: kaçan −32, fazla −150 sn


def _guclu_cip(s: dict) -> bool:
    """Çok karede kesin çıplaklık: freepik_xN / nudenet_xN, N ≥ GUCLU_N ve skor ≥ GUCLU_SKOR."""
    for r in s["reasons"]:
        m = __import__("re").match(r"^(freepik|nudenet)_x(\d+):([\d.]+)", r)
        if m and int(m.group(2)) >= GUCLU_N and float(m.group(3)) >= GUCLU_SKOR:
            return True
    return False


def _kulup_sahneleri(analysis: dict, tohum: list[int]) -> list[tuple[int, int, int]]:
    """Kulüp tohum çekimlerinden renk sürekliliğiyle sahne aralıkları [(ilk kare, son kare, tohum sayısı)]."""
    import cv2
    fps, shots = analysis["fps"], analysis["shots"]
    cap = cv2.VideoCapture(analysis["source"])
    hist_: dict[int, np.ndarray] = {}

    def _h(i):
        if i not in hist_:
            b, e = shots[i]
            hs = []
            for f_ in (0.25, 0.5, 0.75):
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(b + f_ * (e - b)))
                ok, img = cap.read()
                if ok:
                    hsv = cv2.cvtColor(cv2.resize(img, (160, 90)), cv2.COLOR_BGR2HSV)
                    h_ = cv2.calcHist([hsv], [0, 1, 2], None, [12, 4, 4], [0, 180, 0, 256, 0, 256])
                    hs.append(cv2.normalize(h_, None).flatten())
            hist_[i] = np.mean(hs, 0).astype(np.float32) if hs else None
        return hist_[i]
    ref = [h for h in (_h(i) for i in tohum) if h is not None]
    if not ref:
        return []
    ref_ = np.mean(ref, 0).astype(np.float32)
    ts = lambda i: (shots[i][0] + shots[i][1]) / 2 / fps
    uzak = lambda i: min(abs(ts(i) - ts(t)) for t in tohum) > KULUP_MAX
    icinde = set(tohum)
    for yon in (1, -1):
        for t in tohum:
            i, kotu, son_iyi = t + yon, 0, t
            while 0 <= i < len(shots) and kotu < KULUP_TOL and not uzak(i):
                h_ = _h(i)
                if h_ is not None and cv2.compareHist(ref_, h_, cv2.HISTCMP_BHATTACHARYYA) <= KULUP_RENK:
                    # aradaki ayrışık çekimler de sahnenin parçası (kulüpte tek tük farklı ışıklı çekim)
                    icinde.update(range(min(son_iyi, i), max(son_iyi, i) + 1))
                    son_iyi, kotu = i, 0
                else:
                    kotu += 1
                i += yon
    cap.release()
    out, sira = [], sorted(icinde)
    bas = son = sira[0]
    for i in sira[1:]:
        if i == son + 1:
            son = i
            continue
        out.append((shots[bas][0], shots[son][1], sum(bas <= t <= son for t in tohum)))
        bas = son = i
    out.append((shots[bas][0], shots[son][1], sum(bas <= t <= son for t in tohum)))
    return out


# Kısa kare tohumu: KISA_TOHUM sn'den kısa ve yalnız kare sınıflandırıcısına (kare_nude/nude/nipples/topless...) dayanan atlama
# köprü ucu olamaz. Cyberpunk Edgerunners S02E08 4:34: 0.6 sn pembe hologram (kare_nude 0.90) + sarılma (kiss) arasında 73 sn
# kavga/sokak karma köprüsüyle atlanıyordu (kullanıcı bildirdi, 12 Ara). 0: kapalı.
KISA_TOHUM = float(__import__("os").environ.get("KS_KISA_TOHUM", "1.0"))   # A/B 37 film: kaçan/fazla değişmedi
_KARE_SEBEP = __import__("re").compile(r"^(sahipsiz:)?(kare_nude|nude|nipples|topless|bottomless|completely_nude|nudenet(_x\d+)?):")


def _zayif_tohum(s: dict) -> bool:
    """Köprü (sekans/karma) ucu olamayacak atlama: dayanağı yalnız tek karelik freepik isabeti, sınıflandırıcı puanı
    ya da komşu çekim. Clockwork Orange Ludovico dayak görüntüleri (kan → rating explicit, freepik_x1) 47 sn köprü
    kuruyordu (2026-11-30)."""
    if KISA_TOHUM > 0 and s["end"] - s["start"] < KISA_TOHUM and s["reasons"] and all(_KARE_SEBEP.match(r) for r in s["reasons"]):
        return True
    return SEKANS_GUCLU and all(_ZAYIF.match(r) for r in s["reasons"])


def _dup_dist(a: np.ndarray, b: np.ndarray) -> float:
    """İki küçük gri kare arasındaki fark; genel kayma telafi edilerek (kamera kaydırması)."""
    d = float(np.abs(a - b).mean())
    sh = _phase_shift(a, b)
    if sh is not None:
        moved = cv2.warpAffine(a, np.float32([[1, 0, sh[0]], [0, 1, sh[1]]]), a.shape[::-1],
                               borderMode=cv2.BORDER_REPLICATE)
        d = min(d, float(np.abs(moved - b).mean()))
    return d


def _redirect_dups(analysis: dict, work: Path) -> None:
    """Kopya kareyi içerikçe en yakın gerçek kareye bağlar (analysis["frames"] yerinde değişir).
    Analiz kareyi bir öncekiyle karşılaştırıp kopya sayıyor; yavaş değişim (karakterler yavaşça beliriyor,
    uzun yavaş kaydırma) zincir boyunca birikip ilk kaynaktan çok uzaklaşıyor. Haikyuu S4E9 0:04 fansub
    kartında 88-159 kareleri boş 87'ye bağlıydı, kızlar karartılmadı; 17:52 kaydırmada maske geride kaldı.
    Zincirdeki her kare önceki kaynak ile sonraki gerçek kareden (aynı çekimde) hangisine yakınsa ona bağlanır.
    Sonuç bölüm klasöründe önbelleklenir (video bir kez küçük gri okunur)."""
    frames = analysis["frames"]
    if not any("dup" in f for f in frames):
        return
    cache = work / "dup_yon.json"
    key = (work / "analysis.json").stat().st_mtime
    remap = None
    if cache.exists():
        c = json.loads(cache.read_text())
        if c.get("key") == key and c.get("v") == DUP_REDIRECT_V:
            remap = {int(k): v for k, v in c["remap"].items()}
    if remap is None:
        shot = np.zeros(len(frames), int)
        for n, (a, b) in enumerate(analysis["shots"]):
            shot[a:b + 1] = n
        nxt = np.full(len(frames), -1)
        j = -1
        for i in range(len(frames) - 1, -1, -1):
            nxt[i] = j
            if "dup" not in frames[i]:
                j = i
        need = set()
        for i, f in enumerate(frames):
            if "dup" in f and nxt[i] >= 0 and shot[nxt[i]] == shot[i]:
                need |= {i, f["dup"], int(nxt[i])}
        W = MOTION_W
        H = max(1, round(analysis["height"] * W / analysis["width"]))
        proc = subprocess.Popen(["ffmpeg", "-v", "error", "-i", analysis["source"], "-map", "0:v:0",
                                 "-vf", f"scale={W}:{H}:flags=area,format=gray", "-f", "rawvideo", "-"],
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        gray, i = {}, 0
        while i <= max(need, default=-1):
            buf = proc.stdout.read(W * H)
            if len(buf) < W * H:
                break
            if i in need:
                gray[i] = np.frombuffer(buf, np.uint8).reshape(H, W).astype(np.float32)
            i += 1
        proc.kill()
        proc.wait()
        remap = {}
        for i, f in enumerate(frames):
            n_ = int(nxt[i])
            if "dup" not in f or n_ < 0 or shot[n_] != shot[i] or not {i, f["dup"], n_} <= gray.keys():
                continue
            if _dup_dist(gray[n_], gray[i]) < DUP_REDIRECT_GAIN * _dup_dist(gray[f["dup"]], gray[i]):
                remap[i] = n_
        cache.write_text(json.dumps({"key": key, "v": DUP_REDIRECT_V, "remap": remap}))
    for i, n_ in remap.items():
        frames[i]["dup"] = n_


SOFT_FOCUS_REASONS = BIG_FOCUS | {"gogus", "gogus_yakin", "large_breasts", "huge_breasts", "cleavage", "sideboob",
                                  "underboob", "boob", "sideb"}
# Avret şeridi varsayılan açık seviyeler (yalnız gerçek mod; kullanıcı 2026-11-27: "bacaklar sansürlenmeli, ister erkek
# ister kadın olsun")
AVRET_LEVELS = ("kadin", "kati")
SOFT_EDGES = True     # karartma kenarı yumuşatılır (render.soften); kullanıcı 2026-11-24: "tayt gibi oluyor"
DUP_REDIRECT_V = 2
FACE_HOLD = 12        # kare: izde bulunan yüz, dedektör kaçırsa da bu kadar açık tutulur
FACE_HOLD_IOU = 0.5   # ...kafa kutusu o kareyle bu kadar örtüşüyorsa
FACE_MISS_HOLD = 0   # kapalı: yüzü kaçıran en sık neden örtülme; eski maske önüne geçen kişiyi (kadının saçını) açıyordu
FACE_MIN_FILL = 0.15  # yüz maskesi kutusunun bu oranından azsa açılmaz: arkasını dönen kafada yanak/kulak kırıntısı
FACE_PARSE_HOLD = True   # yüz kutusu yerindeyken çöken bölütleme maskesi yerine son sağlamı (2026-11-28, Allied titreme)
FACE_HULL = True         # yüz bölütlemesi en büyük parça + dışbükey kabuk (kullanıcı 2026-11-30: yüzde "harita"
                         # deseni ve titreme, #2/#16/#19/#21/#23/#25: gölge/sakal/el maskede delik bırakıyordu)
FACE_DELIK = __import__("os").environ.get("KS_FACE_DELIK", "1") == "1"  # yüzün içindeki ada delikleri doldurulur (kullanıcı
                         # 2026-11-30 sabah: "harita" titremesi; bölütleme burun/göz gölgesini kare kare saç/kulak sanıyor,
                         # #19 27 sn). Kenara bağlı saç (perçem, yandan düşen tutam) kapalı kalır.
YUZ_SAHIP = __import__("os").environ.get("KS_YUZ_SAHIP", "1") == "1"
BANT_KAFA = __import__("os").environ.get("KS_BANT_KAFA", "1") == "1"   # erkek bandı yüzün kafa kutusunda açılır
ERKEK_BANT = __import__("os").environ.get("KS_ERKEK_BANT", "1") == "1"
ERKEK_NUDE = 0.7
ERKEK_BANT_ETIKET = {"male_underwear", "underwear_only", "fundoshi", "loincloth", "swim_briefs", "male_swimwear",
                     "swim_trunks", "short_shorts", "towel", "naked_towel"}
FACE_OY = int(__import__("os").environ.get("KS_FACE_OY", "5"))  # yüz şekli son N karenin çoğunluğu (1 = kapalı)
KISISIZ = __import__("os").environ.get("KS_KISISIZ", "1") == "1"   # kişisiz ten kutuları (gercek/kisisiz.py), avret seviyelerinde
SAHIPSIZ = __import__("os").environ.get("KS_SAHIPSIZ", "0") == "1"   # maskesiz kadın yüzü → beden bölgesi (sahipsiz_at).
# VARSAYILAN KAPALI: set kliplerinde 1 sn örneklemede 9 tetik, 1 gerçek (Amadeus #13 çiçekli kadın), 8 yanlış (Argo maskeleri,
# duvar kâğıdı, sancak, bulanık leke) → boş arka planda kara dikdörtgen. Açmadan önce yüz doğrulaması (kişi/ten) gerek.
SAHIPSIZ_MIN_PX, SAHIPSIZ_KADIN, SAHIPSIZ_ETIKET, SAHIPSIZ_TUT = 16, 0.3, 0.5, 6   # etiket: yüz kutusunun komşulara düşen payı (#13: 0.37)
SAHIPSIZ_EN, SAHIPSIZ_BOY = 1.6, 7.0   # yüz genişliği/yüksekliği katı: beden dikdörtgeni
YUZ_CEKIRDEK = float(__import__("os").environ.get("KS_YUZ_CEKIRDEK", "0.12"))
PROFIL_GOZ = float(__import__("os").environ.get("KS_PROFIL_GOZ", "0.12"))  # 0 = kapalı; set'te 0.12+burun ≈ yüzlerin %15'i
BAS_PAY = float(__import__("os").environ.get("KS_BAS_PAY", "0.12"))   # baş çevresi dışa genişleme (0 = kapalı)
PENCERE_KISI = __import__("os").environ.get("KS_PENCERE_KISI", "1") == "1"   # yüz penceresi kişi pikselleriyle sınırlı
PROFIL_MUAF = __import__("os").environ.get("KS_PROFIL_MUAF", "0") == "1"   # profilde saç çıkarma muafiyeti (eski)
PROFIL_OVAL = float(__import__("os").environ.get("KS_PROFIL_OVAL", "1.0"))  # 0 = kapalı; elips ölçeği
SAC_MUAF_TUT = int(__import__("os").environ.get("KS_SAC_MUAF_TUT", "12"))   # 0 = kapalı
PROFIL_BURUN = 0.5   # burnun göz aralığı dışına taşması (göz aralığı katı); #25 profilleri ≥0.98  # kutu genişliği payı; 0 = kapalı
# 30 → 0 (11 Ara): karanlık yüzde saç çıkarmama muafiyeti kapalı. Yüz çekirdeği göz/burun/ağzı zaten açık tutuyor; muafken
# kâkül ve şakak saçı saniyelerce açıktı (BB E03 15:28, E05 6:12). 11 karanlık klip (#19 dahil): titreme farkı ≤ 0.008.
SAC_KARANLIK = float(__import__("os").environ.get("KS_SAC_KARANLIK", "0"))
FACE_HOLD_SAC = 0.3      # taşınacak maskenin bu payı şimdiki karede saç etiketliyse tutulmaz
FACE_PARSE_DROP = 0.5    # maske alanı son sağlamın bu payının altına düşerse "çöktü"
                      # yanıp sönüyordu (Mentalist 0:31; 0:30-0:32'de yüzlerin %15'i bu durumda)
                      # (Mentalist 0:31 kalabalık: yüz bir kare bulunup bir kare bulunmuyordu, yüz yanıp sönüyordu)
DUP_REDIRECT_GAIN = 0.9   # sonraki kare belirgin biçimde daha yakın olmalı (eşitlikte önceki kaynak kalır)


MOTION_W = 256          # kayma tahmini çözünürlüğü (genişlik)
MOTION_MIN_RESP = 0.2   # faz korelasyonu güveni: altında kayma uygulanmaz (sahne içi hareket, belirsiz)
MOTION_MIN_PX = 0.5     # tahmin çözünürlüğünde en küçük kayma
MOTION_GAIN = 0.8       # kaydırılmış kaynak, kaydırılmamışa göre en az %20 daha iyi oturmalı
MOTION_PART_MIN = 40    # tahmin çözünürlüğünde parça başına kayma ölçülecek en küçük alan (piksel)
MOTION_PART_PAD = 0.2   # parça kutusuna eklenen pay (hareketin kendisi kutunun dışına taşabilir)


def _skor(r: str) -> float:
    try:
        return float(r.rsplit(":", 1)[1])
    except (IndexError, ValueError):
        return 1.0


def _delik_doldur(m: np.ndarray) -> np.ndarray:
    """Maskenin dışarıdan erişilemeyen kapalı alanlarını (iç delikleri) doldurur."""
    if not m.any():
        return m
    ys, xs = np.nonzero(m)
    y0, x0, y1, x1 = ys.min(), xs.min(), ys.max() + 1, xs.max() + 1
    sub = np.pad(m[y0:y1, x0:x1].astype(np.uint8), 1)
    ff = sub.copy()
    cv2.floodFill(ff, np.zeros((ff.shape[0] + 2, ff.shape[1] + 2), np.uint8), (0, 0), 2)
    out = m.copy()
    out[y0:y1, x0:x1] |= (ff[1:-1, 1:-1] == 0)
    return out


def _yuz_kabuk(m: np.ndarray) -> np.ndarray:
    """Yüz bölütleme maskesi → en büyük bağlı parçanın dışbükey kabuğu (delikler, girintiler dolar)."""
    if not m.any():
        return m
    ys, xs = np.nonzero(m)
    y0, x0 = ys.min(), xs.min()
    sub = m[y0:ys.max() + 1, x0:xs.max() + 1].astype(np.uint8)
    n, lab, st, _ = cv2.connectedComponentsWithStats(sub, connectivity=8)
    if n <= 1:
        return m
    k = 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))
    cs, _ = cv2.findContours((lab == k).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = np.zeros(m.shape, np.uint8)
    cv2.fillPoly(out, [cv2.convexHull(np.vstack(cs)) + np.array([x0, y0])], 1)
    return out.astype(bool)


def _motion_gray(img: np.ndarray) -> np.ndarray:
    h, w = img.shape[:2]
    g = cv2.cvtColor(cv2.resize(img, (MOTION_W, max(1, round(h * MOTION_W / w))), interpolation=cv2.INTER_AREA),
                     cv2.COLOR_BGR2GRAY)
    return g.astype(np.float32)


MOVE_COVER = False    # kapalı: üst üste binen karakterlerde komşuyu da karartıyordu (MHA S6E5 12:29 Bakugo)
MOVE_DIFF = 25        # gri seviye farkı (0-255): bu kadar değişen piksel "kımıldamış"
MOVE_RING = 0.1       # değişim parçası karartmanın bu kadar (boyun oranı) yakınında başlamalı
MOVE_REACH = 0.6      # eklenen değişim karartmadan en çok boyun bu oranı kadar uzanır
MOVE_MAX_SHARE = 0.3  # yakın halkanın bundan fazlası değiştiyse genel hareket sayılır, ekleme yapılmaz


def _cover_moved(region: np.ndarray, ref: np.ndarray, cur: np.ndarray) -> np.ndarray:
    """Kopya karede karakter kımıldadıysa (arka plan sabit, yalnız o bölge değişiyor) kaynak maskesi geride kalır
    (MHA S3E02 13:13 Pixie-Bob koşarken 5 karenin 4'ü kopya sayılmış). Karartmaya bitişik (yakın halkada başlayan)
    değişim parçaları eklenir; başka karakterlerin kımıldaması (bitişik değil) ve genel hareket eklenmez."""
    if not region.any():
        return region
    H, W = region.shape
    diff = (np.abs(cur - ref) > MOVE_DIFF).astype(np.uint8)
    if not diff.any():
        return region
    h, w = diff.shape
    reg = cv2.resize(region.astype(np.uint8), (w, h), interpolation=cv2.INTER_AREA) > 0
    ys, xs = np.nonzero(reg)
    if not len(ys):
        return region
    size = max(ys.max() - ys.min(), xs.max() - xs.min()) + 1
    k = max(3, int(size * MOVE_RING) | 1)
    ring = cv2.dilate(reg.astype(np.uint8), np.ones((k, k), np.uint8)).astype(bool)
    if diff[ring].mean() > MOVE_MAX_SHARE:      # karartmanın çevresi baştan sona değişiyor: kamera hareketi
        return region
    n, lab, stats, _ = cv2.connectedComponentsWithStats(diff, connectivity=8)
    touch = np.unique(lab[ring & (diff > 0)])
    touch = touch[touch > 0]
    if not len(touch):
        return region
    add = np.isin(lab, touch) & ring_limit(reg, size)
    add = cv2.dilate(add.astype(np.uint8), np.ones((3, 3), np.uint8))
    return region | cv2.resize(add, (W, H), interpolation=cv2.INTER_NEAREST).astype(bool)


def ring_limit(reg: np.ndarray, size: int) -> np.ndarray:
    """Eklenecek değişim karartmadan en çok karakter boyunun MOVE_REACH katı kadar uzağa gidebilir."""
    k = max(3, int(size * MOVE_REACH) | 1)
    return cv2.dilate(reg.astype(np.uint8), np.ones((k, k), np.uint8)).astype(bool)


def _phase_shift(ref: np.ndarray, cur: np.ndarray) -> tuple[float, float] | None:
    """ref → cur kayması; güvensizse ya da kaydırılmış ref cur'a daha iyi oturmuyorsa None."""
    if min(ref.shape) < 8:
        return None
    win = cv2.createHanningWindow(ref.shape[::-1], cv2.CV_32F)
    # Kopya şart: phaseCorrelate pencereyi girdinin üstüne yazıyor. Kopya zincirinde aynı kaynak gri kare her karede
    # yeniden kullanılınca ilk kareden sonra bozuk referansla ölçülüyor, maske kaydırmada geride kalıyordu
    # (Haikyuu S4E9 17:52, CSM E5 7:48 Makima)
    (dx, dy), resp = cv2.phaseCorrelate(ref.copy(), cur.copy(), win)
    if resp < MOTION_MIN_RESP or max(abs(dx), abs(dy)) < MOTION_MIN_PX:
        return None
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    moved = cv2.warpAffine(ref, m, ref.shape[::-1], borderMode=cv2.BORDER_REPLICATE)
    if np.abs(moved - cur).mean() > MOTION_GAIN * np.abs(ref - cur).mean():
        return None
    return dx, dy


def _translate(mask: np.ndarray, dx: float, dy: float) -> np.ndarray:
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    return cv2.warpAffine(mask.astype(np.uint8), m, mask.shape[::-1], flags=cv2.INTER_NEAREST).astype(bool)


def _shift_mask(region: np.ndarray, ref: np.ndarray, cur: np.ndarray) -> np.ndarray:
    """Kopya kare maskesini kaynağından bu kareye taşır. Önce genel (kamera) kayma, sonra karartılan her parçanın
    kendi çevresindeki kayma: kopya zincirinde kamera sabitken karakter yürüyebiliyor (Haikyuu S4E9 Kanoka
    kareye kayarak giriyor, maske ilk konumda kalıp yüzün yarısını kapatıyordu)."""
    k = region.shape[1] / ref.shape[1]
    g = _phase_shift(ref, cur)
    if g is not None:
        region = _translate(region, g[0] * k, g[1] * k)
        ref = cv2.warpAffine(ref, np.float32([[1, 0, g[0]], [0, 1, g[1]]]), ref.shape[::-1],
                             borderMode=cv2.BORDER_REPLICATE)
    small = cv2.resize(region.astype(np.uint8), ref.shape[::-1], interpolation=cv2.INTER_NEAREST)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(small, connectivity=8)
    if n <= 1:
        return region
    out = region.copy()
    big = cv2.resize(lab.astype(np.int32).astype(np.float32), region.shape[::-1], interpolation=cv2.INTER_NEAREST).astype(int)
    H, W = ref.shape
    for c in range(1, n):
        x, y, w_, h_, area = stats[c]
        if area < MOTION_PART_MIN:
            continue
        px, py = int(w_ * MOTION_PART_PAD) + 4, int(h_ * MOTION_PART_PAD) + 4
        x0, y0, x1, y1 = max(0, x - px), max(0, y - py), min(W, x + w_ + px), min(H, y + h_ + py)
        sh = _phase_shift(ref[y0:y1, x0:x1], cur[y0:y1, x0:x1])
        if sh is None:
            continue
        part = big == c
        out &= ~part
        out |= _translate(part, sh[0] * k, sh[1] * k)
    return out


def _audio_streams(src: str) -> list[str]:
    """Ses akışlarının dilleri (sırayla); dil etiketi yoksa 'und'."""
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                        "stream=index:stream_tags=language", "-of", "json", src], capture_output=True, text=True)
    try:
        return [st.get("tags", {}).get("language", "und") for st in json.loads(r.stdout).get("streams", [])]
    except json.JSONDecodeError:
        return []


_RENDER_MEMO: dict = {}


def _karar_sonrasi(analysis: dict, decision: dict, work: Path) -> None:
    """decide ile kare planı arasındaki adımlar (yerinde). Yeni adım buraya eklenir: render ve araçlar aynı veriyi görür."""
    _redirect_dups(analysis, work)
    _absorb_fragments(analysis, decision["flagged_tracks"], work)
    _kimlik_kaymasi(analysis, decision["flagged_tracks"], _Masks(work))


def render_verisi(work: str | Path, level_name: str = "kadin") -> tuple[dict, dict]:
    """(analysis, decision): render'ın kare planı kurarken gördüğü hâl. Ölçüm araçları ve kural denemeleri BUNU kullanır;
    ham analysis.json + decision_<seviye>.json aynı şey değildir (decide izleri böler, örnek cinsiyetlerini değiştirir;
    9 Ara kimlik kayması kuralı bu yüzden render'da hiç tetiklenmediği hâlde "çalışıyor" göründü)."""
    work = Path(work)
    analysis = json.loads((work / "analysis.json").read_text())
    ccip = work / "ccip.npy"
    decision = decide(analysis, level_name, np.load(ccip) if ccip.exists() else None, work)
    _karar_sonrasi(analysis, decision, work)
    return analysis, decision


PARCALI = __import__("os").environ.get("KS_PARCALI", "1") == "1"
PARCA_KARE = 6000   # ~4 dk kaynak; sınır çekim başında


class _ParcaYazici:
    """Tam bölüm render'ı parça parça kodlanır (WORK/parca_<seviye>/NNNN.mkv + NNNN.json): süreç yarıda ölürse
    (9 Ara BB E05 render'ı OOM ile son adımda öldü, 2 saat boşa) bitmiş parçalar yeniden işlenmez, okunmadan geçilir.
    Anahtar (karar, analiz, kod, KS_* ortamı, kodlama ayarları) değişince klasör sıfırlanır. Sınırlar çekim başında ve
    döngü durumu (mot_ref) her parça başında sıfırlanır: kesintisiz ve devam eden render aynı kareleri üretir.
    Arayüz Popen gibi (stdin.write / stdin.close / wait): wait() parçaları ses ile birleştirir."""

    def __init__(self, dizin: Path, anahtar: list, shots: list, toplam: int, vgir: list, vkod: list, son: list):
        self.dizin, self.vgir, self.vkod, self.son = dizin, vgir, vkod, son
        k = dizin / "anahtar.json"
        if dizin.exists() and (not k.exists() or json.loads(k.read_text()) != anahtar):
            shutil.rmtree(dizin)
        dizin.mkdir(exist_ok=True)
        k.write_text(json.dumps(anahtar))
        bas = [0]
        for a, _ in shots:
            if a - bas[-1] >= PARCA_KARE:
                bas.append(a)
        self.bas = {b: (n, (bas + [toplam])[n + 1]) for n, b in enumerate(bas)}
        self.no, self.proc, self.n = -1, None, 0
        self.stdin = self
        self.devam = sum((dizin / f"{n:04d}.json").exists() for n in range(len(bas)))

    def _ad(self, no: int, uz: str) -> Path:
        return self.dizin / f"{no:04d}{uz}"

    def sinir(self, i: int):
        """i yeni bir parçanın ilk karesiyse öncekini kapatır; parça bitmişse (yazılan kare, bitiş) döner,
        değilse (). Sınır değilse None."""
        if i not in self.bas or self.bas[i][0] == self.no:
            return None
        self.close()
        no, bit = self.bas[i]
        self.no = no
        if self._ad(no, ".json").exists():
            return json.loads(self._ad(no, ".json").read_text())["n"], bit
        return ()

    def write(self, b: bytes) -> None:
        if self.proc is None:
            self.proc = subprocess.Popen(self.vgir + self.vkod + [str(self._ad(self.no, ".tmp.mkv"))], stdin=subprocess.PIPE)
        self.proc.stdin.write(b)
        self.n += 1

    def close(self) -> None:
        if self.no < 0 or self._ad(self.no, ".json").exists():
            return
        if self.proc is not None:
            self.proc.stdin.close()
            if self.proc.wait() != 0:
                raise RuntimeError(f"ffmpeg hata verdi (parça {self.no})")
            self._ad(self.no, ".tmp.mkv").rename(self._ad(self.no, ".mkv"))
        self._ad(self.no, ".json").write_text(json.dumps({"n": self.n}))
        self.proc, self.n = None, 0

    def wait(self) -> int:
        self.close()
        parcalar = sorted(self.dizin.glob("[0-9][0-9][0-9][0-9].mkv"))
        if not parcalar:
            return 1
        liste = self.dizin / "liste.txt"
        liste.write_text("".join(f"file '{p.name}'\n" for p in parcalar))
        rc = subprocess.call(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(liste)] + self.son)
        if rc == 0:
            shutil.rmtree(self.dizin)
        return rc


def render_video(work: str | Path, level_name: str, out: str | Path, crf: int = 18, quiet: bool = False,
                 propagate: bool = True, temporal: bool = True, only: list | None = None,
                 hardsub: str = "auto", avret: bool | None = None, encoder: str = "x264",
                 analysis: dict | None = None, decision: dict | None = None) -> dict:
    """only: [(ilk kare, son kare), ...] verilirse yalnız bu aralıklar yazılır (odak render; kararlar yine
    tüm bölümün analizinden çıkar, kimlik yayması gibi bölüm bağlamı korunur).
    avret: göbek-diz şeridi (gercek/avret.py). None: gerçek modda AVRET_LEVELS seviyelerinde açık, anime'de kapalı."""
    work, out = Path(work), Path(out)
    # Aynı süreçte aynı bölümün ikinci render'ı (odak: bölüm başına birçok sahne) kararı, parça birleştirmeyi
    # ve kare planını yeniden hesaplamaz: sahne başına ~15 sn saf Python tekrarlanıyordu
    _zam = (lambda ad, _t=[time.time()]: print(f"  [zaman] {ad}: {time.time() - _t[0]:.1f} sn", file=sys.stderr)) \
        if __import__("os").environ.get("KS_ZAMANLA") == "1" else (lambda ad: None)  # KS_ZAMANLA=1: adım süreleri (render başından birikimli)
    # analysis + decision verilirse (canlı mod, kolaysansur/canli.py: zamana bağlı karar) karar burada verilmez
    memo_key = (str(work.resolve()), level_name, (work / "analysis.json").stat().st_mtime,
                id(decision) if decision is not None else None)
    memo = _RENDER_MEMO.get(memo_key)
    if memo is None and decision is not None:
        _RENDER_MEMO.clear()
    elif memo is None:
        _RENDER_MEMO.clear()
        analysis = json.loads((work / "analysis.json").read_text())
        ccip_path = work / "ccip.npy"
        decision = decide(analysis, level_name, np.load(ccip_path) if ccip_path.exists() else None, work)
    else:
        analysis, decision, plan = memo
    (work / f"decision_{level_name}.json").write_text(json.dumps(decision, ensure_ascii=False, indent=1))
    (work / f"censors_{level_name}.json").write_text(
        json.dumps(to_guvenli_izle(decision), ensure_ascii=False, indent=1))

    _zam("analiz+karar+plan")
    src, fps = analysis["source"], analysis["fps"]
    w, h = analysis["width"], analysis["height"]
    skip = np.zeros(analysis["frames_total"], bool)
    blur = np.zeros_like(skip)
    for s in decision["scenes"]:
        a = max(0, int(s["start"] * fps))
        b = min(len(skip), int(np.ceil(s["end"] * fps)))
        (skip if s["action"] == "skip" else blur)[a:b] = True
    # Anlatım kartı (KS_ANLATIM=1): atlanan aralığın başı kart, ses kısık (kolaysansur/anlatim.py)
    kart_ = np.full(len(skip), -1, int); kart_metin = []
    if __import__("os").environ.get("KS_ANLATIM") == "1":
        from . import anlatim as _anl
        for ka_, kb_, km_ in _anl.kartlar(work):
            a_, b_ = max(0, int(ka_ * fps)), min(len(skip), int(np.ceil(kb_ * fps)))
            if b_ > a_ and skip[a_:b_].all():
                kart_[a_:b_] = len(kart_metin); kart_metin.append(km_); skip[a_:b_] = False
    if __import__("os").environ.get("KS_ATLAMASIZ") == "1":
        # İnceleme: atlanacak sahne de karartılmış hâliyle çıksın (karar videoları, kullanıcı karartmayı değerlendirir)
        skip[:] = False
    shots_keep = None
    if only:
        keep = np.zeros_like(skip)
        for a_, b_ in only:
            keep[a_:b_ + 1] = True
        skip |= ~keep
        shots_keep = {n_ for n_, (a_, b_) in enumerate(analysis["shots"]) if keep[a_:b_ + 1].any()}
    if memo is None:
        _karar_sonrasi(analysis, decision, work)
        (work / f"decision_{level_name}.json").write_text(json.dumps(decision, ensure_ascii=False, indent=1))
        plan = _frame_plan(analysis, decision["flagged_tracks"], work)
        _RENDER_MEMO[memo_key] = (analysis, decision, plan)
    flagged = decision["flagged_tracks"]
    fill = {}
    if propagate:  # maske yayma ile doldurma (kolaysansur/stabilize.py)
        from .stabilize import cached_fill
        fill = cached_fill(analysis, decision["flagged_tracks"], _Masks(work), work, level_name, quiet, shots_keep)

    if ORTU_TAMAMLA:
        fill = _ortu_onbellek(analysis, flagged, work, fill)
    _zam("yayma")
    # Ses: atlanan aralıklar kesilir, mute aralıkları kısılır
    def spans(flags):
        out_, start = [], None
        for i, f in enumerate(list(flags) + [False]):
            if f and start is None:
                start = i
            elif not f and start is not None:
                out_.append((start / fps, i / fps))
                start = None
        return out_
    skip_spans = spans(skip)
    mute_flags = np.zeros_like(skip)
    for s in decision["scenes"]:
        if s["action"] != "skip" and s["mute"]:
            mute_flags[max(0, int(s["start"] * fps)):int(np.ceil(s["end"] * fps))] = True
    mute_flags |= kart_ >= 0
    mute_spans = spans(mute_flags)

    vgir = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}",
            "-r", f"{fps}", "-i", "-"]
    cmd = []   # ses girişi ve eşlemeleri (görüntü 0. giriş: ham kare borusu ya da parça listesi)
    langs = _audio_streams(src)
    if langs:
        # Tüm ses akışları dil etiketleriyle taşınır, Japonca varsa varsayılan o olur (BD paketlerinde
        # ilk akış çoğu zaman İngilizce dublaj; MHA S1 AnimeRG)
        cmd += ["-i", src]
        filt = []
        if mute_spans:
            expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in mute_spans)
            filt.append(f"volume=enable='{expr}':volume=0")
        if skip_spans:
            expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in skip_spans)
            filt += [f"aselect='not({expr})'", "asetpts=N/SR/TB"]
        order = sorted(range(len(langs)), key=lambda i: langs[i] != "jpn")
        cmd += ["-map", "0:v"]
        if filt:
            cmd += ["-filter_complex", ";".join(f"[1:a:{i}]{','.join(filt)}[a{i}]" for i in order)]
            for i in order:
                cmd += ["-map", f"[a{i}]"]
        else:
            for i in order:
                cmd += ["-map", f"1:a:{i}"]
        for n, i in enumerate(order):
            cmd += [f"-metadata:s:a:{n}", f"language={langs[i]}"]
        cmd += ["-disposition:a:0", "default", "-c:a", "aac", "-b:a", "192k"]
    ses, cmd = cmd, []
    if encoder == "nvenc":
        # Donanım kodlayıcı (RTX 20+): CPU'yu boşaltır, gerçek zamanlı yolun parçası (research/gercek-zamanli-2026-11-30.md
        # M6). Sabit kalite (cq ≈ crf + 1, x264 crf 18 ile görsel olarak yakın), p5 + hq.
        cmd += ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq", "-rc", "vbr", "-cq", str(crf + 1), "-b:v", "0",
                "-pix_fmt", "yuv420p"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-pix_fmt", "yuv420p"]
    vkod, hiz = cmd, []
    if Path(out).suffix.lower() in (".mp4", ".mov", ".m4v"):
        # moov başta: telefonda/sayfada akış (Range) için. Her araç ayrı faststart yapmak zorundaydı, unutulunca klip
        # açılmıyordu (inceleme-telefon; 2 Ara odak.py yapmıyordu)
        hiz = ["-movflags", "+faststart"]
    parca = None
    if PARCALI and not only:
        import hashlib
        import os as _os
        anahtar = [level_name, crf, encoder, hardsub, avret, propagate, temporal, w, h, PARCA_KARE,
                   hashlib.sha1(json.dumps(decision, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest(),
                   # Karar dışındaki girdiler: yazı kartları (metin + yer), atlama haritası, render'da okunan VLM cevapları
                   hashlib.sha1(json.dumps(kart_metin, ensure_ascii=False).encode() + kart_.tobytes() + skip.tobytes()).hexdigest(),
                   [[p_.name, hashlib.sha1(p_.read_bytes()).hexdigest()] for p_ in sorted([*work.glob("vlm*.json"), *work.glob("elle_*.json")])],
                   (work / "analysis.json").stat().st_mtime,
                   max(p_.stat().st_mtime for p_ in Path(__file__).parent.rglob("*.py")),
                   sorted((k_, v_) for k_, v_ in _os.environ.items() if k_.startswith("KS_"))]
        parca = proc = _ParcaYazici(work / f"parca_{level_name}", anahtar,
                                    # Parça ilk karesi normal yazılan kare olmalı: yazı kartının arka planı önceki
                                    # yazılan kare, devam eden render'da o kare yok (siyah çıkardı)
                                    [s_ for s_ in analysis["shots"] if not skip[s_[0]] and kart_[s_[0]] < 0],
                                    len(skip), vgir, vkod,
                                    ses + ["-c:v", "copy"] + hiz + [str(out)])
        if parca.devam and not quiet:
            print(f"  yarıda kalan render sürüyor: {parca.devam} parça hazır", file=sys.stderr)
    else:
        proc = subprocess.Popen(vgir + ses + vkod + hiz + [str(out)], stdin=subprocess.PIPE)

    cap = cv2.VideoCapture(src)
    masks = _Masks(work)
    frames_ = analysis["frames"]

    def heads_at(i):
        if not 0 <= i < len(frames_):
            return []
        f = frames_[frames_[i]["dup"]] if "dup" in frames_[i] else frames_[i]
        return [(hb, str(c["track"])) for c in f.get("chars", []) for hb in c["heads"]]

    shot_of = np.zeros(len(frames_), int)
    for n_, (a_, b_) in enumerate(analysis["shots"]):
        shot_of[a_:b_ + 1] = n_

    def frame_heads(i):
        """Karedeki tüm kafalar + dedektörün kaçırdığı kafa: aynı sahnede hem önceki hem sonraki
        ±HEAD_FILL karede aynı yerde (IoU ≥ 0.5) görülüp bu karede örtüşeni olmayan. İki yanda
        da görülme şartı: hızlı harekette eski kafa kutusu bedenin üstüne düşüp orayı açmasın."""
        hs = list(heads_at(i))
        side = lambda rng: [hb for j in rng if 0 <= j < len(frames_) and shot_of[j] == shot_of[i]  # noqa: E731
                            for hb in heads_at(j)]
        before = side(range(i - HEAD_FILL, i))
        after = side(range(i + 1, i + HEAD_FILL + 1))
        for hb, t in before:
            if any(_box_iou(hb, o) >= 0.5 for o, _ in after) and all(_box_iou(hb, o) < 0.3 for o, _ in hs):
                hs.append((hb, t))
        return hs

    live_cache = {}

    def live_heads(i, img):
        """Eski analizlerde zayıf izli karelerin kafası kaydedilmemişti (analiz kafa aramıyordu):
        yalnız zayıf izi olup hiç kafası olmayan karelerde kafa dedektörü render sırasında çalışır."""
        src_ = frames_[i].get("dup", i)
        chars_ = frames_[src_].get("chars", [])
        if (not any(c.get("weak") for c in chars_) or any(c["heads"] for c in chars_)
                or any(c.get("body_focus") for c in chars_)):
            return []
        if src_ not in live_cache:
            from PIL import Image
            live_cache.clear()
            live_cache[src_] = _mod.of(analysis).heads(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
        return live_cache[src_]

    face_cache = {}
    sac_cache = {}   # kaynak kare → o karedeki tüm yüz kutularının saç maskesi birleşimi
    face_hold = {}   # iz → [(kaynak kare, kafa kutusu, açılan dikdörtgenin kutuya göre konumu)]

    def face_open(box, src_i, img, t_):
        """İşaretli karakterin kafa kutusundan açılacak alan (bool maske, kare boyu). Kafa istisnası doğrulanmış
        kafayı açar, kutuyu değil: kutu saçla birlikte göğsü (MHA S6E5 0:22) ya da dev yakın planda popoyu
        (S1E1 5:36) içine alıyordu.
          - Kutuda yüz bulunursa yalnız yüz (alın payıyla).
          - Bulunmazsa kafa doğrulanmışsa (izin en yakın örneğinde booru teşhir kutusu kafa kutusuyla örtüşmüyor,
            beden odağı düşük) kutunun üst kısmına iç teğet elips: profil/eğik yüz kararmaz, köşedeki omuz
            ve göğüs kapalı kalır.
          - Doğrulanamazsa açılmaz."""
        x1, y1, x2, y2 = box
        if src_i not in face_cache:
            from PIL import Image
            face_cache.clear()
            face_cache[src_i] = _mod.of(analysis).faces(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)))
        m = np.zeros((h, w), np.uint8)
        found = False
        for fx1, fy1, fx2, fy2 in face_cache[src_i]:
            cx, cy = (fx1 + fx2) / 2, (fy1 + fy2) / 2
            # Yüz kafa kutusuna aitse açılır: merkezi içinde ya da kutusunun yeterli kısmı içinde. Yakın planda
            # kafa kutusu kareden kareye oynuyor, merkez dışarı taşınca yüzün yarısı kararıyordu (Haikyuu S4E9 Kanoka)
            if (x1 <= cx <= x2 and y1 <= cy <= y2) or _overlap_box((fx1, fy1, fx2, fy2), box) >= FACE_IN_HEAD:
                fw, fh = fx2 - fx1, fy2 - fy1
                # Saç ve kulak da açılır: kafa kutusunun yüzün alt sınırına kadarki kısmı. Göğüs yüzün altında
                # kaldığından kapalı kalır (yalnız yüz kutusu açılınca yakın planda saç kararıp yüz yarım görünüyordu)
                r = (max(min(fx1 - FACE_PAD_X * fw, x1), 0), y1,
                     max(fx2 + FACE_PAD_X * fw, x2), min(fy2 + FACE_PAD_DOWN * fh, y2))
                cv2.rectangle(m, (int(r[0]), int(r[1])), (int(r[2]), int(r[3])), 1, -1)
                found = True
                if t_ is not None:
                    bw, bh = max(x2 - x1, 1), max(y2 - y1, 1)
                    face_hold.setdefault(t_, []).append(
                        (src_i, box, ((r[0] - x1) / bw, (r[1] - y1) / bh, (r[2] - x1) / bw, (r[3] - y1) / bh)))
        if t_ in face_hold:
            # Yüz kutusunun boyu kareden kareye oynuyor (saç bir girip bir çıkıyor), dedektör ara ara hiç bulamıyor:
            # yüz yanıp sönüyordu (MHA S1E1 6:58 sınıfta gözlüklü kız). Bu izde son FACE_HOLD karede açılan
            # alanların birleşimi, kafa kutusu aynı yerdeyse kutuya göre aynı konumda açılır.
            face_hold[t_] = [e for e in face_hold[t_] if abs(src_i - e[0]) <= FACE_HOLD]
            bw, bh = x2 - x1, y2 - y1
            for f0, b0, rel in face_hold[t_]:
                if _box_iou(b0, box) >= FACE_HOLD_IOU:
                    cv2.rectangle(m, (int(x1 + rel[0] * bw), int(y1 + rel[1] * bh)),
                                  (int(x1 + rel[2] * bw), int(y1 + rel[3] * bh)), 1, -1)
                    found = True
        if not found:
            # Doğrulama izin ±HEAD_VERIFY_WIN karedeki örneklerine bakar: dev yakın planda kafa kutusu bütün
            # kareyi kaplıyor, popo kutusu ancak birkaç kare sonraki örnekte çıkıyor (S1E1 5:36)
            near = [x for x in analysis["tracks"][t_]["samples"] if abs(x["frame"] - src_i) <= HEAD_VERIFY_WIN] \
                if t_ is not None else []
            focus = max((x["tags"].get(k_, 0) for x in near for k_ in BODY_FOCUS), default=0)
            hit = any(b_["cls"] in HEAD_EXPOSE_CLS and _overlap_box(b_["box"], box) > HEAD_EXPOSE_OV
                      for x in near for b_ in x.get("booru", []))
            verified = focus < BODY_FOCUS_MIN and not hit
            if verified:
                # Dikdörtgen (kullanıcı, 2026-11-17: oval yüzü kesiyor, garip duruyor). Göğsü doğrulama korur:
                # kafa kutusunda booru teşhir kutusu ya da yüksek beden odağı varsa hiç açılmaz.
                cv2.rectangle(m, (int(x1), int(y1)), (int(x2), int(y1 + HEAD_TOP_SHARE * (y2 - y1))), 1, -1)
        return m.astype(bool)

    # Tesettür (gerçek mod, tüm kadınlar seviyesi): kafa değil yalnız yüz açılır — saç, kulak, boyun kararır
    # (kullanıcı, 2026-11-25: anime'de saç çizimdi önemsizdi, gerçek insanda başörtüsü gibi olmalı). Alt
    # seviyelerde (yalnız kötü giyinenler) kafa anime'deki gibi saçla açılır: uygun giyinenin saçı zaten görünüyor.
    be_ = _mod.of(analysis)
    hijab = get_level(level_name).all_women and hasattr(be_, "face_masks")
    fm_cache = {}

    fm_prev = []     # [(kutu, maske, son görüldüğü kare)]
    shot_starts = [a_ for a_, _ in analysis["shots"]]
    parse_iyi = []   # [(kutu, maske, kare, çekim)] son sağlam yüz bölütlemeleri
    yuz_gecmis = []  # [(kutu, maske, kare, çekim)] yüz şekli çoğunluk oyu için son kareler

    def _parse_hold(ham, src_i, shot_, sacs=None):
        """Yüz kutusu yerinde ama bölütleme maskesi çöktüyse (profil/kenarda BiSeNet kareden kareye 37k → 0.5k px,
        Allied 22 sn: açık yüz yanıp sönüyordu) son sağlam maske kutu kaymasıyla taşınır."""
        nonlocal parse_iyi
        parse_iyi = [e for e in parse_iyi if 0 < src_i - e[2] <= FACE_HOLD and e[3] == shot_]
        out, yeni = [], []
        for k_, (b, m) in enumerate(ham):
            eş = max(parse_iyi, key=lambda e: _box_iou(e[0], b), default=None)
            m2 = None
            if eş is not None and _box_iou(eş[0], b) >= FACE_HOLD_IOU and m.sum() < FACE_PARSE_DROP * eş[1].sum():
                dx, dy = (b[0] + b[2] - eş[0][0] - eş[0][2]) / 2, (b[1] + b[3] - eş[0][1] - eş[0][3]) / 2
                M = np.float32([[1, 0, dx], [0, 1, dy]])
                m2 = cv2.warpAffine(eş[1].astype(np.uint8), M, (m.shape[1], m.shape[0]),
                                    flags=cv2.INTER_NEAREST).astype(bool)
                sac = sacs[k_] if sacs is not None and k_ < len(sacs) else None
                if sac is not None and (m2 & sac).sum() >= FACE_HOLD_SAC * max(m2.sum(), 1):
                    # Baş dönmüş: bölütleme çökmesi değil, taşınan oval şimdi saçın üstünde (Airplane #7 12 sn,
                    # kullanıcı "dönerken saç açılıyor")
                    m2 = None
            if m2 is not None:
                out.append((b, m2))
                yeni.append((b, m2, eş[2], shot_))     # tutulan maske yaşlanır: zinciri FACE_HOLD'la sınırlı
            else:
                out.append((b, m))
                yeni.append((b, m, src_i, shot_))
        parse_iyi = yeni + [e for e in parse_iyi if not any(_box_iou(e[0], y[0]) >= FACE_HOLD_IOU for y in yeni)]
        return out

    def _yuz_oy(ham, src_i, shot_):
        """Yüz açıklığının şekli kareden kareye oynuyor (kenarda çentik bir var bir yok, #19 27 sn): aynı yüzün
        son FACE_OY karedeki maskeleri kutu kaymasıyla hizalanıp çoğunluk oyu alınır. Kutu sıçrarsa ya da çekim
        değişirse geçmiş kullanılmaz."""
        nonlocal yuz_gecmis
        yuz_gecmis = [e for e in yuz_gecmis if 0 < src_i - e[2] < FACE_OY and e[3] == shot_]
        out = []
        for b, m in ham:
            es = [e for e in yuz_gecmis if _box_iou(e[0], b) >= FACE_HOLD_IOU]
            if not m.any() or len(es) < 2:
                out.append((b, m))
                continue
            oy = m.astype(np.uint8)
            for b0, m0, _, _ in es:
                dx, dy = (b[0] + b[2] - b0[0] - b0[2]) / 2, (b[1] + b[3] - b0[1] - b0[3]) / 2
                oy += cv2.warpAffine(m0.astype(np.uint8), np.float32([[1, 0, dx], [0, 1, dy]]),
                                     (m.shape[1], m.shape[0]), flags=cv2.INTER_NEAREST)
            out.append((b, oy * 2 > len(es) + 1))
        yuz_gecmis = yuz_gecmis + [(b, m, src_i, shot_) for b, m in ham]
        return out

    sahipsiz_gec: list = []      # [(kare, çekim, kutu)] son sahipsiz kadın yüzleri

    def sahipsiz_at(src_i, img):
        """Bölütlemenin hiç bulmadığı (yüzün altında etiket yok) kadın yüzü: yüzden aşağı beden bölgesi kararır, başka
        kişilerin pikseline taşmaz; yüz sonra yüz maskesiyle açılır. Amadeus #13 12 sn: Mozart'ın arkasındaki kadın
        maskesiz (etiket 0), SCRFD buluyor, genderage erkek 0.08 (2026-11-30). Dedektör kaçırırsa SAHIPSIZ_TUT kare tutulur."""
        nonlocal sahipsiz_gec
        shot_ = bisect_right(shot_starts, src_i)
        lab_ = None
        kutular = []
        face_masks_at(src_i, img)
        # Ham tespitler: yarı örtülü yüzün bölütlemesi küçük kalınca face_masks_at onu FACE_MIN_FILL ile eliyor
        for b in list(getattr(be_, "son_tespit", []) or []):
            x1, y1, x2, y2 = [int(round(v)) for v in b[:4]]
            fw, fh = x2 - x1, y2 - y1
            if fw < SAHIPSIZ_MIN_PX:
                continue
            if lab_ is None:
                lab_ = _etiket(masks, src_i, w, h)
            cy, cx = min(max((y1 + y2) // 2, 0), h - 1), min(max((x1 + x2) // 2, 0), w - 1)
            if lab_[cy, cx] != 0 or lab_[max(0, y1):y2, max(0, x1):x2].astype(bool).mean() > SAHIPSIZ_ETIKET:
                continue
            erkek_, _ = be_._faces.gender_age(img, np.asarray(b[:4], np.float32))
            if erkek_ <= SAHIPSIZ_KADIN:
                kutular.append((x1, y1, x2, y2))
        sahipsiz_gec = [x for x in sahipsiz_gec if 0 < src_i - x[0] <= SAHIPSIZ_TUT and x[1] == shot_]
        tut_ = [x[2] for x in sahipsiz_gec if not any(_box_iou(x[2], k) > 0.3 for k in kutular)]
        sahipsiz_gec += [(src_i, shot_, k) for k in kutular]
        kutular = kutular + tut_
        if not kutular:
            return None
        if lab_ is None:
            lab_ = _etiket(masks, src_i, w, h)
        ek = np.zeros((h, w), bool)
        for x1, y1, x2, y2 in kutular:
            fw, fh = x2 - x1, y2 - y1
            cx = (x1 + x2) / 2
            ek[max(0, int(y1 - 0.6 * fh)):min(h, int(y2 + SAHIPSIZ_BOY * fh)),
               max(0, int(cx - SAHIPSIZ_EN * fw)):min(w, int(cx + SAHIPSIZ_EN * fw))] = True
        return ek & (lab_ == 0)

    muaf_gec: list = []          # [(kare, çekim, kutu)] saç çıkarmadan muaf yüzler (face_masks_at)

    def face_masks_at(src_i, img):
        nonlocal fm_prev
        if src_i not in fm_cache:
            fm_cache.clear()
            shot_ = bisect_right(shot_starts, src_i)
            ham = be_.face_masks(img)
            sacs_ = list(getattr(be_, "son_sac", []) or [])
            sac_cache.clear()
            sac_cache[src_i] = np.logical_or.reduce(sacs_) if sacs_ else None
            if FACE_HULL:
                ham = [(b, _yuz_kabuk(m)) for b, m in ham]
                if len(sacs_) == len(ham):
                    # Kabuk ten parçaları arasındaki saçı da dolduruyordu: saç etiketli piksel açılmaz
                    # Karanlık yüzde (kutu parlaklık ortancası < SAC_KARANLIK) bölütleme gölgeyi saç sanıyor, çıkarma
                    # yüzde delik/titreme yapıyordu: orada yapılmaz (kullanıcı 30 Kas sabah, #19)
                    gri_ = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if SAC_KARANLIK > 0 else None

                    def _karanlik(b):
                        if gri_ is None:
                            return False
                        x1, y1, x2, y2 = [int(round(v)) for v in b[:4]]
                        p_ = gri_[max(0, y1):max(0, y2), max(0, x1):max(0, x2)]
                        return p_.size > 0 and float(np.median(p_)) < SAC_KARANLIK
                    kps_ = list(getattr(be_, "son_kps", []) or [])

                    def _cekirdek(b, m, k):
                        # Yüz çekirdeği (5 anahtar noktanın kabuğu, kutu genişliğinin YUZ_CEKIRDEK'i kadar genişletilmiş)
                        # saç çıkarmadan muaf: profilde bölütleme göz/alın çevresini saç sanıyor, yalnız yanak açık
                        # kalıyordu (#25, kullanıcı 30 Kas sabah: "yanağı hariç her yeri kapalı")
                        if k is None or YUZ_CEKIRDEK <= 0:
                            return np.zeros_like(m)
                        c = np.zeros(m.shape, np.uint8)
                        cv2.fillConvexPoly(c, cv2.convexHull(k.astype(np.int32)), 1)
                        r = max(1, int(YUZ_CEKIRDEK * (b[2] - b[0])))
                        return elips_dilate(c, r).astype(bool) & m
                    tesp_ = list(getattr(be_, "son_tespit", []) or [])
                    if len(kps_) != len(ham) and len(tesp_) == len(kps_):
                        # face_masks bazı tespitleri eliyor (FACE_MIN_FILL): sıra kayınca tüm anahtar noktalar düşüyor,
                        # profil kararı o karede hiç verilmiyordu (#25 22 sn ilk 5 kare oyuk). Kutu örtüşmesiyle eşle.
                        def _kp_bul(b):
                            iou_ = [_box_iou(b[:4], t_[:4]) for t_ in tesp_]
                            j_ = int(np.argmax(iou_)) if iou_ else -1
                            return kps_[j_] if j_ >= 0 and iou_[j_] > 0.5 else None
                        kps_ = [_kp_bul(b) for b, _m in ham]
                    elif len(kps_) != len(ham):
                        kps_ = [None] * len(ham)
                    def _profil(b, k):
                        # Profil: iki göz arası kutu genişliğinin PROFIL_GOZ'ünden kısa. Profilde bölütleme alın/göz
                        # çevresini saç sanıyor (#25); karanlık sahnedeki gibi saç çıkarma atlanır.
                        if k is None or PROFIL_GOZ <= 0:
                            return False
                        ex0, ex1 = sorted((float(k[0][0]), float(k[1][0])))
                        tasma = max(ex0 - float(k[2][0]), float(k[2][0]) - ex1, 0.0) / max(1.0, ex1 - ex0)
                        return (float(np.hypot(*(k[0] - k[1]))) < PROFIL_GOZ * max(1.0, float(b[2] - b[0]))
                                and tasma > PROFIL_BURUN)
                    # Muafiyet (karanlık/profil) kare kare gidip gelince yüz bir oval bir oyuk oluyordu (#25 22 sn,
                    # titreme ölçüsünde set'in en kötüsü): aynı çekimde aynı yerdeki yüz SAC_MUAF_TUT kare muaf kalır.
                    nonlocal muaf_gec
                    muaf_gec = [x for x in muaf_gec if x[1] == shot_ and 0 < src_i - x[0] <= SAC_MUAF_TUT]
                    # Profil muafiyeti KS_PROFIL_MUAF ile (varsayılan kapalı, 30 Kas 22:55): kullanıcı #25/#16 "çok uzun süre
                    # saçı göründü" — omuz üstü profilde bölütlemenin yüze eklediği oval sarı perçemi kapsıyordu; muafken
                    # saç çıkarılmıyordu. Saç çıkarma + anahtar nokta çekirdeği yanak/burun/ağzı açık tutuyor.
                    muaf_ = [_karanlik(b) or (PROFIL_MUAF and _profil(b, k_)) or any(_box_iou(b[:4], x[2]) > 0.3 for x in muaf_gec)
                             for (b, _m), k_ in zip(ham, kps_)]
                    muaf_gec += [(src_i, shot_, list(map(float, b[:4]))) for (b, _m), mu in zip(ham, muaf_) if mu]
                    ham = [(b, m if mu else (m & ~s_) | _cekirdek(b, m, k_))
                           for (b, m), s_, k_, mu in zip(ham, sacs_, kps_, muaf_)]
                    if PROFIL_OVAL:
                        # Profilde bölütleme yüzü kare kare tümden kaçırıyor (#25 22 sn: 521 71k px, 522-529 çoğu 0);
                        # parse tutma kısa, oy sıfıra çekiyordu → yüz oval/oyuk arasında titriyordu. Profil geometrisi
                        # doğrulanmış (arkadan baş değil) boş maskeye anahtar noktalardan oval.
                        from .gercek.faceparse import FaceParser, FACE_ELL as _FE
                        ham = [(b, FaceParser.ellipse_mask(m.shape, k_, max(_FE, PROFIL_OVAL)) & ~s_
                                if (k_ is not None and not m.any() and _profil(b, k_)) else m)
                               for (b, m), k_, s_ in zip(ham, kps_, sacs_)]
                if FACE_DELIK:
                    ham = [(b, _delik_doldur(m)) for b, m in ham]
            if FACE_PARSE_HOLD:
                ham = _parse_hold(ham, src_i, shot_, sacs_ if len(sacs_) == len(ham) else None)
            if FACE_OY > 1:
                ham = _yuz_oy(ham, src_i, shot_)
            cur = [(b, m) for b, m in ham
                   if m.sum() >= FACE_MIN_FILL * max((b[2] - b[0]) * (b[3] - b[1]), 1)]
            held = [(b, m, f0) for b, m, f0 in fm_prev
                    if 0 < src_i - f0 <= FACE_MISS_HOLD and bisect_right(shot_starts, f0) == shot_
                    and not any(_box_iou(b, cb) >= 0.3 for cb, _ in cur)]
            fm_prev = [(b, m, src_i) for b, m in cur] + held
            fm_cache[src_i] = cur + [(b, m) for b, m, _ in held]
        return fm_cache[src_i]

    def face_open_hijab(box, src_i, img, t_):
        face_masks_at(src_i, img)
        x1, y1, x2, y2 = box
        m = np.zeros((h, w), bool)
        bx1, by1 = int(max(x1, 0)), int(max(y1, 0))
        bx2, by2 = int(min(x2, w)), int(min(y2, h))
        found = False
        for fb, fm in fm_cache[src_i]:
            cx, cy = (fb[0] + fb[2]) / 2, (fb[1] + fb[3]) / 2
            if (x1 <= cx <= x2 and y1 <= cy <= y2) or _overlap_box(fb, box) >= FACE_IN_HEAD:
                m |= fm
                found = True
        if t_ is not None and bx2 > bx1 and by2 > by1:
            if found:
                # Yalnız son yama kullanılıyor; liste büyürse bölüm boyu bellek şişiyordu (GoT render'ı OOM)
                face_hold[t_] = [(src_i, box, m[by1:by2, bx1:bx2].copy())]
            elif t_ in face_hold:
                # Dedektör bu karede kaçırdı: izin son FACE_HOLD karedeki yüz maskesi kafa kutusuna göre taşınır
                face_hold[t_] = [e for e in face_hold[t_] if abs(src_i - e[0]) <= FACE_HOLD]
                for f0, b0, patch in face_hold[t_][-1:]:
                    if _box_iou(b0, box) >= FACE_HOLD_IOU and patch.any():
                        m[by1:by2, bx1:bx2] |= cv2.resize(patch.astype(np.uint8), (bx2 - bx1, by2 - by1),
                                                          interpolation=cv2.INTER_NEAREST).astype(bool)
                sac_ = sac_cache.get(src_i)
                if sac_ is not None:
                    # Baş dönünce dedektör kutuyu buluyor ama içi saç: taşınan yama saçı açmasın (Airplane #7 12 sn)
                    m &= ~sac_
        return m

    _zam("plan+yüz hazırlığı")
    regions = _Regions(analysis, plan, fill, masks, temporal=temporal, kadin=set(flagged))
    _zam("regions")
    # Avret şeridi: tamamen karartılmamış her kişide göbek-diz arası teni açıksa yalnız o bant kararır (gercek/avret.py)
    serit = None
    if avret is None:
        avret = analysis.get("mod") == "gercek" and level_name in AVRET_LEVELS
    if avret:
        from .gercek import avret as _avret
        serit = _avret.Serit(analysis, _avret.hazirla(work, analysis, only, quiet), masks, _avret.vlm_oku(work))
    from . import elle as _elle
    elle_ = _elle.oku(work)
    # Kişisiz ten (gercek/kisisiz.py): kişi maskesi olmayan çıplak bacak derisi (laptop ekranındaki fotoğraf, BB E02 15:03)
    kisisiz = None
    if avret and KISISIZ:
        from .gercek import kisisiz as _kis
        kisisiz = _kis.Kutular(_kis.hazirla(work, analysis, masks, only, quiet), analysis, w, h, w, h)
    # Gömlü altyazı karartmanın üstüne geri çizilir (kolaysansur/subs.py). auto: başta örnek karelerle
    # aranır, yoksa katman hiç çalışmaz.
    guard = None
    if hardsub != "off":
        from .subs import HardsubGuard, scan
        # Tarama sonucu bölüm başına bir kez (kaynak dosya değişmedikçe): her odak sahnesinde ~20 sn sürüyordu
        sc_path = work / "hardsub_scan.json"
        sc_key = [str(src), Path(src).stat().st_mtime]
        found = None
        if sc_path.exists():
            d_ = json.loads(sc_path.read_text())
            found = d_["found"] if d_.get("key") == sc_key else None
        if found is None and hardsub != "on":
            found = scan(src, analysis["frames_total"])
            found = bool(found)
            sc_path.write_text(json.dumps({"key": sc_key, "found": found}))
        if hardsub == "on" or found:
            guard = HardsubGuard()
        if not quiet:
            print(f"  gömülü altyazı koruması: {'açık' if guard else 'kapalı (altyazı bulunamadı)'}", file=sys.stderr)
    _zam("avret+altyazı")
    t0, idx, written = time.time(), -1, 0
    kart_gor = son_yazilan = None
    last = len(skip)
    if only:
        idx = min(a_ for a_, _ in only) - 1
        last = max(b_ for _, b_ in only)
        cap.set(cv2.CAP_PROP_POS_FRAMES, idx + 1)
    mot_ref = None
    ref_cap = None
    # Göğüs/popo belirgin karakter: siluet daha güçlü bozulur (render.SOFT_FOCUS)
    focus_tracks = {t for t, v in flagged.items()
                    if any(r.rsplit(":", 1)[0].removeprefix("yolo:") in SOFT_FOCUS_REASONS for r in v["reasons"])}
    while idx < last:
        if parca is not None:
            atla = parca.sinir(idx + 1)
            if atla is not None:
                mot_ref = None   # parça başında döngü durumu sıfır (devam eden render ile kesintisiz aynı)
                if atla:
                    n_, bit_ = atla
                    for _ in range(bit_ - idx - 1):
                        cap.grab()
                    idx, written = bit_ - 1, written + n_
                    continue
        ok, img = cap.read()
        if not ok:
            break
        idx += 1
        # Kamera kayması: kopya kare maskesini kaynağından alır; eski analizlerde yavaş kaydırmada kopya zinciri
        # saniyelerce sürüyor. Kaynak ile bu kare arasındaki genel kayma (faz korelasyonu) kadar maske kaydırılır.
        dup_src = frames_[idx].get("dup", idx) if idx < len(frames_) else idx
        if dup_src == idx:
            # Gri küçük kare yalnız sonraki kopya karede gerekiyor (canlı çekimde neredeyse hiç kopya yok): tembel,
            # kaynak kare tutulur (cap.read her karede yeni dizi verir, yerinde değiştirilmiyor). Render'ın %20'siydi.
            mot_ref = [idx, img, None]
        elif (mot_ref is None or mot_ref[0] != dup_src) and not (idx >= len(skip) or skip[idx]):
            # Aralık kopya zincirinin ortasında başladı (odak render): kaynak kare okunmadı, ayrı okuyucuyla al
            # (Haikyuu S4E9 17:52: 108 karelik kaydırma tek kaynağa bağlı, aralık kaynaktan sonra başlıyor).
            if ref_cap is None:
                ref_cap = cv2.VideoCapture(str(src))
            ref_cap.set(cv2.CAP_PROP_POS_FRAMES, dup_src)
            ok_, ref_img = ref_cap.read()
            if ok_:
                mot_ref = [dup_src, ref_img, None]
        if idx >= len(skip) or skip[idx]:
            continue
        if kart_[idx] >= 0:
            if kart_gor is None or kart_gor[0] != kart_[idx]:
                kart_gor = (kart_[idx], _anl.kart_gorsel(son_yazilan if son_yazilan is not None else img * 0,
                                                         kart_metin[kart_[idx]]).tobytes())
            proc.stdin.write(kart_gor[1]); written += 1
            continue
        subm = guard.mask(img) if guard is not None else None
        orig = img
        small = regions.at(idx)
        band = serit.at(idx) if serit is not None else None
        bant_yalniz = None
        if band is not None:
            bant_yalniz = band & ~small
            small = small | band
        ek_ = sahipsiz_at(frames_[idx].get("dup", idx), img) if hijab and SAHIPSIZ else None
        kt_ = kisisiz.at(idx) if kisisiz is not None else None
        # Elle kapatma kutuları (kolaysansur/elle.py): işaretsiz erkeklerin pikselleri hariç (aynadaki yansıma da işaretsiz iz)
        el_ = _elle.maske(elle_, idx / analysis["fps"], w, h) if elle_ else None
        if el_ is not None and (lab_el := masks(dup_src)) is not None:
            ser_ = [q + 1 for q, c in enumerate(frames_[dup_src].get("chars", [])) if str(c["track"]) not in flagged
                    and analysis.get("_fg", {}).get(str(c["track"])) == "male"]
            el_ &= ~cv2.resize(np.isin(lab_el, ser_).astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)
        if elle_ and (eh_ := _elle.maske(elle_, idx / analysis["fps"], w, h, True)) is not None:
            el_ = eh_ if el_ is None else el_ | eh_
        if small.any() or ek_ is not None or kt_ is not None or el_ is not None:
            region = body_mask(cv2.resize(small.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool), [])
            if ek_ is not None:
                region |= ek_
            if kt_ is not None:
                region |= kt_
            kisi_ = cv2.dilate(region.astype(np.uint8), np.ones((5, 5), np.uint8)).astype(bool) if hijab and PENCERE_KISI else None
            if SOFT_EDGES:
                # Siluet bozma yüz açılmadan önce: kafa kesimi en son, yoksa boyun hattı yumuşayıp belli olur
                region = soften(region, getattr(_mod.of(analysis), "SOFT_FOCUS", SOFT_FOCUS) if any(str(c["track"]) in focus_tracks
                                                          for c in frames_[frames_[idx].get("dup", idx)].get("chars", []))
                                else getattr(_mod.of(analysis), "SOFT_BASE", SOFT_BASE))
            # Yüzler izden bağımsız açık kalır: karakter iki ize bölününce kafa kareden kareye bir
            # izden ötekine atanıyor, öteki izin maskesi yüzü kapatıyordu (KNY S3E04 4:31 Daki)
            src_i = frames_[idx].get("dup", idx)
            labels = None
            fh_ = frame_heads(idx)
            n_heads = Counter(t for _, t in fh_)
            if hijab and BAS_PAY > 0:
                # Baş çevresi payı (kullanıcı 30 Kas 23:15, #25 son kare): maske kenarından taşan ince saç telleri ve
                # tüyler. Karartılan her başın çevresinde maske dışa doğru BAS_PAY × kutu genişliği büyütülür; yüz
                # açıklığı sonra çıkarıldığı için yüz küçülmez. Yalnız başın genişletilmiş kutusu içinde.
                # Elle erkek onaylı kişinin maskesine taşmaz (BB E05 40:58: baş kutusu sarılan oğlanı da kapsıyor, başı kararıyordu)
                on_ = set(analysis.get("_elle_erkek", ()))
                onayli = [q + 1 for q, c in enumerate(frames_[dup_src].get("chars", [])) if str(c["track"]) in on_ and str(c["track"]) not in flagged]
                once_ = region.copy() if onayli else None
                for (x1, y1, x2, y2), t in fh_:
                    if t is None or t not in flagged or flagged[t].get("erkek_bas"):
                        continue
                    bw_ = x2 - x1; r_ = max(1, int(BAS_PAY * bw_))
                    gx1, gy1 = int(max(x1 - 0.5 * bw_, 0)), int(max(y1 - 0.3 * bw_, 0))
                    gx2, gy2 = int(min(x2 + 0.5 * bw_, w)), int(min(y2 + 0.3 * bw_, h))
                    if gx2 > gx1 and gy2 > gy1 and region[gy1:gy2, gx1:gx2].any():
                        region[gy1:gy2, gx1:gx2] |= elips_dilate(region[gy1:gy2, gx1:gx2].astype(np.uint8), r_).astype(bool)
                if once_ is not None and (lab_on := masks(dup_src)) is not None:
                    region &= once_ | ~cv2.resize(np.isin(lab_on, onayli).astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)
            bant_kk = None
            for (x1, y1, x2, y2), t in fh_ + [(hb, None) for hb in live_heads(idx, img)]:
                ys, xs = slice(int(max(y1, 0)), int(min(y2, h))), slice(int(max(x1, 0)), int(min(x2, w)))
                # Kimlik kayması parçası (erkek izi kadına geçmiş): kafa kutusu erkeğin; işaretsiz gibi yalnız kendi
                # piksellerini açar, erkeğin başı/saçı örtülmez (SINIR). İki kafa bu izdeyse aşağıda açılmaz.
                if t is None or (t in flagged and not flagged[t].get("erkek_bas")):
                    ac_ = (face_open_hijab if hijab else face_open)((x1, y1, x2, y2), src_i, orig, t)
                    if kisi_ is not None:
                        # Yüz penceresi kişinin kendi (siluet bozma öncesi) pikselleriyle sınırlı: profil ovali burnun
                        # önündeki boşluğu da açıyordu, kaskta vizör gibi büyük pencere (kullanıcı 30 Kas 23:50, #25 30 sn)
                        ac_ &= kisi_
                    region[ac_] = False
                    continue
                # Tesettür: iki kafalı işaretsiz iz = segmentasyon iki kişiyi birleştirmiş (Mentalist 0:31: kadının başı
                # öndeki adamın izine geçti, adamın kafası kendi pikseli diye kadının saçını açtı). Açılmaz; adamın
                # yüzü yine yüz maskesiyle açık kalır.
                if hijab and n_heads[t] > 1:
                    if not (t in flagged and flagged[t].get("erkek_bas")):
                        continue
                    # Kimlik kayması parçasında iki kafa: komşu karede bu izin tek kafası erkeğinki; ona örtüşen
                    # (IoU ≥ 0.7) kutu açılır, öteki (kadının) açılmaz (BB E04 27933)
                    tek_ = [hb for j_ in (idx - 1, idx + 1) for hb, t2 in frame_heads(j_) if t2 == t
                            and Counter(t3 for _, t3 in frame_heads(j_))[t] == 1]
                    if not tek_ or max(_box_iou((x1, y1, x2, y2), o) for o in tek_) < 0.7 or \
                            any(_box_iou(o2, o) > _box_iou((x1, y1, x2, y2), o) for o in tek_ for o2, t2 in fh_
                                if t2 == t and o2 != (x1, y1, x2, y2)):
                        continue
                # İşaretsiz karakterin kafa kutusu yalnız kendi piksellerini açar: kutu işaretli birinin
                # bedenine taşınca orayı açıyordu (MHA S3E02 10:02 orman: Deku'nun kafası Momo'nun bacağını)
                ks = [k + 1 for k, c in enumerate(frames_[src_i].get("chars", [])) if str(c["track"]) == t]
                if not ks:
                    continue
                # Kalça odağındaki izde kafa kutusu açması yok (yüz, yüz maskesiyle açılır): kafa kadraj dışındayken
                # dedektör gömlek üstünü kafa sanıyor, kutunun altına kadar beden kare kare açılıyordu (#16 29-31 sn,
                # düz yatay kenar)
                if serit is not None and str(t) in serit.odak and int(serit.shot[src_i]) in serit.odak[str(t)]:
                    continue
                if labels is None:
                    labels = _etiket(masks, src_i, w, h)
                own = cv2.dilate(np.isin(labels[ys, xs], ks).astype(np.uint8), OWN_HEAD_KERNEL).astype(bool)
                if bant_yalniz is not None and bant_yalniz.any():
                    # Avret bandı kafa kutusuyla açılmaz: bulanık yakın planda dedektör bütün kareyi kafa sanıyor (BB 3:17,
                    # kutu 9,0-1279,714), külot bandı kenarı hariç açılıyordu. Gerçek kafa Serit'te zaten çıkarılmış;
                    # saç BANT_KAFA ile yüzden açılır.
                    if bant_kk is None:
                        bant_kk = cv2.dilate(cv2.resize(bant_yalniz.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST),
                                             np.ones((15, 15), np.uint8)).astype(bool)
                    own &= ~bant_kk[ys, xs]
                region[ys, xs] &= ~own
            if dup_src != idx and mot_ref is not None and mot_ref[0] == dup_src:
                if mot_ref[2] is None:
                    mot_ref[2] = _motion_gray(mot_ref[1])
                cur_g = _motion_gray(img)
                region = _shift_mask(region, mot_ref[2], cur_g)
                if MOVE_COVER:
                    region = _cover_moved(region, mot_ref[2], cur_g)
            bant_full = kadin_full = None
            if hijab:
                # Yüz maskesi yalnız yüz derisi: kimin olursa olsun açılması güvenli. Kafaya bağlanmadan açılır,
                # çünkü dev yakın planda kafa dedektörü kafayı hiç bulmuyor, yüz tümden kararıyordu (Mentalist 4:05)
                for _, fm in face_masks_at(src_i, orig):
                    if YUZ_SAHIP and fm.any():
                        # Yüz açıklığı yalnız yüzün sahibi olan kişinin (etiket haritasında yüz piksellerinin
                        # çoğunluğu) ve boş arka planın üstünde açar: kabuk/oval yanındaki kişinin bedenine taşınca
                        # kadının kıyafetini açıyordu (#7 Airplane 31 sn, pilotun yüzü, kullanıcı 30 Kas sabah)
                        if labels is None:
                            labels = _etiket(masks, src_i, w, h)
                        lab_ = labels[fm]
                        say_ = np.bincount(lab_[lab_ > 0]) if (lab_ > 0).any() else None
                        if say_ is not None:
                            sahip_ = int(np.argmax(say_))
                            fm = fm & ((labels == sahip_) | (labels == 0))
                    region &= ~fm
                    if BANT_KAFA and bant_yalniz is not None and bant_yalniz.any() and fm.any():
                        # Erkek avret bandı (yalnız Serit'ten gelen) kafayı/saçı örtmez (kullanıcı: "erkekte saçı
                        # kapatmaya da gerek yok"). Tam siluet geri dönüşünde kafa kutusu yoksa saç kararıyordu (BB 50:27
                        # yakın plan). Yüzden kafa kutusu: yanlara %50, yukarı yüz boyu, aşağı %10; yalnız bant pikselleri.
                        ys_, xs_ = np.where(fm)
                        fw_, fh_ = xs_.max() - xs_.min() + 1, ys_.max() - ys_.min() + 1
                        x1_, x2_ = max(0, int(xs_.min() - 0.5 * fw_)), min(w, int(xs_.max() + 0.5 * fw_) + 1)
                        y1_, y2_ = max(0, int(ys_.min() - 1.0 * fh_)), min(h, int(ys_.max() + 0.1 * fh_) + 1)
                        if bant_full is None:
                            k_ = np.ones((31, 31), np.uint8)
                            bant_full = cv2.dilate(cv2.resize(bant_yalniz.astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST), k_).astype(bool)
                            kadin_full = cv2.resize((small & ~bant_yalniz).astype(np.uint8), (w, h), interpolation=cv2.INTER_NEAREST).astype(bool)
                            kadin_full = cv2.dilate(kadin_full.astype(np.uint8), k_).astype(bool)
                        region[y1_:y2_, x1_:x2_] &= ~(bant_full[y1_:y2_, x1_:x2_] & ~kadin_full[y1_:y2_, x1_:x2_])
            if el_ is not None:
                region = region | el_
            img = black_out(img, region)
        if blur[idx]:
            img = blur_frame(img)
        if subm is not None and img is not orig and subm.any():
            img[subm] = orig[subm]
        proc.stdin.write(img.tobytes())
        son_yazilan = img
        written += 1
        if idx % 50 == 0:
            _progress("video", idx, len(skip), t0)
    cap.release()
    _progress("video", len(skip), len(skip), t0)
    print(file=sys.stderr)
    _zam(f"döngü ({written} kare)")
    proc.stdin.close()
    if proc.wait() != 0 and written:   # hiç kare yoksa ffmpeg boş çıktıda hata verir; çağıran frames_out=0'a bakar
        raise RuntimeError("ffmpeg hata verdi")
    # Ayrı altyazı (softsub/yan dosya) varsa zamanı kaydırılıp ayrı katman olarak eklenir
    from .softsub import mux
    # Hiç kare yazılmadıysa (aralığın tamamı atlandı) altyazı eklenecek görüntü yok
    n_subs = mux(src, out, skip_spans, spans(kart_ >= 0)) if written else 0
    if n_subs and not quiet:
        print(f"  {n_subs} altyazı katmanı eklendi", file=sys.stderr)

    summary = {
        "level": level_name, "output": str(out), "frames_in": len(skip), "frames_out": written,
        "skipped_seconds": round(float(skip.sum()) / fps, 2), "blurred_seconds": round(float(blur.sum()) / fps, 2),
        "flagged_tracks": len(decision["flagged_tracks"]), "tracks_total": len(analysis["tracks"]),
        "scenes": [(s["start"], s["end"], s["action"], s["categories"]) for s in decision["scenes"]],
    }
    if not quiet:
        _log(json.dumps(summary, ensure_ascii=False, indent=1))
    return summary


def ensure_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if shutil.which(tool) is None:
            raise RuntimeError(f"{tool} bulunamadı")


# Eski ad (1 Ara): decide + kopya yönlendirme yapıyordu, parça birleştirme ve kimlik kayması eksikti
render_analizi = render_verisi
