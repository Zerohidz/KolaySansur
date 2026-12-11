"""Odak render: önemli test sahnelerini tam bölüm analizlerinden render edip tek videoda birleştirir.

Sahneler tools/odak_sahneler.json'da. Kaynak klipler birleştirilip yeniden analiz edilmez: kimlik
yayması gibi kararlar bölümün diğer sahnelerine dayandığı için kararlar tam analizden çıkar.
  python tools/odak.py -l orta -o out/arsiv/anime_2026-11/odak_orta.mp4
"""
import argparse, json, subprocess, sys, tempfile
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kolaysansur.video import decide, render_video  # noqa: E402
import numpy as np  # noqa: E402

p = argparse.ArgumentParser()
p.add_argument("-l", "--level", default="orta")
p.add_argument("-o", "--out", required=True)
p.add_argument("--tmp", help="Ara klasör; içindeki hazır parçalar yeniden kullanılır")
p.add_argument("--list", default=str(Path(__file__).with_name("odak_sahneler.json")))
p.add_argument("--pad", type=float, default=0.0, help="Sahne başına/sonuna eklenecek bağlam (sn)")
p.add_argument("--ctx", type=float, default=3.0,
               help="Atlanan aralığın öncesi/sonrası için en az bu kadar korunan görüntü gösterilir (sn)")
p.add_argument("--reuse", help="Atlama içermeyen sahnelerin hazır parçası bu klasörden alınır (NN.mp4)")
args = p.parse_args()

scenes = json.loads(Path(args.list).read_text())
for s_ in scenes:
    s_["work"] = str(Path(s_["work"]).expanduser())   # listede ~/... (depoya kişisel yol girmesin)
by_work = defaultdict(list)
cache = {}
for n, s in enumerate(scenes):
    if s["work"] not in cache:
        a = json.loads((Path(s["work"]) / "analysis.json").read_text())
        ccip = Path(s["work"]) / "ccip.npy"
        dec = decide(json.loads(json.dumps(a)), args.level, np.load(ccip) if ccip.exists() else None, s["work"])
        cache[s["work"]] = (a, dec)
    a, dec = cache[s["work"]]
    if s.get("all"):
        rng = (0, a["frames_total"] - 1)
    elif "range" in s:
        rng = tuple(s["range"])
    else:
        sh = [x for f in s["frames"] for x in a["shots"] if x[0] <= f <= x[1]]
        rng = (min(x[0] for x in sh), max(x[1] for x in sh))
    fps, tot = a["fps"], a["frames_total"]
    pad = int(args.pad * fps)
    rng = (max(0, rng[0] - pad), min(tot - 1, rng[1] + pad))
    # Atlanan aralığın nereden kesildiği anlaşılsın: öncesinden ve sonrasından ctx kadar görüntü eklenir
    ctx = int(args.ctx * fps)
    skips = [(max(0, int(x["start"] * fps)), min(tot, int(np.ceil(x["end"] * fps))), x["categories"])
             for x in dec["scenes"] if x["action"] == "skip"]
    hit = [k for k in skips if k[0] <= rng[1] and k[1] - 1 >= rng[0]]
    if hit:
        rng = (max(0, min(rng[0], min(k[0] for k in hit) - ctx)), min(tot - 1, max(rng[1], max(k[1] for k in hit) - 1 + ctx)))
        hit = [k for k in skips if k[0] <= rng[1] and k[1] - 1 >= rng[0]]
    by_work[s["work"]].append((n, rng, hit, fps))

# Sahne numarası kutusu her sahnede farklı renk (döngü): kullanıcı geri bildirimi numarayla verir
PALETTE = ["red", "blue", "green", "orange", "purple", "deeppink", "teal", "saddlebrown", "navy", "darkgoldenrod"]
tmp = Path(args.tmp) if args.tmp else Path(tempfile.mkdtemp(prefix="odak_"))
tmp.mkdir(parents=True, exist_ok=True)
parts = {}


def tc(f, fps):
    t = f / fps
    return f"{int(t // 60)}:{t % 60:04.1f}"


def card(path, text, w, h, fps, dur=1.5):
    tf = path.with_suffix(".txt")
    tf.write_text(text)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c=black:s={w}x{h}:d={dur}:r={fps}",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", str(dur), "-vf",
                    f"drawtext=textfile='{tf}':x=(w-tw)/2:y=(h-th)/2:fontsize={h // 16}:fontcolor=yellow:line_spacing=12",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)


def with_cards(part, rng, hit, fps, w, h, out):
    """Render çıktısını atlanan noktalardan böler, araya 'ATLANDI' kartı koyar."""
    keep = np.ones(rng[1] - rng[0] + 1, bool)
    for a_, b_, _ in hit:
        keep[max(0, a_ - rng[0]):max(0, b_ - rng[0])] = False
    pieces, pos, f = [], 0, 0
    while f < len(keep):
        if keep[f]:
            g = f
            while g < len(keep) and keep[g]:
                g += 1
            pieces.append(("v", pos, pos + g - f))
            pos += g - f
        else:
            g = f
            while g < len(keep) and not keep[g]:
                g += 1
            cats = sorted({c for a_, b_, cs in hit if a_ - rng[0] < g and b_ - rng[0] > f for c in cs})
            pieces.append(("c", f"ATLANDI  {tc(f + rng[0], fps)} - {tc(g + rng[0], fps)}  ({(g - f) / fps:.1f} sn)\n"
                                f"sebep: {', '.join(cats)}"))
        f = g
    files = []
    for k, pc in enumerate(pieces):
        fn = out.with_name(f"{out.stem}_p{k}.mp4")
        if pc[0] == "c":
            card(fn, pc[1], w, h, fps)
        else:
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(part), "-map", "0:v:0", "-map", "0:a:0?",
                            "-vf", f"trim=start_frame={pc[1]}:end_frame={pc[2]},setpts=PTS-STARTPTS",
                            "-af", f"atrim=start={pc[1] / fps}:end={pc[2] / fps},asetpts=PTS-STARTPTS,aresample=48000",
                            "-ac", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(fn)], check=True)
        files.append(fn)
    inp = sum((["-i", str(x)] for x in files), [])
    fc = "".join(f"[{i}:v][{i}:a]" for i in range(len(files))) + f"concat=n={len(files)}:v=1:a=1[v][a]"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *inp, "-filter_complex", fc, "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-crf", "18", "-c:a", "aac", str(out)], check=True)
    for x in files:
        x.unlink()
        x.with_suffix(".txt").unlink(missing_ok=True)


def taze(work) -> float:
    """Parçanın geçerli sayılması için en eski zamanı: kod, elle kayıtlar ve liste bundan yeni olmamalı. --tmp yarıda kalan işi
    sürdürmek için saklanıyor; kayıt değişince eski parça "doğrulama" diye izlendi (BB E04 6:43, 11 Ara 2026)."""
    f = [*(Path(__file__).resolve().parents[1] / "kolaysansur").rglob("*.py"), *Path(work).glob("elle_*.json"),
         *Path(work).glob("atlama_haric.json"), *Path(work).glob("vlm*.json"), *([Path(args.list)] if args.list else [])]
    return max(x.stat().st_mtime for x in f)


for work, items in by_work.items():
    a = cache[work][0]
    for n, rng, hit, fps in items:
        out = tmp / f"{n:02d}.mp4"
        if not out.exists() and not hit and args.reuse and (Path(args.reuse) / f"{n:02d}.mp4").exists():
            out.hardlink_to(Path(args.reuse) / f"{n:02d}.mp4")
        if out.exists() and not args.reuse and out.stat().st_mtime < taze(work):
            print(f"  {n:02d} eski (kod, kayıt ya da liste sonradan değişmiş), yeniden render", file=sys.stderr)
            out.unlink()
        if not out.exists():
            part = tmp / f"{n:02d}.part.mp4"
            summ = render_video(work, args.level, part, only=[rng], quiet=True)
            if summ["frames_out"] == 0:
                # Sahnenin tamamı atlandı (bölüm başı/sonu, bağlam eklenemedi): numarası kaybolmasın diye kart
                card(part, "SAHNE TAMAMEN ATLANDI", a["width"], a["height"], fps, 2)
                part.rename(out)
            elif hit:
                with_cards(part, rng, hit, fps, a["width"], a["height"], out)
                part.unlink()
            else:
                part.rename(out)
        parts[n] = out

lst = tmp / "list.txt"
segs = []
for n in sorted(parts):
    lab = scenes[n]["label"].replace(":", "\\:").replace("'", "")
    col = PALETTE[n % len(PALETTE)]
    seg = tmp / f"s{n:02d}.mp4"
    segs.append(seg)
    if seg.exists() and seg.stat().st_mtime >= parts[n].stat().st_mtime:
        continue
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(parts[n]), "-vf",
                    f"scale=1280:720,fps=24000/1001,"
                    f"drawtext=text='{n + 1}':x=12:y=10:fontsize=54:fontcolor=white:borderw=3:bordercolor=black:box=1:boxcolor={col}@0.9:boxborderw=12,"
                    f"drawtext=text='{lab}':x=12:y=92:fontsize=22:fontcolor=white:box=1:boxcolor=black@0.55:boxborderw=6",
                    "-c:v", "libx264", "-crf", "20", "-c:a", "aac", "-ar", "48000", "-ac", "2", str(seg)], check=True)
lst.write_text("".join(f"file '{s.resolve()}'\n" for s in segs))
# faststart: sayfada/telefonda akış için moov başta (2 Ara: set/bölüm render'ları yapıyordu, odak yapmıyordu)
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy",
                "-movflags", "+faststart", args.out], check=True)
print(args.out)
