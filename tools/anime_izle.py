"""Kullanıcının izleyeceği anime bölümleri: nyaa (RSS) → indir (yalnız VPN) → analiz (anime) → kadın seviyesi render → denetim.

Neden (8 Ara 2026): Cyberpunk Edgerunners S2 E05-E10 el yazması kabuk betiğiyle (out/anime/cyberpunk_s02.sh) yapıldı:
orta seviye (açık sırt/göbek kaçtı), denetim yok, bir bölüm boş kırpımda çöktü ve zincir durdu. Bu araç bölüm başına
bağımsız (biri çökerse diğerleri sürer), her çıktının arkasından tools/anime_denetim.py tablosunu üretir.

  python tools/anime_izle.py ara "Cyberpunk Edgerunners S02 1080p"        # nyaa sonuçları (başlık, boyut, seed, magnet)
  python tools/anime_izle.py indir SLUG MAGNET 'S02E(0[5-9]|10)'          # yalnız VPN bağlıyken
  python tools/anime_izle.py isle SLUG 'S02E(0[5-9]|10)' [--ad Cyberpunk.Edgerunners]

Kaynak + çalışma: ~/Videos/anime/<slug>/kaynak, is/<SxxEyy>/. Çıktı: ~/Videos/izle/<Ad>.SxxEyy.kolaysansur.mkv
GPU işi: çağıran ks-gpu'yu durdurmuş olmalı (tek GPU işi). Denetim tablosu kullanıcıya gösterilmez.
"""
import argparse, re, subprocess, sys, time, urllib.parse, urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
ANIME = Path.home() / "Videos" / "anime"
IZLE = Path.home() / "Videos" / "izle"
SEVIYE = "kadin"
NYAA_NS = {"nyaa": "https://nyaa.si/xmlns/nyaa"}
TRACKER = ("http://nyaa.tracker.wf:7777/announce", "udp://open.stealth.si:80/announce",
           "udp://tracker.opentrackr.org:1337/announce", "udp://exodus.desync.com:6969/announce")


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def vpn_bagli() -> bool:
    r = subprocess.run(["windscribe-cli", "status"], capture_output=True, text=True)
    return "Connect state: Connected" in (r.stdout + r.stderr)


def ara(sorgu: str, n: int = 15) -> list[dict]:
    """nyaa.si RSS (kategori 1_2: İngilizce çevrili anime). Genel istemci adı; kişisel bilgi gönderilmez."""
    url = "https://nyaa.si/?page=rss&c=1_2&f=0&q=" + urllib.parse.quote(sorgu)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    kok = ET.fromstring(urllib.request.urlopen(req, timeout=30).read())
    out = []
    for it in kok.iter("item"):
        g = lambda k: (it.find(k, NYAA_NS).text if it.find(k, NYAA_NS) is not None else "")
        h = g("nyaa:infoHash")
        out.append({"baslik": it.findtext("title"), "boyut": g("nyaa:size"), "seed": int(g("nyaa:seeders") or 0),
                    "magnet": f"magnet:?xt=urn:btih:{h}&dn=" + urllib.parse.quote(it.findtext("title") or "")
                    + "".join("&tr=" + urllib.parse.quote(t, safe="") for t in TRACKER)})
    return sorted(out, key=lambda x: -x["seed"])[:n]


def indir(slug: str, magnet: str, desen: str):
    if not vpn_bagli():
        raise SystemExit("VPN bağlı değil: torrent yalnız VPN ile (windscribe-cli status)")
    k = ANIME / slug / "kaynak"
    k.mkdir(parents=True, exist_ok=True)
    log(f"indir → {k}")
    subprocess.run(["timeout", "4h", "rqbit", "download", "--disable-http-api", "-e", "-o", str(k),
                    "-r", desen + r".*\.(mkv|mp4)$", magnet], check=True)


def isle(slug: str, desen: str, ad: str | None):
    k = ANIME / slug / "kaynak"
    rx = re.compile(desen, re.I)
    bolumler = sorted(p for p in k.rglob("*") if p.suffix.lower() in (".mkv", ".mp4") and rx.search(p.name))
    if not bolumler:
        raise SystemExit(f"{k} içinde '{desen}' ile eşleşen bölüm yok")
    hata = []
    for src in bolumler:
        kod = re.search(r"S\d+E\d+", src.name, re.I)
        kod = kod.group(0).upper() if kod else src.stem
        W = ANIME / slug / "is" / kod
        W.mkdir(parents=True, exist_ok=True)
        isim = ad or re.split(r"[ ._-]S\d+E\d+", src.name, flags=re.I)[0]
        out = IZLE / f"{isim}.{kod}.kolaysansur.mkv"
        if out.exists():
            log(f"{kod}: çıktı var, atlanıyor ({out.name})")
            continue
        try:
            if not (W / "analysis.json").exists():
                log(f"{kod}: analiz")
                subprocess.run([PY, "-m", "kolaysansur", "analyze", str(src), "-w", str(W), "--mod", "anime"],
                               cwd=ROOT, stdout=open(W / "analiz.log", "w"), stderr=subprocess.STDOUT, check=True)
            log(f"{kod}: render ({SEVIYE})")
            subprocess.run([PY, "-m", "kolaysansur", "render", str(W), "-l", SEVIYE, "-o", str(out)], cwd=ROOT,
                           stdout=open(W / "render.log", "w"), stderr=subprocess.STDOUT, check=True)
            subprocess.run([PY, "tools/anime_denetim.py", str(W), str(out), SEVIYE, str(W / "denetim_anime")], cwd=ROOT,
                           stdout=open(W / "denetim_anime.log", "w"), stderr=subprocess.STDOUT)
            log(f"{kod}: RENDER BİTTİ, DENETİM BEKLİYOR: {out} — tablo {W / 'denetim_anime'}_NN.jpg")
        except subprocess.CalledProcessError as e:      # bir bölüm çökerse diğerleri sürer
            log(f"{kod}: HATA {e.returncode} — log {W}")
            hata.append(kod)
    if hata:
        raise SystemExit(f"başarısız bölümler: {hata}")


def main():
    p = argparse.ArgumentParser()
    s = p.add_subparsers(dest="k", required=True)
    a = s.add_parser("ara"); a.add_argument("sorgu")
    i = s.add_parser("indir"); i.add_argument("slug"); i.add_argument("magnet"); i.add_argument("desen")
    j = s.add_parser("isle"); j.add_argument("slug"); j.add_argument("desen"); j.add_argument("--ad")
    x = p.parse_args()
    if x.k == "ara":
        for r in ara(x.sorgu):
            print(f"{r['seed']:5d}  {r['boyut']:>10}  {r['baslik']}\n       {r['magnet'][:90]}")
    elif x.k == "indir":
        indir(x.slug, x.magnet, x.desen)
    else:
        isle(x.slug, x.desen, x.ad)


if __name__ == "__main__":
    main()
