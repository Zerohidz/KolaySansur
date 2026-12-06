"""Kişi örnek segmentasyonu: RTMDet-Ins (COCO, mmdeploy uçtan uca ONNX, Apache-2.0).

tori29umai/rtmdet-ins-onnx-person-masks. Ön işleme anime segmentörüyle aynı (BGR ortalama/sapma, en uzun
kenar 640, sağ-alt 114 dolgusu). Çıktı: dets (N,5) kare koordinatında + skor, labels (N,), masks (N,640,640)
sigmoid. Yalnız COCO 0 (person) tutulur; model kartının önerdiği maske örtüşme NMS'i uygulanır (aynı kişi iki
kez çıkabiliyor). Anime'deki ISNet inceltici anime çizimiyle eğitildi, burada kullanılmaz.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import cv2
import numpy as np
import onnxruntime as ort

from .. import gpu
from ..instances import Instance
from .models import fetch

SIZE = 640
MEAN = np.array([103.53, 116.28, 123.675], np.float32)
STD = np.array([57.375, 57.12, 58.395], np.float32)
PERSON = 0
SCORE_THR = 0.3          # model kartı önerisi (m)
MASK_OVERLAP_THR = 0.85  # iki maskenin küçüğünün bu kadarı örtüşüyorsa aynı kişi
MIN_AREA = 0.0005        # kare alanının bu payından küçük maske gürültü


@dataclass
class Weak:
    """Zayıf adaylar (SCORE_THR altı): yalnız kaybolan izin devamı olarak kullanılır (video.analyze_video)."""
    boxes: np.ndarray
    scores: np.ndarray
    _masks: list = field(default_factory=list)
    heads: list = field(default_factory=list)

    def masks(self, idx):
        return np.stack([self._masks[i] for i in idx]) if len(idx) else np.zeros((0, 1, 1), bool)


SEL_THR = 0.1   # süzgeçli grafın maske eşiği: detect(weak_thr) bunun altına inemez


def _sel_model() -> str:
    """Grafın sonuna maske süzgeci eklenmiş kopya (yoksa üretir; `onnx` paketi yoksa özgün model).

    Özgün model her karede 100 adayın 640x640 maskesini GPU'dan CPU'ya çekiyordu (164 MB, kare başı ~40 ms); detect
    yalnız kişi etiketli ve skoru ≥ 0.1 olanları kullanıyor (kalabalıkta ort. 15). Süzgeç (Compress) aynı koşulu
    grafın içinde uygular, dets/labels değişmez, kalan maskeler özgün sırasıyla gelir: 143 karede birebir aynı
    (2026-12-04)."""
    src = fetch("rtmdet_person")
    dst = src.with_name(src.stem + "_sel2.onnx")
    if dst.exists():
        return str(dst)
    try:
        import onnx
        from onnx import TensorProto as T, helper as H
    except ImportError:
        return str(src)
    m = onnx.load(str(src))
    g = m.graph
    # NMS skor eşiği 0.05 → SEL_THR: detect zaten SEL_THR altını kullanmıyor; düşük skorlu kutu yüksek skorluyu
    # bastıramadığı (açgözlü NMS) ve son top-100 seçimi SEL_THR üstünü değiştirmediği için kullanılan çıktı aynı.
    # NMS kalabalık gerçek karede çağrının en pahalı adımıydı (CUDA NMS).
    nms = next(n for n in g.node if n.op_type == "NonMaxSuppression")
    for init in g.initializer:
        if len(nms.input) > 4 and init.name == nms.input[4]:
            init.CopyFrom(onnx.numpy_helper.from_array(np.array([SEL_THR], np.float32), init.name))
    for o in list(g.output):
        if o.name == "masks":
            g.output.remove(o)
    for n in g.node:
        if n.op_type == "Sigmoid" and n.output[0] == "masks":
            n.output[0] = "masks_all"
    g.node.extend([
        H.make_node("Constant", [], ["sel_i4"], value=H.make_tensor("sel_i4_t", T.INT64, [1], [4])),
        H.make_node("Gather", ["dets", "sel_i4"], ["sel_sc3"], axis=2),
        H.make_node("Squeeze", ["sel_sc3"], ["sel_sc"], axes=[0, 2]),
        H.make_node("Constant", [], ["sel_thr"], value=H.make_tensor("sel_thr_t", T.FLOAT, [], [SEL_THR])),
        H.make_node("Less", ["sel_sc", "sel_thr"], ["sel_lt"]),
        H.make_node("Not", ["sel_lt"], ["sel_ge"]),
        H.make_node("Squeeze", ["labels"], ["sel_lab"], axes=[0]),
        H.make_node("Constant", [], ["sel_p"], value=H.make_tensor("sel_p_t", T.INT64, [], [PERSON])),
        H.make_node("Equal", ["sel_lab", "sel_p"], ["sel_isp"]),
        H.make_node("And", ["sel_ge", "sel_isp"], ["sel_keep"]),
        H.make_node("Compress", ["masks_all", "sel_keep"], ["masks"], axis=1),
    ])
    g.output.append(H.make_tensor_value_info("masks", T.FLOAT, [1, "K", SIZE, SIZE]))
    onnx.checker.check_model(m)
    tmp = dst.with_suffix(".tmp")
    onnx.save(m, str(tmp))
    tmp.replace(dst)
    return str(dst)


class PersonSeg:
    def __init__(self, score_thr: float = SCORE_THR):
        path = _sel_model()
        self.filtered = "_sel" in path.rsplit("rtmdet", 1)[-1]
        self._path = path
        so = ort.SessionOptions()
        so.log_severity_level = 3
        self.sess = ort.InferenceSession(path, so, providers=gpu.providers(path))
        self.score_thr = score_thr
        self._cpu = None
        self._buf = None     # tam çözünürlük büyütme tamponu (her adayda 6 MB ayırma yerine)

    def detect(self, img_bgr: np.ndarray, weak_thr: float = 0.1):
        h, w = img_bgr.shape[:2]
        scale = SIZE / max(h, w)
        nh, nw = int(h * scale + 0.5), int(w * scale + 0.5)
        canvas = np.full((SIZE, SIZE, 3), 114, np.uint8)
        canvas[:nh, :nw] = cv2.resize(img_bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
        x = ((canvas.astype(np.float32) - MEAN) / STD).transpose(2, 0, 1)[None]
        try:
            dets, labels, masks = self.sess.run(None, {"input": x})
        except Exception as e:  # GPU belleği yetmedi (A Beautiful Life klip 2771 ~1000. kare, 2026-11-27): o kare CPU'da
            if "alloc" not in str(e).lower():
                raise
            if self._cpu is None:
                so = ort.SessionOptions()
                so.log_severity_level = 3
                self._cpu = ort.InferenceSession(self._path, so, providers=["CPUExecutionProvider"])
            dets, labels, masks = self._cpu.run(None, {"input": x})
        dets, labels, masks = dets[0], labels[0], masks[0]
        cand = np.nonzero((labels == PERSON) & (dets[:, 4] >= SEL_THR))[0]
        row = dict(zip(cand.tolist(), range(len(cand)))) if self.filtered else None   # aday → süzülmüş maske satırı
        assert weak_thr >= SEL_THR or not self.filtered
        sel = np.nonzero((labels == PERSON) & (dets[:, 4] >= weak_thr))[0]
        sel = sel[np.argsort(-dets[sel, 4])]
        # Son işleme, eskisiyle piksel piksel aynı sonuç (2026-12-04, gerçek zamanlı Faz 1): kalabalıkta ~100 adayın her
        # biri tam çözünürlüğe büyütülüp bool.sum() ile sayılıyordu; analizin en büyük model dışı kalemi.
        # - Doğrusal büyütmede çıktı, kaynak değerlerinin dışbükey birleşimi: kaynakta 0.5'i geçen piksel yoksa maske boş
        #   (alan 0 < MIN_AREA, eskiden de atlanıyordu) → büyütmeden atlanır. Zayıf adaylar (Weak) da aynı süzgeçten
        #   geçiyordu, liste değişmez.
        # - Sayma count_nonzero ile; örtüşme yalnız iki maskenin dolu kutularının kesişiminde sayılır (dışı zaten 0).
        kept, kept_masks, kept_area, kept_box = [], [], [], []
        min_area = MIN_AREA * h * w
        for i in sel:
            src = masks[row[i] if row is not None else i, :nh, :nw]
            if not (src > 0.4999).any():     # pay: ağırlık toplamının float yuvarlaması 0.5'i aşamasın
                continue
            # 1e-20 altı sıfırlanır: denormal çarpımlar büyütmeyi 3-6 kat yavaşlatıyordu; 0.5 eşiğinde sonuç aynı
            # (float32'de 0.5 civarı adım 6e-8, 1e-20'lik terim toplamı değiştiremez)
            src = np.where(src < 1e-20, np.float32(0), src)
            if self._buf is None or self._buf.shape != (h, w):
                self._buf = np.empty((h, w), np.float32)
            m = cv2.resize(src, (w, h), dst=self._buf, interpolation=cv2.INTER_LINEAR) > 0.5
            area = np.count_nonzero(m)
            if area < min_area:
                continue
            ys, xs = np.nonzero(m.any(1))[0], np.nonzero(m.any(0))[0]
            bb = (ys[0], ys[-1] + 1, xs[0], xs[-1] + 1)
            dup = False
            for km, ka, kb in zip(kept_masks, kept_area, kept_box):
                y1, y2, x1, x2 = max(bb[0], kb[0]), min(bb[1], kb[1]), max(bb[2], kb[2]), min(bb[3], kb[3])
                inter = np.count_nonzero(m[y1:y2, x1:x2] & km[y1:y2, x1:x2]) if y1 < y2 and x1 < x2 else 0
                if inter / max(min(area, ka), 1) >= MASK_OVERLAP_THR:
                    dup = True
                    break
            if dup:
                continue
            kept.append(i)
            kept_masks.append(m)
            kept_area.append(area)
            kept_box.append(bb)
        strong, weak_b, weak_s, weak_m = [], [], [], []
        for i, m in zip(kept, kept_masks):
            box = dets[i, :4] / scale
            box[[0, 2]] = box[[0, 2]].clip(0, w)
            box[[1, 3]] = box[[1, 3]].clip(0, h)
            if dets[i, 4] >= self.score_thr:
                strong.append(Instance(box, float(dets[i, 4]), m))
            else:
                weak_b.append(box)
                weak_s.append(float(dets[i, 4]))
                weak_m.append(m)
        weak = Weak(np.array(weak_b).reshape(-1, 4), np.array(weak_s), weak_m)
        return strong, weak

    def __call__(self, img_bgr):
        return self.detect(img_bgr)[0]
