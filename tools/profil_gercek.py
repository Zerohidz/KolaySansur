"""Uçtan uca hız profili (iki mod): aşama başına duvar saati, gerçek zaman oranı ve model başına ORT süresi.

  python tools/profil_gercek.py VIDEO WORK [--mod gercek] [--asama tara,analiz,vlm,render] [--seviye orta] [-o prof.json]

Aşamalar (gerçek mod boru hattı, tools/gercek_korpus.py sırası): tara (tools/gercek_tara.py) → analiz
(analyze_video) → vlm (CPU llama-server; süreç dışı, model süresi ölçülmez) → render (render_video).
r = video süresi / aşama duvar saati (r ≥ 1: gerçek zamandan hızlı). "model" = o aşamada ORT run() toplamı
(iş parçacıkları üst üste binebilir, duvar saatini aşabilir); "model dışı" = duvar − model (Python, maske, disk,
kodlama, çözme). Gerçek zamanlı yol haritası: research/gercek-zamanli-2026-11-30.md (Faz 0).
"""
from __future__ import annotations

import argparse
import json
import runpy
import sys
import threading
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import onnxruntime as ort  # noqa: E402

_T: dict[str, float] = defaultdict(float)
_N: dict[str, int] = defaultdict(int)
_lock = threading.Lock()
_init, _run = ort.InferenceSession.__init__, ort.InferenceSession.run


def _ad(path) -> str:
    p = Path(str(path))
    # imgutils modelleri hep model.onnx: üst klasör adı ayırt eder
    return f"{p.parent.name}/{p.name}" if p.name in ("model.onnx", "model_feat.onnx") else p.name


def _init_w(self, path_or_bytes, *a, **k):
    _init(self, path_or_bytes, *a, **k)
    self._ks_ad = _ad(path_or_bytes) if isinstance(path_or_bytes, (str, Path)) else "bellek"
    self._ks_ep = self.get_providers()[0].replace("ExecutionProvider", "")


def _run_w(self, *a, **k):
    t = time.perf_counter()
    try:
        return _run(self, *a, **k)
    finally:
        key = f"{getattr(self, '_ks_ad', '?')} [{getattr(self, '_ks_ep', '?')}]"
        with _lock:
            _T[key] += time.perf_counter() - t
            _N[key] += 1


ort.InferenceSession.__init__ = _init_w
ort.InferenceSession.run = _run_w


def sure(src: str) -> float:
    import cv2
    cap = cv2.VideoCapture(src)
    fps, n = cap.get(cv2.CAP_PROP_FPS) or 24.0, cap.get(cv2.CAP_PROP_FRAME_COUNT)
    cap.release()
    return n / fps


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("video")
    p.add_argument("work")
    p.add_argument("--mod", default="gercek", choices=("anime", "gercek"))
    p.add_argument("--asama", default="tara,analiz,vlm,render")
    p.add_argument("--seviye", default="orta")
    p.add_argument("--kodlayici", default="x264", choices=("x264", "nvenc"))
    p.add_argument("-o", "--out", help="JSON çıktı (varsayılan WORK/prof.json)")
    p.add_argument("--canli", action="store_true",
                   help="Canlı mod benzetimi (kolaysansur/canli.py): aşamalar tara,analiz,karar,render; vlm yok")
    x = p.parse_args()
    if x.canli:
        from kolaysansur import canli
        canli.ayarla()
        if x.asama == "tara,analiz,vlm,render":
            x.asama = "tara,analiz,karar,render"
        if x.kodlayici == "x264":
            x.kodlayici = "nvenc"
    work = Path(x.work)
    work.mkdir(parents=True, exist_ok=True)
    dur = sure(x.video)
    sonuc = {"video": str(x.video), "sure_sn": round(dur, 2), "mod": x.mod, "seviye": x.seviye, "asamalar": {}}
    asamalar = [a for a in x.asama.split(",") if a]
    if x.mod == "anime":
        asamalar = [a for a in asamalar if a not in ("tara", "vlm")]

    for a in asamalar:
        _T.clear(); _N.clear()
        print(f"== {a}", file=sys.stderr, flush=True)
        t0 = time.perf_counter()
        if a == "tara":
            argv = sys.argv
            sys.argv = ["gercek_tara.py", str(work), "--src", str(x.video)]
            try:
                runpy.run_path(str(ROOT / "tools/gercek_tara.py"), run_name="__main__")
            finally:
                sys.argv = argv
        elif a == "analiz":
            from kolaysansur.mod import backend
            from kolaysansur.video import analyze_video
            an = backend(x.mod).analyzer()
            t0 = time.perf_counter()        # model yükleme hariç (oynatıcıda bir kez olur)
            if x.canli:
                canli.analiz(x.video, work, an)
            else:
                analyze_video(x.video, work, an)
            # Analiz oturumları sonraki aşamada GPU belleğinde kalmasın (CLI'de ayrı süreçler): kalırsa Windows
            # sürücüsü belleği paylaşımlı RAM'e taşırıyor, render'da Cutie 5 ms yerine ~270 ms (ilk ölçüm)
            import gc
            from kolaysansur import mod as _m
            del an
            _m.backend.cache_clear()
            gc.collect()
        elif a == "vlm":
            import gc
            gc.collect()
            from kolaysansur.gercek import vlm
            vlm.puanla(work, gpu=False)
            vlm.iz_puanla(work, gpu=False)
        elif a == "karar":
            c_an, c_karar, ist = canli.nedensel_karar(work, x.seviye)
            (work / f"karar_canli_{x.seviye}.json").write_text(json.dumps(c_karar, ensure_ascii=False))
            sonuc["karar_ist"] = ist
            print(f"  karar: {ist}", file=sys.stderr, flush=True)
        elif a == "render" and x.canli:
            if "karar" not in asamalar:
                c_an, c_karar, ist = canli.nedensel_karar(work, x.seviye)
                t0 = time.perf_counter()
            canli.render(work, x.seviye, work / f"canli_{x.seviye}.mp4", c_an, c_karar, x.kodlayici)
        elif a == "render":
            from kolaysansur.video import render_video
            render_video(work, x.seviye, work / f"prof_{x.seviye}.mp4", quiet=True, encoder=x.kodlayici)
        else:
            raise SystemExit(f"bilinmeyen aşama: {a}")
        wall = time.perf_counter() - t0
        model = sum(_T.values())
        sonuc["asamalar"][a] = {
            "duvar_sn": round(wall, 2), "r": round(dur / wall, 3), "model_sn": round(model, 2),
            "model_disi_sn": round(max(wall - model, 0.0), 2),
            "modeller": {k: {"n": _N[k], "ms": round(1000 * _T[k] / _N[k], 2), "toplam_sn": round(_T[k], 2)}
                         for k in sorted(_T, key=lambda k: -_T[k])},
        }
    top = sum(v["duvar_sn"] for v in sonuc["asamalar"].values())
    sonuc["toplam"] = {"duvar_sn": round(top, 2), "r": round(dur / top, 3) if top else None}
    out = Path(x.out) if x.out else work / "prof.json"
    out.write_text(json.dumps(sonuc, ensure_ascii=False, indent=1))

    print(f"\nvideo {dur:.1f} sn   toplam {top:.1f} sn   r = {sonuc['toplam']['r']}")
    for a, v in sonuc["asamalar"].items():
        print(f"  {a:7} duvar {v['duvar_sn']:7.1f} sn  r {v['r']:6.3f}  model {v['model_sn']:7.1f}  "
              f"model dışı {v['model_disi_sn']:7.1f}")
        for k, m in list(v["modeller"].items())[:12]:
            print(f"      {k:55} {m['n']:6d} × {m['ms']:7.2f} ms = {m['toplam_sn']:6.1f} sn")
    print(f"→ {out}")


if __name__ == "__main__":
    main()
