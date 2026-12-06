---
name: analysis-speed-fp16
description: Analiz neden yavaş (GPU-bound), TensorRT kurulumu tuzakları, fp16 ölçümleri ve yarım kalan A/B doğrulaması
metadata:
  type: project
---

Analiz benzersiz kare başına ~170 ms (tools/profil.py), ~%85'i saf GPU hesabı: kare atlama/thread düzeni
optimizasyonu en fazla %10-15 getirir. Süreyi belirleyen benzersiz kare sayısı (aksiyon), kalabalık değil
(karakter başına ~15 ms). 2026-11-17 ölçümü.

TensorRT: venv CUDA 13 → `tensorrt-cu13` (uv pip ile kuruldu, kullanıcı onayladı). Yükleme sırası şart:
önce `ort.preload_dlls()`, sonra tensorrt_libs içindeki libnvinfer/plugin/onnxparser RTLD_GLOBAL; ters sıra
CUDA EP'yi de düşürüp CPU'ya geçirir. kolaysansur/gpu.py bunu yapıyor, KS_FP16 env ile model seçiliyor
(boş = eski davranış). EVA02 motor derlemesi 7 GB RAM sınırında OOM oldu, 9-10 GB ver.

Model başına (CUDA → TRT fp16): etiket 83→18 ms, inceltme 30→25, tespit 21→11, kafa 15→6.
TRT fp32 kazanç yok (bazen yavaş) ve bit-exact değil.

A/B (tools/fp16_ab.py, sonuçlar out/prof/): MHA klibinde hepsi-fp16 açılma %0.12 px (gürültü %0.003),
en kötü kare 158 %1.1 — gözle bakılmadı. CSM klibi yarıda kaldı: `out/prof/ab.sh` yeniden çalıştır
(bitmiş koşuları atlar). fp16 hız ölçümü henüz yok (ilk koşu motor derlemesini içeriyordu).

**Why:** kullanıcı "kaliteden ödün vermeyelim, açılmalar olmasın ama hızlandıralım" dedi.
**How to apply:** fp16'yı varsayılan yapmadan önce açılmayı kare bazında incele; geçemeyen model CUDA'da kalsın
(muhtemelen yalnız etiket modeli fp16 büyük kazancın çoğunu verir). Food Wars render'ı hızlandırma sonrasına ertelendi.

3 Ara 2026 (gerçek mod, BB S01E02 canlı): analiz yanında CPU ağırlıklı iş (render_analizi/Serit denemeleri) koşarken
3.9 kare/sn, durunca 6.9 kare/sn; GPU kullanımı %44-95 dalgalı, bir iş parçacığı ~%97 CPU. Gerçek mod analizi kısmen
CPU'ya bağlı → (1) GPU işi sürerken kendi CPU denemelerini `nice -n 19` / `systemd-run -p CPUWeight=20` ile koş,
(2) hız çalışmasında CPU tarafı (üretici iş parçacığı: decode + segment ön/son işlem, ana döngü izleme) da ölçülmeli.
Model başına GPU süresi için KS_MODEL_ZAMAN=1 (gpu._zaman_kur); gerçek mod fp16 A/B kuyruğu out/zincir/sabah_3ara.sh.

3 Ara A/B (BB e01 3:00-7:00): JoyTag fp16 73 → 17 ms/çağrı (4.3×) ama RED — yüzü net bir kadın (iz 130) açıkta kaldı.
Yüz cinsiyeti JoyTag+genderage birleşimi; belirsiz örneklerde fp16 farkı ≤ 0.2 ortalamayı FACE_MEAN_SURE altına itiyor.
LayerNorm fp32 fallback yetmedi. fp16 kabulü hızla değil işaretli iz farkı + yüz cinsiyeti kayması ile ölçülmeli.
En pahalı model rtmdet kişi segmentasyonu (%45-54); onun fp16 ölçümü sabah6'da.

**Gerçek mod, 2026-12-04 (RTX 5060, Windows):** TRT fp16 JoyTag ve SigLIP2'de BOZUK (gerçek karede çıktı %29/%21
sapıyor, `kadin` A/B'de karartmanın %47'si açıldı) — layernorm fp32 fallback bile kurtarmıyor; Freepik'i kurtarıyor
(%27 → %0.2). CNN'ler (kafa, SCRFD, ArcFace, genderage) %1–2, A/B açılma %0.086 → varsayılan değil. TRT önbelleği
seçenek değişince temizlenmeli (~/.cache/kolaysansur/trt, motor adı seçenekten bağımsız hash). Windows'ta VRAM
taşması hata vermez, sürücü RAM'e taşır ve 30 kat yavaşlatır (render'da analiz oturumları açıkken Cutie 8 → 270 ms).
Yeni model hızlandırması önce `tools/model_bench.py` + gerçek karede çıktı karşılaştırması, sonra `tools/fp16_ab.py
<klip> <kök> <anahtarlar> <etiket> gercek kadin`. Uçtan uca hız: `tools/profil_gercek.py`. Bkz.
research/gercek-zamanli-2026-11-30.md §11.

**Faz 3 / canlı, 2026-12-05:** anahtar kare (K4 B20) analizi 420 → ~195 sn; canlı ayar (K8 B30, örnek 12, iz başı 24 kare,
fp16 CNN'ler) 112 sn (r 1,09). Kalan en büyük kalem RTMDet (850 × 41 ms); TRT derlemesi NMS/TopK yüzünden düşüyor (graf
bölme gerek). avret (rtmo/segformer) CPU'daydı: GPU'da 131 → 14 ms (`KS_AVRET_GPU=1`, canlıda açık). JoyTag/SigLIP süresi
toplu boyla doğrusal: dolgu (padding) boşa hesap, küçük kovalar kullan. İki GPU işi aynı anda → VRAM taşması, 0,3 fps.
