"""Komut satırı. Argümansız çalıştırılırsa seçimli arayüz (TUI) açılır.

  kolaysansur                                                      # seçimli arayüz
  python -m kolaysansur analyze BOLUM.mkv -w work/bolum1          # modeller, bir kez (yavaş)
  python -m kolaysansur analyze FILM.mkv -w work/film --mod gercek # canlı çekim film/dizi modu
  python -m kolaysansur render work/bolum1 -l orta -o bolum1.mp4   # karar + video (hızlı)
  python -m kolaysansur image resim.jpg -l kati                    # tek görsel, hata ayıklama
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .rules import CHOICES


def main() -> None:
    if len(sys.argv) == 1:
        from .tui import run
        run()
        return
    p = argparse.ArgumentParser(prog="kolaysansur")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", help="Bölümü analiz et (modelleri çalıştırır)")
    a.add_argument("video")
    a.add_argument("-w", "--work", required=True, help="Analiz klasörü")
    a.add_argument("--sample-every", type=int, default=6, help="Kaç karede bir etiketleme (varsayılan 6)")
    a.add_argument("--anahtar", choices=("auto", "acik", "kapali"), default="auto",
                   help="Anahtar kare + yayma (segmentasyon yalnız anahtar karelerde; auto: KS_ANAHTAR, yoksa kapalı)")
    a.add_argument("--mod", choices=("anime", "gercek"), default="anime",
                   help="anime (varsayılan) ya da gercek: canlı çekim film/dizi modelleri")

    r = sub.add_parser("render", help="Seviyeye göre sansürlü video üret")
    r.add_argument("work")
    r.add_argument("-l", "--level", choices=CHOICES, default="orta")
    r.add_argument("-o", "--out", required=True)
    r.add_argument("--only", help="Yalnız bu kare aralıkları: 7428-7521,14435-14502 (odak render)")
    r.add_argument("--altyazi", choices=("auto", "on", "off"), default="auto",
                   help="Gömülü altyazıyı karartmanın üstüne geri çiz (auto: varsa)")
    r.add_argument("--yaymasiz", action="store_true", help="Maske yaymayı (Cutie, GPU) kapat: daha hızlı, daha çok titreme")
    r.add_argument("--avret", choices=("auto", "acik", "kapali"), default="auto",
                   help="Göbek-diz şeridi (gerçek mod): auto = kadin/kati seviyelerinde açık")
    r.add_argument("--kodlayici", choices=("x264", "nvenc"), default="x264",
                   help="Video kodlayıcı: x264 (CPU, varsayılan) ya da nvenc (NVIDIA donanımı, hızlı)")

    i = sub.add_parser("image", help="Tek görseli analiz et ve sansürle")
    i.add_argument("image")
    i.add_argument("-l", "--level", choices=CHOICES, default="orta")
    i.add_argument("-o", "--out")
    i.add_argument("--mod", choices=("anime", "gercek"), default="anime")

    args = p.parse_args()

    if args.cmd == "analyze":
        from .mod import backend
        from .video import analyze_video, ensure_ffmpeg
        ensure_ffmpeg()
        analyze_video(args.video, args.work, backend(args.mod).analyzer(), sample_every=args.sample_every,
                      keyframe={"auto": None, "acik": True, "kapali": False}[args.anahtar])
        if getattr(backend(args.mod), "VLM", False):
            # Analiz modelleri (GPU oturumları) burada serbest; VLM CPU'da ayrı llama-server süreciyle (gercek/vlm.py)
            import gc
            gc.collect()
            # İz renk histogramı (prep._reverse_shot: omuz üstü çekimde arkadan görünen kadın ters çekimdeki yüzüne bağlanır).
            # Yalnız tools/gercek_renk.py ile elle ekleniyordu; korpusun 127 klibinde ve BB'de hiç yoktu, kural ölüydü
            # (BB 8:12 sınıftaki kızlar 671/672/703 açık kalıyordu, 2 Ara).
            import subprocess
            from pathlib import Path as _P
            subprocess.run([sys.executable, str(_P(__file__).resolve().parents[1] / "tools/gercek_renk.py"), str(args.work)])
            from .gercek import vlm
            # VLM GPU'da: analiz modelleri burada bitti, ekran kartı boş (BB S01E02: analiz süreci 1.1 GB tutarken VLM CPU'da
            # 8 iş parçacığıyla saatlerce koştu, GPU %0). Bu süreç zaten GPU işi; tek-GPU-işi kuralı bozulmaz.
            # KS_ANALIZ_VLM_CPU=1 eski CPU yolu.
            vg = os.environ.get("KS_ANALIZ_VLM_CPU") != "1"
            if vg:
                # Analiz oturumları bu süreçte VRAM tutuyor (1 Ara notu: CPU'da kalması bu yüzden kasıtlıydı). Qwen3-VL-2B Q8 +
                # mmproj ~3 GB; ≥ 1 GB pay kuralıyla 4 GB boş değilse CPU (fp16/TRT motorları daha çok tutabilir).
                try:
                    bos_ = int(subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                              capture_output=True, text=True, timeout=20).stdout.split()[0])
                except Exception:
                    bos_ = 0
                vg = bos_ >= 4096
                print(f"  VLM: boş VRAM {bos_} MiB → {'GPU' if vg else 'CPU'}", file=sys.stderr)
            print(f"  VLM puanı (öpüşme / iç çamaşırı, {'GPU' if vg else 'CPU'})…", file=sys.stderr)
            vlm.puanla(args.work, gpu=vg)
            vlm.iz_puanla(args.work, gpu=vg)
            from .gercek import prep
            if prep.ERKEK_MASKE:
                vlm.erkek_maske_puanla(args.work, gpu=vg)
            if prep.YUZSUZ:
                vlm.yuzsuz_puanla(args.work, gpu=vg)
            vlm.kulup_puanla(args.work, gpu=vg)
            vlm.samimi_puanla(args.work, gpu=vg)
            vlm.ic_kadin_puanla(args.work, gpu=vg)
            # Görünen iç çamaşırı (avret.IC_GOR_ESIK): yalnız elle çalıştırılıyordu, yeni bölümde kural ölüydü (2 Ara)
            vlm.ic_gor_puanla(args.work, gpu=vg)
            vlm.ic_gor_iz_puanla(args.work, gpu=vg)

    elif args.cmd == "render":
        from .video import ensure_ffmpeg, render_video
        ensure_ffmpeg()
        only = [tuple(map(int, x.split("-"))) for x in args.only.split(",")] if args.only else None
        render_video(args.work, args.level, args.out, propagate=not args.yaymasiz, only=only, hardsub=args.altyazi,
                     avret={"auto": None, "acik": True, "kapali": False}[args.avret], encoder=args.kodlayici)

    elif args.cmd == "image":
        import cv2

        from .mod import backend
        from .decide import character_reasons, gender, is_person, pair_signal, scene_action, scene_reasons
        from .render import black_out, blur_frame, body_mask
        from .rules import get_level

        img = cv2.imread(args.image)
        if img is None:
            raise SystemExit(f"Görsel okunamadı: {args.image}")
        level = get_level(args.level)
        scene, chars = backend(args.mod).analyzer()(img)
        out = img
        report = {"rating": scene.rating, "characters": []}
        for ch in chars:
            reasons = character_reasons(ch.tags, ch.booru, level, (ch.box[3] - ch.box[1]) / img.shape[0], bool(ch.heads))
            report["characters"].append({"box": [round(v) for v in ch.box], "gender": gender(ch.tags),
                                         "censor": bool(reasons), "reasons": reasons})
            if reasons:
                out = black_out(out, body_mask(ch.mask, ch.heads))
        cats = scene_reasons(scene.rating, scene.tags, level, [gender(c.tags) for c in chars if c.heads],
                             sum(is_person(c.tags, level) for c in chars) >= 2
                             or any(pair_signal(c.tags) for c in chars))
        act = scene_action(c for c, _ in cats)
        report["scene"] = {"action": act, "reasons": [r for _, r in cats]}
        if act:
            out = blur_frame(out)
        print(json.dumps(report, ensure_ascii=False, indent=1))
        if args.out:
            cv2.imwrite(args.out, out)


if __name__ == "__main__":
    main()
