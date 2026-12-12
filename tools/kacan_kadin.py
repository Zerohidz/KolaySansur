"""Render öncesi denetim: erkek sayılıp açık bırakılan ama ham sınıflandırıcının kadın dediği kişilerin ızgarası.

prep.py iz kararını her örneğin etiketine yazar; son etiketlere bakan denetim ham kadın kanıtını göremez (BB 11 Ara: 21 kadın
erkek sayılıp korunuyordu, 20'sinin boyu kare yüksekliğinin %30'undan azdı). Burada ham analysis.json okunur.
Kullanım: python -P tools/kacan_kadin.py WORK CIKTI_ONEKI [--boy 0.3] [--ort 0.3] [--tepe 0.6]
Çıktı: ONEK_0.jpg … ve ONEK.json ([no, iz, saniye, x, y, ham ortanca, ham tepe]; x, y doğrudan elle_kadin.json noktası).
"""
import argparse
import contextlib
import io
import json
from pathlib import Path

import cv2
import numpy as np

from kolaysansur.video import _Masks, render_verisi

SUTUN, EN, BOY, SAYFA = 10, 178, 100, 19


def adaylar(ham: dict, karar: dict, analiz: dict, boy: float, ort: float, tepe: float) -> list[tuple]:
    """Açık bırakılan izlerden ham kadın kanıtı olanlar: (iz, ortanca, tepe). Elle erkek onaylılar ve atlanan sahneler hariç."""
    elle, fps = set(map(str, analiz.get("_elle_erkek", ()))), analiz["fps"]
    atla = [(s["start"], s["end"]) for s in karar["scenes"] if s["action"] == "skip"]
    out = []
    for u, x in analiz["tracks"].items():
        S = ham.get(u, {}).get("samples") or []
        if u in karar["flagged_tracks"] or u in elle or len(S) < 3:
            continue
        if any(b <= x["first"] / fps and x["last"] / fps <= e for b, e in atla):
            continue
        g = [s["tags"].get("1girl", 0) for s in S]
        if float(np.median([s.get("h", 0) for s in S])) < boy and (np.median(g) >= ort or max(g) >= tepe):
            out.append((u, round(float(np.median(g)), 2), round(float(max(g)), 2)))
    return sorted(out, key=lambda z: analiz["tracks"][z[0]]["first"])


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("work", type=Path), p.add_argument("onek")
    p.add_argument("--boy", type=float, default=.3), p.add_argument("--ort", type=float, default=.3), p.add_argument("--tepe", type=float, default=.6)
    o = p.parse_args()
    W = o.work.expanduser()
    with contextlib.redirect_stderr(io.StringIO()):
        a, k = render_verisi(W)
    ham = json.loads((W / "analysis.json").read_text())["tracks"]
    M, cap, R, L = _Masks(W), cv2.VideoCapture(a["source"]), [], []
    for u, ort, tepe in adaylar(ham, k, a, o.boy, o.ort, o.tepe):
        x, en = a["tracks"][u], None
        for f in np.linspace(x["first"], x["last"], 6).astype(int):
            i = a["frames"][f].get("dup", int(f))
            j = [n for n, c in enumerate(a["frames"][i].get("chars") or []) if str(c["track"]) == u]
            lab = M(i)
            if j and lab is not None and (en is None or (lab == j[0] + 1).sum() > en[0]):
                en = ((lab == j[0] + 1).sum(), i, (lab == j[0] + 1).astype(np.uint8))
        if en is None or not en[0]:
            continue
        _, i, m = en
        H, B = m.shape
        ys, xs = np.where(m)
        b = min(1, max((np.ptp(ys) + 1) / H, (np.ptp(xs) + 1) / B) * 1.5 + .05)
        x0 = min(max((xs.min() + xs.max()) / 2 / B - b / 2, 0), 1 - b)
        y0 = min(max((ys.min() + ys.max()) / 2 / H - b / 2, 0), 1 - b)

        def kirp(z, e):
            h, w = z.shape[:2]
            return cv2.resize(z[int(y0 * h):int((y0 + b) * h), int(x0 * w):int((x0 + b) * w)], (EN, BOY), interpolation=e)
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, img = cap.read()
        if not ok:
            continue
        z = np.clip(255 * (kirp(img, cv2.INTER_AREA) / 255.) ** .6, 0, 255).astype(np.uint8)
        cv2.drawContours(z, cv2.findContours(kirp(m, cv2.INTER_NEAREST), 0, 1)[0], -1, (0, 255, 0), 1)
        ic = cv2.distanceTransform(cv2.copyMakeBorder(m, 1, 1, 1, 1, cv2.BORDER_CONSTANT, value=0), cv2.DIST_L2, 5)[1:-1, 1:-1]
        ny, nx = np.unravel_index(ic.argmax(), ic.shape)
        t = i / a["fps"]
        cv2.putText(z, f"{len(L)} {int(t) // 60}:{int(t) % 60:02d}", (2, 11), 0, .36, (0, 255, 255), 1)
        L.append([len(L), u, round(t, 3), round((nx + .5) / B, 4), round((ny + .5) / H, 4), ort, tepe])
        R.append(z)
    Path(o.onek + ".json").write_text(json.dumps(L))
    R += [np.zeros((BOY, EN, 3), np.uint8)] * (-len(R) % SUTUN)
    S = [np.hstack(R[j:j + SUTUN]) for j in range(0, len(R), SUTUN)]
    for n, j in enumerate(range(0, len(S), SAYFA)):
        cv2.imwrite(f"{o.onek}_{n}.jpg", np.vstack(S[j:j + SAYFA]))
    print(len(L), "aday,", -(-len(S) // SAYFA), "sayfa")


if __name__ == "__main__":
    main()
