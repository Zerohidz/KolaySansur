"""Ham analiz skorları + seviye → sansür kararı. Model çalıştırmaz, ucuzdur."""
from __future__ import annotations

from .rules import (ACTION_ORDER, CATEGORY_ACTION, CHILD_MIN, SCENE_CATEGORY, SHORT_TOWEL_LEGS, SKIRT_FOCUS, TORN_SKIN, TORN_SKIN_MIN,
                    WOMAN_MIN, Level)


UNIFORM_TAGS = ("school_uniform", "necktie")
UNIFORM_MIN = 0.7
BOTH_SURE = 0.9
TIGHT_SUIT = ("bodysuit", "skin_tight", "leotard", "latex", "tight_pants", "plugsuit", "pilot_suit")
TIGHT_ASS, TIGHT_SUIT_MIN = 0.8, 0.3
KISS_STRONG = 0.85   # tek örnekte destek aramadan yeter (S6E5 1103 sn Shigaraki yüzüne 0.82, MHA S3E02 243 sn yüze 0.84)

# Bacak görünürlüğü: kısa etek/şort ancak bacakların karede göründüğüne dair kanıt varsa bacak açık
# demektir. Etek etiketi tek başına kanıt değil: belden yukarı kalabalık planında 'skirt' 0.7 çıkıyor
# (MHA S1E1 4:14 hayranlar) — görünmeyen yer karartılmaz.
LEG_EVIDENCE = ("legs", "thighs", "bare_legs", "full_body", "lower_body", "cowboy_shot", "pantyhose", "thighhighs",
                "kneehighs", "socks", "feet", "barefoot", "shoes", "boots", "high_heels", "loafers", "sandals",
                "zettai_ryouiki", "knees", "kneepits")
# Çerçeve belden yukarıysa geometri (kafa/beden oranı, maske altı) bacak kanıtı sayılmaz
UPPER_FRAME = ("upper_body", "portrait", "close-up")
UPPER_FRAME_MAX = 0.5
LEG_EVIDENCE_MIN = 0.25
SHORTS = ("shorts", "denim_shorts", "short_shorts")
SHORTS_GIRL = 0.7
SHORT_BOTTOMS = ("skirt", "pleated_skirt", "miniskirt", "dress", "shorts", "denim_shorts", "short_shorts")
LONG_BOTTOMS = ("long_skirt", "long_dress", "pants", "bike_shorts", "track_pants", "habit", "traditional_nun", "robe",
                "long_coat", "kimono", "hakama", "hakama_skirt")
# Göğüs ölçüsü tek başına sebep değil, niteleyicidir: hatları belli olmalı (kullanıcı 2026-11-17: giyinik
# teyze large_breasts 0.41 "sorun olmaz"; "dar giysiyle ya da göğüs odaklı etiketlerle birlikte"). 'breasts'
# hat bilgisi değil (göğüs görünüyor demek; large 0.35-0.6 örneklerin %85-100'ünde ≥0.6). Gövde de görünmeli.
SIZE_SHAPE = ("skin_tight", "tight_clothes", "tight_shirt", "tight_dress", "taut_shirt", "taut_clothes",
              "impossible_clothes", "covered_nipples", "breast_press", "cleavage", "bodysuit", "breast_focus",
              "sweater_lift", "shirt_lift")
SIZE_SHAPE_MIN = 0.3

# Karışık kırpım (birden çok kişi): sebebin sahibi belli değil. Yalnız kadına özgü giysi sebepleri sayılır
# (anne + çocuk kırpımında annenin eteği: MHA S1E1 13:31). Unisex sebepler (bodysuit, kolsuz) erkek
# kahraman + kızlar kırpımında yanlış kişiye düşüyordu (S6E5 12:18 Bakugo; S1E1 171 sn).
BREAST_MIN = 0.6
CLOSE_BREAST = 0.75
FEMALE_SPECIFIC = {"kisa_etek", "miniskirt", "pantyhose", "thighhighs", "leotard", "highleg_leotard", "highleg",
                   "bikini", "micro_bikini", "swimsuit", "one-piece_swimsuit", "school_swimsuit", "bra", "lingerie",
                   "cleavage", "sideboob", "underboob", "large_breasts", "huge_breasts", "garter_straps",
                   "playboy_bunny", "dress", "strapless", "midriff", "crop_top", "gogus", "gogus_yakin"}


def mixed_crop(tags: dict[str, float], n_heads: int = 1) -> bool:
    return (n_heads >= 2 or tags.get("multiple_girls", 0) >= 0.5 or tags.get("multiple_boys", 0) >= 0.5
            or min(tags.get("1girl", 0), tags.get("1boy", 0)) >= 0.5)


def size_shaped(tags: dict[str, float]) -> bool:
    return (max(tags.get(t, 0) for t in SIZE_SHAPE) >= SIZE_SHAPE_MIN
            and max(tags.get(t, 0) for t in UPPER_FRAME[1:]) < UPPER_FRAME_MAX)


HEADLESS_MALE_SURE = 0.9   # kafasız kırpımda erkek sayılmak için gereken 1boy


def gender(tags: dict[str, float], has_head: bool = True) -> str:
    """'male' yalnızca erkek sinyali net baskınsa; belirsizse kadın kuralları (daha katı).
    Kafasız kırpımda etiketleyici gövdeye bakıp tahmin ediyor: göbeği açık kadın gövdesine 1boy 0.8,
    male_focus 0.93 dedi (Fire Force E3 17:14). Kafasızken erkek ancak 1boy çok yüksekse (kullanıcı:
    "eminliği düşükse yine de sansürlesin, erkek skoru yüksekse yapmasın")."""
    girl = max(tags.get("1girl", 0), tags.get("multiple_girls", 0), tags.get("otoko_no_ko", 0))
    boy = max(tags.get("1boy", 0), tags.get("multiple_boys", 0))
    # Üstsüz erkek kırpımda 1boy zayıf kalabiliyor (Kimetsu'da kadın+nude sanıldı)
    if tags.get("topless_male", 0) >= 0.4 and girl < 0.5:
        return "male"
    # Kırpımda iki kişi (anne + çocuk: MHA S1E1 13:31, 1girl 0.99 + 1boy 0.99): kadın kuralları
    # geçerli; erkek sayılınca kadının eteği hiç değerlendirilmiyordu
    if girl >= BOTH_SURE and boy >= BOTH_SURE:
        return "female"
    if not has_head and boy < HEADLESS_MALE_SURE and tags.get("topless_male", 0) < 0.4:
        return "female"
    return "male" if boy >= 0.35 and boy > girl else "female"


PERSON_TAGS = ("1girl", "1boy", "multiple_girls", "multiple_boys", "solo", "male_focus")
HEADLESS_BODY_H = 0.5          # kafasız ama kareyi dolduran beden...
HEADLESS_BODY_PERSON = 0.9     # ...ve kesin kişi: normal eşikler


def is_person(tags: dict[str, float], level: Level) -> bool:
    # 'no_humans' diyen kırpım insan değil (MHA otobüs sahnesi: no_humans 0.40 + nipples 0.95)
    if tags.get("no_humans", 0) >= 0.3:
        return False
    return max((tags.get(t, 0) for t in PERSON_TAGS), default=0) >= level.person_min


def character_reasons(tags: dict[str, float], booru: list[dict], level: Level,
                      rel_height: float = 1.0, has_head: bool = True, allow_body: bool = True,
                      feet_in_frame=None) -> list[str]:
    """Karakteri tetikleyen sebepler; boşsa karakter temiz.
    rel_height: karakter kutusunun yüksekliği / kare yüksekliği."""
    if rel_height < level.min_char_height or not is_person(tags, level):
        return []
    g = gender(tags, has_head)
    # Kafasız ve erkek olduğu kesin değil: kadın kuralları, ama yalnız kadına özgü kıyafet ve açık göbek
    # sayılır (bodysuit/spread_legs/booru gövde kutusu erkek dövüş planlarında da çıkıyor: MHA S1E1 All Might)
    unsure_male = g == "female" and gender(tags) == "male"
    wanted = level.male_tags if g == "male" else level.female_tags
    tags = dict(tags)
    if g == "female" and "kisa_etek" in wanted:
        # Etek/elbise var ama uzun değil → bacağın çoğu açık (okul eteği: skirt 0.84-0.95,
        # miniskirt yalnız 0.1-0.3 çıkıyor; MHA S3E02). Pantolon/şort varsa etek değildir.
        # Şort da sayılır: 'shorts' hiçbir kurala girmiyordu (CSM E5 Power, shorts 0.79, bacaklar açık)
        sk = max(tags.get(t, 0) for t in SHORT_BOTTOMS if t not in SHORTS)
        girl_ = max(tags.get("1girl", 0), tags.get("multiple_girls", 0))
        if has_head and girl_ >= SHORTS_GIRL and girl_ - max(tags.get("1boy", 0), tags.get("multiple_boys", 0)) >= 0.3:
            # Şort erkekte de giyiliyor; kafasız bacak kırpımında etiketleyici erkeğe de 1girl 0.9 diyor, voleybolcu
            # erkekler karartılıyordu (Haikyuu S4E9): yalnız açıkça kadınsa
            sk = max([sk] + [tags.get(t, 0) for t in SHORTS])
        long_ = max(tags.get(t, 0) for t in LONG_BOTTOMS)
        legs = max(tags.get(t, 0) for t in LEG_EVIDENCE)
        # Etiket tam boy karede de 'full_body' demeyebiliyor (oturan anne, uzak kızlar): karakterin
        # maskesi kare altına değmiyorsa ayakları kadrajda, bacakları görünür (feet_in_frame: çağıranın
        # maske ölçümü, pahalı olduğu için yalnız gerektiğinde çağrılır)
        geo = (feet_in_frame is not None and max(tags.get(t, 0) for t in UPPER_FRAME) < UPPER_FRAME_MAX
               and feet_in_frame())
        if sk >= 0.5 and long_ < 0.3 and (legs >= LEG_EVIDENCE_MIN or geo):
            tags["kisa_etek"] = sk
    if max(tags.get(t, 0) for t in TORN_SKIN) < TORN_SKIN_MIN:
        tags.pop("torn_clothes", None)
    if max(tags.get(t, 0) for t in UNIFORM_TAGS) >= UNIFORM_MIN:
        # Gömlek + kravatlı üniformada 'bodysuit' yanlış (MHA S3E02 5:10 otobüs, Yaoyorozu 0.55);
        # kahraman kostümünde kravat/okul üniforması çıkmıyor
        tags.pop("bodysuit", None)
    if not size_shaped(tags):
        tags.pop("large_breasts", None)
        tags.pop("huge_breasts", None)
    if g == "male" and tags.get("topless_male", 0) < 0.3:
        # Giyinik erkekte havlu: alında ıslak havlu, boyunda havlu (MHA S3E02 Kota bayılmış, 0.80)
        tags.pop("towel", None)
        tags.pop("naked_towel", None)
    reasons = [f"{t}:{s:.2f}" for t, s in tags.items() if t in wanted and s >= level.threshold(t, g)]
    if g == "male" and tags.get("topless_male", 0) >= 0.3:
        # Üstsüz erkek: tagger alt kısım görünmese de 'nude' diyor (Mushoku, oturan çocuk 0.71).
        # Çıplaklığı ancak belden aşağısını gösteren etiketler kanıtlar.
        reasons = [r for r in reasons if not r.startswith(("nude:", "completely_nude:"))
                   or tags.get("bottomless", 0) >= 0.5 or tags.get("groin", 0) >= 0.5]
    if g == "male":
        towel = max(tags.get("towel", 0), tags.get("naked_towel", 0))
        legs = max(tags.get("bare_legs", 0), tags.get("thighs", 0))
        if towel >= level.tag_threshold and legs >= SHORT_TOWEL_LEGS:
            reasons.append(f"kisa_havlu:{min(towel, legs):.2f}")
    if level.all_women and g == "female":
        woman = max(tags.get("1girl", 0), tags.get("multiple_girls", 0))
        if woman >= WOMAN_MIN and tags.get("child", 0) < CHILD_MIN:
            reasons.append(f"kadin:{woman:.2f}")
    if unsure_male:
        reasons = [r for r in reasons if r.rsplit(":", 1)[0] in FEMALE_SPECIFIC | {"navel"}]
    # Kafasız iz (el, segmentasyon hatası) yalnız çok yüksek skorla tetikler. İstisna: kareyi
    # dolduran ve kesin kişi olan beden (sırtı dönük, yüzü saçla kapalı: KNY S3E04 Daki, yan göğüs
    # 0.83-0.87 elenmişti) normal eşiklerle değerlendirilir. Video kararında yalnız hiçbir karesinde
    # kafası görülmeyen ize uygulanır (allow_body): kafası başka karede görülen izin kafasız karesi
    # çoğu kez kırpım hatası (MHA S3E02 Kaminari 'kız+etek' 0.94 sanıldı, kimlikle yayıldı).
    body = allow_body and rel_height >= HEADLESS_BODY_H and max(tags.get("1girl", 0), tags.get("1boy", 0)) >= HEADLESS_BODY_PERSON
    if not has_head and not body:
        reasons = [r for r in reasons if float(r.rsplit(":", 1)[1]) >= level.headless_min]
    # Dar kostümde vurgulu popo: kostüm etiketi tek başına zayıf kalsa da (koşu, bulanık, kafasız kısa iz) 'ass'
    # güçlüyse beden hatları açıkça görünüyor demek. MHA S6E5 4:57 Lady Nagant koşarken: bodysuit 0.40-0.72,
    # ass 0.85-0.91, her iz 5-10 kare ve kafasız. Kesin erkek kırpımında uygulanmaz.
    tight = max(tags.get(k, 0) for k in TIGHT_SUIT)
    if (tags.get("ass", 0) >= TIGHT_ASS and tight >= TIGHT_SUIT_MIN
            and not (tags.get("1boy", 0) >= 0.8 and tags.get("1girl", 0) < 0.3)):
        reasons.append(f"dar_popo:{tags['ass']:.2f}")
    # Belirgin göğüs: giyimli ama göğüs hatları vurgulu çizilmiş kadın (MHA S6E5 Burnin: breasts 0.72-0.81,
    # large_breasts 0.2'de kalıyor). Tek etiket gürültülü, booru göğüs bölgesi kutusu da şart.
    br = max(tags.get("breasts", 0), tags.get("large_breasts", 0) * 1.3)
    if (br >= BREAST_MIN and tags.get("1girl", 0) >= 0.9 and tags.get("1boy", 0) < 0.5
            and any(b["cls"] == "bust" and b["score"] >= 0.6 for b in booru)):
        reasons.append(f"gogus:{br:.2f}")
    # Göğüs yakın planı: kadraj göğse yakın, kişi etiketi zayıf (yüz yarım), booru kutusu çıkmıyor
    # (MHA S6E5 0:15 Mirko alttan çekim: breasts 0.80, close-up 0.71, 1girl 0.60)
    # Kafa şart: kafasız kırpımda (forma, gömlek, gökyüzü) etiketleyici göğüs uyduruyor (Haikyuu S4E9 20:34)
    elif (has_head and tags.get("breasts", 0) >= CLOSE_BREAST and tags.get("close-up", 0) >= 0.5 and g == "female"
            and tags.get("1girl", 0) >= 0.5 and tags.get("1boy", 0) < 0.3):
        reasons.append(f"gogus_yakin:{tags['breasts']:.2f}")
    reasons += [f"yolo:{b['cls']}:{b['score']:.2f}" for b in booru
                if b["cls"] in level.booru_classes and b["score"] >= level.booru_thr(b["cls"])
                # kadın bölgeleri (göğüs) erkekte tetiklemesin; açık popo/bacak açma herkeste
                and not ((g == "male" or unsure_male) and b["cls"] in {"boob", "sideb", "belly", "hip", "butt"})]
    return reasons


def pair_signal(tags: dict[str, float]) -> bool:
    """Tek kırpımda iki kişi: öpüşen ikiliyi segmentasyon çoğu kez tek karakter ayırıyor.
    Gerçek öpüşmelerde solo≈0 ve 1girl+1boy birlikte çıktı; tek yüz yakın planında solo yüksek."""
    if tags.get("solo", 0) >= 0.5:
        return False
    return (min(tags.get("1girl", 0), tags.get("1boy", 0)) >= 0.3
            or tags.get("multiple_girls", 0) >= 0.3 or tags.get("multiple_boys", 0) >= 0.3)


# Varsayılan KAPALI: etek odağı çoğunlukla kadının başı kadraj dışındayken tetikleniyor, cinsiyet listesi ise yalnız başı görünenleri
# sayıyor; kadının bacakları + erkeğin yüzü aynı çekimdeyse kapı gerçek atlamayı engelleyebilir. A/B 37 canlı çekim: tarafsız
# (anime yok, risk ölçülemedi). Cyberpunk E08 6:17 bu yüzden atlama_haric ile değil elle bırakıldı (12 Ara).
ETEK_KADIN = float(__import__("os").environ.get("KS_ETEK_KADIN", "0"))   # çekim örneklerinde en az bu oranda kadın; 0: kapalı


BANYO_DESTEK = float(__import__("os").environ.get("KS_BANYO_DESTEK", "0.3"))   # 0: kapalı. A/B 37 film: kaçan 1889→1889, fazla 4159→4138
BANYO_YALNIZ = 0.85   # bu skorun üstündeki küvet etiketi desteksiz de sayılır


def scene_reasons(rating: dict[str, float], scene_tags: dict[str, float], level: Level,
                  genders: list[str] | None = None, pair: bool | None = None) -> list[tuple[str, str]]:
    """[(kategori, sebep)]; boşsa sahne temiz.

    genders: karedeki karakterlerin cinsiyetleri. Kadın yoksa rating tetiklemez: erkek
    karakterler kendi kurallarıyla değerlendirilir, üstsüz dövüş sahnesi tüm kareyi bulanıklaştırmasın.
    """
    out = [(SCENE_CATEGORY[t], f"{t}:{s:.2f}") for t, s in scene_tags.items()
           if t in level.scene_tags and s >= level.scene_overrides.get(t, level.scene_threshold)]
    if "upskirt" in level.scene_tags:   # etek odaklı / alttan çekim (rules.SKIRT_FOCUS)
        sk = max(scene_tags.get("skirt", 0), scene_tags.get("pleated_skirt", 0), scene_tags.get("miniskirt", 0))
        low = max(scene_tags.get("lower_body", 0), scene_tags.get("head_out_of_frame", 0))
        girl = max(scene_tags.get("1girl", 0), scene_tags.get("multiple_girls", 0))
        # Uzun etek/palto alttan çekimi değil (Haikyuu S4E9 3:39: Shimizu'nun uzun paltosu, long_skirt 0.75-0.83)
        long_ = max(scene_tags.get("long_skirt", 0), scene_tags.get("long_dress", 0))
        # Kadın kapısı (KS_ETEK_KADIN): çekimde kadın karakter yoksa etek odağı sayılmaz. Cyberpunk S02E08 6:17: D'nin paltosu
        # 'skirt 0.87, 1girl 0.69', ardından Roman'ın şortlu bacakları 4 sn atlanıyordu (çekimde yalnız iki erkek, 12 Ara).
        # Kare başı cinsiyet gürültülü (iki erkek izinin 6 örneğinden biri 'female'), varlık değil oran bakılır.
        kadin_ok = not ETEK_KADIN or not genders or genders.count("female") / len(genders) >= ETEK_KADIN
        if (sk >= SKIRT_FOCUS["skirt"] and low >= SKIRT_FOCUS["lower_body_or_headless"] and girl >= SKIRT_FOCUS["girl"]
                and long_ < SKIRT_FOCUS["long_max"] and kadin_ok):
            out.append(("etek_odak", f"etek_odak:{sk:.2f}"))
    top = max(rating, key=rating.get) if rating else None
    # Rating ancak karede bir kadın karakter varsa sayılır: karakter yokken (yumurta, krema,
    # hediye kutusu yakın planı) dbrating 'explicit' diyebiliyor (CG R2E03).
    female_present = genders is None or "female" in genders
    # Banyo da öyle: tek başına giyinik erkek lavabo başında 'bathtub' alıyor (CG R2E03 876. sn).
    if not female_present:
        out = [(c, r) for c, r in out if c != "banyo"]
    # Yalnız eşya: banyo sebebi yalnız 'bathtub'/'bath' ise ve yıkanma/su/çıplaklık desteği yoksa küvet eşyadır
    # (Cyberpunk S02E10 10:27: odadaki boş küvet 'bathtub 0.65', bathing/water ≤ 0.17, 3 sn atlanıyordu, 12 Ara).
    if BANYO_DESTEK and any(c == "banyo" for c, _ in out):
        destek_ = max(scene_tags.get(k, 0) for k in ("bathing", "water", "wet", "partially_submerged", "steam",
                                                      "nude", "completely_nude", "showering", "bubble_bath", "soap_bubbles"))
        if (all(r.split(":")[0] in ("bathtub", "bath") for c, r in out if c == "banyo") and destek_ < BANYO_DESTEK
                and max(scene_tags.get("bathtub", 0), scene_tags.get("bath", 0)) < BANYO_YALNIZ):
            out = [(c, r) for c, r in out if c != "banyo"]
    # Yakınlaşma için sahnede iki kişi gerekir: ya iki ayrı karakter ya da iki kişiyi birden
    # gösteren tek kırpım (pair_signal). Tek yüze, kayalığa 'kiss' dendi (MHA S3E02).
    # pair: bu koşul sağlandı mı (None: bilinmiyor, eleme yok).
    if pair is False:
        # Çok güçlü öpüşme kişi tespitinden bağımsız: segmentasyon yakın planda kişi bulamayabiliyor
        # (CSM E5 304 sn kiss 0.90, 0 iz)
        out = [(c, r) for c, r in out if c not in ("yakinlasma", "temas")
               or (c == "yakinlasma" and float(r.rsplit(":", 1)[1]) >= KISS_STRONG)]
    if top in level.ratings and female_present and rating[top] >= level.rating_min.get(top, 0):
        out.append((f"rating:{top}", f"rating:{top}:{rating[top]:.2f}"))
    return out


def scene_action(categories) -> tuple[str, bool] | None:
    """Kategorilerden en ağır aksiyon: (aksiyon, mute)."""
    acts = [CATEGORY_ACTION[c] for c in set(categories)]
    if not acts:
        return None
    action = max((a for a, _ in acts), key=ACTION_ORDER.get)
    return action, any(m for a, m in acts)
