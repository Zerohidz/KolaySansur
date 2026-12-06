"""Canlı (gerçek zamanlı) mod: ekran kuralı — sistem geleceği görmez, yalnız GECIKME_SN kadar önden bakar.

Ekran koruma vizyonunda görüntü ekrana 0,5 sn gecikmeli yansır: bir kare gösterilirken sistem 12 kare (24 fps) ilerisini
analiz etmiş olur. Çevrimdışı modda karar tüm filmi görerek verilir (bir izin herhangi bir örneği işaretliyse izin
TAMAMI karartılır); canlı modda bir kare, yalnız o kare + gecikme payına kadar görülenle verilen kararla çizilir.

Bu dosya canlı modu aynı boru hattı üstünde BENZETİR (tools/profil_gercek.py --canli):
  1. analiz: anahtar kare + yayma (K_MAX 8, hareket bütçesi 30), örnek 12 karede bir, kişi kırpımı iz başına en çok
     saniyede bir, kesme TransNet yerine kare farkı (TransNet ~1 sn ileri bakar), seçili CNN'ler TensorRT fp16
     (tools/fp16_ab.py ile açılma %0,086 ölçülen anahtarlar), VLM yok (CPU'da çekim başına saniyeler).
  2. karar: her ADIM karede bir, analiz o anki bilinen kareye (kare + gecikme) kırpılıp decide yeniden çalışır; çıkan
     işaretli izler yalnız o adımın karelerine uygulanır. İz, işaretlendiği andan GECIKME kadar öncesinden itibaren
     karartılır; daha önceki kareleri ekranda çoktan geçmiştir (canlı modun güvenlik bedeli, rapor §12).
  3. render: Cutie yayması yok, NVENC; sahne atlaması ekranda yapılamaz → o kareler tam bulanıklaştırılır.

Gerçek bir canlı oynatıcıda üç aşama aynı anda koşar (analiz GPU'da, karar CPU iş parçacığında, çizim + kodlama
NVENC'te); benzetim onları sırayla çalıştırıp her birinin süresini ayrı ölçer.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

GECIKME_SN = 0.5
ADIM = 6                    # kare: karar bu sıklıkla yenilenir (gerçek oynatıcıda sürekli)
K_MAX, BUTCE = 8, 30.0      # anahtar kare (kolaysansur/keyframe.py, tools/kf_sim.py ızgarası)
ORNEK = 12                  # kare: dönemsel örnek (çevrimdışı 6)
IZ_ORNEK = 24               # kare: aynı izin kişi kırpımı en sık bu kadar karede bir sınıflanır
FP16 = {"g_puan", "g_kafa", "g_yuz", "g_kimlik", "g_yas"}
OFF = 1_000_000
PENCERE_SN = 60.0           # karar penceresi: son bu kadar sn'de yaşayan izler (kimlik yayması, sahne devamı yeter)             # işaretli iz parçası numarası = özgün iz + OFF


def ayarla() -> None:
    """Canlı mod ayarlarını süreç içinde uygular (model oturumları açılmadan önce çağrılmalı)."""
    from . import gpu, keyframe
    from .gercek import avret
    from .gercek.backend import GercekBackend
    gpu.FP16 = set(FP16)
    avret.GPU = True
    keyframe.K_MAX, keyframe.MOTION_BUDGET = K_MAX, BUTCE
    GercekBackend.TRANSNET = False
    GercekBackend.VLM = False


def analiz(video, work, analyzer) -> dict:
    from .video import analyze_video
    return analyze_video(video, work, analyzer, sample_every=ORNEK, keyframe=True, track_resample=IZ_ORNEK)


def _kirp(a: dict, T: int, lo: int = 0) -> dict:
    """Analizi ilk T kareye kırpar; lo'dan önce biten izler ve örnekler düşer (kayan pencere: karar süresi film
    uzunluğundan bağımsız kalır). Kare listesi mutlak indeksli kalır; decide izleri yerinde böldüğü için penceredeki
    karakter kayıtları kopyalanır."""
    frames = list(a["frames"][:T])
    for f in range(lo):                     # pencere öncesi: karakter kaydı yok (izleri düştü)
        if "chars" in frames[f]:
            frames[f] = {**frames[f], "chars": []}
    for f in range(lo, T):
        fr = frames[f]
        if "chars" in fr:
            frames[f] = {**fr, "chars": [dict(c) for c in fr["chars"]]}
    tracks = {}
    for k, tr in a["tracks"].items():
        if tr["first"] >= T or tr["last"] < lo:
            continue
        # Örnek ve etiket sözlükleri kopyalanır: decide (gercek/prep.py) etiketleri yerinde iz cinsiyetine çeviriyor;
        # paylaşılırsa bir adımın (az örnekle verilmiş, yanlış olabilen) kararı sonraki adımların girdisi oluyordu
        tracks[k] = {**tr, "last": min(tr["last"], T - 1),
                     "samples": [{**s, "tags": dict(s["tags"])} for s in tr["samples"] if s["frame"] < T]}
    return {**a, "frames": frames, "frames_total": T, "tracks": tracks,
            "shots": [[s, min(e, T - 1)] for s, e in a["shots"] if s < T],
            "scene_samples": [s for s in a["scene_samples"] if lo <= s["frame"] < T]}


# Örnek-yerel tolerans (yalnız EKLER, decide'ın işaretlediği hiçbir şeyi kaldırmaz). Canlı modda iz örneği seyrek
# (kişi başı saniyede bir) ve iz kimliği anahtar kare eşleşmesine dayanıyor; kadın + erkek karışık iz decide'da
# "örneklerin çoğu erkek" kuralına takılıp kadın kısmı açık kalıyordu (Ocean's 2 dk canlı iz 159: 1433'te 1girl 0.86,
# sonraki 5 örnek 1boy 0.8; çevrimdışı ayrı iz, işaretli). Kural: bir karede kişinin önceki ya da sonraki bilinen
# örneğinin kendi sebebi varsa (o örneğin cinsiyetiyle, iz çoğunluğuna bakmadan) o kare karartılır.
YEREL = True
# Yeni iz toleransı (yalnız EKLER; yalnız tüm kadınları karartan seviyelerde). Örnek seyrek olduğu için izin ilk
# 1-2 örneği cinsiyeti belirlemeye yetmiyor; ilk örnek yanlışsa (kırpıma komşu girmiş) kadın sonraki örneklere kadar
# açık kalıyordu (Ocean's 2 dk 305-347: ilk örnek 1boy 0.84, beden skoru -0.049; ikinci örnek beden +0.05). İz
# YENI_MIN örneğe ulaşana kadar, örneklerinden biri açıkça kadın diyorsa (beden skoru >= YENI_BEDEN ya da yüzden kız)
# ve yüzden kesin erkek görülmediyse karartılır. Kanıt şartsız hali (her yeni iz karanlık) kalabalıkta herkesi
# kararttı: fazladan %492.
YENI_MIN = 3
# Yapışkan işaret (yalnız EKLER): bir iz bir adımda işaretlenince iz bitene kadar işaretli kalır. Çevrimdışı karar izin
# tamamına bakar; canlıda kanıt az örnekle oran eşiğini geçip sonra sebepsiz örnekler gelince oran düşüyor ve iz
# yeniden AÇILIYORDU (Ocean's 2 dk orta: taytlı kadın 14,7 sn karartılı, 15,2 sn açık).
YAPISKAN = True
# İstisna: decide o adımda işaretlemiyorsa ve erkek kanıtı varsa (yüzden kesin erkek >= 1 ya da bedenden kesin erkek
# >= 2 örnek) iz yapışkanlıktan çıkar. Ocean's 20-24 sn öndeki erkek oyuncu; 17,5-22 sn öndeki bulanık el/erkek (ilk
# örnekleri belirsiz → varsayılan kadın, 4 sn yapışık kaldı; kullanıcı QC 2026-12-05).
YAPISKAN_YUZ, YAPISKAN_BEDEN = 1, 2
BEDEN_ERKEK = -0.03            # kadin_skor: bedenden kesin erkek (kadın kümesi ~ +0.02..+0.05)
# Yüzden erkek düzeltmesi (decide işaretini KALDIRIR, tek istisna): yalnız 'kadin:' sebebiyle işaretli izde yüzden
# kesin erkek >= YUZ_ERKEK_MIN örnek ve kız yüzü (1girl >= 0.5) hiç yoksa işaret düşer. gercek/prep.py beden skorunu
# (>= 0.02) yüzün önüne koyuyor; çevrimdışında izin onlarca örneğinin ortancası bu eşiğin altında kalıyor, canlıda 2-3
# örnekle uzun saçlı erkek eşiği geçip kararıyordu (Ocean's 15-22 sn patenci: yüz 1boy 0.997 / 0.904, beden +0.03;
# çevrimdışı 80 örnek, 25 kesin erkek yüz, beden ortancası 0.016 → erkek).
YUZ_ERKEK_MIN = 2
YUZ_KESIN = 0.85
YENI_BEDEN = 0.02              # gercek/prep.py BODY_OVER_FACE: beden "açıkça kadın"


def _yerel(at: dict, level_name: str, T: int) -> dict[int, list[str]]:
    """İz → [(örnek karesi, sebepler)] (yalnız sebebi olan, T'den önce bilinen örnekler)."""
    from .decide import FEMALE_SPECIFIC, character_reasons, gender, mixed_crop
    from .rules import CHILD_MIN, get_level
    level = get_level(level_name)
    if level.all_women:                     # decide ile aynı (gerçek mod, kolaysansur/gercek/prep.py)
        from dataclasses import replace
        from .gercek.prep import MIN_CHAR_H
        level = replace(level, min_char_height=min(level.min_char_height, MIN_CHAR_H))
    out = {}
    for tid, tr in at["tracks"].items():
        ss = []
        for s in tr["samples"]:
            if s["frame"] >= T:
                continue
            tg = s["tags"]
            r = character_reasons(tg, s["booru"], level, s.get("h", 1.0), True, False)
            if mixed_crop(tg, 1):
                r = [x for x in r if x.rsplit(":", 1)[0] in FEMALE_SPECIFIC]
            if gender(tg) == "male" or (level.all_women and tg.get("child", 0) >= CHILD_MIN):
                r = [x for x in r if not x.startswith("kadin:")]
            ss.append((s["frame"], r))
        if any(r for _, r in ss):
            out[int(tid)] = ss
    return out


def _yeni_iz(a: dict, T: int) -> set[int]:
    """Henüz YENI_MIN örneğe ulaşmamış, kadın kanıtı olan, yüzden kesin erkek görülmemiş izler (ham etiketlerle, kırpılmamış analizden)."""
    out = set()
    for tid, tr in a["tracks"].items():
        if tr["first"] >= T:
            continue
        ss = [s for s in tr["samples"] if s["frame"] < T]
        if len(ss) >= YENI_MIN:
            continue
        if any("yas" in s["tags"] and s["tags"].get("1boy", 0) >= YUZ_KESIN and s["tags"].get("1girl", 0) < 0.3
               for s in ss):
            continue
        if any(s["tags"].get("kadin_skor", -1) >= YENI_BEDEN
               or ("yas" in s["tags"] and s["tags"].get("1girl", 0) >= 0.5 > s["tags"].get("1boy", 0)) for s in ss):
            out.add(int(tid))
    return out


def _erkek_kanit(a: dict, tid: str, T: int) -> tuple[int, int, int]:
    """İzin T'den önce bilinen örneklerinde (ham etiket): yüzden kesin erkek, bedenden kesin erkek, kız yüzü sayısı.
    decide'ın böldüğü yeni iz numarası analizde yok → (0, 0, 0)."""
    tr = a["tracks"].get(tid)
    if tr is None:
        return 0, 0, 0
    yuz = beden = kiz = 0
    for s in tr["samples"]:
        if s["frame"] >= T:
            continue
        t = s["tags"]
        if "yas" in t and t.get("1boy", 0) >= YUZ_KESIN and t.get("1girl", 0) < 0.3:
            yuz += 1
        if "yas" in t and t.get("1girl", 0) >= 0.5:
            kiz += 1
        if t.get("kadin_skor", 0) <= BEDEN_ERKEK and t.get("1boy", 0) >= 0.8 and t.get("1girl", 0) < 0.3:
            beden += 1
    return yuz, beden, kiz


def _yerel_sebep(ss: list, f: int) -> list[str]:
    if YAPISKAN:                            # kanıt görülen iz bundan sonra hep karanlık (ss: bilinen örnekler)
        return [x for _, r in ss for x in r]
    import bisect
    fr = [x for x, _ in ss]
    i = bisect.bisect_right(fr, f)
    r = []
    if i > 0:
        r += ss[i - 1][1]
    if i < len(ss):
        r += ss[i][1]
    return r


def _ortak_maskeler(work: Path, kap: int):
    """Karar adımları arasında paylaşılan maske önbelleği: video._Masks (özet önbelleği dahil), en çok `kap` kare."""
    import cv2
    from .video import _Masks

    class _Ortak(_Masks):
        def __call__(self, f: int):
            v = self.cache.get(f)
            if v is None:
                v = self.cache[f] = cv2.imread(str(self.work / "masks" / f"{f:06d}.png"), cv2.IMREAD_GRAYSCALE)
                while len(self.cache) > kap:
                    self.cache.pop(next(iter(self.cache)))
            return v

    return _Ortak(work)


def nedensel_karar(work, level: str) -> tuple[dict, dict, dict]:
    """Ekran kuralıyla karar. Dönüş: (render için analiz, karar, istatistik)."""
    from . import video
    from .video import decide
    work = Path(work)
    a = json.loads((work / "analysis.json").read_text())
    cc_p = work / "ccip.npy"
    cc = np.load(cc_p) if cc_p.exists() else None
    fps, N = a["fps"], a["frames_total"]
    L = int(round(GECIKME_SN * fps))
    tara_p, tam_p = work / "tara.npz", work / "tara_tam.npz"
    tara = None
    if tara_p.exists() or tam_p.exists():
        if not tam_p.exists():
            tara_p.replace(tam_p)
        with np.load(tam_p) as z:            # Windows: açık kalan npz dosyayı kilitliyor
            tara = {k: z[k] for k in z.files}
    per_frame: list[dict | None] = [None] * N
    sahne: list[dict | None] = [None] * N
    sureler, n_yerel, n_yeni, yapis, n_yuz_erkek = [], 0, 0, {}, 0
    from .rules import get_level
    seviye = get_level(level)
    # Maskeler karar boyunca değişmez: decide her çağrıda yeni _Masks açıp _link_continuation için aynı kareleri diskten
    # yeniden okuyordu (upstream birleşmesi 2026-12-05: karar 58 → 203 sn, imread + isin + dilate ~45 sn). Tek, pencere
    # boyu önbellekli yükleyici paylaşılır.
    eski_masks = video._Masks
    ortak = _ortak_maskeler(work, int(PENCERE_SN * fps) + L + ADIM)
    video._Masks = lambda _w: ortak
    try:
        for c in range(0, N, ADIM):
            T = min(N, c + L + 1)
            at = _kirp(a, T, max(0, T - int(PENCERE_SN * fps)))
            if tara is not None:
                keep = tara["frame"] < T
                np.savez(tara_p, **{k: (v[keep] if v.ndim and len(v) == len(keep) and k not in ("nn_classes",) else v)
                                    for k, v in tara.items()})
            t0 = time.perf_counter()
            d = decide(at, level, cc, work)
            sureler.append(time.perf_counter() - t0)
            fl = dict(d["flagged_tracks"])
            dusen = set()
            if seviye.all_women and YUZ_ERKEK_MIN:
                for t_ in list(fl):
                    if all(r.startswith("kadin:") for r in fl[t_]["reasons"]):
                        yuz, _, kiz = _erkek_kanit(a, t_, T)
                        if yuz >= YUZ_ERKEK_MIN and not kiz:
                            del fl[t_]
                            dusen.add(int(t_))
                            n_yuz_erkek += 1
            if YAPISKAN:
                for t_, v_ in fl.items():
                    yapis.setdefault(t_, v_)
                for t_ in list(yapis):
                    if t_ not in fl:
                        yuz, beden, _ = _erkek_kanit(a, t_, T)
                        if yuz >= YAPISKAN_YUZ or beden >= YAPISKAN_BEDEN:
                            del yapis[t_]
                fl = {**yapis, **fl}
            yer = _yerel(at, level, T) if YEREL else {}
            yeni = _yeni_iz(a, T) if YENI_MIN and seviye.all_women else set()
            for f in range(c, min(c + ADIM, N)):
                fr = at["frames"][f]
                if "chars" in fr:
                    pf = {}
                    for k, ch in enumerate(fr["chars"]):
                        if str(ch["track"]) in fl:
                            pf[k] = fl[str(ch["track"])]
                        elif ch["track"] in dusen:
                            continue
                        elif ch["track"] in yer and (r := _yerel_sebep(yer[ch["track"]], f)):
                            pf[k] = {"reasons": sorted(set(r)), "gender": "yerel"}
                            n_yerel += 1
                        elif ch["track"] in yeni:
                            pf[k] = {"reasons": ["yeni_iz"], "gender": "yeni"}
                            n_yeni += 1
                    per_frame[f] = pf
            for s in d["scenes"]:
                a_, b_ = max(c, int(s["start"] * fps)), min(c + ADIM, N, int(np.ceil(s["end"] * fps)))
                for f in range(a_, b_):
                    sahne[f] = s
    finally:
        video._Masks = eski_masks
        if tara is not None:
            tam_p.replace(tara_p)

    # Render girdisi: işaretli karelerdeki karakter iz numarası özgün + OFF (işaretsiz kısım özgün numarada kalır)
    out = json.loads((work / "analysis.json").read_text())
    flagged, span = {}, {}
    for f, fl in enumerate(per_frame):
        if not fl:
            continue
        for k, info in fl.items():
            ch = out["frames"][f]["chars"][k]
            new = ch["track"] + OFF
            ch["track"] = new
            flagged[str(new)] = info
            lo, hi = span.get(new, (f, f))
            span[new] = (min(lo, f), max(hi, f))
    for new, (lo, hi) in span.items():
        tr = out["tracks"][str(new - OFF)]
        out["tracks"][str(new)] = {**tr, "first": lo, "last": hi,
                                   "samples": [s for s in tr["samples"] if lo <= s["frame"] <= hi]}
        flagged[str(new)] = {**flagged[str(new)], "first": lo, "last": hi}
    scenes, f = [], 0
    while f < N:
        if sahne[f] is None:
            f += 1
            continue
        g = f
        while g + 1 < N and sahne[g + 1] is not None:
            g += 1
        s = sahne[f]
        scenes.append({**s, "start_frame": f, "end_frame": g, "start": round(f / fps, 3), "end": round((g + 1) / fps, 3),
                       "action": "blur", "mute": bool(s.get("mute") or s.get("action") == "skip")})
        f = g + 1
    karar = {"level": level, "scenes": scenes, "flagged_tracks": flagged, "canli": True}
    # Biriken gecikme: karar adımları sırayla, her ADIM/fps saniyede bir gelir; bütçeyi aşan adım sonrakileri bekletir.
    # Tek adımın bütçeyi aşması sorun değil, birikim önden bakma payını (GECIKME_SN) yemedikçe.
    gec, gec_max, adim_sn = 0.0, 0.0, ADIM / fps
    for t_ in sureler:
        gec = max(0.0, gec + t_ - adim_sn)
        gec_max = max(gec_max, gec)
    ist = {"karar_cagri": len(sureler), "karar_ort_sn": round(float(np.mean(sureler)), 3) if sureler else 0,
           "karar_max_sn": round(float(np.max(sureler)), 3) if sureler else 0, "karar_top_sn": round(sum(sureler), 2),
           "karar_asan_adim": int(sum(t_ > adim_sn for t_ in sureler)), "karar_birikim_max_sn": round(gec_max, 3),
           "adim_sn": round(ADIM / fps, 3), "iz": len(flagged), "sahne": len(scenes), "yerel_kare_kisi": n_yerel, "yeni_kare_kisi": n_yeni, "yuz_erkek_dusen": n_yuz_erkek}
    return out, karar, ist


def render(work, level: str, out_path, analysis: dict, karar: dict, encoder: str = "nvenc"):
    from .video import render_video
    return render_video(work, level, out_path, quiet=True, propagate=False, hardsub="off", encoder=encoder,
                        analysis=analysis, decision=karar)
