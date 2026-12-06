# KolaySansur'u gerçek zamanlı yapmak: yöntemler, kalite bedeli, tolerans

Tarih: 2026-11-30. Hedef donanım: RTX 40/50 serisi, en az 6 GB VRAM (alt uç RTX 4050 Laptop 6 GB, orta RTX 4060/5060
8 GB). Ölçümler bu makinede (RTX 5060 8 GB, Windows 11, ORT 1.32, TensorRT 10) alındı; "tahmin" yazan her sayı ölçülmedi.

Okuyucu: alanda uzman olmayan bir bilgisayar mühendisi. Teknik ayrıntıdan çok "ne işe yarar, neye mal olur" anlatılıyor;
uygulamayı ben yapacağım.

---

## 0. Kısa cevap

1. **Bugün sistem gerçek zamanın 3–8 katı yavaş.** Anime: 24 dk bölüm analiz 1–1,5 sa (+render). Gerçek mod: 40 dk bölüm
   analiz 2–2,5 sa + render 1,5 sa, üstüne CPU'da VLM; GoT 60 dk yalnız analiz 3 sa 50 dk. Hedef için gerçek modda
   **~6–10 kat** hızlanma gerekiyor.
2. **"Gerçek zamanlı"yı doğru tanımlamak işin yarısı.** Dosya diskte duruyor; oynatma başından itibaren analiz oynatma
   noktasının **önünde** koşabilir. Bu "önden analiz eden oynatıcı" düzeninde gereken şey gecikme değil **verim**:
   1 dakikalık videoyu 1 dakikadan kısa sürede işlemek. Bu düzen bugünkü kalitenin neredeyse tamamını korur
   (çekim/iz bazlı kararlar, atlama). Sıfır gecikmeli canlı filtre ise kararların yarısını bozar (bkz. §2).
3. **Hızlanma üç basamakta gelir.**
   - Kalite kaybı olmayan mühendislik (TensorRT fp16, toplu çalıştırma, GPU'da video çözme, tekrarlanan işleri
     birleştirme): **~2–3 kat** (tahmin; tek tek model kazancı aşağıda ölçüldü: büyük modellerde 2–4,6 kat, küçüklerde ~1 kat).
     Ölçümün asıl dersi: bugünkü sürenin yarısı model dışı iş (Python, maske işlemleri, disk, kodlama), en büyük
     model kalemi de her karede çalışan kişi segmentasyonu (§3).
   - Daha az iş (anahtar kare + yayma, kademeli kapılar, uyarlanır örnekleme): **~2–3 kat** daha, küçük kalite bedeli,
     tolerans ile kapatılır.
   - Daha küçük / damıtılmış modeller, INT8/FP8: **~1,5–2 kat** daha, ölçülmesi gereken kalite bedeli. 6 GB kartlarda
     gerekli olabilir.
4. **Tolerans (güvenlik payı) hızın kalite bedelini "fazla sansüre" çevirir.** Yani hızlı sistem kaçırmaz, biraz daha
   fazla kapatır. Projenin ilkesi ("kaçırmak fazla sansürden kötü") ile uyumlu. En önemli tolerans aslında bir
   **sistem kuralı**: analiz edilmemiş kare asla gösterilmez; analiz geride kalırsa oynatma bekler.

---

## 1. Proje bugün nasıl çalışıyor (hız gözüyle)

### 1.1 Akış

```
analyze:  [TransNetV2 tüm video] → her kare: oku → (anime: kopya kare atla) → kişi segmentasyonu + kafa
          → her 6 karede / yeni çekimde / yeni izde: sınıflandırma (kare + kişi kırpımları)
          → analysis.json + masks/*.png
          (gerçek) + tara: 2 fps NudeNet + Freepik + SigLIP2  → tara.npz
          (gerçek) + VLM: çekim başına 1–3 kare Qwen3-VL-2B (CPU, llama-server) → vlm.json
          (gerçek) + ses: CLAP (CPU)
render:   decide (saf Python, 3–4 sn) → Cutie maske yayma (GPU, çekim içinde ileri+geri)
          → her kare: kafa/yüz tespiti, (tesettür) yüz bölütleme, (avret) poz + giysi bölütleme
          → karartma/bulanıklık → libx264 kodlama, ses kesme/kısma
```

### 1.2 Kim, ne sıklıkta çalışıyor

| Aşama | Anime modeli | Gerçek mod modeli | Sıklık |
|---|---|---|---|
| Kişi maskesi | AnimeInsSeg (RTMDet-L + ISNet inceltme) | RTMDet-Ins-m | her **farklı** kare (anime'de 2–3 kare tekrar → ~1/2–1/3; canlı çekimde **her kare**) |
| Kafa | anime head YOLO11m | real_head YOLO11m | segmentasyonla aynı |
| Kare + kişi etiketi | WD EVA02-Large (kişi başına ayrı çağrı) | JoyTag ViT-B (kare + kırpımlar tek toplu çağrı) | 6 karede bir + yeni çekim + yeni iz (≈ 4–5/sn) |
| Bölge | booru_yolo | NudeNet 640m | örnek karelerde |
| Kare puanı | dbrating | Freepik (EVA02) | örnek karelerde |
| Kimlik | CCIP | SCRFD + ArcFace + genderage | yüzü görünen kişide, örnek karelerde |
| Beden cinsiyeti | — | SigLIP2-so400m (kişi kırpımı) | örnek karelerde, kişi başına |
| Tarama | — | NudeNet + Freepik + SigLIP2 | 2 fps (ayrı geçiş) |
| Çekim sınırı | kare farkı | TransNetV2 | tüm video, 50 karede bir pencere |
| Öpüşme/yatak | — | Qwen3-VL-2B | çekim başına 1–3 kare (CPU, ~8 sn/çekim) |
| Maske yayma | Cutie small | Cutie small | render, işaretli grup × çekim |
| Render'da yüz | anime yüz/kafa | SCRFD + BiSeNet yüz bölütleme | işaretli kişili her kare |
| Avret şeridi | — | RTMO poz + SegFormer giysi | çekimde ADIM karede bir |

Önemli gözlem: **canlı çekimde segmentasyon + kafa her karede çalışıyor** (anime'deki ücretsiz "kopya kare" kazancı yok)
ve aynı modellerin bir kısmı **iki-üç kez** çalışıyor (NudeNet/Freepik analizde ve taramada; kafa/yüz analizde ve
render'da). Gerçek zaman için ilk kazanç buradan gelir.

### 1.3 Sistem neden doğası gereği "offline"

Kararların çoğu geleceğe bakıyor. Gerçek zamanlı tasarımda her birinin ne kadar ileriyi görmesi gerektiği
("ufuk") belirleyici:

| Karar kuralı | Ufuk (ileriye bakış) | Sıfır gecikmeli canlı filtrede |
|---|---|---|
| İz bir örnekte sakıncalıysa **tüm iz** karartılır | iz uzunluğu (sn – dk) | iz başı açık gösterilir, sonra kapanır → sızıntı |
| Kimlik yayması (≥2 izde sansürlenen karakterin diğer izleri) | **tüm bölüm** | yalnız ileriye doğru çalışır |
| Sahne kanıtı tekrarı (±5 sn, ≥2 örnek) | 5 sn | ya tek örnekle karar (yanlış alarm ↑) ya gecikme |
| Sahne devamı köprüsü / komşu çekim / sekans | 30–60 sn | çalışmaz |
| Atlama (görüntü + ses kesilir) | olayın sonu | atlanamaz, ancak "kara ekran + sessiz" |
| Cutie maske yayma (ileri **ve geri**) | çekim | yalnız ileri yön |
| Zamansal yumuşatma / salınım / parça yutma | ±2 … ±12 kare | 0,5 sn gecikme ile mümkün |
| TransNetV2 | ~50 kare (~2 sn) | 2 sn gecikme ile mümkün |
| VLM çekim puanı | çekim ortası kare | çekim ortasını beklemek gerekir |

Sonuç: ufku sıfıra indirmek kaliteyi ciddi düşürür; **ufku 30–120 sn'lik bir tampona sığdırmak** neredeyse hiç
düşürmez. Tek gerçek kayıp "tüm bölüm" ufuklu kimlik yayması: onu da §2.4'teki ön tarama kapatır.

---

## 2. "Gerçek zamanlı" ne demek: dört tanım

| | Tanım | Gereken | Kalite | Ne zaman |
|---|---|---|---|---|
| **A. Canlı filtre** | Kare girer, ~40 ms içinde sansürlü çıkar | gecikme < 1 kare | düşük (§1.3'ün çoğu bozulur) | kaynak canlıysa (TV, tarayıcı akışı) |
| **B. Gecikmeli yayın** | Sabit D sn gecikme (televizyondaki "7 saniye gecikme") | verim ≥ 1×, ufuk ≤ D | ufuk ≤ D olan kurallar tam | canlı kaynak, kısa gecikme kabul |
| **C. Önden analiz eden oynatıcı** | Dosya; analiz oynatma noktasının önünde koşar, oynatıcı analiz edilmemiş kareyi göstermez | ortalama verim ≥ 1× (anlık değil) | offline'a çok yakın | **yerel dosya (bizim durum)** |
| **D. Hibrit iki geçiş** | Önce tüm dosyada hızlı ön tarama (düşük fps), sonra C | C + ön tarama süresi | offline'a en yakın | C'nin üstüne kimlik yayması ve çekim haritası |

**Öneri: C + D.** VidAngel, ClearPlay ve VideoSkip de aynı ilkeyle çalışıyor: kararlar önceden hazırlanmış bir
zaman çizelgesi (atla/sustur listesi), oynatma sırasında uygulanıyor. Bizim farkımız listeyi oynatmanın biraz
önünde otomatik üretmek.

### 2.1 C'nin matematiği: ne kadar beklemek gerekir

r = analiz hızı / oynatma hızı (r = 1: 1 dk video 1 dk'da işleniyor), T = video süresi, W = kuralların ihtiyaç
duyduğu ufuk.

- r ≥ 1 ise: başlangıçta yalnız W kadar (ör. 60 sn video için ~60/r sn) beklenir, sonra hiç durmaz.
- r < 1 ise: hiç durmadan bitmek için başlangıç bekleme ≈ T × (1/r − 1).
  Örnek: 40 dk bölüm, r = 0,8 → 10 dk bekleme; r = 0,5 → 40 dk.
- Hız sahneye göre 3 kat oynuyor (aksiyon yavaş, sohbet hızlı; bkz. docs/hafiza/time-estimates.md). Tampon bunu
  emer: önemli olan **ortalama** r, anlık değil. Aksiyonlu bir bölüm sonunda tampon azalırsa oynatıcı kısa süre
  "yükleniyor" der; bu güvenli davranış.

Bu yüzden hedefi "r ≥ 1,2 ortalama" koymak yeterli; %20 pay sahne dalgalanmasını ve masaüstünün GPU kullanımını
karşılar.

### 2.2 A neden önerilmiyor

HaramBlur (tarayıcı eklentisi; yüz/cinsiyet için Human kütüphanesi + nsfwjs, tamamen tarayıcıda) tam olarak A'yı
yapıyor; kullanıcı yorumlarındaki ana şikâyet "bulanıklık geldiğinde iş işten geçmiş oluyor". A'da her karar
geçmişe bakar; ilk sakıncalı kare(ler) kaçınılmaz olarak görünür. Ayrıca Netflix/Disney+ gibi DRM'li akışlarda
ekran yakalama çoğu zaman kara görüntü verir; A bu kaynaklarda zaten çalışmaz. A yalnız "ileride tarayıcı/TV akışı"
hedefi gelirse, B ile birlikte (kısa gecikme) düşünülmeli.

### 2.3 C'de kararlar nasıl değişir

- Analiz çekim çekim ilerler; bir çekim **kapanınca** (TransNetV2 sınırı + ~2 sn) o çekimin izleri, sahne kararı ve
  maske yayması tamamlanır. Karar kuralı (decide) kayan pencere üzerinde çalışır: son W saniyelik bölüm hâlâ
  "geçici", daha eskisi "kesin".
- Oynatıcı yalnız "kesin" bölgeyi oynatır. W = 60 sn ile devam köprüsü (60 sn), sekans (30 sn), komşu çekim, ±5 sn
  kanıt tekrarı bugünkü gibi çalışır.
- Atlama bugünkü gibi: kesin bölgede atlama aralığının başı ve sonu bilinir.

### 2.4 D: hızlı ön tarama ne kazandırır

Oynatmadan önce tüm dosyada (ör. 1 fps, küçük çözünürlük) TransNetV2 + yüz kimliği + ucuz kare puanı. 40 dk bölüm
için tahmini 1–2 dk (tahmin; TransNetV2 48×27 girdiyle çok ucuz, ölçüm §3). Kazanç:

- **Kimlik galerisi baştan hazır:** bölümün sonunda sansürlenen karakterin baştaki izleri de karartılır (kimlik
  yaymasının geriye dönük yarısı).
- **Çekim haritası:** C'deki pencere çekim sınırına hizalanır; uzun çekimde "çekim bitmedi" beklemesi olmaz.
- **Risk haritası:** ucuz puanla şüpheli bölgeler önceden bilinir; ağır modeller (VLM) yalnız oralarda çalışır.

---

## 3. Bütçe: kare başına 41,7 ms

24 fps'te bir karenin tüm işi ortalama 41,7 ms'ye sığmalı (25 fps: 40 ms). Bunun bir kısmı oynatıcıya, masaüstüne
ve ses/video çözmeye gider; modellere ~30–35 ms kalır.

### 3.1 Ölçüm: model başına gecikme (RTX 5060 8 GB, toplu boyut 1, rastgele girdi)

Betik: `tools/model_bench.py` — rastgele girdi, 3 ısınma + 20 çağrı ortalaması, ORT 1.32 (girdi/çıktı CPU↔GPU kopyası dâhil).

| Model | Görev | CUDA fp32 (ms) | TRT fp16 (ms) | Kat |
|---|---|---|---|---|
| RTMDet-Ins-m 640 | gerçek: kişi maskesi | 25,2 | **derlenmedi** (mmdeploy NMS düğümü) | — |
| real_head YOLO11m 640 | gerçek: kafa | 10,4 | 4,7 | 2,2× |
| JoyTag ViT-B 448, 1 kırpım | gerçek: etiket | 15,1 | 7,2 | 2,1× |
| JoyTag ViT-B 448, 4 kırpım | gerçek: etiket (kare + 3 kişi) | 61,7 | 13,4 | **4,6×** |
| NudeNet 640m | gerçek: açık bölge | 11,1 | 11,2 | 1,0× |
| Freepik EVA02 448 | gerçek: kare puanı | 14,8 | 5,4 | 2,7× |
| SigLIP2-so400m 224, 1 kırpım | gerçek: beden cinsiyeti / tarama | 12,6 | 7,6 | 1,7× |
| SigLIP2-so400m 224, 4 kırpım | | 37,3 | 17,8 | 2,1× |
| SCRFD-10G 640 | gerçek: yüz | 8,7 | 5,2 | 1,7× |
| ArcFace R50 112 | gerçek: kimlik | 9,4 | 5,0 | 1,9× |
| genderage 96 | gerçek: cinsiyet/yaş | 1,8 | 0,7 | 2,6× |
| BiSeNet 512 | gerçek: tesettür yüz maskesi | 16,7 | 14,3 | 1,2× |
| RTMO-m 640 | gerçek: poz (avret) | 13,1 | 4,4 | 3,0× |
| SegFormer-B2 448 | gerçek: giysi (avret) | 15,7 | 4,7 | 3,3× |
| TransNetV2 (100 kare) | çekim sınırı | 14,9 | 8,6 | 1,7× |
| Cutie image_encoder 480×864 | maske yayma (5 graftan biri) | 7,9 | 10,5 | 0,75× |
| AnimeInsSeg RTMDet-L 640 | anime: kişi maskesi | 21,5 | 11,8 | 1,8× |
| AnimeInsSeg ISNet 720 | anime: maske inceltme | 35,1 | 16,5 | 2,1× |
| anime head YOLO11m | anime: kafa | 10,3 | 9,5 | 1,1× |
| CCIP CAFormer | anime: kimlik | 15,0 | 9,2 | 1,6× |
| WD EVA02-Large 448 | anime: etiket | (bu makinede önbellekte yok) 4070L'de 83 | 4070L'de 18 | 4,6× |

Çıkarımlar:
- **Büyük transformerlar TRT fp16'dan en çok kazanıyor** (JoyTag toplu 4,6×, EVA02 4,6×). Küçük modellerde
  (NudeNet, BiSeNet, anime kafa, Cutie kodlayıcı) kazanç yok ya da ters: süre hesaptan değil çağrı yükünden ve
  CPU↔GPU kopyasından geliyor (NudeNet 1×22×8400, BiSeNet 19×512×512 float çıktı). Bunlarda kazanç **IO binding**
  (çıktıyı GPU'da tutup son işlemeyi GPU'da yapmak) ve toplu çalıştırmadan gelir, TRT'den değil.
- **Gerçek modun en pahalı kalemi kişi segmentasyonu**: RTMDet-m TRT'ye girmiyor, her karede 25 ms. 24 fps'te yalnız
  bu + kafa ≈ 0,85 sn / video sn. Gerçek zaman bu kalem çözülmeden olmaz → Y1 (anahtar kare) ve RTMDet'in
  TRT uyumlu bir modelle (RF-DETR-Seg, NMS'siz) değişmesi ya da NMS'in graf dışına alınması.
- TRT motor derlemesi model başına 18–100 sn (bir kerelik, önbelleğe yazılıyor).

Okuma: "CUDA" bugünkü varsayılan (anime'de yalnız etiket modeli TRT fp16). **Düzeltme (2026-12-04, §11):** bu
tablodaki hızlar doğru ama TRT fp16 her modelde kayıpsız değil: JoyTag ve SigLIP2 çıktısı gerçek karelerde %29 / %21
sapıyor (kullanılamaz), Freepik ancak layernorm fp32'de tutulunca %0,2'ye iniyor, CNN'ler %1–2. Ölçüm girdi kopyası dâhil, ön/son işleme
(Python, numpy) hariç; gerçek boru hattında ön/son işleme de ~%15 ekliyor (anime profili).

### 3.2 Saniyelik video başına GPU yükü (gerçek mod, tahmin)

Bir saniyede (24 kare, ortalama 2 kişi, 1 yüz, örnekleme ~4,5/sn) bugünkü sıklıklarla:

| Kalem | Sıklık | Bugün (CUDA) ms / video sn | Hepsi TRT fp16 | Dengeli profil (tahmin) |
|---|---|---|---|---|
| Kişi maskesi + kafa | 24 kare | 854 | 718 (RTMDet TRT'siz) | 78 (8 fps anahtar kare, TRT uyumlu seg ~5 ms + kafa; ara kareler donanım akışı) |
| Örnek sınıflandırma (JoyTag 4, Freepik, NudeNet, SigLIP 4, SCRFD, ArcFace+genderage) | ~4,5/sn | 652 | 263 | 146 (~2,5/sn: işaretli iz atlanır, sakin çekimde seyrek) |
| Tarama (NudeNet + Freepik + SigLIP kare) | 2/sn | 77 | 48 | ~25 (örnek karelerle birleşir) |
| TransNetV2 | 0,5/sn | 7 | 4 | 4 |
| Render: kafa + yüz + yüz bölütleme + Cutie (işaretli kişili karelerin ~yarısı) | ~12 kare | ~790 | ~650 | ~240 (kafa/yüz analizden gelir, bölütleme anahtar karede, Cutie yalnız ileri) |
| Avret poz + giysi | ~4/sn | 115 | 36 | 36 |
| **Toplam model süresi** | | **~2,5 sn** | **~1,7 sn** | **~0,53 sn** |
| VLM (CPU, ayrı) | çekim başına | ~2,1 sn CPU (8 sn × 0,27 çekim/sn) | — | ~0,4 sn CPU (çekimlerin ~%20'si) ya da GPU |

(Cutie kalemi kaba tahmin: 5 graftan biri ölçüldü; ileri + geri yayma. Render'da işaretli kare payı bölüme göre
çok değişir.)

Okuma:
- Bugünkü **saf model süresi ~2,5 sn / video sn** (2,5× yavaş). Gözlenen toplam 5–6× yavaş (analiz 3–3,75×, render
  2,25×; 4070 Laptop). Aradaki fark **modellerin dışı**: Python ön/son işleme, 1080p'de numpy maske işlemleri, PNG
  yazma, CPU'da video çözme, libx264 kodlama. Yani gerçek zaman için model hızlandırmak kadar **model dışı yükü**
  (§4.1 M4–M7) ezmek gerekiyor.
- Yalnız "her şeyi TRT'ye çevir" 1,5× getiriyor; yetmez, çünkü en büyük kalem (her kare segmentasyon) TRT'ye girmiyor
  ve her karede çalışıyor.
- Dengeli profilde model süresi ~0,5 sn / video sn → model dışı yük 1,3× kalırsa r ≈ 1,4 (5060 / 4060 sınıfı).
  RTX 4050 Laptop (FP32 tepe ~9 TFLOPS, 6 GB) bu kartın kabaca yarı hesap gücünde (tahmin) → r ≈ 0,7 → orada "Hafif" profil gerekiyor (§5).

---

## 4. Hızlandırma yöntemleri

Her yöntem: ne yapar, neden hızlandırır, kalite etkisi, risk. Kazançlar ölçülmüş tek-model sayılarından ya da
literatürden; bileşik kazançlar **tahmin**.

### 4.1 Kayıpsız / kayba yakın mühendislik (önce bunlar)

| # | Yöntem | Ne | Kazanç | Kalite | Not |
|---|---|---|---|---|---|
| M1 | **TensorRT fp16 her modelde** | Modeli GPU'ya özel derleyip yarım hassasiyette tensör çekirdeklerinde çalıştırmak | büyük modelde 2–4,6×, küçükte ~1× (ölçüm §3.1) | piksel düzeyinde çok küçük fark; A/B şart | RTMDet-Ins (mmdeploy özel NMS düğümü) TRT'de derlenmedi: NMS'i graf dışına almak ya da modeli değiştirmek gerekiyor |
| M2 | **Toplu çalıştırma** | Kırpımları / kareleri tek çağrıda | küçük modellerde 2–3× | yok | anime EVA02 kişi başına ayrı çağrıyor; gerçek mod zaten topluyor |
| M3 | **Tekrarı birleştirmek** | NudeNet/Freepik/SigLIP analizde ve taramada ayrı ayrı; kafa/yüz analizde ve render'da yeniden | ~%20–30 toplam iş | yok (aynı çıktı) | tek geçiş, sonuçlar bellekte |
| M4 | **GPU'da video çözme (NVDEC)** + GPU'da ön işleme | 1080p çözme/yeniden boyutlandırma CPU'dan çıkar, CPU↔GPU kopyası azalır | CPU'yu boşaltır; GPU'ya ~0 | yok | PyNvVideoCodec doğrudan GPU belleğine çözer, CUDA Array Interface ile verir |
| M5 | **Diske yazmamak** | maske PNG'leri, büyük JSON yerine bellekte halka tampon | orta | yok | canlı mimaride zaten gerekli |
| M6 | **Kodlamayı donanıma vermek (NVENC)** | libx264 `medium` 1080p CPU'yu yiyor | CPU'yu boşaltır | çok küçük (yüksek bitrate ile görünmez) | bkz. §8 HLS |
| M7 | **Eşzamanlı akış** | GPU'da model sırası yerine ardışık düzen: kare N çözülürken N−1 segmentlenir, N−6 sınıflandırılır | GPU boşluklarını doldurur, %10–20 | yok | analizde bugün tek üretici iş parçacığı var |

**Bileşik beklenti:** 2–3× (tahmin). Gerçek mod için tek başına yetmez ama kalite riski olmadan alınan en büyük adım.

### 4.2 Daha az iş (algoritmik)

**Y1. Anahtar kare + yayma.** Ağır segmentasyonu her karede değil 6–12 fps'te çalıştır, aradaki karelerde maskeyi
hareket bilgisiyle taşı. Literatürdeki adı "Deep Feature Flow" (Zhu ve ark. 2017): pahalı ağ seyrek anahtar karelerde,
ucuz optik akış aradaki karelerde. Seçenekler:

- **Donanım optik akışı (NVIDIA Optical Flow, NVOFA):** RTX 20/30/40'ta (ve sonrasında) ayrı bir donanım birimi;
  Ada'da 1080p'de ~536 fps (NVIDIA uygulama notu), yani GPU hesabından neredeyse bedava. Kaba (4×4 ızgara) akış
  verir; maske taşımaya yeter. (Blackwell/RTX 50 için yayınlanmış sayı bulamadım; doğrulanmalı.)
- **Cutie (zaten projede):** daha akıllı (nesne belleği var), daha pahalı. Bugün render'da ileri+geri çalışıyor;
  canlıda yalnız ileri.
- **Uyarlanır anahtar kare:** hareket büyükse, yeni kişi girerse, akış güveni düşükse hemen anahtar kare. (Yüz videosu
  bölütlemede anahtar kare seçimini öğrenen çalışma: arXiv 1907.01296.)

Kazanç: canlı çekimde segmentasyon + kafa her karede çalıştığı için **en büyük tek kalem** budur; 24 → 8 fps ≈ bu
kalemde 3× (tahmin). Kalite bedeli: hızlı harekette kenar gecikmesi, örtülmede (biri önünden geçince) maske kayması.
2024 tarihli "Deep Common Feature Mining" çalışması tam bu riske dikkat çekiyor: anahtar kare yöntemleri büyük
hareket ve örtülmede yaymaya fazla güveniyor. Çözüm: §6.1 hareket uyarlı uzamsal pay + uyarlanır anahtar kare.

**Y2. Kademeli kapılar (cascade).** Ucuz model önce sorar, pahalı model yalnız gerekirse çalışır.

- Karede kişi yoksa kişi modelleri hiç çalışmaz (bugün de kısmen böyle).
- **İşaretli iz tekrar sınıflandırılmaz:** karar "örneklerden biri sakıncalıysa tüm iz" (VEYA). İz bir kez
  işaretlendiyse yeni örnekler sonucu çoğunlukla değiştirmez → o izin etiketleme maliyeti biter. Dikkat: kuralların
  bir kısmı çelişen kanıtla sebebi düşürüyor (`_uncontradicted`, uzun etek vb.), yani tamamen tek yönlü değil;
  bu sebepler için örnekleme sürmeli. Ayrıntı uygulamada.
- **`kadin` seviyesi:** her yetişkin kadın zaten karartılıyor; kadın izinde kıyafet etiketi gerekmez, yalnız
  cinsiyet/çocuk kararı gerekir.
- NudeNet 320n (12 MB, çok hızlı) kapı, 640m yalnız kapı ateşlerse. Freepik/SigLIP aynı mantık.
- **VLM yalnız aday çekimlerde:** ≥ 2 kişi, yakın plan, ön taramada şüpheli puan. Bugün her çekime soruluyor.

**Y3. Uyarlanır örnekleme.** Bugün sabit: 6 karede bir sınıflandırma. Sakin, temiz, kişileri değişmeyen çekimde
12–24 karede bir; yeni iz, hareket, şüpheli puan varsa hemen. Kalite riski: kıyafet değişimi gibi yavaş olaylarda
gecikme; ±W tampon sayesinde geç fark edilen sebep yine **tüm ize** uygulanır (C düzeninin büyük avantajı).

**Y4. Çekim düzeyinde ağır işleri azaltmak.** VLM'i GPU'ya almak (bugün CPU'da ~8 sn/çekim; 40 dk bölümde ~1,5 sa,
tek başına gerçek zamanın 2 katı). GPU'da birkaç yüz ms beklenir (tahmin; llama.cpp'de Qwen3-VL görüntü kodlama
hızı için güvenilir kaynak bulamadım, ölçülmeli). Daha iyisi: §4.4'teki SigLIP sondası.

### 4.3 Daha küçük modeller (kalite bedelli, A/B şart)

| Bugünkü | Aday | Beklenen hız | Kalite riski |
|---|---|---|---|
| RTMDet-Ins-m (COCO mask AP 42,1) | RTMDet-Ins-s (38,7) · RF-DETR-Seg-S/M (Apache-2.0, 43,1/45,3; T4 TRT 4,4/5,9 ms) · YOLO26-seg (AGPL) | m → s ~1,4×; RF-DETR-M **hem hızlı hem daha iyi** (üretici ölçümü) | s: küçük/uzak kişide kaçırma ↑. RF-DETR TRT'ye temiz derlenir (NMS'siz) → M1 sorununu da çözer |
| SigLIP2-so400m (856 MB) | SigLIP2-base 224/256 (186 MB) | ~4–5× (tahmin) | cinsiyet/kişi ayrımı ölçümü yeniden (arkadan kadın kaçırma %0 hedefi) |
| NudeNet 640m | 320n kapı + 640m doğrulama | kapı ~5× | kapı küçük bölgeyi kaçırırsa 640m hiç çalışmaz → kapı eşiği düşük tutulur |
| Freepik EVA02 | Marqo ViT-tiny 384 (ikili) kapı | ~5× (tahmin) | yalnız kapı olarak |
| WD EVA02-Large (anime) | WD SwinV2/ViT v3 (base) | ~3× (tahmin) | kıyafet etiketlerinde F1 biraz düşer; kural eşikleri yeniden |
| Qwen3-VL-2B Q8 | Q4_K_M · daha küçük VLM · SigLIP sondası (§4.4) | 1,5–2× / ≫ | Q4'te Yes-logit kayması; sondada AUC ölçülmeli |

### 4.4 Damıtma (distillation): öğretmeni öğrenciye sıkıştırmak

Fikir: pahalı modellerin (VLM, birkaç ayrı sınıflandırıcı) çıktısını etiket olarak kullanıp tek, küçük bir modeli
eğitmek. Projenin elinde bunun için **hazır veri** var: korpus analizlerindeki tara.npz (SigLIP2 gömmeleri), vlm.json
puanları, VideoSkip listeleri, 4 GT bölümü.

- **Hafif sürüm (önerilen ilk adım): SigLIP gömmesine doğrusal sonda.** SigLIP2 zaten taramada hesaplanıyor. Üstüne
  lojistik regresyon (birkaç bin parametre) "öpüşme", "yatak", "iç çamaşırı" için VLM puanlarını ve VideoSkip
  etiketlerini taklit eder. Çalışma maliyeti ~0 ms. Araştırma notlarında 4. öneri (zamansal başlık) bunun genişlemesi.
  Risk: VLM'in çekim ortasındaki tek kareden gördüğünü taklit eder, daha fazlasını değil; AUC ≥ VLM olmadan
  VLM kaldırılmaz, kapı olarak kullanılır.
- **Ağır sürüm: tek omurga, çok başlık.** Bir omurga (ör. SigLIP2-base) + başlıklar: kare puanı, sahne etiketleri,
  çıplaklık sınıfları, 227 kural etiketi, cinsiyet/çocuk. 5–6 model yerine bir ileri geçiş. ShareChat gibi büyük
  platformlar video moderasyonunu bu yolla sıkıştırıyor. Dezavantajlar: eğitim altyapısı (torch), **nadir ama kritik
  sınıflarda** (tam da güvenlik açısından önemli olanlar) veri az; her model güncellemesinde tam yeniden doğrulama;
  AGPL/ticari olmayan lisanslı öğretmenlerin çıktısından öğrenmenin lisans durumu belirsiz. Uzun vadeli seçenek.
- SenBen (CVPRW 2026, Florence-2 öğrenci 241M) tek modelle film sahnesi etiketliyor ama 4090'da kare başına 733 ms:
  "tek büyük model" gerçek zaman çözümü değil.

### 4.5 Sayısal hassasiyet: INT8 / FP8 / FP4

- **INT8:** CNN'lerde (YOLO, RTMDet, SCRFD, BiSeNet) fp16'ya göre tipik 1,3–2× (tahmin). Kalibrasyon için temsilî
  kare seti gerekir (korpus var). TensorRT 10.8 notu: derinlemesine (depthwise) evrişimli ağlarda FP8 yerine INT8
  öneriliyor.
- **FP8:** RTX 40 (Ada) ve 50 (Blackwell) tensör çekirdeklerinde var; transformerlarda (JoyTag, SigLIP, EVA02)
  INT8'den genelde daha güvenli.
- **FP4 (NVFP4):** yalnız RTX 50. NVIDIA FLUX'ta tam bağlı katmanlarda FP8'e göre 3,1× bildiriyor, ama dikkat
  katmanları FP8'de kalıyor, uçtan uca kazanç daha az. Sınıflandırıcıda doğruluk ölçümü yayınlanmamış.
- Kalite riski fp16'dan belirgin yüksek: sınır skorlarında kayma → karar eşikleri değişebilir. Yalnız A/B (karar
  farkı + piksel açılması) geçen model düşürülür. Küçük modellerde (kafa, yüz: 1–5 ms) kazanç çağrı yükünde kaybolur;
  hedef büyük modeller.

---

## 5. Kaliteden ne kadar ödün vermek gerekir: üç profil

Kalite projenin kendi ölçüleriyle: **açılma** (karartılması gerekirken açık kalan piksel %), **taşma** (gereksiz
karartılan piksel %), **kaçan sn** (atlanması gerekirken atlanmayan), **fazla sn** (gereksiz atlanan). Bugünkü
referans (Cutie'li, KNY odak klibi): açılma %1,07, taşma %1,36; gerçek mod GoT: kaçan ~10 sn (VLM ile).

| Profil | Hedef kart | İçerik | Beklenen verim r (tahmin) | Beklenen kalite (tahmin, ölçülecek) |
|---|---|---|---|---|
| **Tam** | 4070+ / 5060 8 GB | Tüm modeller, M1–M7, C + D düzeni, W = 60–120 sn | 0,8–1,3× | offline ile aynı (yalnız fp16 farkı); kimlik yayması ön taramayla |
| **Dengeli** | 4060 / 5060 8 GB | + Y1 (12 fps anahtar kare + akış), Y2 kapılar, Y3, VLM kapılı GPU'da, SigLIP base | 1,5–2,5× | açılma +%0,1–0,5 → hareket uyarlı pay ile ~offline; taşma +%0,5–1,5; kaçan sn ≈ offline (kapılar temkinli eşikte) |
| **Hafif** | 4050 Laptop 6 GB | + 8 fps anahtar kare, NudeNet/Freepik kapı, VLM yerine SigLIP sondası, RTMDet-s/RF-DETR-S, INT8 | 1,5–2× (zayıf kartta) | uzak/küçük kişide kaçırma ↑ → küçük figür eşiği düşürülür (taşma ↑); öpüşme/yatak sondası AUC'u kadar iyi; fazla sn ↑ |

Neden "kalite kaybı = fazla sansür": her profil kaçırma riskini **tolerans** ile fazla sansüre çevirir (§6).
Gençlere yönelik sistemde bu doğru yöndeki hata. Kabul ölçütü önerisi: **kaçan sn ve açılma offline'dan kötü
olamaz; taşma ve fazla sn belirlenen bir bütçe kadar artabilir** (ör. taşma +%1, fazla +%10). Bütçe kullanıcı kararı.

---

## 6. Tolerans (güvenlik payı) ve etkisi

"Tolerans" tek bir sayı değil, beş ayrı düğme. Hepsinin ortak bedeli fazla sansür; kazancı hızın getirdiği hatayı
örtmek.

### 6.1 Uzamsal pay (maskeyi genişletmek)

Yayma ile taşınan maske, kişinin gerçek yerinden en fazla **hız × son gerçek tespitten geçen süre** kadar sapar.

- Örnek: 1080p'de 4 sn'de kadrajı yürüyerek geçen kişi ≈ 480 px/sn. 12 fps anahtar karede en uzak kare 83 ms →
  akışsız ≤ 40 px sapma; akışla taşınırsa kalan hata bunun ~%10–20'si → 4–8 px (tahmin).
- Bedel: genişletme kenar boyunca alan ekler. 300×800 px'lik kişide çevre ~2200 px; 20 px pay ≈ 44 bin px ≈ kişinin
  alanının %18'i, karenin %2'si. Siyah siluet "kalınlaşır", yandaki kişinin yüzüne taşabilir.
- **Öneri: hareket uyarlı pay.** Akış büyüklüğünden kişi başına pay: durağan sahnede ~0 (bugünkü gibi), hızlı
  sahnede artar. Yüz açma bugünkü gibi her zaman paydan sonra uygulanır (yüz önceliği). Mevcut CLIP_PX/genişletme
  mantığına eklenir.

### 6.2 Zamansal pay (erken başla, geç bitir)

- Karartmayı iz kaybolduktan sonra N kare daha tut (bugün GAP_FILL 8). Atlama/bulanıklığı olayın başına/sonuna
  taşır (bugün SCENE_PAD 0,25 sn).
- C düzeninde gelecek bilindiği için pay iki yöne de bedava uygulanır. A düzeninde "erken başla" imkânsız.
- Bedel doğrusal: bölümde 20 atlama × 2 × 0,25 sn ek ≈ 10 sn fazla atlama.

### 6.3 Karar eşiği toleransı

Küçük/hızlı model aynı kareye daha düşük skor verebilir; aynı eşikle kaçırma artar. Eşiği düşürmek kaçırmayı geri
alır, yanlış alarmı artırır (ROC eğrisinde sola-yukarı kayma). Eşik gözle değil, mevcut GT bölümleri (GoT, HotD,
Boys, Spartacus) ve korpus üzerinde "kaçan sn offline'dan kötü değil" koşulunu sağlayan en yüksek değer olarak
seçilir. Bu, projenin bugünkü A/B yöntemiyle aynı.

### 6.4 Belirsizlik bandı (ihtiyat ilkesi)

Her skor üç bölgeye ayrılır: kesin temiz / belirsiz / kesin sakıncalı. Belirsiz bölgede **geçici olarak sakıncalı
say**, pahalı model (veya daha çok örnek) teyit ederse kaldır. C düzeninde teyit tampon içinde biter, izleyici
geçici kararı hiç görmez; yalnız teyit edilemeyen kalır (fazla sansür). Kademeli kapıları (Y2) güvenli yapan budur:
ucuz kapı "emin değilim" dediğinde pahalı model çalışır, "temiz" demesi için yüksek güven gerekir.

### 6.5 Sistem toleransı (en önemlisi)

- **Analiz edilmemiş kare gösterilmez.** Tampon boşalırsa oynatıcı durur ("hazırlanıyor"), ham kare asla.
- GPU hatası / CUDA düşmesi (projede yaşandı: "CUDA busy → CPU'ya düşüş") → o bölüm için tüm kare bulanık +
  sessiz, ya da duraklat. Sessiz CPU düşüşü yasak (CPU 1 kare/sn, tampon anında biter).
- Tampon eşiği altına inince otomatik "Hafif" profile geç (daha az iş, daha çok pay).
- Bu düğmeler model doğruluğundan bağımsız olarak "hiçbir koşulda sızıntı yok" garantisini verir.

### 6.6 Özet tablo

| Düğme | Neyi kapatır | Bedeli | Başlangıç önerisi |
|---|---|---|---|
| Uzamsal pay | yayma/anahtar kare kenar hatası | siluet kalınlaşır, taşma ↑ | hareket uyarlı, 0–3 % kare yüksekliği |
| Zamansal pay | olay sınırı hatası, iz kopması | fazla sn ↑ | karartma +8 kare (bugünkü), sahne ±0,5 sn |
| Eşik kaydırma | küçük modelin düşük skoru | yanlış alarm ↑ | GT'de "kaçan ≤ offline" koşuluyla |
| Belirsizlik bandı | kapı modelinin kaçırması | pahalı model daha sık çalışır | kapı eşiği düşük, "temiz" için yüksek güven |
| Sistem kuralı | gecikme, GPU hatası | bekleme | her zaman açık |

---

## 7. 6 GB VRAM

Model dosyaları (fp16 karşılığı): JoyTag ~180 MB, SigLIP2-so400m ~860 MB, Freepik ~170 MB, NudeNet ~50 MB,
RTMDet-m ~60 MB, ArcFace ~90 MB, RTMO ~45 MB, SegFormer ~55 MB, BiSeNet ~25 MB, Cutie ~50 MB, küçükler ~30 MB →
**~1,6 GB ağırlık**. Üstüne ara tensörler, TensorRT çalışma alanı, CUDA bağlamı (~0,3–0,5 GB süreç başına), video
çözme yüzeyleri, Windows masaüstü (~0,5–1 GB). Qwen3-VL-2B Q8 + mmproj ~2,5–3 GB, ayrı süreçte (ikinci CUDA bağlamı).

- 8 GB: VLM dâhil sığar ama sıkı (projede 8 GB'de "10+ oturum arena büyümesiyle doldu" yaşandı; çözüm sabit şekiller,
  kovalar, tek süreç, oturum başı tavan — gpu.py'de kısmen var).
- 6 GB: VLM ile **sığmaz** (tahmin). Hafif profilde VLM yerine SigLIP sondası; so400m yerine base (−650 MB).
- TensorRT motorları ORT arenasından öngörülebilir bellek kullanır; motorların önceden derlenip dağıtılması gerekir
  (bu makinede derleme model başına 30–60 sn, EVA02 için 9–10 GB RAM ister: kullanıcının makinesinde ilk açılışta
  bir kerelik iş; kart mimarisine özgü olduğu için 40 ve 50 seri için ayrı motor).

---

## 8. Oynatıcı tarafı

| Seçenek | Nasıl | Artı | Eksi |
|---|---|---|---|
| **Canlı HLS (önerilen ilk adım)** | Analiz + render 10–20 sn'lik parçalar halinde NVENC ile kodlanır, büyüyen bir `.m3u8` çalma listesine eklenir | mpv/VLC/tarayıcı/GuvenliIzle doğrudan oynatır; render_video büyük ölçüde aynen kullanılır; atlama = parçaya yazmamak, ses kesme bugünkü gibi; işlenmiş bölgede ileri/geri sarma | parça süresi kadar ek gecikme; ikinci kodlama (yüksek bitrate ile görünmez); disk |
| mpv + betik | mpv Lua betiği atla/sustur listesini okur (GuvenliIzle formatı), karartmayı ikinci maske videosuyla bindirir | özgün kalite, kodlama yok | büyüyen maske dosyasıyla bindirme kırılgan; piksel maskesi için karmaşık |
| Kendi oynatıcı | Çözme (NVDEC) → GPU'da maske → ekran, ses senkronu | en düşük gecikme, en esnek | ses/görüntü senkronu, sarma, altyazı: ayrı büyük iş |

HLS ile sistem ilk günden "oynat ve izle" deneyimi verir; kendi oynatıcı ileride A/B düzeni gerekirse yapılır.

---

## 9. Benzer projeler ve araştırmalar

**Ürünler**
- **HaramBlur** (tarayıcı eklentisi): yüz/cinsiyet tespiti (Human) + nsfwjs, tamamen istemcide, görüntü ve video
  bulanıklaştırma. Sıfır gecikmeli (A) yaklaşım; kullanıcı yorumu: bulanıklık geç geliyor. Ders: A düzeni bizim
  kalite çıtamızı geçemez.
- **VidAngel, ClearPlay, VideoSkip:** atla/sustur listeleri önceden hazırlanır, oynatma sırasında uygulanır
  (ClearPlay filmin belirli karelerine bağlı işaretler kullanıyor). Bizim C düzeninin ürün kanıtı; VideoSkip zaten
  disref katmanında.
- **OBS Real-time video censor:** ekranı 224×224 MobileNet ile sınıflandırıp kaydı bulanıklaştırıyor; yalnız tüm
  kare, küçültme detay kaybettiriyor. nsfwrecog (PyPI): ONNX + CUDA, bölge sansürü, web kamerası demosu.
  İkisi de bizim kişi/kıyafet düzeyimizin çok altında.

**Literatür ve araçlar**
- Anahtar kare + akış: Deep Feature Flow (Zhu ve ark., arXiv 1611.07715); öğrenen anahtar kare seçimi (arXiv
  1907.01296); Deep Common Feature Mining (arXiv 2403.02689; K=10'da 80 FPS, büyük harekette yayma riskine uyarı).
- Gerçek zamanlı video nesne takibi: EdgeTAM (CVPR 2025; iPhone 15 Pro Max'te 16 FPS, en küçük SAM 2 ~1 FPS) —
  Cutie'ye hafif alternatif; SAM 2/3 ailesi 6 GB'de gerçek zaman için ağır.
- Gerçek zamanlı örnek bölütleme: RF-DETR-Seg (Apache-2.0) ve YOLO26-seg (AGPL) T4 TRT fp16 2–22 ms (Roboflow ölçümü).
- Çevrimiçi eylem tespiti (yalnız geçmişle "öpüşme başlıyor" demek): LSTR (NeurIPS 2021), MiniROAD (ICCV 2023;
  kare özniteliklerinin üstünde ms altı GRU). Bizim §4.4 sondasının zamansal hâli.
- NVIDIA Optical Flow SDK (donanım akışı; Ada 1080p ~536 fps, Ampere'nin ~2,5 katı), PyNvVideoCodec (NVDEC/NVENC,
  doğrudan GPU belleği), TensorRT FP4 (RTX 50) ve INT8/FP8 notları.
- Endüstri: NVIDIA DeepStream aynı ardışık düzenin hazır hâli (NVDEC → TensorRT → izleyici → ekran) ama esas olarak
  Linux/Jetson; Windows masaüstü ürün için uygun değil.

---

## 10. Önerilen yol haritası

| Faz | İş | Kabul ölçütü |
|---|---|---|
| 0 | Ölçüm altyapısı: gerçek mod için `tools/profil.py` (aşama başı ms), bölüm başı verim r, kalite tabanı (eval_prop açılma/taşma, korpus kaçan/fazla) | tablo + taban sayılar |
| 1 | Kayıpsız: M1 (TRT fp16, RTMDet NMS sorunu), M2, M3 (tara + analiz + render'daki tekrarlar tek geçiş), M5, M7 | karar farkı ≈ 0, açılma farkı gürültü düzeyi; r ölçülür |
| 2 | C + D mimarisi: ön tarama, çekim hizalı akan analiz, kayan pencereli karar, HLS parça render (NVENC), sistem toleransı (§6.5) | bir bölüm baştan sona duraklamasız oynar (8 GB kartta); offline ile karar farkı listelenir |
| 3 | Y1–Y4 + tolerans düğmeleri (§6), her biri A/B | kaçan/açılma offline'dan kötü değil, taşma/fazla bütçe içinde |
| 4 | 6 GB profili: küçük modeller, SigLIP sondası, INT8/FP8; isteğe bağlı damıtma | 4050 6 GB sınıfı kartta r ≥ 1,2 |

Faz 1 ve 2 tek başına "Tam" profili 8 GB kartta gerçek zamana yaklaştırır (tahmin); Faz 3 payı açar; Faz 4 alt
ucu (6 GB) kapsar.

---

## 11. Faz 0–1 sonuçları (2026-12-04, ölçüldü)

Klip: Ocean's Eleven 20:00–22:00 (2 dk, 1920×800, 23,976 fps, kalabalık kumarhane + sohbet), gerçek mod, `orta`
seviye, RTX 5060 8 GB, Windows. Araç: `tools/profil_gercek.py` (aşama duvar saati, r, model başına ORT süresi).

| Aşama | Taban (sn) | Faz 1 sonrası (sn) | Kat | Çıktı |
|---|---|---|---|---|
| tara | 18 | 16 | 1,1× | aynı |
| analiz | 1327 | 420 | **3,2×** | izler, kareler, çekimler birebir aynı; sahne skorlarında ≤0,0005 GPU gürültüsü |
| VLM (CPU) | 109 | 111 | — | değişmedi |
| render (x264, Cutie dâhil) | 108 | 130* | — | kare kare aynı |
| render, Cutie önbellekli: x264 / NVENC | 78 / — | 78 / **50** | 1,6× (NVENC) | NVENC isteğe bağlı (`--kodlayici nvenc`) |
| **Toplam** | **1562** | **677** (NVENC ile ~600) | **2,3×** | |

r (gerçek zaman oranı) 0,08 → 0,18. *Render 108 → 130 farkı ölçüm gürültüsü/Cutie yeniden hesabı, kodda render
yavaşlatan değişiklik yok (tek değişiklik tembel hareket hesabı, %20 CPU kazancı).

**Ne yapıldı (hepsi çıktıyı değiştirmiyor, doğrulandı):**
1. Kişi segmentasyonu son işlemesi (analizin en büyük model dışı kalemi): boş aday maskeleri büyütmeden atlama,
   denormal sayıları sıfırlama (büyütme 3–6 kat yavaşlıyordu), tampon yeniden kullanımı, `count_nonzero`, örtüşmeyi
   kutu kesişiminde sayma. 540 → 98 ms/kare, 240 karede birebir aynı.
2. RTMDet grafına maske süzgeci (Compress): 100 aday maske (164 MB/kare) yerine yalnız kullanılan ~15'i GPU'dan
   çekiliyor. 143 karede birebir aynı.
3. TransNetV2 GPU'da: 34 → 3,5 sn, kesme kararları aynı.
4. Render'da hareket referansı tembel: %20 CPU, 2879 karede aynı.
5. İsteğe bağlı NVENC kodlama.

**Ne reddedildi:**
- TRT fp16 JoyTag/SigLIP2: kararları bozuyor (`kadin` A/B: karartmanın %47'si açıldı). Bu ikisi analizin en büyük
  iki sınıflandırma kalemi; hızlandırmaları ya başka hassasiyet (TRT'de katman katman fp32 seçimi) ya da model
  değişimi (Faz 3–4) ister.
- TRT fp16 Freepik + kafa/yüz/kimlik/yaş: izler ve sahneler aynı, açılma %0,086 (3 karede >%1), kazanç analizin ~%7'si.
  Kalite önceliğiyle varsayılan değil, `KS_FP16=g_puan,g_kafa,g_yuz,g_kimlik,g_yas` ile açılabilir.

**Öğrenilenler:**
- **Windows'ta VRAM taşması sessizce 30 kat yavaşlatıyor:** analiz oturumları belleği tutarken render çalışınca sürücü
  GPU belleğini sistem RAM'ine taşıyor, Cutie çağrısı 8 → 270 ms. Hata vermiyor. Tek süreçli gerçek zamanlı mimaride
  (Faz 2) toplam VRAM bütçesi sert sınır olmalı; 6 GB'de daha da kritik.
- Analiz artık **GPU'ya bağlı**: 420 sn'nin 321'i model (segmentasyon + kafa her karede, 2500'er çağrı). Kayıpsız
  yoldan kalan kazanç küçük; sonraki büyük adım her karede çalışan segmentasyonu azaltmak (Faz 3, Y1) ve
  JoyTag/SigLIP2'yi hızlandırmak.
- Bu klipte gerçek zaman için hâlâ ~5,5 kat gerekiyor (kalabalık sahne; sohbet ağırlıklı bölümde daha az).

## 12. Faz 3: anahtar kare + güvenli yayma (2026-12-05, ölçüldü)

**Faz 2 (önden bakan oynatıcı) çıkarıldı:** vizyon ekranın canlı korunması; gelecek görülemez. Kullanıcı kararı: ekran
0,5 sn gecikmeli (12 kare önden bakma), film modunda en çok 3 dk bekleme, 4 GB karta kadar kademeli kalite (§14).

**Ne yapıldı** (`kolaysansur/keyframe.py`, `video._segment_stream(keyframe=True)`): kişi segmentasyonu + kafa yalnız
anahtar karelerde. Ara karede iki uçtaki anahtar karenin kişileri eşleştirilir (kaydırılmış maske IoU ≥ 0,3); eşleşen
kişi iki uçtan ara konuma kaydırılıp BİRLEŞTİRİLİR ve hareket kadar genişletilir; yalnız bir uçta olan (giren/çıkan)
kişi kamera hareketiyle (faz korelasyonu) taşınıp örtülü kalır. Seçici: en çok K kare, kare farkı birikimi bütçeyi
aşınca erken anahtar kare, kesmede kesme karesi + önceki kare anahtar. Sınıflama ve iz takibi genişletilmemiş "çekirdek"
maskeyle (genişletilmiş maske komşunun gövdesini kırpıma sokup cinsiyeti kaydırıyordu), karartma genişletilmiş maskeyle.
İz kimliği eşleşmeden taşınır. Çevrimdışı varsayılan KAPALI (`KS_ANAHTAR=1` / `analyze --anahtar acik`).

**Yer gerçeğine karşı benzetim** (`tools/kf_gt.py` her karede RTMDet, `tools/kf_sim.py`; Ocean's + Snatch 50:00 2'şer dk):

| Ayar | segmentasyon çağrısı / kare (O / S) | kişi pikseli kapsaması (O / S) |
|---|---|---|
| K4 bütçe 20 (çevrimdışı öneri) | 0,32 / 0,28 | %99,82 / %99,91 |
| K8 bütçe 30 (canlı) | 0,20 / 0,17 | %99,82 / %99,67 |

Kalan kaçaklar dedektör titremesi (tek karede 0,3-0,5 skorlu kişi). Hızlı kaydırmada çıkan kişinin eski yerinde
kalması (Snatch 1535-1537, kapsama %13-25) kamera hareketiyle taşıma ile giderildi.

**Uçtan uca** (çevrimdışı karar, Ocean's 2 dk): analiz 420 → ~190-200 sn (**2,1-2,2×**). Karar farkı:
- `orta`: açılma %23 piksel. Kaynağı arka plandaki 2 minik yaya (pantyhose 0,39): iki koşu farklı yayayı işaretliyor.
- `kadin`: açılma %34,8 (fazladan %47,6). **Gürültü tabanı ölçüldü:** aynı çevrimdışı analizde yalnız örnek aralığı
  6 → 7: %3,5; yalnız iz eşiği TRACK_IOU 0,3 → 0,25: **%37,3**. Yani anahtar kare farkı, iz takibindeki küçük bir
  oynamanın ürettiği farkla aynı büyüklükte. `kadin` kararı iz bölünmesine kırılgan (ör. iz 177 32 örneğin 4'üyle
  işaretli; iz ikiye bölününce yarısı eşiğin altında kalıyor). Bu, anahtar kareye değil karar kuralına ait bir zayıflık
  (sonraki iş: iz parçalanmasına dayanıklı oy).

Denenip bırakılan: zayıf merkez eşleşmesi (kalabalıkta farklı kişileri bağladı, açılma %47), örnekleri anahtar
kareye erteleme (örnek sayısını %22 düşürdü), RTMDet NMS eşiğini grafta yükseltme (birebir aynı, hız kazancı yok),
RTMDet TensorRT (NMS/TopK şekil çıkarımı başarısız; graf bölme gerekir).

## 13. Canlı mod (ekran kuralı) benzetimi (2026-12-05, ölçüldü)

`kolaysansur/canli.py`, `tools/profil_gercek.py --canli`. Ekran kuralı: bir kare, ancak o kare + 0,5 sn'ye (12 kare)
kadar görülenle verilen kararla çizilir. Benzetim aynı boru hattını sırayla çalıştırır, her aşamanın süresini ayrı
ölçer; gerçek oynatıcıda üç aşama (analiz GPU, karar CPU iş parçacığı, çizim + NVENC) aynı anda koşar.

**Canlı ayarlar:** anahtar kare K8 bütçe 30; dönemsel örnek 12 karede bir; aynı izin kişi kırpımı en sık 24 karede bir;
kesme TransNet yerine kare farkı (TransNet ~1 sn ileri bakar); VLM yok (CPU'da çekim başına saniyeler; §15); seçili
CNN'ler TRT fp16 (§11'de açılma %0,086); avret modelleri (poz, giysi) GPU'da (131 → 14 ms, 103 → 14 ms). Karar her 6
karede (0,25 sn) bir, son 60 sn'lik pencereyle yeniden; sahne atlaması ekranda yapılamaz → o kareler tam bulanık.

### 13.1 Hız (Ocean's 2 dk = 121,4 sn, RTX 5060 8 GB)

| Aşama | Duvar (sn) | GPU model (sn) | Not |
|---|---|---|---|
| tara (2 fps) | 13,8 | 8,9 | |
| analiz | 111,8 | 78,7 | r 1,09. RTMDet 850 × 41 ms = 35 sn, JoyTag 18, SigLIP2 8,6, kafa (TRT) 8,4 |
| karar `kadin` | 58,2 | — | 480 çağrı, ort. 0,109 sn, en çok 0,203 sn (0,25 sn adım içinde) |
| karar `orta` | 25,8 | — | ort. 0,044 sn |
| render `kadin` (NVENC, Cutie yok) | 107 | 14,9 | yüz ayrıştırma + avret şeridi CPU son işlemesi ağır |
| render `orta` | 23 | 0,2 | |

- Sırayla toplam (`kadin`) ~293 sn → r 0,41. Aşamalar paralel koşunca darboğaz en yavaş aşama: analiz 112 sn ve
  render 107 sn, video 121 sn. **Bu klipte gerçek zamanın hemen altında (%8-10 pay);** GPU toplamı ~102 sn. Sağlam
  değil: kalabalık sahne uzarsa ya da GPU başka işle paylaşılırsa geri düşer. Pay için sıradaki kalemler RTMDet TRT
  (graf bölme; fp16 ile ~2×), render CPU son işlemesi (yüz ayrıştırma sonrası, PNG çözme) ve JoyTag'in küçültülmesi.
- Kalabalık sahne en kötü durum; sohbet ağırlıklı bölümde analiz belirgin hızlı (anahtar kare aralığı uzar).

### 13.2 Güvenlik bedeli ve tolerans (çevrimdışı tam karara karşı)

Ölçüler (`tools/ab_render.py`): açılma = çevrimdışında karartılıp canlıda açık piksel; **uzak açılma** = bunların canlı
karartmasına 15 px'ten uzak olanları (maske biçim farkını ayıklar: Cutie'li çevrimdışı maske ile genişletilmiş anahtar
kare maskesi aynı kişiyi farklı piksellerle örter); fazladan = canlıda karartılıp çevrimdışında açık (kalite bedeli).
Hepsi çevrimdışı karartılmış alana oran.

| `kadin` | açılma | uzak | fazladan |
|---|---|---|---|
| Canlı, toleranssız | %44,0 | — | %50,8 |
| + örnek etiketi kopyası (hata düzeltmesi) | %43,8 | — | %58,2 |
| + örnek-yerel sebep | %43,8 | — | %58,2 (bu klipte etkisiz) |
| + yeni iz (kanıt şartsız) — reddedildi | %23,6 | %21,5 | **%492** |
| + yeni iz (kadın kanıtı şartlı) | %36,4 | %34,5 | %60,7 |
| + yapışkan işaret | %16,8 | %13,9 | %141 (öndeki erkek oyuncu 20-24 sn karanlık) |
| + yüzden kesin erkekte (2 örnek) yapışkanlık kalkar | %19,1 | %16,3 | %100 |
| **+ az örnekte beden > yüz kuralı düzeltmesi, erken serbest bırakma (son ayar)** | **%19,4** | **%16,7** | **%81** |

| `orta` | açılma | uzak | fazladan |
|---|---|---|---|
| Canlı, toleranssız | %100 (0 iz) | — | — |
| + örnek-yerel sebep | %53,0 | %51,5 | %38,9 |
| **+ yapışkan (son ayar)** | **%28,2** | **%25,9** | **%102** (küçük taban: çevrimdışı yalnız 2 iz) |

Toleranslar (5. dışında hepsi yalnız EKLER, decide'ın işaretlediği hiçbir şeyi kaldırmaz):
1. **Örnek etiketi kopyası (hata):** decide (gercek/prep.py) örnek etiketlerini yerinde iz cinsiyetine çeviriyor;
   kırpılmış analiz örnekleri paylaşınca bir adımın az örnekle verdiği (yanlış olabilen) karar sonraki adımın girdisi
   oluyordu.
2. **Örnek-yerel sebep:** bir karede kişinin önceki/sonraki bilinen örneğinin kendi sebebi varsa (iz çoğunluğuna
   bakmadan) karartılır; yapışkan modda kanıt görülen iz bundan sonra hep karanlık.
3. **Yeni iz:** iz 3 örneğe ulaşana kadar örneklerinden biri açıkça kadın diyorsa (beden skoru ≥ 0,02 ya da yüzden kız)
   ve yüzden kesin erkek görülmediyse karanlık. Örnek seyrek (kişi başı ~1 sn): ilk örnek yanlışsa (kırpıma komşu
   girmiş) kadın sonraki örneklere kadar açık kalıyordu (13-14 sn pembe şapkalı kadın).
4. **Yapışkan işaret:** iz bir kez işaretlenince bitene kadar işaretli. Canlıda kanıt az örnekle oran eşiğini geçip
   sonra sebepsiz örnekler gelince iz yeniden açılıyordu (orta: taytlı kadın 14,7 sn karanlık, 15,2 sn açık). İstisna:
   decide o adımda işaretlemiyorsa ve yüzden kesin erkek (≥ 0,85) 1 ya da bedenden kesin erkek (≤ -0,03) 2 örnek
   görülmüşse serbest kalır.
5. **Az örnekte beden > yüz düzeltmesi (tek kaldıran kural, yalnız `kadin`):** gercek/prep.py beden skoru ≥ 0,02 ise
   yüzü eziyor (kısa saçlı kadın için). Çevrimdışında izin onlarca örneğinin ortancası bu eşiğin altında kalıyor;
   canlıda 2-3 örnekle uzun saçlı patenci ERKEK (yüz 1boy 0,997 / 0,904, beden +0,03) kadın sayılıp 15-22 sn kararıyordu
   (kullanıcı QC 2026-12-05; çevrimdışı aynı kişi 80 örnek, 25 kesin erkek yüz, beden 0,016 → erkek). Yalnız `kadin:`
   sebebiyle işaretli izde ≥ 2 kesin erkek yüz ve hiç kız yüzü yoksa işaret düşer.
6. Denenip etkisiz kalan: HITS_MIN 1 / oran 0, FEMALE_SHARE 0,34, WOMAN_MIN 0,4 (karar kuralının oy eşikleri canlı
   açılmanın kaynağı değil).

**Kalan açılmanın elle sınıflandırması** (en yüksek uzak açılmalı 12 saniye, kaynak | çevrimdışı | canlı ızgarası):
- Çevrimdışının kendi yanlış pozitifi: 62-65 sn dumandaki kısa saçlı, ceketli erkek (toleranssız haldeki uzak
  açılmanın %44'ü buydu; son ayarda canlı da kısmen karartıyor).
- Arka plan kalabalığı (19-24 sn masa sahnesinin arkasındaki minik figürler, 15-18 sn parktaki uzak yayalar): iki mod
  farklı figürleri karartıyor; ikisi de eksik/fazla.
- **Canlıya özgü gerçek kaçak, giderilemeyen:** orta 13,0-13,3 sn, taytlı kadın kadraja girerken. Sebebi (tayt) 0,5
  sn'den sonra görünür hale geliyor; çevrimdışı geleceği görerek baştan karartıyor. Ekran modunun kaçınılmaz bedeli;
  ancak "her kadını karart" (kadin) seviyesi ya da daha uzun gecikme kapatır.
- Bilerek bırakılan fazladan: 17,5-20,5 sn öndeki erkeğin bulanık eli/omzu. İlk ~2 sn'lik örnekleri belirsiz ("insan
  yok" dahil), `kadin` seviyesi belirsizi karartıyor; ikinci bedenden kesin erkek örneğiyle serbest kalıyor. Daha erken
  bırakmak tek kirli örnekle kadını açabilir (pembe şapkalı kadının ilk örneği tam böyleydi: beden -0,049, 1boy 0,84).

**Sonuç:** son ayarla canlı mod bu klipte çevrimdışının karartmasının ~%83'ünü (uzak açılma %16,7, bunun bir kısmı
çevrimdışının yanlış pozitifi) karşılıyor; bedeli karartılan alanın ~1,8 katına çıkması (fazladan %81: kalabalıkta yeni
izler, yapışan yanlış işaretler, genişletilmiş maske). Kalite kontrol videoları `out/rt/qc/` (kaynak | çevrimdışı |
canlı, yan yana) — kullanıcı değerlendirmesi bekliyor.

## 14. Vizyon: bilgisayar ekranının canlı korunması (2026-12-04, değerlendirme)

Hedef: ekranda ne oynarsa oynasın (tarayıcıda video, yerel oynatıcı, sosyal medya) görüntü bu sistemden geçip korunmuş
olarak görünsün. Geleceği görmek mümkün değil; kullanıcı 0,5 sn gecikmeyi kabul etti.

**Mümkün mü?** Evet, ama iki kısıtla: (1) ekran görüntüsü ancak bir ayna/örtü penceresiyle "geciktirilebilir",
(2) korumalı içerik (DRM) yakalanamaz. Hız tarafı bu raporun canlı mod ölçümüyle aynı problem: kare başına ≤ 41,7 ms.

### 14.1 Mimari: ekranı nasıl "geciktiririz"
| Yöntem | Nasıl | Artı | Eksi |
|---|---|---|---|
| A. Örtü (overlay) | Saydam, tıklama geçiren, hep üstte pencere; yalnız riskli bölgeleri siyah/bulanık boyar. Ekranın kendisi gecikmez. | Etkileşim anlık; kolay | Önden bakma yok: içerik belirdiği an ekranda; tespit + çizim süresi kadar (~3-5 kare, 0,1-0,2 sn) açık kalır. Ekran kuralının güvenlik payını kullanamaz. |
| B. Gecikmeli ayna | Ekran Desktop Duplication (DXGI) ile yakalanır (~1 ms, GPU'da kalır), 0,5 sn tamponlanır, işlenmiş hali tam ekran tıklama geçiren pencerede gösterilir. | 12 kare önden bakma: belirmeye başlayan içerik gösterilmeden kapanır | Kullanıcı 0,5 sn eski görüntüye tıklar (fare/yazı gecikmeli hisseder); ses de 0,5 sn geciktirilmeli (ses döngüsü yakalama + sistem sesini susturma, Windows'ta mümkün ama zahmetli) |
| C. Karma (önerilen) | Ekranın HAREKETLİ dikdörtgeni (video oynatıcı bölgesi) bulunur; yalnız o bölge B gibi gecikmeli aynalanır, arayüzün geri kalanı canlı kalır. Statik bölgeler (yazı, menü) A gibi örtüyle korunur. | Yazı/arayüz anlık, video güvenli | Video bölgesi tespiti (kare farkı + dikdörtgen kararlılığı) ve ses gecikmesi gerekli |
| D. Kendi oynatıcımız | Kullanıcı videoyu uygulamanın içinde açar (yerel dosya, URL; film modu) | En kaliteli: 3 dk önden analiz, sahne atlama, ses senkronu | Ekrandaki her şeyi kapsamaz |

Öneri: ürün iki ayaklı olmalı. Film/dizi için D (film modu, 3 dk önden analiz: çevrimdışı kaliteye çok yakın, aşağıda),
genel ekran için C. A tek başına güvenli değil (içerik önce görünür, sonra kapanır).

### 14.2 Ekran moduna özgü zorluklar
- **DRM**: Netflix/Disney+/Prime gibi korumalı oynatıcılar donanım DRM'i kullanıyorsa ekran yakalamada video alanı SİYAH
  gelir: analiz edilemez. Sistem kuralı gereği o alan karartılır (güvenli ama işe yaramaz). Çözüm yalnız tarayıcı eklentisi
  (video öğesini geciktirip işlemek) ya da yazılım DRM'li tarayıcı; bu, vizyonun en büyük pratik engeli.
- **Sahne atlama yok**: ekranda zaman ileri sarılamaz; atlanacak sahne tam ekran bulanık + karartma olur (canlı modda
  böyle yapıldı). Oynatıcıyı duraklatmak/ileri sarmak ancak oynatıcıya özel entegrasyonla (eklenti, medya tuşları).
- **Karar gecikmesi**: çevrimdışı modda bir izin TEK örneği işaretliyse izin tamamı karartılır. Canlı modda iz,
  kanıtın görüldüğü andan 0,5 sn öncesinden itibaren karartılır; daha öncesi ekrandan geçmiştir. Bu bedel ölçüldü (§13).
- **Çözünürlük**: ekran 1440p/4K olabilir; analiz zaten 640 px'e küçültüyor, yakalama küçültülerek alınır. Maliyet kare
  boyundan değil model girdi boyundan gelir.
- **Durağan içerik**: yazı, menü, fotoğraf: kare farkı yok → kopya kare yolu (analiz yok) zaten var; ekran modunda yükün
  çoğu bu yüzden filmden ucuz.
- **GPU paylaşımı**: ekranın kendisi (oyun, tarayıcı) aynı GPU'yu kullanır; 6 GB kartta bellek bütçesi sert olmalı (§11:
  bellek dolunca Windows sessizce 30× yavaşlatıyor). Ekran modu kendi bütçesini ölçüp aşınca kaliteyi düşürmeli.
- **Ses**: B/C'de video 0,5 sn gecikirse ses de gecikmeli; aksi halde dudak senkronu bozulur. Windows WASAPI döngü yakalama
  + uygulama sesini sanal cihaza yönlendirme gerekir.

### 14.3 Film modu: 3 dk önden analiz ve kademeli kalite
Kullanıcının fikri (başta kaliteyi düşür, tampon dolunca orijinale çık) doğru ve uygulanabilir:
- Film modunda oynatma, analiz 3 dk öndeyken başlar. 3 dk tampon, izlerin neredeyse hepsinin (bir izin ömrü bir çekim:
  saniyeler) tamamen görülmesi demek: karar çevrimdışı kararla büyük ölçüde aynı olur. Kimlik yayması ve sahne devamı
  gibi dakikalar ötesine bakan kurallar tampon içinde kalır.
- Gerekli hız: T sn'lik filmde oynatma 180 sn sonra başlıyorsa analiz ortalama r ≥ T/(T+180) yeterli; 2 saatlik filmde
  r ≥ 0,976 (yani gerçek zamana çok yakın). Tampon sabit kalmalı: analiz geri düşerse tampon erir.
- Kademeli kalite: tampon > 150 sn → tam kalite (çevrimdışı ayarlar); 60-150 sn → canlı ayarları (anahtar kare 8, örnek
  12); < 60 sn → en ucuz (anahtar kare 12, kırpım sınıflaması yalnız yeni izde) + belirsiz her şey karartılır; tampon
  0'a inerse oynatma duraklar (sistem kuralı: analiz edilmemiş kare gösterilmez). Kalite her zaman güvenlik yönünde düşer.
- 4 GB VRAM: aynı merdiven, bir basamak daha: kişi segmentasyonu daha küçük girdi (640 → 480) ya da küçük model, JoyTag
  yerine yalnız SigLIP2 (aynı gömmeden birçok soru), oturumlar sırayla yüklenmez hepsi fp16. Ölçülmedi (bu makinede 8 GB).

## 15. JEV (TypeSafe AI) değerlendirmesi (2026-12-04, belgelerden; deneme yapılmadı)

**Ne:** TypeSafe AI'ın "System One" karar modeli. Metin üretmez; girdiye (metin/JSON/resim) karşı tipli sorular sorulur,
hepsi tek istekte paralel cevaplanır: Choice (seçenek + olasılık), Score (sıralı ölçek), Noul (evet olasılığı 0-1), Box
(TEK kutu + güven). Yalnız API (ağırlıklar kapalı), ABD'de barındırılıyor. Görüntü desteği "danger zone" başlığıyla
deneysel; video yok (kare dizisi gönderilir); resim 280-1568 px. Gecikme: şirket 70-500 ms diyor (Batı Kıyısı'ndan);
bağımsız bir denemede tek resim ortanca ~0,36 sn. Fiyat: girdi $0,042 / 1M token, çıktı ücretsiz; resim token sayısı
belgelenmemiş (bir örnek: 66 KB fotoğraf ≈ 3.830 token ≈ $0,00016). Kaynaklar: docs.typesafe.ai (introduction, models,
images, primitives/box, api/system-one), typesafe.ai/blog (introducing-system-one-models-and-jev, jev-1-14),
typesafe.ai/legal (privacy-policy, acceptable-use), docs.aimlapi.com (jev-1.14 token örneği).

### 15.1 Sistemde neresi?
| Adım | Bugün | JEV yapabilir mi | Yorum |
|---|---|---|---|
| Çekim başına öpüşme / iç çamaşırı / yatak sorusu | Qwen3-VL-2B, CPU, 2 dk klipte 110 sn; canlı modda YOK | **Evet, en uygun yer** | Üç Noul sorusu tek istekte; çekim başı 1-3 kare. Canlı modda boşluğu doldurur. |
| İz başına cinsiyet / giysi / çocuk | JoyTag + SigLIP2 + genderage (yerel, ms) | Kısmen | Choice soruları birden çok modelin yerine geçebilir; ama kırpım başına ağ isteği, çok kişili karede onlarca istek. Yerel modeller daha hızlı ve ücretsiz. |
| Kare puanı / 2 fps tarama | Freepik, NudeNet, SigLIP2 (yerel, 5-15 ms) | Evet ama anlamsız | Yerel daha hızlı, ücretsiz, çevrimdışı. |
| Kişi maskesi (segmentasyon) | RTMDet-Ins her anahtar karede | **Hayır** | Box tek kutu döndürür, maske yok, "yok" cevabı yok (her soruya bir kutu); karartma piksel maskesi ister. |
| Bölge bulma (çıplak bölge kutusu) | NudeNet | Hayır | Soru başına tek kutu, küçük hedefte kaçırma belgelenmiş. |

### 15.2 Hız / kalite kazancı (tahmin)
- Hız: VLM adımı çevrimdışı 2 dk klipte 110 sn (CPU); saatlik videoda ~55 dk. JEV ile çekim başı 1 istek (~0,4 sn), 20
  paralel istekle saatlik video ~1-2 dk: VLM adımında ~30-50× kazanç. Analizin geri kalanı değişmez.
- Canlı mod: çekim başında (ilk 0,5 sn içinde) istek; ~0,4 sn cevap → ekran kuralına sığar ama sınırda; ağ gecikmesi
  sıçrarsa ilk karelerde yerel tolerans (belirsizse karart) devreye girmeli.
- Kalite: BİLİNMİYOR. Görüntü için yayımlanmış ölçüm yok; şirket görüntüyü "pürüzlü" (jagged) ve deneysel diyor; aynı
  soruya tekrar cevaplarda (metin) %3,8'e varan değişkenlik. Çıplak içerik politikada açıkça ne yasak ne serbest; model
  reddediyor mu bilinmiyor. Mutlaka VideoSkip etiketli korpusta A/B gerekir (öpüşen 100 / temiz 500 çekim ≈ $0,10).

### 15.3 1 saatlik video ne kadara mal olur (tahmin)
Varsayım: 1 saat = 86.400 kare (24 fps), ~600 çekim, kare başı 1.500-4.000 token (resim boyuna göre; tek ölçüm noktası
3.830), $0,042 / 1M token. Fiyat şirketin kendi deyişiyle sübvanse olabilir; değişebilir.

| Senaryo | Resim sayısı | Token | Maliyet / saat |
|---|---|---|---|
| S1 Çekim başına 1 kare, 3 soru (VLM yerine; önerilen tek kullanım) | 600 | 0,9-2,4 M | **$0,04-0,10** |
| S2 Çekim başına 3 kare (bugünkü VLM gibi) | 1.800 | 2,7-7,2 M | $0,11-0,30 |
| S3 2 fps sahne taraması (tara yerine) | 7.200 | 11-29 M | $0,45-1,21 |
| S4 İz başına 3 kırpım (cinsiyet/giysi; ~1.500 iz, küçük kırpım ~1.500 token) | 4.500 | ~6,8 M | $0,28 |
| S5 Anahtar karelerde tam kare (6 fps) | 21.600 | 32-86 M | $1,36-3,63 |
| S6 Her kare (24 fps) | 86.400 | 130-346 M | $5,4-14,5 |
Karşılaştırma: yerel GPU'da 1 saatlik analiz ~150 W × ~1-2 sa ≈ 0,15-0,3 kWh ≈ birkaç kuruş-₺ seviyesinde.

### 15.4 Görüş ve öneri
- JEV, çekirdeğin (maske, bölge, kişi) yerini TUTAMAZ: piksel maskesi yok, kutu sorusu "yok" diyemiyor.
- Doğru yer tek: VLM sorusu (giyinik öpüşme, iç çamaşırı, yatak). Orada hem hız (CPU VLM'in 30-50 katı) hem canlı moda
  uygunluk getirir; maliyeti saatte ~10 cent altı.
- Ama projenin ilkeleriyle çelişiyor: çevrimdışı ilk hedef, izlenen içeriğin ABD'deki bir sunucuya gitmesi (gizlilik:
  ne izlendiği), çıplak içerik politikası belirsiz, deneysel görüntü desteği, ölçülmemiş kalite.
- Öneri: çekirdeğe koyma. İsteğe bağlı "çevrimiçi VLM" seçeneği olarak değerlendir; önce (1) TypeSafe'ten çıplak içerik
  analizine yazılı izin, (2) VideoSkip korpusunda küçük A/B (öpüşme/iç çamaşırı; Qwen3-VL ile karşılaştırma), (3) sıfır
  saklama (ZDR) anlaşması. Bu sırada yerel seçenek: Qwen3-VL'i GPU'da çekim başında çalıştırmak (canlı modda bellek
  bütçesi izin verirse) ya da SigLIP2 gömmesine öpüşme sondası (tara zaten 2 fps gömme üretiyor; ek maliyet ~0).

## 16. Sonraki adımlar (2026-12-05)

1. **Pay için hız:** RTMDet TensorRT (NMS/TopK'yı graf dışına bölüp fp16; analizin en büyük kalemi), render CPU son
   işlemesi (yüz ayrıştırma sonrası, maske PNG çözme), JoyTag yerine SigLIP2 gömmesinden sonda.
2. **`kadin` kararının iz parçalanmasına dayanıklılığı** (§12): oy, iz bölünmesinden bağımsız olmalı (kimlik/bölge
   bazlı); hem çevrimdışı hem canlıda açılma gürültüsünü düşürür.
3. **Canlıda VLM boşluğu** (öpüşme / iç çamaşırı / yatak sorusu canlıda yok): SigLIP2 sondası (tara zaten gömme
   üretiyor) ya da GPU'da Qwen3-VL; JEV ancak §15.4 şartlarıyla.
4. **Fazladan karartmayı düşürmek:** yeni iz ve yapışkan işaret toleranslarının kalabalık sahnede maliyeti (kullanıcı
   QC sonucuna göre ayar).
5. **Gerçek ekran prototipi** (§14 C mimarisi): DXGI yakalama + 0,5 sn tampon + tıklama geçiren pencere; önce video
   bölgesi tespiti ve ses gecikmesi.
6. **4 GB merdiveni** ölçümü (bu makinede VRAM sınırlanarak): girdi 640 → 480, JoyTag'siz profil.

---

## 17. Upstream birleşmesi (2026-12-05, ölçüldü)

Zerohidz/KolaySansur main (298 commit: erkek bandı, anlatım, VLM, omuz üstü, faststart, DUP_BLOK...) bu dala birleşti;
çakışmalarda iki taraf da korundu. Ocean's 2 dk, aynı çevrimdışı referansla (out/rt/f2/ab_<seviye>.mp4):

| | önce (§13 son) | birleşme + düzeltmeler |
|---|---|---|
| kadin açılma / uzak / fazladan | %19,4 / %16,7 / %81 | %18,2 / %15,3 / %96 |
| orta açılma / uzak / fazladan | %28,2 / %25,9 / %102 | %28,2 / %25,9 / %100 |
| karar kadin (480 adım) | 58 sn, ort 0,109 / en çok 0,199 sn | 42 sn, ort 0,088 / en çok 0,198 sn |
| bütçeyi (0,25 sn) aşan adım, en çok birikim | (ölçülmedi; en çok 0,199) | 0, 0 sn |
| analiz | 111,8 sn | 115,5 sn (ilk koşu 162,6: TRT motor ısınması) |
| render kadin | 106,5 sn | 125,3 sn (aşağıya bkz.) |

Fazladan artışı upstream'in daha temkinli kurallarından (güvenli yön).

**Karar gerilemesi ve düzeltmesi.** Birleşmeden hemen sonra karar 203 sn, 480 adımın 199'u bütçeyi aşıyor, gecikme 6,9 sn'ye
birikiyordu (ortalama 0,162 sn bunu gizliyordu; artık `karar_asan_adim` ve `karar_birikim_max_sn` istatistikleri var). İki
sebep: (1) decide her adımda _link_continuation için maskeleri diskten yeniden okuyordu → canli.py adımlar arası ortak
maske önbelleği; (2) erkek çekim kapısı koruması (JOY_MALE_KORU) decide'ı her çağrıda kapısız ikinci kez koşturuyordu →
video.py `_KAPI_ETKI`: kapı o çağrıda hiçbir örneği düşürmediyse ikinci geçiş atlanır (kapısız karar birebir aynı olur).
Doğrulama: 4 iş klasörü × 2 seviyede kısayollu ve zorla iki geçişli decide birebir aynı; pozitif kontrolde (JOY_MALE_NN 2,
SCENE_NUDITY 0) bayrak kalkıyor ve ikinci geçiş koşuyor. Canlı karar çıktısı düzeltmelerden önceyle birebir aynı.

**Render.** Kod gerilemesi yok: aynı analiz + karar girdisiyle eski kod (7dfc987) 146,9 sn, birleşmiş kod 130,4 sn. 106,5 →
125 sn farkı analizin değişmesinden: upstream kurallarıyla daha çok iz karartılıyor, yüz ayrıştırma 697 → 782 çağrı.
Render r ≈ 0,97, gerçek zamanın biraz altında; en büyük kalem yüz maskeleri (face_masks_at ~71 sn, model 14 sn).

## Kaynaklar

- HaramBlur: https://github.com/alganzory/HaramBlur · https://addons.mozilla.org/en-US/firefox/addon/haramblur
- Deep Feature Flow: https://www.arxiv.org/pdf/1611.07715 · Dinamik yüz video bölütleme: https://arxiv.org/pdf/1907.01296
- Deep Common Feature Mining: https://arxiv.org/html/2403.02689v2
- EdgeTAM: https://arxiv.org/html/2501.07256v1 · https://openaccess.thecvf.com/content/CVPR2025/papers/Zhou_EdgeTAM_On-Device_Track_Anything_Model_CVPR_2025_paper.pdf
- NVIDIA Optical Flow SDK: https://docs.nvidia.com/video-technologies/optical-flow-sdk/nvofa-application-note · https://developer.nvidia.com/blog/av1-encoding-and-fruc-video-performance-boosts-and-higher-fidelity-on-the-nvidia-ada-architecture
- RF-DETR / YOLO26 ölçümleri: https://rfdetr.roboflow.com/latest/learn/benchmarks/ · https://roboflow.com/blog/rf-detr-segmentation
- PyNvVideoCodec: https://docs.nvidia.com/video-technologies/pynvvideocodec/pynvc-api-prog-guide/latest/using_pynvvideocodec_apis.html · https://cvcuda.github.io/CV-CUDA/interop/pynvvideocodec.html
- TensorRT FP4 (RTX 50): https://developer.nvidia.com/blog/nvidia-tensorrt-unlocks-fp4-image-generation-for-nvidia-blackwell-geforce-rtx-50-series-gpus · FLUX Kontext düşük hassasiyet: https://developer.nvidia.com/blog/optimizing-flux-1-kontext-for-image-editing-with-low-precision-quantization · TensorRT 10.8 notları: https://docs.nvidia.com/deeplearning/tensorrt/10.14.1/getting-started/release-notes-10/10.8.0.html
- Çevrimiçi eylem tespiti: LSTR https://arxiv.org/pdf/2107.03377 · MiniROAD https://openaccess.thecvf.com/content/ICCV2023/papers/An_MiniROAD_Minimal_RNN_Framework_for_Online_Action_Detection_ICCV_2023_paper.pdf
- OBS gerçek zamanlı sansür: https://obsproject.com/forum/resources/real-time-video-censor.784/ · https://github.com/SergeyKalutsky/vsc · nsfwrecog: https://pypi.org/project/nsfwrecog/1.0/
- ClearPlay: https://www.wikipedia.org/wiki/ClearPlay · VidAngel: https://help.vidangel.com/hc/en-us/articles/360055408672
- Moderasyonda damıtma: https://medium.com/sharechat-techbyte/faster-accurate-and-scalable-video-content-moderation-d8bebf96734b · çok öğretmenli damıtma araştırması: https://arxiv.org/pdf/2308.04268
- Kart karşılaştırması: https://www.notebookcheck.net/GeForce-RTX-4050-Laptop-GPU-vs-GeForce-RTX-4060_11457_11593.247598.0.html
- JEV / TypeSafe AI: https://docs.typesafe.ai (introduction, models, images, primitives/box, api/system-one) ·
  https://typesafe.ai/blog (introducing-system-one-models-and-jev, jev-1-14) · https://typesafe.ai/legal (privacy-policy,
  acceptable-use) · token örneği: https://docs.aimlapi.com (jev-1.14)
- Ekran yakalama: Windows Desktop Duplication API (DXGI), WASAPI loopback (Microsoft Learn)
- Proje içi: KARARLAR.md, research/gercek/README.md, research/gercek/yontem-arastirmasi-2026-11-27.md,
  docs/hafiza/analysis-speed-fp16.md, docs/hafiza/time-estimates.md, research/gercek/YAPILACAKLAR.md (hız notu)
