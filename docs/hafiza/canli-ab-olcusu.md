---
name: canli-ab-olcusu
description: Canlı/anahtar kare çıktısını çevrimdışıyla karşılaştırırken piksel "açılma" güvenlik ölçüsü değil; uzak açılma + kare ızgarası
metadata:
  type: feedback
---

Gerçek mod `kadin` kararı iz takibine çok kırılgan: aynı çevrimdışı analizde yalnız TRACK_IOU 0.3 → 0.25 piksel açılmayı
%37 yaptı (örnek aralığı 6 → 7: %3,5). Canlı/anahtar kare A/B'sindeki %35-45 açılmanın büyük kısmı (a) maske biçim
farkı (Cutie'li çevrimdışı vs genişletilmiş anahtar kare maskesi: aynı kişi, farklı piksel), (b) çevrimdışının kendi
yanlış pozitifi (Ocean's 63-65 sn dumandaki erkek). Gerçek kaçak ancak kare ızgarasında görüldü (13-14 sn pembe
şapkalı kadın: yeni izin ilk örneği yanlış).

**Why:** 2026-12-05 tolerans düğmeleri (HITS_MIN, FEMALE_SHARE, WOMAN_MIN) piksel açılmayı hiç değiştirmedi; saatlerce
yanlış hedefe ayar yapıldı.
**How to apply:** `tools/ab_render.py` çıktısında `uzak_acilma_%` (B karartmasına >15 px uzak açılan piksel) bak; en
yüksek saniyelerden kaynak | A | B ızgarası çıkar, gözle sınıflandır (kaçak / biçim / A'nın fazlası). Bkz.
[[rule-change-verification]], [[analysis-speed-fp16]].

Izgarada kişinin cinsiyetini kıyafetten/duruştan tahmin edip rapora yazma: 2026-12-05 uzun saçlı patenci erkeği iki kez
"patenci kadın" diye raporladım, kullanıcı QC'de yakaladı (canlı onu kararttığı için fazladan karartma sayılmalıydı).
Emin değilsen kırpımı büyütüp bak ya da izin yüz örneklerine (yas + 1boy/1girl) bak.

Karar hızı: ortalama değil biriken gecikme ölçülür (`karar_birikim_max_sn`, `karar_asan_adim`). Birleşme sonrası ort 0,162 sn bütçe içinde görünürken 199/480 adım aşıyor, 6,9 sn birikiyordu (pencere büyüdükçe adım pahalanır). Render yavaşladıysa önce aynı analiz+karar girdisiyle eski/yeni kod A/B (git worktree + models junction), sonra profil.
