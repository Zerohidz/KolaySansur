"""Model başına gecikme: CUDA fp32 vs TensorRT fp16 (ORT), rastgele girdi, ısınmadan sonra ortalama ms.
python tools/model_bench.py <proje kökü> <çıktı.tsv>
Gerçek zamanlı bütçe ölçümü: research/gercek-zamanli-2026-11-30.md §3."""
import os, sys, time, ctypes, glob
from pathlib import Path
import numpy as np
import onnxruntime as ort

ort.preload_dlls()
import tensorrt_libs
d = Path(tensorrt_libs.__file__).parent
if os.name == "nt":
    _h = os.add_dll_directory(str(d))
    _libs = ("nvinfer_10.dll", "nvinfer_plugin_10.dll", "nvonnxparser_10.dll")
else:
    _libs = ("libnvinfer.so.10", "libnvinfer_plugin.so.10", "libnvonnxparser.so.10")
for f in _libs:
    ctypes.CDLL(str(d / f), mode=getattr(ctypes, "RTLD_GLOBAL", 0))

root = Path(sys.argv[1]); out = Path(sys.argv[2])
hub = Path.home() / ".cache/huggingface/hub"
def hf(pat):
    r = glob.glob(str(hub / pat), recursive=True)
    return r[0] if r else None
G = root / "models/gercek"
C = root / "models/cutie_onnx"
# (ad, yol, {girdi: şekil}, toplu boyutlar)
M = [
    ("rtmdet_ins_m_person (gercek seg)", G / "rtmdet_ins_m_person.onnx", {"input": (1, 3, 640, 640)}, [1]),
    ("real_head yolo11m", hf("models--deepghs--real_head_detection/**/head_detect_v0_m_yv11/model.onnx"), {"*": (1, 3, 640, 640)}, [1]),
    ("joytag ViT-B 448", G / "joytag.onnx", {"input": (1, 3, 448, 448)}, [1, 4]),
    ("nudenet 640m", G / "nudenet_640m.onnx", {"images": (1, 3, 640, 640)}, [1]),
    ("freepik eva02 448", G / "freepik_nsfw_fp16.onnx", {"pixel_values": (1, 3, 448, 448)}, [1]),
    ("siglip2 so400m 224", G / "siglip2_so400m_vision_fp16.onnx", {"pixel_values": (1, 3, 224, 224)}, [1, 4]),
    ("scrfd 10g 640", G / "isf_det_10g.onnx", {"input.1": (1, 3, 640, 640)}, [1]),
    ("arcface r50 112", G / "isf_w600k_r50.onnx", {"input.1": (1, 3, 112, 112)}, [1]),
    ("genderage 96", G / "isf_genderage.onnx", {"data": (1, 3, 96, 96)}, [1]),
    ("bisenet faceparse 512", G / "faceparse_bisenet_r18.onnx", {"input": (1, 3, 512, 512)}, [1]),
    ("rtmo-m pose 640", G / "rtmo_m_body7_640.onnx", {"input": (1, 3, 640, 640)}, [1]),
    ("segformer b2 clothes 448", G / "segformer_b2_clothes.onnx", {"pixel_values": (1, 3, 448, 448)}, [1]),
    ("transnetv2 (100 kare)", G / "transnetv2.onnx", {"input": (1, 100, 27, 48, 3)}, [1]),
    ("cutie image_encoder 480x864", C / "image_encoder.onnx", {"image": (1, 3, 480, 864)}, [1]),
    ("anime wd-eva02-large 448", hf("models--SmilingWolf--wd-eva02-large-tagger-v3/**/model.onnx"), {"*": (1, 448, 448, 3)}, [1]),
    ("anime rtmdet-l seg 640", hf("models--Faor-Mati--anime-character-segmentation/**/anime_segmentor_rtmdet_e60_simplified.onnx"), {"*": (1, 3, 640, 640)}, [1]),
    ("anime isnet refine 720", hf("models--Faor-Mati--anime-character-segmentation/**/mask_refiner_isnetdis_refine_last_simplified.onnx"), {"*": None}, [1]),
    ("anime head yolo11m", hf("models--deepghs--anime_head_detection/**/head_detect_v2.0_m_yv11/model.onnx"), {"*": (1, 3, 640, 640)}, [1]),
    ("anime ccip caformer", hf("models--deepghs--ccip_onnx/**/ccip-caformer-24-randaug-pruned/model_feat.onnx"), {"*": None}, [1]),
]
cache = Path.home() / ".cache/kolaysansur/trt_bench"; cache.mkdir(parents=True, exist_ok=True)
CFG = {
    "cuda32": ["CUDAExecutionProvider"],
    "trt16": [("TensorrtExecutionProvider", {"trt_fp16_enable": True, "trt_engine_cache_enable": True,
               "trt_engine_cache_path": str(cache), "trt_timing_cache_enable": True,
               "trt_timing_cache_path": str(cache), "trt_max_workspace_size": str(2 << 30)}), "CUDAExecutionProvider"],
}
DT = {"tensor(float)": np.float32, "tensor(float16)": np.float16}

def feed(sess, spec, b):
    f = {}
    for i in sess.get_inputs():
        sh = spec.get(i.name, spec.get("*"))
        if sh is None:
            sh = [d if isinstance(d, int) and d > 0 else 1 for d in i.shape]
            if len(sh) == 4 and sh[1] in (3, 4) and sh[2] == 1:   # dinamik uzamsal
                sh[2] = sh[3] = 720
        sh = list(sh); sh[0] = b if len(sh) and i.shape and not isinstance(i.shape[0], int) else sh[0]
        f[i.name] = np.random.rand(*sh).astype(DT.get(i.type, np.float32))
    return f

with out.open("w", encoding="utf-8") as fo:
    fo.write("model\tcfg\tbatch\tms\tload_s\n")
    for name, path, spec, batches in M:
        if not path or not Path(path).exists():
            fo.write(f"{name}\t-\t-\tYOK\t\n"); fo.flush(); continue
        for cfg, prov in CFG.items():
            try:
                t = time.perf_counter()
                o = ort.SessionOptions(); o.log_severity_level = 3
                s = ort.InferenceSession(str(path), o, providers=prov)
                used = s.get_providers()[0]
                for b in batches:
                    x = feed(s, spec, b)
                    for _ in range(3):
                        s.run(None, x)
                    load = time.perf_counter() - t
                    n = 20; t0 = time.perf_counter()
                    for _ in range(n):
                        s.run(None, x)
                    ms = 1000 * (time.perf_counter() - t0) / n
                    fo.write(f"{name}\t{cfg}:{used[:4]}\t{b}\t{ms:.1f}\t{load:.0f}\n"); fo.flush()
                del s
            except Exception as e:
                fo.write(f"{name}\t{cfg}\t-\tHATA {str(e)[:120]!r}\t\n"); fo.flush()
print("bitti")
