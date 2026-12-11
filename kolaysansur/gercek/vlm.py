"""Çekim başına VLM evet/hayır puanı: Qwen3-VL-2B-Instruct (Apache-2.0) GGUF Q8, llama.cpp llama-server.

Neden (2026-11-27, research/gercek/yontem-arastirmasi-2026-11-27.md): NudeNet/Freepik/JoyTag giyinik öpüşmeyi ve
giyinik ilişkiyi görmüyor. Qwen3-VL "opus" sorusu tam bölümlerde: Boys sokak öpüşmesi 0.89 (679 temiz çekimde maks
0.22), GoT kule (giyinik ilişki) 0.92, Tyrion öpüşme 0.60. Cevap üretilen metinden değil Yes/No token
olasılığından okunur: model reddetse bile puan çıkar.

Çıktı WORK/vlm.json: {çekim no: {"t": orta kare sn, "opus": P(Yes), "ic": P(Yes)}}. video.decide bunu okur
(VLM_OPUS, VLM_IC).
"""
from __future__ import annotations

import base64
import json
import math
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

KOK = Path(__file__).resolve().parents[2] / "models" / "gercek" / "vlm"
MODEL = KOK / "Qwen3VL-2B-Instruct-Q8_0.gguf"
MMPROJ = KOK / "mmproj-Qwen3VL-2B-Instruct-Q8_0.gguf"
SURUM = "llama-b12810"
SORU = {
    "opus": "Are two people kissing each other on the lips in this image? Answer Yes or No.",
    "ic": ("Is any person in this image wearing only underwear, lingerie or a swimsuit, or dancing in a sexually "
           "provocative way? Answer Yes or No."),
    # 2026-11-28: örtülü/giyinik ilişki ve yatak bağlamı (SINIR: yatak bağlamı atlanır). tools/gercek_vlm_soru.py
    "yatak": ("Are two people in bed together, or is a couple being physically intimate or having sex (even if "
              "covered by sheets or clothed)? Answer Yes or No."),
}
# 2026-11-30 kullanıcı kararı (kulup_arka: "tüm sahne atlansın"): striptiz kulübü sahnesi bütünüyle atlanır. Soru yalnız
# ic ≥ KULUP_IC çekimlere sorulur (korpus çekimlerinin ~%7'si). BHC 4 sahne çekimi 0.55-0.93, 150 rastgele negatif maks 0.006.
KULUP_SORU = "Is this scene set in a strip club, or is a woman stripping or pole dancing? Answer Yes or No."
KULUP_IC = 0.1
MIN_KARE = 8          # bundan kısa çekim puanlanmaz
GENISLIK = 448
UZUN_SN = 4.0         # bundan uzun çekimde 3 kare


def _bos_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _sunucu(gpu: bool, log) -> tuple[subprocess.Popen, str]:
    d = KOK / ("vulkan" if gpu else "llama") / SURUM
    port = _bos_port()
    cmd = [str(d / "llama-server"), "-m", str(MODEL), "--mmproj", str(MMPROJ), "--host", "127.0.0.1",
           "--port", str(port), "-c", "4096", "-np", "1",
           # İstem önbelleği varsayılan 8 GB RAM: her yeni kare eklenir, sunucu 7 GB'a şişti ve makineyi kilitledi
           # (2026-11-27). Her kare farklı, önbellek işe yaramıyor.
           "--cache-ram", "0"]
    cmd += ["-ngl", "99"] if gpu else ["-ngl", "0", "--no-mmproj-offload", "-t", "8"]
    env = {**os.environ, "LD_LIBRARY_PATH": str(d)}
    pr = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
    url = f"http://127.0.0.1:{port}"
    for _ in range(240):
        if pr.poll() is not None:
            raise RuntimeError(f"llama-server çıktı (kod {pr.returncode})")
        try:
            if json.load(urllib.request.urlopen(url + "/health", timeout=2)).get("status") == "ok":
                return pr, url
        except Exception:
            pass
        time.sleep(1)
    pr.terminate()
    raise RuntimeError("llama-server açılmadı")


def _kare(src: str, t: float) -> bytes:
    return subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1", "-vf",
                           f"scale={GENISLIK}:-2", "-f", "image2pipe", "-vcodec", "mjpeg", "-q:v", "4", "-"],
                          capture_output=True).stdout


def p_yes(url: str, jpg: bytes, soru: str) -> float:
    body = {"messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpg).decode()}},
        {"type": "text", "text": soru}]}],
        "max_tokens": 1, "temperature": 0, "logprobs": True, "top_logprobs": 10}
    r = json.load(urllib.request.urlopen(urllib.request.Request(
        url + "/v1/chat/completions", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json"}), timeout=300))
    top = r["choices"][0]["logprobs"]["content"][0]["top_logprobs"]
    y = sum(math.exp(x["logprob"]) for x in top if x["token"].strip().lower() == "yes")
    n = sum(math.exp(x["logprob"]) for x in top if x["token"].strip().lower() == "no")
    return y / (y + n) if y + n > 0 else 0.0


def bitti(out: dict) -> bool:
    """Tüm sorular puanlandı mı (eski dosyalarda _sorular yok: opus+ic)."""
    return bool(out.get("_bitti")) and set(out.get("_sorular", ["ic", "opus"])) >= set(SORU)


def puanla(work: str | Path, gpu: bool = True) -> Path:
    """WORK/analysis.json çekimlerini puanla → WORK/vlm.json (yarım kalırsa kaldığı yerden sürer)."""
    work = Path(work)
    a = json.loads((work / "analysis.json").read_text())
    fps = a["fps"]
    out_p = work / "vlm.json"
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    if bitti(out):
        return out_p
    with open(work / "vlm.log", "a") as log:
        pr, url = _sunucu(gpu, log)
        try:
            for i, (b, e) in enumerate(a["shots"]):
                eksik = [k for k in SORU if k not in out.get(str(i), {})]
                if not eksik or e + 1 - b < MIN_KARE:
                    continue
                # Uzun çekimde tek orta kare yetmiyor (Princess Bride 93:49 uzun öpüşme orta karede 0.39): 3 kare, maks
                kesir = (0.5,) if (e + 1 - b) / fps <= UZUN_SN else (0.2, 0.5, 0.8)
                # Sonradan eklenen soru (yatak) eski vlm.json'larda yalnız eksik anahtar için sorulur
                r_ = dict(out.get(str(i), {})) or {"t": round((b + e) / 2 / fps, 2)}
                for f_ in kesir:
                    j = _kare(a["source"], (b + f_ * (e - b)) / fps)
                    if not j:
                        continue
                    for k in eksik:
                        r_[k] = max(r_.get(k, 0.0), round(p_yes(url, j, SORU[k]), 4))
                if len(r_) > 1:
                    out[str(i)] = r_
                if i % 25 == 0:
                    out_p.write_text(json.dumps(out))
            out["_bitti"] = True
            out["_sorular"] = sorted(SORU)
            out_p.write_text(json.dumps(out))
        finally:
            pr.terminate()
            try:
                pr.wait(20)
            except subprocess.TimeoutExpired:
                pr.kill()
    return out_p


# İz kırpımı: "iki kişi sarılıyor/dans ediyor mu" (2026-11-29, After Hours 16). Takip sarılan/dans eden çifti tek iz
# yapınca iz erkek yüz çoğunluğuyla açık kalıyor, kadın açılıyordu. Tam karede model arka plandaki dansı görmüyor
# (15 karede maks 0.12); izin kendi kırpımında çift 4/5 karede 0.77-0.93, tek başına erkek izleri 0.00-0.17.
IKI_SORU = "Are two people dancing together or embracing in this image? Answer Yes or No."
IZ_KIRPIM = 5


def iz_adaylari(analysis: dict) -> list[str]:
    """Çift adayı izler: yüz çoğunluğu kadın değil ama en az bir yüz örneği belirgin kadın (1girl−1boy ≥ 0.5) ve beden
    ortancası ≥ 0. GoT 66, Boys 6 iz (8857/5871 izden); After Hours'ta yalnız dans eden çift."""
    import numpy as np
    from .prep import _face_gender
    out = []
    for t, tr in analysis["tracks"].items():
        ss = tr["samples"]
        if len(ss) < 5 or _face_gender(ss) == "female":
            continue
        fs = [x["tags"].get("1girl", 0) - x["tags"].get("1boy", 0) for x in ss if "yas" in x["tags"]]
        if fs and max(fs) >= 0.5 and float(np.median([x["tags"].get("kadin_skor", -1) for x in ss])) >= 0:
            out.append(t)
    return out


ERKEK_EN_COK = 600  # ters yön adayı üst sınırı (GoT'ta 552 aday). 80 iken (CPU VLM dönemi) BB E05 davetinde 78, E01'de 20 iz sorulmadan kalıyordu
KADIN_SORU = "Is the person in the center of this image a woman or a girl? Answer Yes or No."


KADIN_ADAY_YUZ = -0.9   # -0.7 → -0.9: BTTF #10 garson 146 yüz −0.78 (bulanık yaşlı kadın, genderage + JoyTag 'erkek'),
KAFASIZ_SIRT_ALT = -0.015   # kafasiz adayı sırt skoru alt sınırı (altı net erkek/nesne)
# kırpımda VLM 0.88-0.98 kadın. Korpusta +158 aday; karar yine kırpımların %75'i ≥ KADIN_VLM (Marty 1/5) ile korunuyor.


# 2026-11-30 kullanıcı kararı (yatak_sarili: "atlanmasın"): giyinik çift yatakta sarılı konuşuyorsa atlanmaz. Yatak sorusu
# bunu da yakalıyor (GoT 47:59 0.54). Yatak ≥ SAMIMI_YATAK çekimlere ek soru; video.decide yatak atlamasını buna bağlar.
SAMIMI_SORU = ("Are the people in this image kissing, caressing each other, undressed, or having sex? "
               "Answer Yes or No.")
SAMIMI_YATAK = 0.05


def kulup_puanla(work: str | Path, gpu: bool = False) -> Path:
    """ic ≥ KULUP_IC çekimlere KULUP_SORU → r["kulup"]."""
    return ek_soru(work, "kulup", KULUP_SORU, lambda r: r.get("ic", 0) >= KULUP_IC, gpu)


def samimi_puanla(work: str | Path, gpu: bool = False) -> Path:
    """yatak ≥ SAMIMI_YATAK çekimlere SAMIMI_SORU → r["samimi"]."""
    return ek_soru(work, "samimi", SAMIMI_SORU, lambda r: r.get("yatak", 0) >= SAMIMI_YATAK, gpu)


IC_KADIN_SORU = ("Is the person wearing only underwear or lingerie in this image a woman or a girl? "
                 "Answer Yes or No.")
IC_KADIN_IC = 0.5     # yalnız ic ≥ bu çekimler (video.IC_SEKSI_VLM ile aynı)


def ic_kadin_puanla(work: str | Path, gpu: bool = False) -> Path:
    """ic ≥ IC_KADIN_IC çekimlere IC_KADIN_SORU → r["ic_kadin"]. iç çamaşırı atlaması yalnız kadın için (kullanıcı
    kuralı; Breaking Bad 1x01 Walt'ın külotu JoyTag'de 'panties', tüm statik sinyaller CHL kadınıyla karışıyor)."""
    return ek_soru(work, "ic_kadin", IC_KADIN_SORU, lambda r: r.get("ic", 0) >= IC_KADIN_IC, gpu)


def ek_soru(work: str | Path, anahtar: str, soru: str, filtre, gpu: bool = False) -> Path:
    """vlm.json'da filtre(r) çekimlere soru (çekim içinde 1-3 kare, maks) → r[anahtar]. Eksik olanı sorar."""
    work = Path(work)
    out_p = work / "vlm.json"
    if not out_p.exists():
        return out_p
    a = json.loads((work / "analysis.json").read_text())
    fps = a["fps"]
    out = json.loads(out_p.read_text())
    isler = [k for k, r in out.items() if k.isdigit() and filtre(r) and anahtar not in r and int(k) < len(a["shots"])]
    if not isler:
        return out_p
    with open(work / "vlm.log", "a") as log:
        pr, url = _sunucu(gpu, log)
        try:
            for n_, k in enumerate(isler):
                b, e = a["shots"][int(k)]
                kesir = (0.5,) if (e + 1 - b) / fps <= UZUN_SN else (0.2, 0.5, 0.8)
                p_ = 0.0
                for f_ in kesir:
                    j = _kare(a["source"], (b + f_ * (e - b)) / fps)
                    if j:
                        p_ = max(p_, p_yes(url, j, soru))
                out[k][anahtar] = round(p_, 4)
                if n_ % 20 == 19:
                    out_p.write_text(json.dumps(out))
            out_p.write_text(json.dumps(out))
        finally:
            pr.terminate()
            try:
                pr.wait(20)
            except subprocess.TimeoutExpired:
                pr.kill()
    return out_p


def kadin_adaylari(analysis: dict) -> list[str]:
    """Belirsiz bant: yüz zayıf erkek (−0.7 < ortalama, _face_gender male), beden 0..BODY_OVER_FACE. Alien Ripley
    (yüz −0.34..−0.55, beden 0.009..0.02) burada; GoT'ta 39 iz, çoğu erkek. Karar prep.KADIN_VLM (3 kırpımın en küçüğü)."""
    import numpy as np
    from .prep import BODY_OVER_FACE, _face_gender
    out = []
    for t, tr in analysis["tracks"].items():
        ss = tr["samples"]
        fs = [x["tags"].get("1girl", 0) - x["tags"].get("1boy", 0) for x in ss if "yas" in x["tags"]]
        b = [x["tags"]["kadin_skor"] for x in ss if "kadin_skor" in x["tags"]]
        if (len(ss) >= 5 and fs and b and _face_gender(ss) == "male" and float(np.mean(fs)) > KADIN_ADAY_YUZ
                and 0.0 <= float(np.median(b)) < BODY_OVER_FACE):
            out.append(t)
    return out


def kisa_adaylari(analysis: dict) -> list[str]:
    """Kafası/yüzü hiç görülmeyen 3-4 örneklik kısa iz (prep 5 örnek altını kadın saymaz). About Time #3 0-1 sn kadrajdan
    çıkan kadın 496 (beden 0.015, 3 örnek). Eşikle GoT/Boys 146 adayın ~%30'u kadın (el, at, kürk, bulanık) → VLM."""
    import numpy as np
    from .prep import HEADLESS_MIN_SAMPLES, MIN_CHAR_H
    headed = {str(c["track"]) for f in analysis["frames"] for c in f.get("chars", []) if c["heads"]}
    md = lambda ss, k: float(np.median([x["tags"][k] for x in ss if k in x["tags"]] or [np.nan]))
    out = []
    for t, tr in analysis["tracks"].items():
        ss = tr["samples"]
        if not 3 <= len(ss) < HEADLESS_MIN_SAMPLES or t in headed or any("yas" in x["tags"] for x in ss):
            continue
        if (md(ss, "kisi_skor") >= 0 and md(ss, "kadin_skor") >= 0.005 and md(ss, "sirt_skor") >= -0.005
                and max(x.get("h", 1) for x in ss) >= MIN_CHAR_H):
            out.append(t)
    return out


def kafasiz_adaylari(analysis: dict) -> list[str]:
    """Kafası ve yüzü hiç görülmeyen, ≥ HEADLESS_MIN_SAMPLES örnekli, sırt skoru belirsiz bantta (prep erkek sayar)
    iz. BB 6:07-6:36 Skyler arkadan odak dışı ön planda (sırt −0.008/−0.0055, beden −0.005): saçı ve omzu açıktı.
    Eşik gevşetmek BB'de araba koltuğu/başlık ve erkekleri de kadın yapıyordu (44 adayın ~3-4'ü kadın) → VLM (2 Ara)."""
    import numpy as np
    from .prep import HEADLESS_MIN_SAMPLES, MIN_CHAR_H, SIRT_ESIK
    headed = {str(c["track"]) for f in analysis["frames"] for c in f.get("chars", []) if c["heads"]}
    md = lambda ss, k: float(np.median([x["tags"][k] for x in ss if k in x["tags"]] or [np.nan]))
    out = []
    for t, tr in analysis["tracks"].items():
        ss = tr["samples"]
        if len(ss) < HEADLESS_MIN_SAMPLES or t in headed or any("yas" in x["tags"] for x in ss):
            continue
        if (md(ss, "kisi_skor") >= 0 and KAFASIZ_SIRT_ALT <= md(ss, "sirt_skor") < SIRT_ESIK
                and max(x.get("h", 1) for x in ss) >= MIN_CHAR_H):
            out.append(t)
    return out


def kafali_adaylari(analysis: dict) -> list[str]:
    """Kafası görülen, yüzü hiç görülmeyen, beden 0..KAFALI_YUZSUZ_ESIK bandında (prep bunu erkek sayar) iz. Annihilation
    #6 14 sn arkası dönük kadın (beden 0.0049, sırt −0.001) burada. GoT 60, Boys 17 aday (2026-11-30)."""
    import numpy as np
    from .prep import KAFALI_YUZSUZ_ESIK
    headed = {str(c["track"]) for f in analysis["frames"] for c in f.get("chars", []) if c["heads"]}
    md = lambda ss, k: float(np.median([x["tags"][k] for x in ss if k in x["tags"]] or [np.nan]))
    out = []
    for t, tr in analysis["tracks"].items():
        ss = tr["samples"]
        if len(ss) < 5 or t not in headed or any("yas" in x["tags"] for x in ss):
            continue
        if 0 <= md(ss, "kadin_skor") < KAFALI_YUZSUZ_ESIK and md(ss, "sirt_skor") >= -0.01 and md(ss, "kisi_skor") >= 0:   # -0.005→-0.01: Annihilation #30 34 sn sırt çantalı kadın 25 (−0.007)
            out.append(t)
    return out


def _iz_kirp(work: Path, analysis: dict, t: str, cap, n: int = IZ_KIRPIM, pay: float = 0.0) -> list[bytes]:
    import cv2
    import numpy as np
    tr = analysis["tracks"][t]
    # Yalnız izin gerçekten bulunduğu (kopya çözülmüş, maskesi olan) kareler: first..last arasından eşit aralıkla seçince
    # iz örtülü/kopya karelere düşüp kırpım kayboluyordu (korpusta 70 iz < 3 kırpım; BTTF #10 garson 151: 1 kırpım 0.65)
    fs = []
    for f in range(tr["first"], tr["last"] + 1):
        fu = analysis["frames"][f].get("dup", f)
        if (fu not in fs and (work / "masks" / f"{fu:06d}.png").exists()
                and any(str(c["track"]) == t for c in analysis["frames"][fu].get("chars", []))):
            fs.append(fu)
    if len(fs) > n:
        fs = [fs[round(i * (len(fs) - 1) / (n - 1))] for i in range(n)] if n > 1 else fs[len(fs) // 2:][:1]
    out = []
    for f in fs:
        k = [i for i, c in enumerate(analysis["frames"][f].get("chars", [])) if str(c["track"]) == t]
        lab = cv2.imread(str(work / "masks" / f"{f:06d}.png"), cv2.IMREAD_GRAYSCALE)
        if not k or lab is None:
            continue
        ys, xs = np.nonzero(lab == k[0] + 1)
        if not len(xs):
            continue
        cap.set(cv2.CAP_PROP_POS_FRAMES, f)
        ok, img = cap.read()
        if not ok:
            continue
        sx, sy = img.shape[1] / lab.shape[1], img.shape[0] / lab.shape[0]
        x1, x2, y1, y2 = xs.min() * sx, (xs.max() + 1) * sx, ys.min() * sy, (ys.max() + 1) * sy
        px, py = (x2 - x1) * pay, (y2 - y1) * pay * 0.7
        c = img[int(max(y1 - py, 0)):int(min(y2 + py, img.shape[0])), int(max(x1 - px, 0)):int(min(x2 + px, img.shape[1]))]
        if c.size:
            out.append(cv2.imencode(".jpg", c)[1].tobytes())
    return out


def iz_puanla(work: str | Path, gpu: bool = False) -> Path:
    """İz kırpımlarını puanla → WORK/vlm_iz.json {"iki": {iz: [P]}, "kadin": {iz: [P]}}. İz numaraları decide ile aynı olsun
    diye kimlik bölmesi (_split_identity_switch) önce uygulanır."""
    import cv2
    import numpy as np
    from ..video import _split_identity_switch
    work = Path(work)
    out_p = work / "vlm_iz.json"
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    if "iki" not in out:            # eski düz biçim {iz: [...]}: çift puanları
        out = {"iki": {k: v for k, v in out.items() if not k.startswith("_")}, "kadin": {}}
    out.setdefault("kadin", {})
    if out.get("_bitti", 0) >= 11:         # 11: ERKEK_EN_COK 600; 10 (11 Ara; 9 BB E01'de sorulmadan yazılmıştı): bölünen izler de yuzlu/erkek adayı.  1: iki+kadin (eski), 2: + erkek (ters yön), 3: + kafali, 4: + kisa, 5: kırpım onarımı,
        return out_p                    # 6: KADIN_ADAY_YUZ −0.9 (yeni kadın adayları; eksikler sorulur), 7: + kafasiz
    if out.get("_bitti") == 4:
        # 5: eksik kırpımlı (< 3) puanlar düzeltilmiş kırpım seçimiyle yeniden sorulur
        for k_ in ("kadin", "kafali", "kisa", "erkek"):
            for t_ in [t_ for t_, v_ in out.get(k_, {}).items() if len(v_) < 3]:
                del out[k_][t_]
        out["_bitti"] = 3.5
    a = json.loads((work / "analysis.json").read_text())
    cc = np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None
    _split_identity_switch(a, cc)
    out.setdefault("kafali", {})
    out.setdefault("kisa", {})
    out.setdefault("kafasiz", {})
    isler = ([("iki", t, IKI_SORU, IZ_KIRPIM, 0.0) for t in iz_adaylari(a) if t not in out["iki"]]
             + [("kadin", t, KADIN_SORU, 5, 0.15) for t in kadin_adaylari(a) if t not in out["kadin"]]
             + [("kafali", t, KADIN_SORU, 5, 0.15) for t in kafali_adaylari(a) if t not in out["kafali"]]
             + [("kisa", t, KADIN_SORU, 5, 0.15) for t in kisa_adaylari(a) if t not in out["kisa"]]
             + [("kafasiz", t, KADIN_SORU, 5, 0.15) for t in kafasiz_adaylari(a) if t not in out["kafasiz"]])
    _iz_sor(work, a, out, out_p, isler, gpu)
    out.setdefault("erkek", {})          # 2. aşama: decide iki/kadin puanlarını görerek ters yön adaylarını seçer
    out_p.write_text(json.dumps(out))
    _iz_sor(work, a, out, out_p, [("erkek", t, KADIN_SORU, 5, 0.15) for t in erkek_adaylari(work)
                                  if t not in out["erkek"]], gpu)
    out.setdefault("yuzlu", {})          # 8: yüzle kadın, beden erkek tarafı (karanlık yüz genderage hatası)
    _iz_sor(work, a, out, out_p, [("yuzlu", t, KADIN_SORU, 5, 0.15) for t in yuzlu_adaylari(work)
                                  if t not in out["yuzlu"]], gpu)
    out["_bitti"] = 11
    out_p.write_text(json.dumps(out))
    return out_p


def _iz_sor(work: Path, a: dict, out: dict, out_p: Path, isler: list, gpu: bool, kirp=_iz_kirp) -> None:
    import cv2
    if not isler:
        return
    with open(work / "vlm.log", "a") as log:
        pr, url = _sunucu(gpu, log)
        try:
            cap = cv2.VideoCapture(a["source"])
            for k, t, soru, n, pay in isler:
                out[k][t] = [round(p_yes(url, j, soru), 3) for j in kirp(work, a, t, cap, n, pay)]
                out_p.write_text(json.dumps(out))
        finally:
            pr.terminate()
            try:
                pr.wait(20)
            except subprocess.TimeoutExpired:
                pr.kill()


def erkek_adaylari(work: Path, en_cok: int = ERKEK_EN_COK) -> list[str]:
    """Ters yön: decide'ın kadın diye kararttığı, yüzü hiç görülmemiş (yas yok), beden kanıtı zayıf (< BODY_OVER_FACE)
    izler; en çok örnekli en_cok tanesi. A United Kingdom iz 472 (karısıyla yan yana adam, beden 0.007) burada.
    Test 2026-11-29: 36 izde 3 "erkek" (üçü de erkek), 30 rastgele GoT izinde kadın açılmadı, Daenerys saçı 0.64-0.85."""
    import contextlib
    import io
    import numpy as np
    from ..video import _split_identity_switch, decide
    from .prep import BODY_OVER_FACE
    an = json.loads((work / "analysis.json").read_text())
    cc = np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None
    _split_identity_switch(an, cc)      # bölünen izin parçası da aday (yuzlu_adaylari ile aynı hata)
    with contextlib.redirect_stderr(io.StringIO()):
        fl = decide(json.loads((work / "analysis.json").read_text()), "kadin", cc, work)["flagged_tracks"]
    out = []
    for t in fl:
        ss = an["tracks"].get(t, {}).get("samples", [])
        b = [x["tags"]["kadin_skor"] for x in ss if "kadin_skor" in x["tags"]]
        if len(ss) >= 5 and not any("yas" in x["tags"] for x in ss) and (not b or float(np.median(b)) < BODY_OVER_FACE):
            out.append(t)
    return sorted(out, key=lambda t: -len(an["tracks"][t]["samples"]))[:en_cok]


_ISARETLI: dict = {}


def _isaretli(work: Path) -> dict:
    """decide'ın kadın seviyesinde işaretlediği izler (süreç içinde önbellekli; korpus kliplerinde decision_kadin.json yok)."""
    import contextlib
    import io
    import numpy as np
    from ..video import decide
    k = str(work)
    if k not in _ISARETLI:
        cc = np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None
        with contextlib.redirect_stderr(io.StringIO()):
            _ISARETLI[k] = decide(json.loads((work / "analysis.json").read_text()), "kadin", cc, work)["flagged_tracks"]
    return _ISARETLI[k]


def erkek_yuz_adaylari(work: Path) -> list[str]:
    """Ters yönün yüzlü eksiği: decide'ın kadın diye kararttığı, yüz örneği olan ama yüz cinsiyeti belirsiz (_face_gender
    None), beden kanıtı zayıf (< BODY_OVER_FACE) ≥ 5 örnekli iz. erkek_adaylari yüzü hiç görülmeyeni sorar; bu iz arada
    kalıyordu. BB S01E02 42:05 plastiğe sarılı ceset 1313 (yüz 1boy 0.39-0.66, beden 0.005) kadın sayılıp küvet çekimini
    atlatıyordu. Korpus 3 Ara: 10 çalışmada 214 aday (GoT 106)."""
    import numpy as np
    from .prep import BODY_OVER_FACE, _face_gender
    an = json.loads((work / "analysis.json").read_text())
    fl = _isaretli(work)
    out = []
    for t in fl:
        ss = an["tracks"].get(t, {}).get("samples", [])
        b = [x["tags"]["kadin_skor"] for x in ss if "kadin_skor" in x["tags"]]
        if (len(ss) >= 5 and any("yas" in x["tags"] for x in ss) and _face_gender(ss) is None
                and b and float(np.median(b)) < BODY_OVER_FACE):
            out.append(t)
    return out


def yuz_zayif_adaylari(work: Path) -> list[str]:
    """Yüz kararı zayıf kadın izi: _face_gender "female" ama yalnız 1-2 yüz örneğinden (FACE_MIN_N 1), beden < 0.05, ≥ 5
    örnek. BB S01E02 47:25 gaz maskeli Jesse arkadan (iz 1417): maskeli tek yüz 1girl 0.83, beden 0.039 → başıyla tam
    karartılıyordu; yuzlu (beden < 0) kapsamıyordu. Korpus 3 Ara: 85 aday (GoT 42, Boys 22)."""
    import numpy as np
    from .prep import _face_gender
    an = json.loads((work / "analysis.json").read_text())
    fl = _isaretli(work)
    out = []
    for t in fl:
        ss = an["tracks"].get(t, {}).get("samples", [])
        b = [x["tags"]["kadin_skor"] for x in ss if "kadin_skor" in x["tags"]]
        if (len(ss) >= 5 and 1 <= sum("yas" in x["tags"] for x in ss) <= 2 and _face_gender(ss) == "female"
                and b and float(np.median(b)) < 0.05):
            out.append(t)
    return out


def erkek_yuz_puanla(work: str | Path, gpu: bool = False) -> Path:
    """erkek_yuz_adaylari → vlm_iz.json "erkek_yuz" (prep KS_ERKEK_YUZ=1), yuz_zayif_adaylari → "yuz_zayif"
    (prep KS_YUZ_ZAYIF=1). İkisi de A/B bekliyor."""
    import numpy as np
    from ..video import _split_identity_switch
    work = Path(work)
    out_p = work / "vlm_iz.json"
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    out.setdefault("erkek_yuz", {})
    a = json.loads((work / "analysis.json").read_text())
    _split_identity_switch(a, np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None)
    out.setdefault("yuz_zayif", {})
    _iz_sor(work, a, out, out_p, [("erkek_yuz", t, KADIN_SORU, 5, 0.15) for t in erkek_yuz_adaylari(work)
                                  if t not in out["erkek_yuz"]]
            + [("yuz_zayif", t, KADIN_SORU, 5, 0.15) for t in yuz_zayif_adaylari(work) if t not in out["yuz_zayif"]], gpu)
    out_p.write_text(json.dumps(out))
    return out_p


def _iz_kirp_maske(work: Path, analysis: dict, t: str, cap, n: int = 5, pay: float = 0.0) -> list[bytes]:
    """_iz_kirp gibi ama kişi maskesinin dışı gri: kırpıma giren komşu cevabı belirlemesin (BB E04 iz 28: yanındaki
    kadın yüzünden 0.88, maskeli 0.14)."""
    import cv2
    import numpy as np
    sira = lambda f: [i for i, c in enumerate(analysis["frames"][f].get("chars", [])) if str(c["track"]) == t]
    tr = analysis["tracks"][t]
    fs = [f for f in range(tr["first"], tr["last"] + 1) if "dup" not in analysis["frames"][f] and sira(f)
          and (work / "masks" / f"{f:06d}.png").exists()]
    if len(fs) > n:
        fs = [fs[round(i * (len(fs) - 1) / (n - 1))] for i in range(n)]
    out = []
    for f in fs:
        lab = cv2.imread(str(work / "masks" / f"{f:06d}.png"), cv2.IMREAD_GRAYSCALE)
        cap.set(cv2.CAP_PROP_POS_FRAMES, f)
        ok, img = cap.read()
        if lab is None or not ok:
            continue
        m = cv2.resize((lab == sira(f)[0] + 1).astype(np.uint8), (img.shape[1], img.shape[0]), interpolation=cv2.INTER_NEAREST)
        m = cv2.dilate(m, np.ones((15, 15), np.uint8))
        ys, xs = np.nonzero(m)
        if len(xs):
            img[m == 0] = 128
            out.append(cv2.imencode(".jpg", img[ys.min():ys.max() + 1, xs.min():xs.max() + 1])[1].tobytes())
    return out


YUZSUZ_H = 0.12          # iz yüksekliği (kadraj oranı) alt sınırı
YUZSUZ_SOR = 0.65        # maskeli soru yalnız düz puanı bunu geçen izlere (prep.OMUZ_VLM ile aynı; 0.70 iken BB E01 208 0.68 sorulmuyordu)


def yuzsuz_adaylari(work: Path) -> list[str]:
    """Kararın erkek bıraktığı, yüzü hiç görülmeyen, ≥ 3 örnekli izler (BB'de bölüm başı 188-293)."""
    import numpy as np
    an = json.loads((work / "analysis.json").read_text())
    from ..video import _split_identity_switch
    _split_identity_switch(an, np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None)
    fl = _isaretli(work)
    return [t for t, tr in an["tracks"].items()
            if t not in fl and len(tr.get("samples", [])) >= 3 and not any("yas" in x["tags"] for x in tr["samples"])
            and float(np.median([x.get("h", 0) for x in tr["samples"]])) >= YUZSUZ_H]


def yuzsuz_puanla(work: str | Path, gpu: bool = False) -> Path:
    """yuzsuz_adaylari → vlm_iz.json "yuzsuz" (düz kırpım), "yuzsuz_m" (kişi dışı gri), "yuzsuz_alan" (ortanca maske
    alanı / kadraj). prep.yuzsuz_kadin kullanır (KS_YUZSUZ). iz_puanla'dan sonra çağrılır; eksikleri sorar."""
    import cv2
    import numpy as np
    from ..video import _split_identity_switch
    from .prep import YUZSUZ_ALT
    work = Path(work)
    out_p = work / "vlm_iz.json"
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    for k in ("yuzsuz", "yuzsuz_m", "yuzsuz_alan"):
        out.setdefault(k, {})
    a = json.loads((work / "analysis.json").read_text())
    _split_identity_switch(a, np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None)
    if not out.get("_yuzsuz_bitti"):
        # Önce alan (bedava): çok küçük figür sorulmaz, cevabı kullanılmıyor
        for t in yuzsuz_adaylari(work):
            if t in out["yuzsuz_alan"]:
                continue
            al = []
            for x in a["tracks"][t]["samples"]:
                f = a["frames"][x["frame"]].get("dup", x["frame"])
                k = [i for i, c in enumerate(a["frames"][f].get("chars", [])) if str(c["track"]) == t]
                lab = cv2.imread(str(work / "masks" / f"{f:06d}.png"), cv2.IMREAD_GRAYSCALE) if k else None
                if lab is not None:
                    al.append(float((lab == k[0] + 1).mean()))
            if al:
                out["yuzsuz_alan"][t] = round(float(np.median(al)), 4)
        out_p.write_text(json.dumps(out))
        _iz_sor(work, a, out, out_p, [("yuzsuz", t, KADIN_SORU, 5, 0.15) for t, al in out["yuzsuz_alan"].items()
                                      if al >= YUZSUZ_ALT and t not in out["yuzsuz"]], gpu)
    gecen = [t for t, v in out["yuzsuz"].items() if v and float(np.median(v)) >= YUZSUZ_SOR and t in a["tracks"]]
    _iz_sor(work, a, out, out_p, [("yuzsuz_m", t, KADIN_SORU, 5, 0.0) for t in gecen if t not in out["yuzsuz_m"]], gpu,
            _iz_kirp_maske)
    out["_yuzsuz_bitti"] = 1
    out_p.write_text(json.dumps(out))
    return out_p


def erkek_maske_puanla(work: str | Path, gpu: bool = False) -> Path:
    """"yuzlu" + "erkek" adaylarına KADIN_SORU, kişi dışı gri kırpımla → vlm_iz.json "erkek_m" (prep.maske_erkek)."""
    import numpy as np
    from ..video import _split_identity_switch
    work = Path(work)
    out_p = work / "vlm_iz.json"
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    out.setdefault("erkek_m", {})
    a = json.loads((work / "analysis.json").read_text())
    _split_identity_switch(a, np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None)
    isler = [t for t in dict.fromkeys([*out.get("yuzlu", {}), *out.get("erkek", {})])
             if t in a["tracks"] and t not in out["erkek_m"]]
    _iz_sor(work, a, out, out_p, [("erkek_m", t, KADIN_SORU, 5, 0.0) for t in isler], gpu, _iz_kirp_maske)
    out_p.write_text(json.dumps(out))
    return out_p


def yuzlu_adaylari(work: Path) -> list[str]:
    """Ters yön, yüzlü: decide'ın yüzle kadın kararı verdiği ama beden skoru erkek tarafında (< 0) olan iz. genderage
    karanlık yüzde erkeğe "kadın" diyor (BB 30:02 Jesse 2122: 0.05, normalize edince 0.99; normalizasyon kadınları da
    bozduğu için reddedildi, hafıza genderage-karanlik). BB'de 17 aday (2 Ara)."""
    import contextlib
    import io
    import numpy as np
    from ..video import _split_identity_switch, decide
    an = json.loads((work / "analysis.json").read_text())
    cc = np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None
    _split_identity_switch(an, cc)      # bölünen izin parçası analysis.json'da yok, aday olamıyordu (BB E01 3:30 Walt 3508)
    with contextlib.redirect_stderr(io.StringIO()):
        fl = decide(json.loads((work / "analysis.json").read_text()), "kadin", cc, work)["flagged_tracks"]
    out = []
    for t, v in fl.items():
        ss = an["tracks"].get(t, {}).get("samples", [])
        if len(ss) < 3 or not any("yas" in x["tags"] for x in ss) or not str(v["reasons"][0]).startswith("kadin"):
            continue
        b = [x["tags"]["kadin_skor"] for x in ss if "kadin_skor" in x["tags"]]
        if b and float(np.median(b)) < 0:
            out.append(t)
    return out


# 2026-12-02: giyinirken/soyunurken görünen iç çamaşırı (BB 37:11 Walt Jr. kabinde kot giyiyor, kucağında boxer). "ic"
# sorusu "YALNIZ iç çamaşırı" dediği için tişörtlüye hayır (0.006). Tüm çekimlere sorulur (~3 dk/bölüm GPU).
# BB: 466 → 0.27; bilinen külot çekimleri 0.6-1.0; giyinik 302/729/234 0.3-0.99 (fazla: yalnız bel-diz bandı).
IC_GOR_SORU = ("Is any person's underwear (boxers, briefs or panties) visible in this image, for example while changing "
               "clothes? Answer Yes or No.")


def ic_gor_puanla(work: str | Path, gpu: bool = False) -> Path:
    """Tüm çekimlere IC_GOR_SORU → r["ic_gor"] (avret.IC_GOR_ESIK kullanır)."""
    return ek_soru(work, "ic_gor", IC_GOR_SORU, lambda r: True, gpu)


# İz düzeyi (2 Ara): çekim sorusu (ic_gor) evet derse çekimin TÜM izleri bel-diz bandı alıyordu. Endgame #27'de giyinik
# Tony + pijamalı çocuk, BB hastane/SWAT/Jesse çekimleri yalnız bu yüzden bantlıydı. Eşiği geçen çekimlerde her ize kişi
# kırpımıyla (5 kırpım, pay 0.15) aynı soru; avret.IC_GOR_IZ_ESIK altındaki iz bant almaz. BB+korpus 37 iz ölçümü:
# gerçekler 466 Walt Jr. 0.93, 729 gömlek+külot 0.67, 553 çıplak sırt 0.42, BTTF uzak figür 0.73; fazlalar ≤0.08
# (Endgame, hastane, SWAT, 675/749/751), 583 köpek+yerdeki giysi 0.06-0.48.
IC_GOR_CEKIM_ESIK = 0.25     # avret.IC_GOR_ESIK ile aynı (döngüsel içe aktarma olmasın diye burada)


def ic_gor_iz_puanla(work: str | Path, gpu: bool = False, esik: float = IC_GOR_CEKIM_ESIK) -> Path:
    """ic_gor ≥ esik çekimlerin izlerine kişi kırpımıyla IC_GOR_SORU → WORK/vlm_icgor.json {iz: [P]}. Eksikleri sorar."""
    import numpy as np
    from ..video import _split_identity_switch
    work = Path(work)
    out_p = work / "vlm_icgor.json"
    v_p = work / "vlm.json"
    if not v_p.exists():
        return out_p
    ara_p = out_p.with_suffix(".part")      # yarıda kalırsa kaldığı yerden ({"ic_gor": {iz: [P]}})
    out = json.loads(out_p.read_text()) if out_p.exists() else \
        json.loads(ara_p.read_text())["ic_gor"] if ara_p.exists() else {}
    cek = {int(k) for k, r in json.loads(v_p.read_text()).items()
           if k.isdigit() and isinstance(r, dict) and r.get("ic_gor", 0) >= esik}
    a = json.loads((work / "analysis.json").read_text())
    cc = np.load(work / "ccip.npy") if (work / "ccip.npy").exists() else None
    _split_identity_switch(a, cc)
    isler = [t for t, tr in a["tracks"].items() if tr["shot"] in cek and t not in out]
    if not isler:
        out_p.write_text(json.dumps(out))
        return out_p
    _iz_sor(work, a, {"ic_gor": out}, ara_p, [("ic_gor", t, IC_GOR_SORU, 5, 0.15) for t in isler], gpu)
    out_p.write_text(json.dumps(out))
    ara_p.unlink(missing_ok=True)
    return out_p


# 2026-12-02: son çare bandı alan izlerde pantolon sorusu (kıyafet aralığında giyinik kişi: BB 62 kırmızı ceketli Jesse,
# JoyTag red_shirt ortancası 0; yelek/kot etiketleri 0.15'te gürültü). avret.GIYINIK_VETO bunu da kullanır.
PANTOLON_SORU = "Is this person wearing long pants or jeans that cover the legs? Answer Yes or No."


def pantolon_puanla(work: str | Path, gpu: bool = False) -> Path:
    """Serit'in son çare yoluna (tam_yedek / vlm_ac) giren izlere PANTOLON_SORU → WORK/vlm_pantolon.json {iz: [P]}."""
    import contextlib
    import io
    from ..video import _Masks, render_analizi
    from . import avret as A
    work = Path(work)
    out_p = work / "vlm_pantolon.json"
    out = json.loads(out_p.read_text()) if out_p.exists() else {}
    with contextlib.redirect_stderr(io.StringIO()):
        a, _ = render_analizi(work)
        s = A.Serit(a, A.oku(work, a), _Masks(work), A.vlm_oku(work))
    isler = [t for t in sorted(s.tam_yedek | s.vlm_ac, key=int) if t not in out and a["tracks"].get(t, {}).get("samples")]
    if isler:
        _iz_sor(work, a, {"p": out}, out_p, [("p", t, PANTOLON_SORU, 4, 0.1) for t in isler], gpu)
    out_p.write_text(json.dumps(out))
    return out_p


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("work")
    ap.add_argument("--cpu", action="store_true")
    ap.add_argument("--iz", action="store_true", help="yalnız iz kırpımı (çift) puanı")
    ap.add_argument("--ic-kadin", action="store_true", help="yalnız iç çamaşırı cinsiyet sorusu")
    ap.add_argument("--ic-gor", action="store_true", help="görünen iç çamaşırı: çekim + iz düzeyi")
    ap.add_argument("--pantolon", action="store_true", help="son çare bantlı izlere pantolon sorusu")
    ap.add_argument("--erkek-yuz", action="store_true", help="yüzü belirsiz zayıf kadın izlerine ters yön sorusu (A/B)")
    x = ap.parse_args()
    if x.erkek_yuz:
        print(erkek_yuz_puanla(x.work, gpu=not x.cpu), file=sys.stderr)
        sys.exit(0)
    if x.pantolon:
        print(pantolon_puanla(x.work, gpu=not x.cpu), file=sys.stderr)
    elif x.ic_gor:
        ic_gor_puanla(x.work, gpu=not x.cpu)
        print(ic_gor_iz_puanla(x.work, gpu=not x.cpu), file=sys.stderr)
    else:
        print((ic_kadin_puanla if x.ic_kadin else iz_puanla if x.iz else puanla)(x.work, gpu=not x.cpu), file=sys.stderr)
        if x.iz:
            from kolaysansur.gercek import prep
            if prep.ERKEK_MASKE:
                erkek_maske_puanla(x.work, gpu=not x.cpu)
            if prep.YUZSUZ:
                yuzsuz_puanla(x.work, gpu=not x.cpu)
