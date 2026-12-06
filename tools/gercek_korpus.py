"""VideoSkip korpusu: katalogdaki (research/gercek/disref/katalog.json) cinsellik/çıplaklık aralığı olan her bölüm/film
için indir → listedeki aralıkların ±PAY sn'sini kes (kaynak silinir) → klipleri tara + analiz et → listeyi hizala →
sistemin KENDİ kararını (dış liste kapalı) listeye göre ölç. Sürekli iyileştirme döngüsünün veri tarafı.

  python tools/gercek_korpus.py plan                 → research/gercek/korpus/plan.json
  python tools/gercek_korpus.py indir-sira           → sıradaki öğeyi bul/indir/kes (tampon dolu değilse); döngüde çağrılır
  python tools/gercek_korpus.py gpu-sira             → kesilmiş sıradaki öğeyi tara+analiz+ölç (tek GPU işi)
  python tools/gercek_korpus.py olc SLUG|--hepsi     → yeniden ölç (kural değişikliği sonrası; GPU'suz)
  python tools/gercek_korpus.py ozet                 → korpus tablosu

Durum: research/gercek/korpus/<slug>/durum.json (asama: bulunamadi|indirme_hatasi|kesildi|analiz|olculdu|hata).
Klipler: ~/Videos/gercek/korpus/<slug>/klip_<a>/ (klip.mkv sesli, tara.npz, analysis.json, offset.json), altyazi.srt.
Bölüm KULLANICIYA GÖSTERİLMEZ (explicit içerik): yalnız sayısal sonuç ve denetim sayfası.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kolaysansur.gercek import disref as DR  # noqa: E402

KAT = ROOT / "research" / "gercek" / "disref"
KOR = ROOT / "research" / "gercek" / "korpus"
VID = Path.home() / "Videos" / "gercek" / "korpus"
DL = Path.home() / "Videos" / "gercek" / "korpus_indir"
PAY = 75
DURGUN, YENIDEN_MAX = 900, 2     # sn ilerlemesiz indirme → rqbit yeniden; bu kadar yeniden başlatmadan sonra bırak
DURGUN_MB = 20      # DURGUN sn içinde bundan az gerçek ilerleme = durgun
# İndirme bütçesi (kullanıcı 2026-11-27: "370 gb indirme yapmak istemiyorum, 50 gb ile başla"). Kaynaklar silinse de
# indirilen toplam bayt sayılır; dolunca indirici durur. Artırmak: out/gercek/korpus/butce_gb dosyasına sayı yaz.
BUTCE_GB = 50
BUTCE_DOSYA = ROOT / "out" / "gercek" / "korpus" / "butce_gb"
TAMPON = 5            # GPU'yu bekleyen kesilmiş öğe sınırı
UA = {"User-Agent": "Mozilla/5.0"}
VIDEO_UZ = (".mkv", ".mp4", ".avi", ".m4v")
# Yanlış yüklenmiş (katalog ajanı: 1401 = A Good Girl's Guide, Breaking Bad sayfasında; 769 = GoT S1E2, S1E1'de)
KARA_SKP = {1401, 769}
# Canlı çekim değil (gerçek mod canlı çekim; "animeye uğraşma") ve zaten elde olan bölümler
DISLA = re.compile(r"(?i)creature commandos|gravity falls|simpsons|family guy|south park|rick and morty|bojack|"
                   r"invincible|arcane|harley quinn|big mouth|futurama|bluey|avatar the last|animated")
MEVCUT = {"game_of_thrones_s01e01", "the_boys_s01e01", "house_of_the_dragon_s01e01"}
TRACKERS = ["udp://tracker.opentrackr.org:1337/announce", "udp://open.stealth.si:80/announce",
            "udp://tracker.torrent.eu.org:451/announce", "udp://exodus.desync.com:6969/announce",
            "udp://open.demonii.com:1337/announce"]


def log(m):
    print(f"{time.strftime('%H:%M:%S')} {m}", flush=True)


def jget(url, timeout=30):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "ignore"))


def slugla(v):
    t = re.sub(r"[^a-z0-9]+", "_", (v.get("dizi") or v.get("baslik", "")).lower()).strip("_")[:40]
    return f"{t}_s{v['sezon']:02d}e{v['bolum']:02d}" if v.get("tur") == "dizi" else f"film_{t}"


def durum(slug):
    p = KOR / slug / "durum.json"
    return json.loads(p.read_text()) if p.exists() else {}


def durum_yaz(slug, **k):
    p = KOR / slug / "durum.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    d = durum(slug) | k | {"guncel": time.strftime("%Y-%m-%d %H:%M")}
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1))
    return d


def skpler(v):
    """Öğenin kullanılabilir, tekilleştirilmiş .skp dosyaları (yanlış bölüm dosyası elenir)."""
    import hashlib
    out, gor = [], set()
    for sk in v.get("skipler", []):
        p = KAT / "vs" / f"{sk['id']}.skp"
        if not p.exists() or sk["id"] in KARA_SKP:
            continue
        dm = re.search(r"s(\d{1,2})[ ._-]*e(?:p)?(\d{1,3})", sk.get("dosya_adi", "").lower())
        if v.get("tur") == "dizi" and dm and (int(dm.group(1)), int(dm.group(2))) != (v["sezon"], v["bolum"]):
            continue
        h = hashlib.sha1(p.read_bytes()).hexdigest()
        if h in gor or not DR.oku(p):
            continue
        gor.add(h)
        out.append(p)
    return out


# ---------------------------------------------------------------- plan
def plan():
    vids = json.loads((KAT / "katalog.json").read_text())["videolar"]
    vids = [v for v in (vids.values() if isinstance(vids, dict) else vids) if isinstance(v, dict)]
    ogeler = []
    for v in vids:
        fs = skpler(v)
        if not fs or DISLA.search(f"{v.get('dizi') or ''} {v.get('baslik') or ''}") or slugla(v) in MEVCUT:
            continue
        sn = max(sum(b - a for a, b, _ in DR.oku(f)) for f in fs)
        ogeler.append({"slug": slugla(v), "tur": v.get("tur"), "baslik": v.get("baslik"), "dizi": v.get("dizi"),
                       "sezon": v.get("sezon"), "bolum": v.get("bolum"), "imdb": v.get("imdb"),
                       "released": v.get("released"), "skp": [f.name for f in fs], "sex_sn": round(sn, 1)})
    # Çeşitlilik: önce her dizinin/filmin ilk öğesi (dizi ve film dönüşümlü), sonra kalan bölümler
    tekil = {}
    for o in sorted(ogeler, key=lambda o: (o["sezon"] or 0, o["bolum"] or 0)):
        tekil.setdefault(o["dizi"] or o["slug"], []).append(o)
    dizi_ilk = [l[0] for l in tekil.values() if l[0]["tur"] == "dizi"]
    film = [l[0] for l in tekil.values() if l[0]["tur"] != "dizi"]
    sira = []
    for i in range(max(len(dizi_ilk), len(film))):
        sira += dizi_ilk[i:i + 1] + film[i:i + 1]
    sira += [o for l in tekil.values() for o in l[1:]]
    KOR.mkdir(parents=True, exist_ok=True)
    (KOR / "plan.json").write_text(json.dumps(sira, ensure_ascii=False, indent=1))
    log(f"plan: {len(sira)} öğe ({sum(o['tur'] == 'dizi' for o in sira)} bölüm)")


# ---------------------------------------------------------------- torrent bul
def _se_re(o):
    return re.compile(rf"s0?{o['sezon']}[ ._-]*e0?{o['bolum']}(?!\d)", re.I)


def _ad_uyar(ad: str, dizi: str) -> bool:
    """Torrent adı dizinin adıyla başlamalı ("LEGO ONE PIECE S01E01" ≠ One Piece; 2026-11-27)."""
    n = lambda t: re.sub(r"^the ", "", re.sub(r"[^a-z0-9]+", " ", t.lower()).strip())  # noqa: E731
    return n(ad).startswith(n(dizi))


def bul(o):
    """→ (magnet, dosya regex | None, ad)."""
    if o["tur"] == "dizi":
        rx = _se_re(o)
        adaylar = []
        if o.get("imdb"):
            try:
                tor = jget(f"https://eztvx.to/api/get-torrents?imdb_id={o['imdb'].lstrip('t')}&limit=100").get(
                    "torrents") or []
                for t in tor:
                    ad_ = t.get("filename", "") or t.get("title", "")
                    if rx.search(ad_) and _ad_uyar(ad_, o["dizi"]) and int(t.get("seeds", 0)) > 0:
                        adaylar.append((int(t["seeds"]), int(t.get("size_bytes", 0)), t["magnet_url"], t["filename"]))
            except Exception as e:
                log(f"eztv: {e}")
        q = f"{o['dizi']} S{o['sezon']:02d}E{o['bolum']:02d}"
        try:
            for t in jget("https://apibay.org/q.php?q=" + urllib.parse.quote(q)):
                if t["id"] != "0" and rx.search(t["name"]) and _ad_uyar(t["name"], o["dizi"]) and int(t["seeders"]) > 0:
                    adaylar.append((int(t["seeders"]), int(t["size"]), _mag(t["info_hash"], t["name"]), t["name"]))
        except Exception as e:
            log(f"apibay: {e}")
        # Sezon paketi yedeği: dosya regex'iyle yalnız bölüm
        paket = None
        if not adaylar:
            try:
                for t in jget("https://apibay.org/q.php?q=" + urllib.parse.quote(f"{o['dizi']} S{o['sezon']:02d}")):
                    if t["id"] != "0" and int(t["seeders"]) > 2 and not rx.search(t["name"]) and _ad_uyar(t["name"], o["dizi"]):
                        paket = (_mag(t["info_hash"], t["name"]), t["name"])
                        break
            except Exception:
                pass
        if adaylar:
            # makul boyut (≤ 3 GB) içinde en çok kaynaklı
            uygun = [a for a in adaylar if 0 < a[1] <= 2e9] or adaylar
            s = max(uygun, key=lambda a: (min(a[0], 50), -a[1]))
            return s[2], None, s[3]
        if paket:
            return paket[0], rf"(?i)s0?{o['sezon']}[ ._-]*e0?{o['bolum']}\b.*\.(mkv|mp4|avi)$", paket[1]
        return None
    # film: YTS (imdb) → apibay (ad + yıl)
    if o.get("imdb"):
        for base in ("https://yts.pw", "https://movies-api.accel.li"):
            try:
                m = jget(f"{base}/api/v2/list_movies.json?query_term={o['imdb']}")["data"].get("movies") or []
                if m:
                    ts = [t for t in m[0].get("torrents", []) if t.get("seeds", 0) > 0]
                    ts.sort(key=lambda t: ({"720p": 0, "1080p": 1}.get(t["quality"], 2), -t["seeds"]))
                    if ts:
                        return _mag(ts[0]["hash"], m[0]["title_long"]), None, m[0]["title_long"] + " " + ts[0]["quality"]
                break
            except Exception as e:
                log(f"yts {base}: {e}")
    yil = re.search(r"(19|20)\d\d", o.get("released") or o.get("baslik") or "")
    ad = re.sub(r"\(\d{4}\)", "", o.get("baslik") or "").strip()
    try:
        for t in jget("https://apibay.org/q.php?q=" + urllib.parse.quote(f"{ad} {yil.group(0) if yil else ''}".strip())):
            if t["id"] != "0" and int(t["seeders"]) > 2 and int(t["size"]) <= 6e9:
                return _mag(t["info_hash"], t["name"]), None, t["name"]
    except Exception as e:
        log(f"apibay: {e}")
    return None


def _mag(h, n):
    return f"magnet:?xt=urn:btih:{h}&dn={urllib.parse.quote(n)}" + "".join(f"&tr={urllib.parse.quote(t)}"
                                                                              for t in TRACKERS)


# ---------------------------------------------------------------- indir + kes
def pencereler(araliklar, sure):
    iv = sorted([max(0.0, a - PAY), min(sure, b + PAY)] for a, b, _ in araliklar)
    m = []
    for a, b in iv:
        if m and a <= m[-1][1] + 10:
            m[-1][1] = max(m[-1][1], b)
        else:
            m.append([a, b])
    return [w for w in m if w[1] - w[0] > 5]


def sure_al(src):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def indir_kes(o):
    slug = o["slug"]
    r = bul(o)
    if not r:
        durum_yaz(slug, asama="bulunamadi")
        log(f"{slug}: torrent bulunamadı")
        return
    mag, rx, ad = r
    hedef = DL / slug
    hedef.mkdir(parents=True, exist_ok=True)
    durum_yaz(slug, asama="indiriliyor", torrent=ad)
    log(f"{slug}: indiriliyor ← {ad}")
    cmd = ["rqbit", "download", "-e", "-o", str(hedef), mag] + (["-r", rx] if rx else [])
    # Durgunluk bekçisi: VPN yeniden bağlanınca rqbit eşleri "ölü" sayıp toparlanamıyordu (A Serious Man %67'de
    # 3 sa, Music and Lyrics metadata yok; 2026-11-27). Klasör DURGUN sn büyümezse rqbit yeniden başlatılır (inen
    # parçalar korunur); YENIDEN_MAX kez durgunsa öğe bırakılır.
    t0, durgun_say = time.time(), 0
    while True:
        with open(hedef / "dl.log", "a") as lf:
            pr = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT)
            son_b, son_t, durgun = -1, time.time(), False
            while pr.poll() is None:
                time.sleep(30)
                # Gerçek blok (st_size seyrek ön ayırmada sabit) ve en az DURGUN_MB ilerleme: An Ideal Husband 4 sa
                # boyunca 90 sn'de 16 KB büyüdü, "büyüyor" sayıldı; 3 sa sınırı da yalnız durgun dalında bakılıyordu.
                b = sum(x.stat().st_blocks * 512 for x in hedef.rglob("*") if x.is_file())
                if b > son_b + DURGUN_MB * 1e6:
                    son_b, son_t = b, time.time()
                if time.time() - son_t > DURGUN or time.time() - t0 > 3 * 3600:
                    durgun = True
                    pr.terminate()
                    try:
                        pr.wait(30)
                    except subprocess.TimeoutExpired:
                        pr.kill()
                        pr.wait()
                    break
        if not durgun or time.time() - t0 > 3 * 3600:
            break
        durgun_say += 1
        log(f"{slug}: indirme durgun ({son_b / 1e6:.0f} MB), yeniden başlatma {durgun_say}")
        if durgun_say > YENIDEN_MAX:
            break
    vids = sorted((p for p in hedef.rglob("*") if p.suffix.lower() in VIDEO_UZ and p.stat().st_size > 50e6),
                  key=lambda p: p.stat().st_size, reverse=True)
    if rx:
        vids = [p for p in vids if re.search(rx, p.name)] or vids
    if not vids or sure_al(vids[0]) < 60:
        inen = sum(p.stat().st_size for p in hedef.rglob("*") if p.is_file())
        durum_yaz(slug, asama="indirme_hatasi", indirilen_gb=round(inen / 1e9, 3))
        log(f"{slug}: indirme başarısız")
        shutil.rmtree(hedef, ignore_errors=True)
        return
    src = vids[0]
    inen = sum(p.stat().st_size for p in hedef.rglob("*") if p.is_file())
    durum_yaz(slug, indirilen_gb=round(inen / 1e9, 3))
    araliklar = [x for f in o["skp"] for x in DR.oku(KAT / "vs" / f)]
    sure = sure_al(src)
    ws = pencereler(araliklar, sure)
    out = VID / slug
    out.mkdir(parents=True, exist_ok=True)
    for a, b in ws:
        k = out / f"klip_{int(a)}"
        k.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{a:.3f}", "-i", str(src), "-t", f"{b - a:.3f}",
                        "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-c:v", "libx264", "-preset", "veryfast",
                        "-crf", "18", "-c:a", "aac", "-b:a", "128k", str(k / "klip.mkv")], check=True)
        (k / "offset.json").write_text(json.dumps({"a": a, "b": b}))
    # İngilizce altyazı (denetim sayfası için; varsa SDH)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-map", "0:s:m:language:eng?", "-frames:s", "999999",
                    str(out / "altyazi.srt")], capture_output=True)
    shutil.rmtree(hedef, ignore_errors=True)   # kaynak silinir: disk ve gereksiz explicit dosya
    durum_yaz(slug, asama="kesildi", torrent=ad, sure=round(sure, 1), klip=len(ws),
              klip_sn=round(sum(b - a for a, b in ws), 1))
    log(f"{slug}: {len(ws)} klip, {sum(b - a for a, b in ws):.0f} sn")


def harcanan_gb(pl):
    return sum(durum(o["slug"]).get("indirilen_gb", 0) for o in pl)


def butce():
    try:
        return float(BUTCE_DOSYA.read_text().strip())
    except Exception:
        return BUTCE_GB


def vpn_bagli() -> bool:
    """Torrent yalnız Windscribe VPN bağlıyken (kullanıcı 2026-11-27: "torrent indirirken windscribe kullanmayı unutma")."""
    # windscribe-cli aynı anda iki kez çağrılınca ikisi de boş döner (paralel indiriciler): kilit + yeniden deneme
    import fcntl
    # Uygulama (GUI) kapalıyken windscribe-cli onu açmaya çalışıyor; servisin ekranı olmadığından Qt çöküyor
    # (2026-11-29: reboot sonrası 216 SIGABRT). Uygulamayı ks-vpn bekçisi açar; burada yalnız bakılır.
    if subprocess.run(["pgrep", "-x", "Windscribe"], capture_output=True).returncode != 0:
        return False
    KOR.mkdir(parents=True, exist_ok=True)
    with open(KOR / ".vpn_kilit", "w") as kf:
        fcntl.flock(kf, fcntl.LOCK_EX)
        for _ in range(3):
            try:
                r = subprocess.run(["windscribe-cli", "status"], capture_output=True, text=True, timeout=30)
                if "Connect state: Connected" in (r.stdout + r.stderr):
                    return True
            except Exception:
                pass
            time.sleep(3)
    return False


def indir_sira():
    if not vpn_bagli():
        log("VPN bağlı değil: indirme bekliyor")
        return False
    pl = json.loads((KOR / "plan.json").read_text())
    if harcanan_gb(pl) >= butce():
        log(f"bütçe doldu: {harcanan_gb(pl):.1f}/{butce():.0f} GB")
        return False
    bekleyen = sum(durum(o["slug"]).get("asama") in ("kesildi", "analiz", "indiriliyor", "aliniyor") for o in pl)
    if bekleyen >= TAMPON:
        return False
    import fcntl
    with open(KOR / ".kilit", "w") as kf:      # paralel indiriciler aynı öğeyi almasın
        fcntl.flock(kf, fcntl.LOCK_EX)
        sec = next((o for o in pl if not durum(o["slug"]).get("asama")), None)
        if sec:
            durum_yaz(sec["slug"], asama="aliniyor")
    for o in ([sec] if sec else []):
        if True:
            try:
                indir_kes(o)
            except Exception as e:
                durum_yaz(o["slug"], asama="hata", hata=f"indir: {e}"[:300])
                log(f"{o['slug']}: hata {e}")
            return True
    return False


# ---------------------------------------------------------------- analiz + ölç
def klipler(slug):
    return sorted((VID / slug).glob("klip_*"), key=lambda k: int(k.name.split("_")[1]))


VLM_ADIM = True    # CPU: GPU belleğiyle çakışmaz; 54 çekim ~2 dk (Princess Bride klip 5481, 2026-11-27)


def _vlm_bitti(k):
    try:
        from kolaysansur.gercek import vlm as _v
        return _v.bitti(json.loads((k / "vlm.json").read_text()))
    except Exception:
        return False


def _cuda_hazir(bekle: int = 300, deneme: int = 12) -> bool:
    """Yeni süreçte CUDA oturumu açılabiliyor mu. 2026-11-27 22:26: işçi GPU "busy or unavailable" iken başladı, tüm
    modeller sessizce CPU'ya düştü (1 kare/sn, 6 yerine). GPU gelene kadar bekle; gelmezse CPU'da devam."""
    kod = ("import kolaysansur.gpu as g, onnxruntime as o; m='models/cutie_onnx/pixel_readout.onnx'; "
           "import sys; sys.exit(0 if 'CUDAExecutionProvider' in o.InferenceSession(m, providers=g.providers(m))"
           ".get_providers() else 1)")
    for i in range(deneme):
        if subprocess.run([sys.executable, "-c", kod], cwd=ROOT, capture_output=True).returncode == 0:
            return True
        log(f"CUDA yok ({i + 1}/{deneme}), {bekle} sn bekleniyor")
        time.sleep(bekle)
    return False


def gpu_sira():
    pl = json.loads((KOR / "plan.json").read_text())
    for o in pl:
        d = durum(o["slug"])
        if d.get("asama") in ("kesildi", "analiz"):
            slug = o["slug"]
            durum_yaz(slug, asama="analiz")
            for k in klipler(slug):
                v = k / "klip.mkv"
                if not (k / "tara.npz").exists():
                    log(f"{slug}/{k.name}: tara")
                    subprocess.run([sys.executable, "tools/gercek_tara.py", str(k), "--src", str(v)], cwd=ROOT,
                                   stdout=open(k / "tara.log", "w"), stderr=subprocess.STDOUT)
                if not (k / "analysis.json").exists():
                    _cuda_hazir()
                    log(f"{slug}/{k.name}: analiz")
                    subprocess.run([sys.executable, "-m", "kolaysansur", "analyze", str(v), "-w", str(k), "--mod",
                                    "gercek"], cwd=ROOT, stdout=open(k / "analiz.log", "w"), stderr=subprocess.STDOUT)
                if VLM_ADIM and (k / "analysis.json").exists() and not _vlm_bitti(k):
                    # Aynı GPU sırasında (tek GPU işi): Qwen3-VL öpüşme/iç çamaşırı puanı → klip/vlm.json
                    log(f"{slug}/{k.name}: vlm")
                    subprocess.run([sys.executable, "-m", "kolaysansur.gercek.vlm", str(k), "--cpu"], cwd=ROOT,
                                   stdout=open(k / "vlm.out", "w"), stderr=subprocess.STDOUT)
            eksik = [k.name for k in klipler(slug) if not (k / "analysis.json").exists() or not (k / "tara.npz").exists()]
            if eksik:
                # Geçici GPU bellek hatası (başka bir GPU işiyle çakışma) olabilir: bir kez yeniden dene
                n_ = d.get("deneme", 0) + 1
                durum_yaz(slug, asama="kesildi" if n_ < 2 else "hata", deneme=n_, hata=f"analiz eksik: {eksik}")
                return True
            try:
                olc(o)
            except Exception as e:
                durum_yaz(slug, asama="hata", hata=f"olc: {e}"[:300])
            return True
    # Boş zaman: VLM'siz ölçülmüş öğelere VLM geri doldurma (CPU), sonra yeniden ölçüm (2026-11-27 gece)
    if VLM_ADIM:
        for o in pl:
            if durum(o["slug"]).get("asama") != "olculdu":
                continue
            eksik = [k for k in klipler(o["slug"]) if (k / "analysis.json").exists() and not _vlm_bitti(k)]
            if not eksik:
                continue
            for k in eksik:
                log(f"{o['slug']}/{k.name}: vlm (geri doldurma)")
                subprocess.run([sys.executable, "-m", "kolaysansur.gercek.vlm", str(k), "--cpu"], cwd=ROOT,
                               stdout=open(k / "vlm.out", "w"), stderr=subprocess.STDOUT)
            try:
                olc(o)
            except Exception as e:
                durum_yaz(o["slug"], asama="hata", hata=f"olc: {e}"[:300])
            return True
    return False


def hizala_seyrek(ref, klip_sinyal):
    """Yalnız klip kapsamındaki saniyelerle ofset: [(a, sinyal dizisi)] → (ofset, fark)."""
    T = int(max(a + len(s) for a, s in klip_sinyal)) + 2
    v = np.zeros(T, np.float32)
    ok = np.zeros(T, bool)
    for a, s in klip_sinyal:
        v[int(a):int(a) + len(s)] = np.maximum(v[int(a):int(a) + len(s)], s)
        ok[int(a):int(a) + len(s)] = True
    egri = {}
    for o_ in range(-int(PAY) + 5, int(PAY) - 4):
        m = np.zeros(T, bool)
        for a, b, _ in ref:
            m[max(int(a + o_), 0):max(min(int(b + o_), T), 0)] = True
        i, d = m & ok, ~m & ok
        # Olay penceresinin çoğu klip dışına taşan ofset geçersiz: ortalama birkaç kapsanan saniyeden hesaplanıp
        # arama sınırına yapışıyordu (Being There, Black Bag: −70 = sınır, 2026-11-28).
        if i.sum() >= 3 and d.sum() >= 3 and i.sum() >= 0.8 * m.sum():
            egri[o_] = float(v[i].mean() - v[d].mean())
    return DR.ic_tepe(egri)


YAKIN_SN = 30
SINYALLI = DR.SINYALLI
# Kullanıcı kararı bekleyen sınıflar (iç çamaşırı/mayo/açık giysi, çıplaklıksız soyunma): kaçanları ayrı raporlanır
BEKLEYEN = re.compile(r"underwear|lingerie|bikini|swimsuit|bathing suit|\bbra\b|panties|immodest|cleavage|"
                      r"undress(?!.*(nud|breast|naked))|nothing seen|revealing|skimpy|costume", re.I)


def olc(o, seviye="kadin"):
    import kolaysansur.video as V
    slug = o["slug"]
    ks = klipler(slug)
    kl = []
    for k in ks:
        off = json.loads((k / "offset.json").read_text())
        kl.append((k, off["a"], off["b"]))
    sig = [(a, DR.sinyal(k / "tara.npz")) for k, a, _ in kl]
    sonuc = {"slug": slug, "skp": {}, "seviye": seviye}
    # Sistemin KENDİ kararı: dış liste kapalı (yoksa liste kendini ölçer)
    eski = DR.araliklar
    DR.araliklar = lambda *a, **k: ([], [])
    try:
        atla = []
        for k, a, _ in kl:
            an = json.loads((k / "analysis.json").read_text())
            c = k / "ccip.npy"
            with contextlib.redirect_stderr(io.StringIO()):
                d = V.decide(an, seviye, np.load(c) if c.exists() else None, k)
            (k / f"decision_{seviye}_oz.json").write_text(json.dumps(d, ensure_ascii=False))
            atla += [[s["start"] + a, s["end"] + a, s["categories"]] for s in d["scenes"] if s["action"] == "skip"]
    finally:
        DR.araliklar = eski
    kapsam = [(a, b) for _, a, b in kl]
    atl_sn = {t for x, y, _ in atla for t in range(int(x), int(np.ceil(y)))}
    tum_ref, tum_ref_ham = set(), set()
    for f in o["skp"]:
        ref = DR.oku(KAT / "vs" / f)
        # Hizalama tüm satırlarla (HARIC dahil: Princess Bride'da gömleksiz erkek satırları çıkınca ofset −5 → −25 kaydı)
        ofs, fark = hizala_seyrek(DR.oku(KAT / "vs" / f, haric=False), sig)
        if not any(SINYALLI.search(et) for _, _, et in ref):
            # Çıplaklık olayı yoksa tara sinyali hizalayamaz, tepe gürültü (BTTF "sex 1" listesi: 57 sn, doğrusu 0 —
            # 2848 "grabbing thigh" sofrada el, kare kontrolü 2026-11-30). Klipler liste zamanından kesildi → 0.
            ofs, fark = 0, DR.MIN_FARK
        olay = []
        for a, b, et in ref:
            a2, b2 = a + ofs, b + ofs
            sn = set(range(int(a2), int(np.ceil(b2))))
            tum_ref |= {t for t in range(int(a2) - 3, int(np.ceil(b2)) + 3)}
            tum_ref_ham |= {int(a2), int(np.ceil(b2))}
            olay.append({"t": [round(a2, 1), round(b2, 1)], "etiket": et, "sn": len(sn),
                         "bekleyen": bool(BEKLEYEN.search(et)),
                         "kapsanan": len(sn & atl_sn), "oran": round(len(sn & atl_sn) / max(len(sn), 1), 3)})
        sonuc["skp"][f] = {"ofset": ofs, "fark": round(fark, 3), "olaylar": olay,
                           # zayıf hizalamada liste konumu belirsiz: olaylar ölçüme güvenilir girmez (ozet ayırır)
                           "zayif": bool(fark < DR.MIN_FARK)}
    kap_sn = {t for a, b in kapsam for t in range(int(a), int(b))}
    fazla = sorted((atl_sn & kap_sn) - tum_ref)
    sonuc["fazla_sn"] = len(fazla)
    # Liste olayına ≤YAKIN_SN bitişik fazla çoğu zaman listenin dar çizdiği gerçek içerik (Allied: öpüşme olaydan 6 sn
    # önce, banyo 1 dk önce); uzak fazla asıl yanlış atlama. Özet ikisini ayrı gösterir.
    yakin = {t for t in tum_ref_ham for t in range(t - YAKIN_SN, t + YAKIN_SN + 1)}
    sonuc["fazla_uzak_sn"] = len(set(fazla) - yakin)
    sonuc["kapsam_sn"] = len(kap_sn)
    ol = [x for s in sonuc["skp"].values() for x in s["olaylar"]]
    sonuc["olay"] = len(ol)
    sonuc["yakalanan"] = sum(x["oran"] >= 0.8 for x in ol)
    sonuc["ref_sn"] = sum(x["sn"] for x in ol)
    sonuc["kacan_sn"] = sum(x["sn"] - x["kapsanan"] for x in ol)
    sonuc["kacan_bekleyen_sn"] = sum(x["sn"] - x["kapsanan"] for x in ol if x["bekleyen"])
    (KOR / slug / "sonuc.json").write_text(json.dumps(sonuc, ensure_ascii=False, indent=1))
    durum_yaz(slug, asama="olculdu")
    log(f"{slug}: {sonuc['yakalanan']}/{sonuc['olay']} olay, kaçan {sonuc['kacan_sn']}/{sonuc['ref_sn']} sn, "
        f"fazla {sonuc['fazla_sn']} sn")
    return sonuc


def ozet():
    pl = json.loads((KOR / "plan.json").read_text())
    from collections import Counter
    print(Counter(durum(o["slug"]).get("asama", "bekliyor") for o in pl))
    print(f"indirilen {harcanan_gb(pl):.1f} / {butce():.0f} GB")
    T = Counter()
    for o in pl:
        p = KOR / o["slug"] / "sonuc.json"
        if p.exists():
            s = json.loads(p.read_text())
            zayif = all(x["fark"] < DR.MIN_FARK for x in s["skp"].values())
            if not zayif:     # tüm listeleri zayıf hizalanan film toplama girmez (olay konumu belirsiz)
                for k in ("olay", "yakalanan", "ref_sn", "kacan_sn", "fazla_sn", "kapsam_sn", "fazla_uzak_sn",
                      "kacan_bekleyen_sn"):
                    T[k] += s.get(k, 0)
            print(f"  {o['slug']:45s} {s['yakalanan']:3d}/{s['olay']:<3d} kaçan {s['kacan_sn']:5d}/{s['ref_sn']:<5d} "
                  f"fazla {s['fazla_sn']:4d} (uzak {s.get('fazla_uzak_sn', '?'):>4})" + ("  [hizalama zayıf, toplam dışı]" if zayif else ""))
    if T:
        print(f"TOPLAM {T['yakalanan']}/{T['olay']} olay, kaçan {T['kacan_sn']}/{T['ref_sn']} sn "
              f"(%{100 * T['kacan_sn'] / max(T['ref_sn'], 1):.1f}; bunun {T['kacan_bekleyen_sn']} sn'si kullanıcı kararı bekleyen sınıf), fazla {T['fazla_sn']} sn (uzak {T['fazla_uzak_sn']}) / {T['kapsam_sn']} klip sn")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("komut", choices=["plan", "indir-sira", "gpu-sira", "olc", "ozet"])
    ap.add_argument("slug", nargs="?")
    ap.add_argument("--hepsi", action="store_true")
    a = ap.parse_args()
    if a.komut == "plan":
        plan()
    elif a.komut == "indir-sira":
        sys.exit(0 if indir_sira() else 3)
    elif a.komut == "gpu-sira":
        sys.exit(0 if gpu_sira() else 3)
    elif a.komut == "olc":
        pl = {o["slug"]: o for o in json.loads((KOR / "plan.json").read_text())}
        for s in (pl if a.hepsi else [a.slug]):
            if (KOR / s / "sonuc.json").exists() or a.slug:
                olc(pl[s])
    else:
        ozet()
