# Klasör düzeni (2 Ara 2026)

**Videolar `~/Videos/` altında, kökte üç klasör:**

| Yol | Ne |
|---|---|
| `~/Videos/izle/<Dizi>.SxxEyy.kolaysansur.vN.mp4` | **İzlenecek** sansürlü bölümün son hazır sürümü (yalnız bu üstte durur) |
| `~/Videos/izle/eski/` | Önceki sürümler (silinmez; yer gerekirse buradan) |
| `~/Videos/gercek/<dizi>/` | Canlı aksiyon kaynağı + çalışma klasörü `is/` (analiz, önbellek, render logu, denetim). BB, GoT, The Boys, Mentalist, Spartacus |
| `~/Videos/gercek/korpus/` | Korpus klipleri (ks-indir yazar, canlı) |
| `~/Videos/anime/<slug>/` | Anime: `kaynak/` (torrent), `is/<SxxEyy>/` çalışma + `denetim_anime_NN.jpg` (tools/anime_izle.py) |

`out/izle` → `~/Videos/izle` kısayoludur.

**`out/` — üretilen her şey (git dışında):**

| Yol | Ne | Canlı mı |
|---|---|---|
| `out/gercek/karartma/` | İnceleme sayfası (`:8765/set`) klipleri, set.json, yorumlar | **evet** (ks-inceleme) |
| `out/gercek/korpus/` | Korpus sırası: gpu.sh, indirici.sh, loglar | **evet** (ks-gpu, ks-indir) |
| `out/gercek/…` | Diğer gerçek mod deneyleri (got, hotd, kesit…) | hayır |
| `out/bb/` | Bölüm render betikleri (`bb_vN.sh`) | — |
| `out/ab/` | Atlama/bant A/B sonuçları (`gen/` = tools/ab) | — |
| `out/anlatim/` | Atlanan sahne anlatımı denemeleri | — |
| `out/log/` | Tek seferlik iş logları | — |
| `out/arsiv/anime_2026-11/` | Anime dönemi (13-26 Kas): cg, mha, kny, haikyu, checkpoints, eski `data/` ve `runs/` | hayır |

Kurallar:
- Yeni bölüm: kaynak/çalışma `~/Videos/gercek/<dizi>/` (tools/bolum_izle.py), betik `out/bb/`, çıktı `~/Videos/izle/` üstü;
  bir önceki sürüm aynı anda `eski/`'ye. `izle/` içine kaynak ya da çalışma klasörü konmaz.
- Yeni anime bölümü: `tools/anime_izle.py ara/indir/isle` → `~/Videos/izle/<Ad>.SxxEyy.kolaysansur.mkv` (kadin seviyesi).
- Tek seferlik log `out/log/`'a; `out/` köküne dosya bırakılmaz.
- `out/gercek/karartma` ve `out/gercek/korpus` taşınmaz (systemd servisleri yolu sabit kullanıyor).
