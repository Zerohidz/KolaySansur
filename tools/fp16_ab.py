"""fp16 doğrulaması: aynı klibi eski ayarla (KS_FP16 boş) ve verilen fp16 ayarıyla analiz + orta render eder,
kare kare karşılaştırır. "Açılma" = eski çıktıda karartılmış, yenide açık piksel (kaynak karede zaten
siyah olanlar hariç). Kullanım: python tools/fp16_ab.py <klip> <iş kökü> <KS_FP16 değeri> [etiket] [mod: anime|gercek] [seviye: orta]"""
import os, subprocess, sys, time
from pathlib import Path
import numpy as np, cv2

clip, root, fp, tag = sys.argv[1], Path(sys.argv[2]), sys.argv[3], (sys.argv[4] if len(sys.argv) > 4 else sys.argv[3])
# Gerçek mod (3 Ara): KS_AB_MOD=gercek → analiz --mod gercek, render -l kadin; model süreleri KS_MODEL_ZAMAN ile
# <iş>.zaman dosyasına (gpu._zaman_kur). Analizden önce tara (TransNet/disref sinyali) gerekiyorsa çağıran yapar.
# 5./6. konum argümanı (mod, seviye) verilirse ortam değişkenini ezer.
MOD = sys.argv[5] if len(sys.argv) > 5 else os.environ.get("KS_AB_MOD", "anime")
SEVIYE = sys.argv[6] if len(sys.argv) > 6 else ("kadin" if MOD == "gercek" else "orta")

def run(name, val):
    w = root / name
    out = root / f"{name}.mp4"
    if out.exists():
        return out, 0.0
    env = dict(os.environ, KS_FP16=val, KS_MODEL_ZAMAN="1")
    if val:
        # Isınma (ölçülmez): TRT EP açık profil yoksa yeni toplu boyutta motoru yeniden derliyor (run_bucketed 1/4/8);
        # derleme süresi analiz süresine karışmasın diye motorlar önce aynı ayarla kısa kesitte önbelleğe alınır.
        isi = root / f"{name}_isinma"
        kes = root / "isinma.mkv"
        if not kes.exists():
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", clip, "-t", "60", "-c", "copy", str(kes)], check=True)
        subprocess.run([sys.executable, "-m", "kolaysansur", "analyze", str(kes), "-w", str(isi), "--mod", MOD], env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=open(root / f"{name}_isinma.log", "w"))
    t = time.time()
    with open(root / f"{name}.zaman", "w") as zf:
        subprocess.run([sys.executable, "-m", "kolaysansur", "analyze", clip, "-w", str(w), "--mod", MOD], env=env,
                       check=True, stdout=subprocess.DEVNULL, stderr=zf)
    ta = time.time() - t
    subprocess.run([sys.executable, "-m", "kolaysansur", "render", str(w), "-l", SEVIYE, "-o", str(out), "--altyazi", "off"],
                   env=dict(os.environ, KS_FP16=""), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out, ta

base, ta0 = run("eski", "")
new, ta1 = run(f"yeni_{tag}", fp)
if ta0: print(f"analiz eski {ta0:.0f} sn")
if ta1: print(f"analiz yeni({fp}) {ta1:.0f} sn")

ca, cb, cs = cv2.VideoCapture(str(base)), cv2.VideoCapture(str(new)), cv2.VideoCapture(clip)
acil, kapan, blk_a, n, worst = [], [], 0, 0, []
while True:
    oa, a = ca.read(); ob, b = cb.read(); os_, s = cs.read()
    if not (oa and ob and os_):
        break
    src_dark = s.max(2) < 30
    ka = (a.max(2) < 12) & ~src_dark          # eski çıktıda karartılmış
    kb = (b.max(2) < 12) & ~src_dark
    A = ka.sum()
    open_ = (ka & ~kb).sum(); close = (kb & ~ka).sum()
    blk_a += A
    acil.append(open_); kapan.append(close)
    if A > 2000:
        worst.append((open_ / A, n))
    n += 1
acil, kapan = np.array(acil), np.array(kapan)
px = 1 if n == 0 else blk_a
print(f"{n} kare | eski karartılmış toplam {blk_a} px | açılma {acil.sum()} px (%{100*acil.sum()/max(px,1):.3f}) | "
      f"fazladan karartma {kapan.sum()} px (%{100*kapan.sum()/max(px,1):.3f})")
worst.sort(reverse=True)
print("en çok açılan kareler (oran, kare):", [(round(r, 3), f) for r, f in worst[:8]])
print("açılması %1'i geçen kare sayısı:", sum(1 for r, _ in worst if r > 0.01))
