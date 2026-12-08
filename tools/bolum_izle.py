"""Kullanıcının izleyeceği tek bölüm/film: bul → indir (yalnız bölüm dosyası) → tara → analiz → VLM → iz → ASR (yalnız analiz
için) → kadın seviyesi tam render (altyazısız, faststart). Kullanıcı 30 Kas 23:50: "breaking bad ilk sezon ilk bölümü indir,
renderla... altyazısız olsun... analiz için altyazı indir de". Torrent yalnız VPN bağlıyken (windscribe-cli status).
  python tools/bolum_izle.py "Breaking Bad" 1 1 tt0903747
Kaynak + çalışma: ~/Videos/gercek/<slug>/ (is/ alt klasörü). İzlenecek çıktı: ~/Videos/izle/<Ad>.S01E01.kolaysansur.mp4
(docs/klasorler.md)"""
import json, re, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT)); sys.path.insert(0, str(ROOT / "tools"))
PY = sys.executable
IZLE = Path.home() / "Videos" / "izle"
KAYNAK = Path.home() / "Videos" / "gercek"
MAG = None


def log(m):
    print(time.strftime("%H:%M:%S"), m, flush=True)


def vpn_bagli() -> bool:
    r = subprocess.run(["windscribe-cli", "status"], capture_output=True, text=True)
    return "Connect state: Connected" in (r.stdout + r.stderr)


def adim(ad, cmd, logf):
    log(ad)
    r = subprocess.run(cmd, cwd=ROOT, stdout=open(logf, "w"), stderr=subprocess.STDOUT)
    if r.returncode:
        raise SystemExit(f"{ad} başarısız ({r.returncode}), log: {logf}")


def main(dizi, sezon, bolum, imdb):
    slug = re.sub(r"\W+", "_", dizi.lower()).strip("_") + f"_s{sezon:02d}e{bolum:02d}"
    import os
    # KS_BOLUM_IS=is_hizli: ayrı çalışma dizini + çıktı adı (ör. fp16 hızlı mod yavaş modun yanında). Analizden bağımsız
    # küçük girdiler (tarama, altyazı, döküm, sözlü karar, VideoSkip, kullanıcı istisnaları) ana is/'den kopyalanır.
    ek = os.environ.get("KS_BOLUM_IS", "is")
    D = KAYNAK / slug; W = D / ek; W.mkdir(parents=True, exist_ok=True)
    if ek != "is":
        import shutil
        for ad_ in ("tara.npz", "klip.srt", "asr.json", "sozlu.json", "disref_haric.json"):
            if (D / "is" / ad_).exists() and not (W / ad_).exists():
                shutil.copy2(D / "is" / ad_, W / ad_)
        if (D / "is" / "disref").is_dir() and not (W / "disref").exists():
            shutil.copytree(D / "is" / "disref", W / "disref")
    # Bölüm koduyla eşleşen dosya: sezon paketinden parça sınırı yüzünden başka bölümler de iniyor (BB e02 klasöründe
    # e04/e07 tam boy; ilk büyük mkv seçilince yanlış bölüm analiz edilirdi)
    kod = re.compile(rf"(?i)s{sezon:02d}e{bolum:02d}(?!\d)")
    src = next((p for p in sorted(D.rglob("*")) if p.suffix.lower() in (".mkv", ".mp4") and "is" not in p.parts
                and p.stat().st_size > 100e6 and kod.search(p.name)), None)
    if src is None:
        if not vpn_bagli():
            raise SystemExit("VPN bağlı değil — torrent indirilmez")
        import gercek_korpus as GK
        if MAG:     # elle seçilmiş (ör. sezon paketi; EZTV imdb araması yanlış diziyi döndürebiliyor: "Breaking Brad")
            mag, rx, ad = GK._mag(MAG, f"{dizi} S{sezon:02d}"), rf"(?i)s{sezon:02d}e{bolum:02d}\b.*\.(mkv|mp4|srt)$", MAG
        else:
            r = GK.bul({"tur": "dizi", "imdb": imdb, "dizi": dizi, "sezon": sezon, "bolum": bolum, "slug": slug})
            if not r:
                raise SystemExit("torrent bulunamadı")
            mag, rx, ad = r
        log(f"indir: {ad}")
        cmd = ["rqbit", "download", "-e", "-o", str(D / "kaynak"), mag]
        if rx:
            cmd[3:3] = ["-r", rx]
        subprocess.run(["timeout", "3h"] + cmd, stdout=open(D / "dl.log", "w"), stderr=subprocess.STDOUT)
        src = max((p for p in (D / "kaynak").rglob("*") if p.suffix.lower() in (".mkv", ".mp4") and kod.search(p.name)),
                  key=lambda p: p.stat().st_size, default=None)
        if src is None:
            raise SystemExit("indirme başarısız")
    log(f"kaynak: {src.name} {src.stat().st_size / 1e9:.2f} GB")
    v = W / "klip.mkv"
    if not v.exists():
        v.symlink_to(src)
    srt = next(iter(sorted(src.parent.glob(src.stem + "*.srt"))), None)
    if srt and not (W / "klip.srt").exists():
        (W / "klip.srt").write_bytes(srt.read_bytes())     # yalnız analiz için (anlatım/sözlü içerik); videoya girmez
    if not (W / "tara.npz").exists():
        adim("tara", [PY, "tools/gercek_tara.py", str(W), "--src", str(v)], W / "tara.log")
    if not (W / "analysis.json").exists():
        adim("analiz", [PY, "-m", "kolaysansur", "analyze", str(v), "-w", str(W), "--mod", "gercek"], W / "analiz.log")
    if '"renk"' not in (W / "analysis.json").read_text():
        # İz renk histogramı (ters çekim kuralı); eski analizlerde yok (2 Ara: BB'de ve korpusta hiç yoktu)
        adim("renk", [PY, "tools/gercek_renk.py", str(W)], W / "renk.log")
    # VLM GPU'da (çağıran ks-gpu'yu durdurmuş olmalı; KS_BOLUM_CPU=1 eski CPU yolu). CPU'da bölüm başı saatler sürüyordu.
    import os
    cpu = ["--cpu"] if os.environ.get("KS_BOLUM_CPU") == "1" else []
    if not (W / "vlm.json").exists():
        adim("vlm", [PY, "-m", "kolaysansur.gercek.vlm", str(W)] + cpu, W / "vlm.out")
    # İz soruları (iki/kadin/kafali/kisa/kafasiz/erkek/yuzlu; kendi _bitti sürümüyle eksikleri sorar)
    adim("vlm iz", [PY, "-m", "kolaysansur.gercek.vlm", str(W), "--iz"] + cpu, W / "vlm_iz.out")
    # Görünen iç çamaşırı (çekim + iz) ve son çare bantlı izlere pantolon sorusu (avret giyinik vetosu)
    if not (W / "vlm_icgor.json").exists():
        adim("vlm ic_gor", [PY, "-m", "kolaysansur.gercek.vlm", str(W), "--ic-gor"] + cpu, W / "vlm_icgor.out")
    if not (W / "vlm_pantolon.json").exists():
        adim("vlm pantolon", [PY, "-m", "kolaysansur.gercek.vlm", str(W), "--pantolon"] + cpu, W / "vlm_pantolon.out")
    if not (W / "asr.json").exists() and not (W / "klip.srt").exists():
        log("asr (yalnız analiz için, videoya girmez)")
        from kolaysansur import anlatim
        anlatim.konusma(W, str(v))
    # Sözlü içerik (kullanıcı kuralı: saf erotik / hayal ettiren konuşma atlanır, yerine kısa yazı kartı). Harness yoksa
    # sessizce geçilir (render görsel kurallarla yine çalışır).
    import os
    try:
        from kolaysansur import sozlu
        log("sözlü süzgeç")
        sozlu.calistir(W, str(v))
        os.environ["KS_SOZLU"] = "1"; os.environ["KS_ANLATIM"] = "1"
    except Exception as e:      # noqa: BLE001
        log(f"sözlü süzgeç atlandı: {e}")
    out = IZLE / (f"{dizi.replace(' ', '.')}.S{sezon:02d}E{bolum:02d}.kolaysansur"
                  + ("" if ek == "is" else "." + ek.removeprefix("is_")) + ".mp4")
    tmp = W / "render.mp4"
    # Render ÖNCESİ kaynak taraması (1 Ara 2026 dersi: v1→v7 yedi render, her kaçak kaynak+maske ile önceden görülebilirdi).
    # Karar dosyası henüz yoksa (ilk render) decide'ı render yapacak; tarama varsa önceki kararla koşar.
    if (W / "decision_kadin.json").exists():
        adim("kaynak taraması (render öncesi)", [PY, "tools/ic_sahne_tarama.py", str(W), str(W / "decision_kadin.json"),
                                                 "--kaynak", str(W / "denetim_kaynak"), "3"], W / "denetim_kaynak.log")
        log(f"kaynak tablosu: {W / 'denetim_kaynak'}_NN.jpg — render sürerken denetle; kaçak varsa render'ı durdur")
    adim("render", [PY, "-m", "kolaysansur", "render", str(W), "-l", "kadin", "-o", str(tmp)], W / "render.log")
    # Altyazısız (kullanıcı isteği): gömülü altyazı akışları atılır; faststart
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(tmp), "-map", "0:v", "-map", "0:a?", "-sn", "-c", "copy",
                    "-movflags", "+faststart", str(out)], check=True)
    # Denetim (1 Ara 2026 dersi): v1 "hazır" denmişti, karavan çekiminde erkek avret bandı yoktu; 30 sn'lik ızgara
    # örneklemesi kaçırdı. Render bitince otomatik aday listesi + kare tablosu; kullanıcıya "hazır" denmeden önce
    # denetleyici tabloya ve (önceki sürüm varsa) tools/acilan_denetim.py çıktısına bakar.
    adim("erkek bant denetimi", [PY, "tools/erkek_bant_denetim.py", str(W), str(W / "denetim_erkek.jpg")],
         W / "denetim_erkek.log")
    adim("iç çamaşırı sahne taraması", [PY, "tools/ic_sahne_tarama.py", str(W), str(W / "decision_kadin.json"), str(out),
                                          str(W / "denetim_ic")], W / "denetim_ic.log")
    # Kişisiz ten (8 Ara, BB E02 laptop ekranı): render'ın kişi maskesi olmayan tene bastığı kutular; nesneye basmış mı bak
    adim("kişisiz ten ızgarası", [PY, "tools/kisisiz_ten.py", str(W), str(W / "denetim_kisisiz"), "--onbellek"],
         W / "denetim_kisisiz.log")
    # Atlama ızgarası (hafıza batch-atlama-raporu): her atlamanın baş/orta/son karesi + sebep, yalnız denetleyici için
    adim("atlama ızgarası", [PY, "tools/atlama_izgara.py", str(W)], W / "atlamalar.log")
    log(f"RENDER BİTTİ, DENETİM BEKLİYOR: {out} — adaylar {W / 'denetim_erkek.log'}, tablo {W / 'denetim_erkek.jpg'}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if len(a) > 4:
        MAG = a[4]
    main(a[0], int(a[1]), int(a[2]), a[3])
