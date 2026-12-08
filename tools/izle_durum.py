"""~/Videos/izle üstündeki her çıktı için denetim onayı var mı? Onay: yanında <dosya>.denetim (kim/ne zaman/ne bakıldı).

Neden (8 Ara 2026): 2 Ara ve 6-7 Ara'da denetimsiz render'lar izle/'de bekledi (Cyberpunk orta, BB E03 klozet kaçanı).
Not/hafıza bunu önlemedi → oturum başında koşulan mekanik liste.
  python tools/izle_durum.py                    # onaysızları listeler, varsa çıkış 1
  python tools/izle_durum.py onayla DOSYA "not"  # denetim bittiğinde işaret yazar
"""
import sys, time
from pathlib import Path

IZLE = Path.home() / "Videos" / "izle"
if len(sys.argv) > 2 and sys.argv[1] == "onayla":
    f = Path(sys.argv[2]).expanduser()
    Path(str(f) + ".denetim").write_text(time.strftime("%F %T") + " " + " ".join(sys.argv[3:]) + "\n")
    sys.exit(0)
eksik = [p for p in sorted(IZLE.iterdir()) if p.suffix in (".mp4", ".mkv")
         and not Path(str(p) + ".denetim").exists()]
for p in eksik:
    print("DENETİMSİZ", p.name, time.strftime("%d %b %H:%M", time.localtime(p.stat().st_mtime)))
sys.exit(1 if eksik else 0)
