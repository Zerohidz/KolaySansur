# KolaySansur

Film, dizi ve animeyi bilgisayarınızda önceden tarayıp İslami hassasiyete göre sansürler. Açık giyinen
kişileri yüzleri dışında karartır, uygunsuz sahneleri görüntüsü ve sesiyle keser, kesilen yere ne olduğunu
anlatan kısa bir kart koyar. Çıktı sıradan bir video dosyasıdır; televizyonda, telefonda, her oynatıcıda
sansürlü açılır. Amaç, ailece ve gençlerle kumandaya uzanmadan izleyebilmek.

**Tanıtım sayfası:** <https://kolaysansur.zerohidz.com>

<p align="center">
  <img src="site/img/bb-skyler-walter.webp" width="820" alt="Breaking Bad S01E04: Skyler White yüzü dışında karartılmış, Walter White olduğu gibi">
  <br><sub><b>Breaking Bad</b> · S01E04 — Skyler White ve Walter White. Skyler'ın yalnız yüzü açık, Walter'a dokunulmadı.</sub>
</p>

## Ne yapar

| | |
|---|---|
| **Karartır** | Kadında yüz hariç her şey (saç, boyun, beden) siyaha boyanır. Erkekte göbek–diz arası örtülür, yalnız açıksa (şort, mayo, çıplak gövde). Karar kişi başına verilir ve kişi çekim boyunca izlenir. |
| **Atlar** | Öpüşme, yatak, çıplaklık, banyo sahneleri görüntü ve sesle birlikte kesilir. |
| **Anlatır** | Kesilen yere "Atlanan sahnede: …" kartı konur; hikâyede neyin kaçtığı bilinir, sahne görülmez. |
| **Susturur** | Görüntüsü temiz ama konuşması uygunsuz kısımlar konuşma dökümünden bulunup atlanır. Ayrı altyazıda küfürler `#$@!` ile değişir. |

İki mod var: **gerçek** (canlı çekim film/dizi) ve **anime**. Kurallar ve seviyeler ortak, yalnız modeller farklı.

## Örnekler

Hepsi programın kendi çıktısından, elle düzeltilmemiş kareler (`kadin` seviyesi).

<table>
<tr>
<td width="50%"><img src="site/img/bb-hank-marie.webp" alt="Breaking Bad: Hank Schrader'ın şortlu bacakları bantlı, Marie Schrader karartılmış"><br><sub><b>Breaking Bad</b> · S01E04 — Hank Schrader ve Marie Schrader. Hank şortlu: göbek–diz bandı. Marie tamamen örtülü.</sub></td>
<td width="50%"><img src="site/img/bb-skyler-bahce.webp" alt="Breaking Bad: Skyler White bahçede, yüzü dışında karartılmış"><br><sub><b>Breaking Bad</b> · S01E04 — Skyler White. Saç ve boyun da örtülü, yalnız yüz açık.</sub></td>
</tr>
<tr>
<td><img src="site/img/bb-banka.webp" alt="Breaking Bad: banka kuyruğunda sırtı dönük kadınlar karartılmış"><br><sub><b>Breaking Bad</b> · S01E04 — banka kuyruğu. Sırtı dönük kadınlar da bulunur; yüz görünmeyince baş da örtülür.</sub></td>
<td><img src="site/img/bb-atlanan-kart.webp" alt="Atlanan sahne kartı"><br><sub><b>Breaking Bad</b> · S01E04 — atlanan sahne kartı. Ofisteki kaba konuşma 32 sn kesildi, yerine bu kart çıktı.</sub></td>
</tr>
<tr>
<td><img src="site/img/bttf-lorraine.webp" alt="Geleceğe Dönüş: Lorraine Baines karartılmış, Marty McFly olduğu gibi"><br><sub><b>Geleceğe Dönüş</b> (1985) — Lorraine Baines ve Marty McFly.</sub></td>
<td><img src="site/img/allied-marianne.webp" alt="Müttefik: Marianne Beauséjour profilden, yüzü dışında karartılmış"><br><sub><b>Müttefik</b> (2016) — Marianne Beauséjour ve Max Vatan. Yüz maskesi profilde de yüzle döner.</sub></td>
</tr>
<tr>
<td><img src="site/img/amadeus-saray.webp" alt="Amadeus: saray kalabalığında yalnız kadınlar karartılmış"><br><sub><b>Amadeus</b> (1984) — saray kalabalığı. Peruklu erkekler karışmadı.</sub></td>
<td><img src="site/img/prensesgelin-meydan.webp" alt="Prenses Gelin: meydan kalabalığı"><br><sub><b>Prenses Gelin</b> (1987) — meydan kalabalığı, yüzlerce küçük figür.</sub></td>
</tr>
<tr>
<td><img src="site/img/mha-mina.webp" alt="My Hero Academia: Mina Ashido karartılmış, Denki Kaminari olduğu gibi"><br><sub><b>My Hero Academia</b> · S03E02 — Mina Ashido ve Denki Kaminari (anime modu: baş saçıyla açık kalır).</sub></td>
<td><img src="site/img/haikyu-salon.webp" alt="Haikyu: koşan oyuncular açık, seyirciler karartılmış"><br><sub><b>Haikyu!!</b> · S04E09 — spor salonu. Oyuncular açık, kenardaki seyirciler örtülü.</sub></td>
</tr>
<tr>
<td><img src="site/img/flashgordon-ekran.webp" alt="Flash Gordon: ekranlarda görünen kişiler de karartılmış"><br><sub><b>Flash Gordon</b> (1980) — ekrandaki ekran: dürbünde görünenler de kişi sayılır.</sub></td>
<td><img src="site/img/annihilation-ekip.webp" alt="Yok Oluş: dört kişi karartılmış, öndeki sırt çantalı kişi kaçmış"><br><sub><b>Yok Oluş</b> (2018) — <b>kaçan örneği</b>: arkadaki dört kişi örtüldü, öndeki uzak ve sırtı dönük kişi kaçtı.</sub></td>
</tr>
</table>

<sub>Kareler yalnız aracın ne yaptığını göstermek için; dizi ve filmlerin hakları sahiplerine aittir.</sub>

## Kurulum

Python 3.10–3.13, `ffmpeg`/`ffprobe`. NVIDIA GPU önerilir (CUDA kütüphaneleri pip ile gelir). Linux'ta geliştirildi.

```bash
git clone https://github.com/Zerohidz/KolaySansur && cd KolaySansur
uv venv --python 3.12 .venv && source .venv/bin/activate
uv pip install -e .            # TensorRT hızlandırması için: uv pip install -e '.[hiz]'
```

Modeller ilk çalıştırmada Hugging Face'ten iner (anime ~1,5 GB, gerçek mod ~1 GB). Sonrasında internet gerekmez.

## Kullanım

İki aşama: **analiz** bir kez yapılır (yavaş), seviye değişince yalnız **render** tekrarlanır (hızlı, modeller yeniden çalışmaz).

```bash
# film / dizi (canlı çekim)
kolaysansur analyze bolum.mkv -w is/bolum --mod gercek
kolaysansur render is/bolum -l kadin -o bolum_sansurlu.mp4
kolaysansur render is/bolum -l orta  -o bolum_orta.mp4        # aynı analizden başka seviye

# anime (varsayılan mod)
kolaysansur analyze bolum01.mkv -w is/bolum01
kolaysansur render is/bolum01 -l orta -o bolum01_sansurlu.mp4

# tek görsel (hata ayıklama)
kolaysansur image kare.jpg --mod gercek -l kadin -o kare_sansurlu.jpg
```

Argümansız `kolaysansur` adım adım soran bir menü açar (önce içerik türünü sorar). Mod analizde seçilir ve
`analysis.json`'a yazılır; render aynı modu kendisi kullanır.

Faydalı render seçenekleri: `--only 7428-7521,…` yalnız bu kare aralıklarını yazar (hızlı kontrol),
`--kodlayici nvenc` GPU ile kodlar, `--altyazi on|off` gömülü altyazıyı karartmanın üstüne geri çizer,
`--avret acik|kapali` göbek–diz bandını açar/kapatır (varsayılan: `kadin` ve `kati` seviyelerinde açık). Uzun render parça parça kodlanır; yarıda kalırsa kaldığı
yerden sürer.

### Seviyeler (birikimli)

| Seviye | Karakter | Sahne |
|---|---|---|
| `hafif` | çıplaklık; iç çamaşırı, mayo/bikini, havlu; dekolte, yan/alt göğüs, göğüs/kalça açan kesikler, kalçayı açan önlük/yırtmaç, leotard/bunny, şeffaf/ıslak kıyafet; **göbek, crop top, kısa etek (okul eteği dahil: `skirt` var, `long_skirt` yok), şort, uyluk, dar/vücuda oturan kostüm**; erkekte çıplaklık, iç çamaşırı, kısa havlu | öpüşme, sarkıntılık, üstüne çıkma, banyo/kaplıca/duş, alttan etek çekimi → **atlanır**; çıplaklık → çekim de atlanır; `explicit` ≥0,8 → atlanır, `questionable` ≥0,75 → bulanık + sessiz |
| `orta` | + açık omuz, kolsuz, açık bacak, çorap/tayt, büyük göğüs vurgusu; erkekte mayo/şort, belde havlu (üstsüzken) | + yanaktan/alından/elden öpme |
| `kati` | + açık kol, kısa kol, köprücük kemiği; erkekte üstsüzlük, kaslı gövde | + sarılma, çift sahneleri (bulanık) |
| `kadin` | `orta` + **çocuk olmayan tüm kadınlar** (yüz hariç). Gerçek modda tesettür maskesi: yalnız yüz (cilt, kaş, göz, burun, dudak) açık; saç, kulak, boyun kararır. Animede baş saçıyla açık kalır. Çocuk ayrımı yaş/`child` sinyaliyle; çocuklara normal `orta` kuralları | `orta` ile aynı |

Erkek avret bandı (göbek–diz) yalnız açık erkekte uygulanır; ayrıntılar ve ayar değişkenleri:
[`docs/avret-bandi.md`](docs/avret-bandi.md). Etiket listeleri ve eşikler: [`kolaysansur/rules.py`](kolaysansur/rules.py).

### Atlanan sahne kartı ve sözlü süzgeç (isteğe bağlı)

- **Anlatım kartı** ([`kolaysansur/anlatim.py`](kolaysansur/anlatim.py)): atlamalar olaylara birleştirilir, her olay için
  bağlam (atlamanın *öncesi ve sonrası*ndaki karartılmış kareler + altyazı) bir kuyruğa yazılır. Atlanan aralığın içinden
  hiçbir kare gönderilmez. Cevabı kullanıcının kendi yapay zekâ aracı (Claude Code / opencode, headless) yazar; uygulama
  hiçbir LLM API'sine kendisi bağlanmaz. Cevap yoksa render yalnız atlar.
- **Sözlü süzgeç** ([`kolaysansur/sozlu.py`](kolaysansur/sozlu.py)): görüntüsü temiz ama konuşması cinsel/kaba olan
  bölümleri bulur. Altyazı yoksa konuşma yerelde dökülür (faster-whisper). Yalnız metin gider, film adı ve görüntü gitmez.
- **Altyazı kelime süzgeci**: ayrı altyazı dosyasında küfür/cinsel kelimeler `#$@!` ile değişir.
- **VideoSkip listeleri**: bölüm için hazır bir VideoSkip atlama listesi varsa cinsellik/çıplaklık aralıkları da atlanır.

### Çıktılar (çalışma klasörü)

| Dosya | İçerik |
|---|---|
| `analysis.json` | Ham model skorları: sahneler, sahne örnekleri, karakter izleri, kareler |
| `masks/` | Karakter maskeleri (küçültülmüş etiket haritası) |
| `decision_<seviye>.json` | Hangi kişi/sahne neden sansürlendi |
| `censors_<seviye>.json` | Sahne sansürleri **GuvenliIzle formatında** (`start`, `end`, `action: skip/blur`, `mute`). Orijinal videonun zaman çizelgesine göredir. |

## Nasıl çalışır

1. **Çekim sınırları** bulunur (gerçek modda TransNetV2, animede kare farkı; animede tekrar eden çizimler atlanır).
2. Her farklı karede **kişiler ayrılır** (maske), **baş ve yüz** bulunur; kişiler çekim içinde izlenir, yüz kimliğiyle
   çekimler arası bağlanır.
3. **Okuma**: kare için rating + sahne etiketleri, her kişi için kıyafet etiketleri + açık bölge dedektörü. Dedektörlerin
   görmediği giyinik öpüşme/iç çamaşırı gibi durumlar için küçük bir görüntü-dil modeli (Qwen3-VL-2B, yerel llama.cpp)
   çekim başına evet/hayır sorusuyla puanlanır.
4. **Karar** (render sırasında): bir kişi izi örneklerinden birinde bile sakıncalıysa tüm iz boyunca karartılır.
   İlke: **kaçırmak, fazla örtmekten kötüdür.** Sahne de aynı şekilde.
5. **Render**: maskeler kareye boyanır (yüz açılır), atlamalar kesilir, kartlar eklenir.

| Görev | Anime | Gerçek mod |
|---|---|---|
| Kişi maskesi | AnimeInsSeg | RTMDet-Ins (COCO person) |
| Kıyafet/sahne etiketleri | WD EVA02 tagger | JoyTag |
| Açık bölge | booru_yolo | NudeNet 640m |
| Kare puanı | anime_dbrating | Freepik nsfw detector |
| Baş / yüz | anime head detection | real_head_detection, SCRFD, BiSeNet yüz bölütleme |
| Kimlik, cinsiyet/yaş | CCIP | ArcFace, insightface genderage |

Model seçimi ve gerekçeleri: [`KARARLAR.md`](KARARLAR.md) (anime), [`research/gercek/`](research/gercek/README.md) (gerçek mod).

## Hız

RTX 4070 Laptop ölçümleri:

- Gerçek mod: 46 dakikalık Breaking Bad S01E04'ün analizi ~1 sa 35 dk (~12 kare/sn). Render bunun üstüne.
- Anime: 24 dakikalık bölüm kabaca 1–1,5 saat.

Hız profili ve fp16/TensorRT denemeleri: `research/` altında.

## Bilinen sınırlar

- Uzak ve küçük, sırtı dönük kişiler kaçabiliyor (yukarıdaki *Yok Oluş* örneği).
- Ters yönde hatalar: arkadan çekilmiş uzun saçlı erkek ara sıra kadın sanılıp örtülüyor; karanlıkta aşağı bakan
  küçük yüzler kararabiliyor (güvenli yönde hata).
- Gerçek modda alna düşen saç tutamı yüzle birlikte açık kalabiliyor.
- Eşikler bölüm denetimleriyle ayarlanıyor; her yeni bölüm yeni düzeltme getiriyor. İzlemeden önce denetim
  ızgaralarına bakılması önerilir (`tools/bolum_izle.py`, `tools/anime_izle.py` bölüm sonunda üretir).

## Lisans notu

Bazı modeller (insightface: yalnız ticari olmayan araştırma; NudeNet ve Ultralytics YOLO'ları: AGPL-3.0) dağıtım ve
ticari kullanımı kısıtlar. Kişisel, çevrimdışı kullanım içindir. Ayrıntı: [`KARARLAR.md`](KARARLAR.md),
[`research/gercek/README.md`](research/gercek/README.md).

## Geliştirme

```bash
python tools/eval.py data/eval/bangumi data/eval/frames -o out/eval   # anime: her seviyede karar + kontak sayfaları
python -m pytest tests                                                 # mantık testleri
```

Klasör düzeni ve bölüm iş akışı: [`docs/klasorler.md`](docs/klasorler.md).
Tanıtım sayfası kaynağı `site/`, yayını `site/deploy.sh`.
