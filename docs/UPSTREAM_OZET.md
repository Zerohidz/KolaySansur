# Gerçek zamanlı KolaySansur — fork özeti

Fork: `ESADev/KolaySansur` · Upstream: `Zerohidz/KolaySansur` · Durum: upstream main'in tamamı birleşik, üstünde
**19 commit** (21 dosya, +2388 / −70). Ayrıntılı rapor: `research/gercek-zamanli-2026-11-30.md` (§11–17).

## Hedef

Gerçek modu gerçek zamana yaklaştırmak ve sonunda **ekranı canlı korumak**: görüntü ~0,5 sn gecikmeyle gösterilir,
sistem geleceği görmez. Varsayılan çevrimdışı akışın çıktısını değiştirmeden.

## Sonuç (Ocean's Eleven 2 dk, gerçek mod, RTX 5060 8 GB, Windows)

| | Önce | Sonra |
|---|---|---|
| Çevrimdışı analiz (çıktı birebir aynı) | 1327 sn | 420 sn (**3,2×**) |
| Çevrimdışı toplam | 1562 sn (r 0,08) | 677 sn, NVENC ile ~600 (r 0,18–0,2) |
| Anahtar kare ile analiz (isteğe bağlı) | 420 sn | ~195 sn |
| **Canlı mod** analiz / karar / render | — | 115 / 42 / 125 sn → her aşama ≈ gerçek zaman |

r = video süresi / işlem süresi. Canlıda üç aşama paralel çalışacak şekilde tasarlandı; karar adımı ort. 0,088 sn,
en çok 0,198 sn (bütçe 0,25 sn), gecikme birikmesi 0.

**Canlı doğruluk** (aynı klibin çevrimdışı çıktısına göre; "uzak açılma" = çevrimdışının kararttığı, canlının
15 px yakınında bile karartmadığı piksel):

| Seviye | Açılma | Uzak açılma | Fazladan karartma |
|---|---|---|---|
| `kadin` | %18,2 | %15,3 | %96 |
| `orta` | %28,2 | %25,9 | %100 |

Elle sınıflandırma: kalan açılmanın çoğu arka plan kalabalığı ve çevrimdışının kendi yanlış pozitifleri. Canlıya özgü
tek gerçek kaçak, sebebi kadraja girdikten 0,5 sn sonra görünen kişi (ekran modunun kaçınılmaz bedeli).

## Ne değişti

**Çıktıyı değiştirmeyen hızlandırmalar (varsayılan açık, birebir doğrulandı)**
- Kişi segmentasyonu son işlemesi 540 → 98 ms/kare; maske süzme RTMDet grafiğinin içinde.
- TransNetV2 GPU'da (34 → 3,5 sn, CPU'ya düşer); render'da hareket referansı tembel hesap.
- `decide`: erkek çekim kapısı o çağrıda hiçbir örneği düşürmediyse kapısız ikinci geçiş atlanır
  (4 klasör × 2 seviye birebir aynı; pozitif kontrolle bayrağın kalktığı gösterildi).
- Windows: TensorRT yükleme, baştaki boşluklu HTML indirmelerinin reddi.

**İsteğe bağlı (varsayılan kapalı)**
- TensorRT fp16 (`KS_FP16`): yalnız CNN'ler + Freepik. JoyTag/SigLIP2'de fp16 **bozuk** (kadın kararının %47'si
  açılıyor), bu yüzden kapalı tutuldu.
- NVENC kodlayıcı (`--kodlayici nvenc`), render 78 → 50 sn.
- Anahtar kare + güvenli yayma (`kolaysansur/keyframe.py`, `--anahtar acik`): segmentasyon karelerin ~%20–30'unda,
  kişi pikseli kapsaması %99,7+.

**Yeni: canlı mod benzetimi** (`kolaysansur/canli.py`, `tools/profil_gercek.py --canli`)
- Her 6 karede bir karar; yalnız o ana + 12 kare (0,5 sn) kadar bilinenle.
- Yalnız güvenli yönde toleranslar: örnek-yerel sebep, kadın kanıtlı yeni iz, yapışkan işaret (erkek kanıtıyla
  bırakılır). Tek çıkaran kural: `kadin` seviyesinde 2+ kesin erkek yüzü ve hiç kız yüzü olmayan iz (uzun saçlı
  erkek kullanıcı QC'sinde yakalandı).

**Araçlar:** `tools/profil_gercek.py` (aşama/model süreleri), `tools/ab_render.py` (açılma / uzak açılma / fazladan),
`tools/model_bench.py`, `tools/fp16_ab.py`, `tools/kf_gt.py` + `tools/kf_sim.py`.

## Öğrenilenler (upstream için de geçerli)

- Piksel açılma tek başına güvenlik ölçüsü değil: maske şekli farkı şişiriyor. Uzak açılma + ızgara ile bakılmalı.
- `kadin` kararı iz takibine kırılgan: yalnız `TRACK_IOU` 0,3 → 0,25 yapmak %37 açılma farkı üretti (gürültü tabanı).
- Windows'ta VRAM taşması hata vermez, ~30× yavaşlatır. Aynı anda tek GPU işi.
- Canlı hız ortalamayla değil biriken gecikmeyle ölçülmeli: ort. 0,16 sn bütçe içinde görünürken 199/480 adım
  aşıyordu.

## Birleştirme önerisi

Hızlandırmalar ve araçlar risksiz: varsayılan çıktı değişmiyor. `canli.py` ve `keyframe.py` ayrı modül, yalnız
çağrılınca devreye giriyor. `upstream/main`'den sonra çakışma yok, fork temiz birleşir.

## Açık işler

- Render r ≈ 0,97; en büyük kalem yüz maskeleri.
- Gerçek oynatıcı / ekran yakalama (bugün benzetim; üç aşama sırayla ölçülüyor).
- İz parçalanmasına dayanıklı kadın oyu.
- Daha çok klipte canlı doğrulama (canlı mod bugün yalnız Ocean's 2 dk; anahtar kare Ocean's + Snatch).
