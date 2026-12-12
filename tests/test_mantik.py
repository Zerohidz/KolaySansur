"""Saf mantık testleri (model/video gerektirmez). Çalıştırma: .venv/bin/python tests/test_mantik.py

Bant/maske regresyonu ayrı: tools/bant_regresyon.py (BB çalışma klasörü gerekir).
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kolaysansur.gercek import avret as A          # noqa: E402
from kolaysansur.video import disref_suz           # noqa: E402


def test_disref_sozlu_atlatmaz():
    dr = [(10.0, 20.0, "1764:sex 2"), (30.0, 131.0, "1401:sex 2 (verbal)"), (40.0, 45.0, "1401:nudity 3 (Verbal)")]
    assert disref_suz(dr, [], sozlu=False) == [(10.0, 20.0, "1764:sex 2")]
    assert disref_suz(dr, [], sozlu=True) == dr            # KS_DISREF_SOZLU=1: eski davranış


def test_disref_kullanici_istisnasi():
    dr = [(1276.6, 1281.2, "1764:sex 2"), (1578.0, 1589.0, "1764:sex 2 (nudity)")]
    haric = [[1276.0, 1282.5, "el hareketi"]]
    assert disref_suz(dr, haric, sozlu=False) == [(1578.0, 1589.0, "1764:sex 2 (nudity)")]
    # Yalnız örtüşme düşer; uç uca değen aralık kalır
    assert disref_suz([(1282.5, 1290.0, "x")], haric, sozlu=False) == [(1282.5, 1290.0, "x")]


def test_disref_kisa_sinyalsiz():
    sig = np.zeros(100, np.float32)
    sig[50:55] = 0.6
    vlm = {"0": {"opus": 0.0, "yatak": 0.0, "ic": 0.0, "ic_gor": 0.0, "kulup": 0.0}}
    shots = [(0, 480), (481, 1440)]
    # 2.4 sn ham + notta çıplaklık yok + tara/vlm sinyalsiz → düşer
    dr = [(10.0, 14.4, "1764:sex 2"), (50.0, 54.4, "1764:sex 2"), (20.0, 24.4, "1764:sex 2 (nudity)")]
    assert disref_suz(dr, [], sozlu=False, sig=sig, vlm=vlm, shots=shots, fps=24.0, pad=1.0) == [
        (50.0, 54.4, "1764:sex 2"),
        (20.0, 24.4, "1764:sex 2 (nudity)"),
    ]


def test_kaydir():
    m = np.zeros((6, 8), bool)
    m[2:4, 3:5] = True
    s = A._kaydir(m, 2, -1)
    assert s.sum() == m.sum() and s[1:3, 5:7].all()
    assert A._kaydir(m, 10, 0).sum() == 0                # tamamen dışarı
    assert A._kaydir(m, -4, 0).sum() == 2                # yarısı taşar
    assert (A._kaydir(m, 0, 0) == m).all()


def test_giyinik_imzasi():
    iz = lambda **t: {"samples": [{"tags": dict(t)} for _ in range(3)]}
    assert A._giyinik(iz(jeans=0.3))
    assert A._giyinik(iz(red_shirt=0.2))
    assert A._giyinik(iz(pants=0.5))
    assert not A._giyinik(iz(pants=0.3, underwear=0.6))
    assert not A._giyinik(iz(denim=0.9))                 # kot önlük: denim imza değil (BB 2881)


def test_kiyafet_cekimleri():
    # 10 sn'lik çekimler, fps 1: çekim i = [10i, 10i+9]
    sh = [(10 * i, 10 * i + 9) for i in range(40)]
    # 2 ve 6 arası boşluk 31 sn ≤ 90 → 2..6; uçlar 15 sn: 1 (6 sn önce) ve 7 (1 sn sonra), 0 ve 8 (11 sn) da ≤ 15
    k = A.kiyafet_cekimleri([2, 6], sh, 1.0, sn=90, uc=15)
    assert set(range(2, 7)) <= k and {0, 1, 7, 8} <= k and 9 not in k
    # Uzak tohumlar (boşluk > sn) birleşmez; tek tohum genişlemez
    assert A.kiyafet_cekimleri([2, 30], sh, 1.0, sn=90, uc=15) == set()
    assert A.kiyafet_cekimleri([5], sh, 1.0, sn=90, uc=15) == set()
    # Üç tohum zinciri: 2-6 ve 6-12 (boşluk 51 sn) birleşir
    assert set(range(2, 13)) <= A.kiyafet_cekimleri([2, 6, 12], sh, 1.0, sn=90, uc=0)


def test_atr_delen():
    # BB E03 20:47 klozetteki Walt (iz 940): JoyTag pants 0.5 → giyinik vetosu; ATR uyluk derisi + JoyTag bare_legs 0.13
    class S:
        atr_delen = A.Serit.atr_delen
    s = S()
    walt = [0.79, 0.84, 0.59, 0.0, 0.0, 0.0, 0.65, 0.28, 0.07, 0.32, 0.61, 0.09, 0.0, 0.55, 0.11, 0.67, 0.7, 0.71]
    s._oran = {("940", 324): walt, ("940", 325): [0.9, 0.9]}          # 2 ölçüm < ATR_DEL_MIN
    s.iz_ornek_ = {"940": [{"tags": {"bare_legs": 0.13, "pants": 0.5}}] * 5}
    assert s.atr_delen("940") == {324}
    # Önlük/torpido: ATR yüksek ama JoyTag açık bacak 0 (BB E03 386 sn, E01 1512 sn) → delmez
    s.iz_ornek_ = {"940": [{"tags": {"pants": 0.38}}] * 5}
    assert s.atr_delen("940") == set()


def test_bassiz_kafasiz_yedek():
    # Kafa dedektörü kutu vermeyen iz (BB 0:42 gaz maskesi): baş kadraj içinde ve üst dar → üst %30 açılır
    class S:
        _bassiz, _poz_basi = A.Serit._bassiz, A.Serit._poz_basi
        _olcek, frames, shot, _ham, iz, shape = 1.0, [{"chars": []}], [0], {}, {}, (100, 60)
    s = S()
    m = np.zeros((100, 60), bool)
    m[10:30, 25:35] = True          # baş (dar)
    m[30:100, 10:50] = True         # gövde (geniş)
    r = s._bassiz(m.copy(), [{"track": 1}], "1", 0)
    assert not r[:30].any() and r[40:].all(axis=None) is not None and r[40:, 10:50].all()
    # Maske üst kenara dayanıyor (arkadan külot yakın planı): dokunulmaz
    m2 = np.zeros((100, 60), bool); m2[0:100, 10:50] = True; m2[0:20, 10:50] = False; m2[0:20, 25:35] = True
    assert (s._bassiz(m2.copy(), [{"track": 1}], "1", 0) == m2).all()
    # Üst daralmıyor (bölünmüş bel parçası): dokunulmaz
    m3 = np.zeros((100, 60), bool); m3[20:90, 10:50] = True
    assert (s._bassiz(m3.copy(), [{"track": 1}], "1", 0) == m3).all()


def test_poz_basi():
    # Kutusuz baş pozdan açılır (BB E01 gaz maskesi); göbek-diz şeridi ve zayıf/omuzsuz poz açılmaz
    class S:
        _bassiz, _poz_basi = A.Serit._bassiz, A.Serit._poz_basi
        _olcek, frames, shot, _ham, shape = 1.0, [{"chars": []}], [0], {}, (200, 120)
    kp = np.zeros((17, 3), np.float32)
    kp[:5] = [[60, 20, .9], [63, 17, .9], [57, 17, .9], [67, 20, .9], [53, 20, .9]]
    kp[5:7] = [[80, 45, .9], [40, 45, .9]]
    kp[11:15] = [[70, 105, .9], [50, 105, .9], [70, 150, .9], [50, 150, .9]]
    m = np.zeros((200, 120), bool)
    m[0:200, 30:90] = True                                   # üst kenara dayanan maske: eski yedek çalışmazdı
    s = S(); s.iz = {"1": [(0, kp, None, 0, None)]}
    r = s._bassiz(m.copy(), [{"track": 1}], "1", 0)
    assert not r[20, 60] and r[60:, 30:90].all()
    ters = kp.copy(); ters[:5, 1] += 100                      # baş noktaları kalçaya düşmüş: şerit kapalı kalır
    s.iz = {"1": [(0, ters, None, 0, None)]}
    serit = A.serit_maskesi(ters, (200, 120)) & m
    assert serit.any() and s._bassiz(m.copy(), [{"track": 1}], "1", 0)[serit].all()
    zayif = kp.copy(); zayif[:5, 2] = 0.31
    omuzsuz = kp.copy(); omuzsuz[5:7, 2] = 0
    for k in (zayif, omuzsuz):
        s.iz = {"1": [(0, k, None, 0, None)]}
        assert s._poz_basi("1", 0, m) is None


def test_sahipsiz_ten():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from kisisiz_ten import sahipsiz
    # BB E02 15:03: laptop ekranındaki bacaklar (kişi maskesi yok) aday; kişinin kendi kolu aday değil
    ten = np.zeros((100, 200), np.uint8)
    ten[10:30, 20:40] = 13            # ekran içi bacak (400 px)
    ten[60:80, 150:170] = 14          # kişinin kolu
    ten[50:52, 100:102] = 12          # gürültü (alan küçük)
    kisi = np.zeros((100, 200), bool); kisi[55:100, 160:200] = True
    assert sahipsiz(ten, kisi, alan=0.01, genis=0.03) == [(20, 10, 40, 30, 400)]
    assert sahipsiz(ten, np.zeros_like(kisi), alan=0.01, genis=0.03)[1][:4] == (150, 60, 170, 80)


def test_anime_cikti_zamani():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    from anime_denetim import cikti_zamani
    # Cyberpunk S2E05: 3629-3652 atlandı (24 kare); 3700. kare çıktıda 3676. kare
    assert cikti_zamani(3700, 24.0, [(3629, 3652)]) == 3676 / 24.0
    assert cikti_zamani(3600, 24.0, [(3629, 3652)]) == 3600 / 24.0      # atlamadan önce kayma yok
    assert cikti_zamani(100, 10.0, [(10, 19), (50, 59)]) == 8.0


def test_vlm_erkek():
    from kolaysansur.gercek.prep import vlm_erkek
    assert vlm_erkek([0.05, 0.1, 0.2])                   # BB 2122 Jesse karanlık yüz
    assert vlm_erkek([0.05, 0.1, 0.2, 0.9])              # 3/4 = %75
    assert not vlm_erkek([0.05, 0.1, 0.9, 0.9])
    assert not vlm_erkek([0.05, 0.1])                    # < 3 kırpım: karar yok
    assert not vlm_erkek(None) and not vlm_erkek([])


def test_yuz_oyu():
    from kolaysansur.gercek.prep import yuz_oyu
    # BB iz 130 (fp16): ortalama 0.265 belirsiz, 5 emin kadın yüzü
    assert yuz_oyu([0.93, 0.95, 0.81, -0.26, -0.15, -0.39, -0.42, -0.46, 0.84, 0.8]) == "female"
    assert yuz_oyu([0.9, -0.1, 0.2]) is None                # emin örnek < 3
    assert yuz_oyu([0.9, 0.8, -0.7, -0.8]) is None          # karışık
    assert yuz_oyu([-0.9, -0.8, -0.7, 0.6]) == "male"       # 3/4 = %75


def test_kimlik_kaymasi():
    from kolaysansur.video import _kimlik_kaymasi, KAYMA_OFF
    erkek = {"1boy": 0.99}
    kiz = {"1girl": 0.64, "1boy": 0.32}
    # kare 0-29: erkek iz 1 + kadın iz 2; 10-14: kadın izi kayıp, 1'in örneği kadın (BB E04 19:24)
    frames = [{"chars": [{"track": 1, "heads": []}] + ([] if 10 <= i <= 14 else [{"track": 2, "heads": []}])}
              for i in range(30)]
    tracks = {"1": {"shot": 0, "first": 0, "last": 29,
                    "samples": [{"frame": f, "tags": kiz if f == 12 else erkek} for f in range(0, 30, 6)]},
              "2": {"shot": 0, "first": 0, "last": 29, "samples": []}}
    fl = {"2": {"reasons": ["kadin:0.9"], "gender": "female", "first": 0, "last": 29}}
    a = {"frames": frames, "tracks": tracks}
    assert _kimlik_kaymasi(a, fl) == [("1", 10, 14)]
    yid = str(1 + KAYMA_OFF)
    assert yid in fl and [c["track"] for c in frames[12]["chars"]] == [int(yid)]
    assert [c["track"] for c in frames[9]["chars"]] == [1, 2]
    # kadın izi karede varsa (komşu kadın kırpıma girmiş) bölünmez
    frames2 = [{"chars": [{"track": 1, "heads": []}, {"track": 2, "heads": []}]} for _ in range(30)]
    fl2 = {"2": dict(fl["2"])}
    assert _kimlik_kaymasi({"frames": frames2, "tracks": json.loads(json.dumps(tracks))}, fl2) == []


def test_ic_sahne():
    from kolaysansur.gercek.avret import ic_sahne_cekimleri
    sh = [(i * 100, i * 100 + 99) for i in range(12)]       # 25 fps: 4'er sn
    ig = {2: 0.3, 3: 0.05, 4: 0.6, 5: 0.0, 6: 0.3}          # 3 tohum; 3 ara çekim (bacak), 5 başka mekân
    assert ic_sahne_cekimleri(ig, sh, 25.0) == {2, 3, 4, 6}
    assert ic_sahne_cekimleri({2: 0.3, 4: 0.6}, sh, 25.0) == set()              # iki tohum yetmez
    assert ic_sahne_cekimleri({2: 0.3, 4: 0.4, 6: 0.3}, sh, 25.0) == set()      # güçlü cevap yok


def test_yuzsuz_kadin():
    from kolaysansur.gercek.prep import yuzsuz_kadin as y
    assert y([0.87] * 5, [0.78] * 5, 0.074, 9)            # BB E04 47
    assert not y([0.88] * 5, [0.14] * 5, 0.05, 17)        # E04 28: komşudaki kadın
    assert not y([0.92] * 5, [0.74] * 5, 0.211, 8)        # E02 1155: ön planda Walt
    assert y([0.91] * 3, [0.82] * 3, 0.298, 3)            # E04 1287: büyük ama emin
    assert not y([0.95] * 5, [0.90] * 5, 0.004, 7)        # E01 71: uzakta küçücük Walt
    assert not y([0.87] * 5, [0.78] * 5, None, 9) and not y(None, None, None, 9)


def test_maske_erkek():
    from kolaysansur.gercek.prep import maske_erkek as m
    assert m([0.02] * 5) and m([0.0, 0.1, 0.2])
    assert not m([0.573, 0.267, 0.18, 0.144, 0.144])       # Annihilation 151: kadın
    assert not m([0.0, 0.0, 0.0, 0.0, 0.4]) and not m([0.3] * 5) and not m([0.0, 0.0]) and not m(None)


def test_kanitli_araliklar():
    from kolaysansur.gercek.avret import kanitli_araliklar as k
    v = {str(i): {"ic": 0.0, "ic_gor": 0.0} for i in range(20)}
    v["3"]["ic"] = 0.9; v["12"].pop("ic_gor")
    assert k({2, 3, 4, 7, 8, 11, 12}, v, 0.25) == {2, 3, 4, 11, 12}     # 7-8 kanıtsız; 11-12'de soru sorulmamış


def test_omuz_vlm():
    from kolaysansur.gercek import prep
    y = lambda c: [{"tags": {"yas": 30, "1girl": float(c == "k"), "1boy": float(c == "e")}}] * 3
    a = {"tracks": {"1": {"shot": 0, "samples": y("k")}, "2": {"shot": 1, "samples": y("e")},
                    "3": {"shot": 1, "samples": [{"tags": {}, "h": 0.99}] * 3}, "4": {"shot": 1, "samples": [{"tags": {}, "h": 0.99}] * 3}}}
    v = {"yuzsuz": {"3": [.7] * 3, "4": [.7] * 3}, "yuzsuz_m": {"3": [.7] * 3, "4": [.3] * 3}, "yuzsuz_alan": {"3": .3, "4": .3}}
    eski, prep.OMUZ_VLM = prep.OMUZ_VLM, 0.65
    try:
        assert prep._omuz_vlm(a, v) == {"3"}
        a["tracks"]["1"]["samples"] = y("e")        # karşı çekimde de erkek → kanıt yok
        assert prep._omuz_vlm(a, v) == set()
    finally:
        prep.OMUZ_VLM = eski


def test_kopuk_parca():
    import numpy as np
    from kolaysansur.video import kopuk_parca
    L = np.zeros((100, 200), np.uint8); L[20:90, 60:120] = 1; L[20:90, 10:50] = 2     # 1 kadın, 2 erkek (ana gövde)
    L[60:80, 80:100] = 2; L[5:15, 180:195] = 2                                        # kadının içindeki parça; uzaktaki parça
    m = kopuk_parca(L, [1], {2: [(30, 30)]})
    assert m[70, 90] and not m[10, 185] and not m[50, 30]
    assert kopuk_parca(L, [1], {2: [(90, 70)]}) is None      # parçada erkeğin başı var
    assert kopuk_parca(L, [1], {2: []}) is None              # erkeğin başı bulunamadı: parça yüz olabilir
    assert kopuk_parca(L, [1], {2: []}, [(75, 5, 105, 35)])[70, 90]     # kadın başının altında → gövdesi


def test_erkek_ic_sahibi():
    from kolaysansur.video import erkek_ic_sahibi
    def a(vlm, ic=0.7, fg="male"):
        return {"_vlm_iz": vlm, "_fg": {"1": fg}, "frames": [{"chars": [{"track": 1}]}],
                "tracks": {"1": {"samples": [{"frame": 0, "tags": {"underwear": ic}}]}}}
    s = {"frame": 0, "tags": {"panties": 0.77}}
    er = {"yuzsuz": {"1": [0.01, 0.01, 0.02]}}
    assert erkek_ic_sahibi(a(er), s) == "1"
    assert erkek_ic_sahibi(a({}), s) is None                                   # sorulmamış: atlama kalır
    assert erkek_ic_sahibi(a({"yuzsuz": {"1": [0.01, 0.4, 0.5]}}), s) is None   # kararsız cevap
    assert erkek_ic_sahibi(a(er, ic=0.3), s) is None                           # çamaşır onun kırpımında değil
    assert erkek_ic_sahibi(a(er, fg="female"), s) is None
    assert erkek_ic_sahibi(a(er), {"frame": 0, "tags": {"panties": 0.77, "nude": 0.75}}) is None


def test_atlama_haric():
    import json, tempfile
    from pathlib import Path
    from kolaysansur.video import atlama_haric
    k = lambda a, b, *r: {"start": a, "end": b, "action": "skip", "reasons": list(r)}
    sc = [k(10, 20, "nude:0.55", "komsu_3:0.00"), k(12, 14, "kiss:0.70"), k(15, 18, "nude:0.50", "freepik_x1:0.93"), k(18, 40, "nude:0.50"),
          k(13, 14, "disref:vs:sex")]
    with tempfile.TemporaryDirectory() as d:
        assert atlama_haric(sc, d) == sc
        (Path(d) / "atlama_haric.json").write_text(json.dumps([[9, 21, "davet"]]))
        assert atlama_haric(sc, d) == sc[1:]
        y = [k(10, 12, "vlm_yatak:0.22"), k(13, 14, "vlm_yatak:0.30", "kiss:0.70"), k(15, 16, "kiss:0.70")]
        assert atlama_haric(y, d) == y
        (Path(d) / "atlama_haric.json").write_text(json.dumps([[9, 21, "ultrason", ["vlm_yatak", "kiss"]]]))
        assert atlama_haric(y, d) == y[1:]
        (Path(d) / "atlama_haric.json").write_text(json.dumps([[9, 21, "davet"]]))
        kop = {**k(0, 20, "karma:0-30sn"), "shot": None, "start_frame": 0, "end_frame": 480}
        (r,) = atlama_haric([kop], d)
        assert (r["start"], r["end"], r["end_frame"]) == (0, 9, 216)


def test_erkek_bas_izleri():
    from kolaysansur.video import erkek_bas_izleri
    yuz = lambda k, e, n=4: {"samples": [{"tags": {"yas": 40, "1girl": k, "1boy": e}} for _ in range(n)]}
    an = {"_fg": {"1": "male", "2": "male", "3": "female", "4": "male"}, "tracks": {"1": yuz(0, 1), "2": yuz(0, 1), "3": yuz(1, 0), "4": yuz(0, 1, 1)}}
    fl = {"1": {"reasons": ["yolo:nopan:0.72"]}, "2": {"reasons": ["nude:0.7", "kadin:0.9"]}, "3": {"reasons": ["nude:0.7"]}, "4": {"reasons": ["nude:0.7"]}}
    assert erkek_bas_izleri(an, fl) == ["1"]


def test_elle_kapat():
    import tempfile
    from kolaysansur import elle
    with tempfile.TemporaryDirectory() as d:
        assert elle.oku(d) == [] and elle.maske([], 1, 10, 10) is None
        p = Path(d) / "elle_kapat.json"
        p.write_text(json.dumps([[10, 12, [0, 0, .2, .2], [.8, .8, 1, 1], "ayna"]]))
        k = elle.oku(d)
        assert elle.maske(k, 9.9, 100, 50) is None and elle.maske(k, 12.1, 100, 50) is None
        a, b = elle.maske(k, 10, 100, 50), elle.maske(k, 11, 100, 50)
        assert a.shape == (50, 100) and a[5, 5] and not a[25, 50] and b[25, 50] and not b[5, 5]
        p.write_text(json.dumps([[10, 12, [0, 0, .2, .2], [0, 0, .2, .2], "kol", "hepsi"], [10, 12, [.8, .8, 1, 1], [.8, .8, 1, 1], "hepsi"]]))
        k = elle.oku(d)
        a, b = elle.maske(k, 11, 100, 50), elle.maske(k, 11, 100, 50, True)
        assert a[45, 90] and not a[5, 5] and b[5, 5] and not b[45, 90]      # neden alanındaki "hepsi" seçenek sayılmaz
        for kotu in ([[10, 60, [0, 0, 1, 1], [0, 0, 1, 1]]], [[1, 2, [.5, 0, .2, 1], [0, 0, 1, 1]]]):
            p.write_text(json.dumps(kotu))
            try:
                elle.oku(d)
                assert False
            except ValueError:
                pass


def test_elle_erkek():
    import tempfile
    from kolaysansur import elle
    lab = np.zeros((10, 20), np.uint8)
    lab[2:8, 10:18] = 2
    an = {"fps": 10.0, "frames": [{"chars": [{"track": 7}, {"track": 33}]}, {"dup": 0}]}
    with tempfile.TemporaryDirectory() as d:
        assert elle.erkek_izleri(an, lambda i: lab, d) == set()
        p = Path(d) / "elle_erkek.json"
        p.write_text(json.dumps([[0.1, .7, .5, "Walt Jr."]]))
        assert elle.erkek_izleri(an, lambda i: lab, d) == {"33"} and elle.erkek_izleri(an, lambda i: lab, d, giyinik=True) == set()
        p.write_text(json.dumps([[0.1, .7, .5, "ceketli", "giyinik"]]))
        assert elle.erkek_izleri(an, lambda i: lab, d, giyinik=True) == {"33"}
        assert elle.kadin_izleri(an, lambda i: lab, d) == set()
        (Path(d) / "elle_kadin.json").write_text(json.dumps([[0.1, .7, .5, "misafir"]]))
        assert elle.kadin_izleri(an, lambda i: lab, d) == {"33"}
        p.write_text(json.dumps([[0.0, .1, .1, "boş yer"]]))
        try:
            elle.erkek_izleri(an, lambda i: lab, d)
            assert False
        except ValueError:
            pass


def test_elle_yasla():
    import importlib.util
    sp = importlib.util.spec_from_file_location("elle_yaz", Path(__file__).resolve().parents[1] / "tools/elle_yaz.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)
    shots, f = [[0, 99], [100, 199], [200, 299]], 24.0
    b, e = m.yasla(shots, f, 101 / f, 198 / f)
    assert 99 / f < b < 100 / f and 199 / f < e < 200 / f       # ilk ve son kare içeride, komşu çekim dışarıda
    assert m.yasla(shots, f, 120 / f, 150 / f) == (round(120 / f, 4), round(150 / f, 4))


def test_kacan_kadin_adaylari():
    import importlib.util
    sp = importlib.util.spec_from_file_location("kacan_kadin", Path(__file__).resolve().parents[1] / "tools/kacan_kadin.py")
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)

    def iz(g, h=.2):
        return {"samples": [{"h": h, "tags": {"1girl": v}} for v in g]}
    ham = {"1": iz([.4, .4, .4]), "2": iz([.1, .1, .7]), "3": iz([.1, .1, .1]), "4": iz([.9, .9, .9], .8),
           "5": iz([.9, .9, .9]), "6": iz([.9, .9, .9]), "7": iz([.9, .9, .9])}
    # render verisinde karar her örneğe yazılmıştır (0.2): araç buna değil ham kanıta bakmalı
    tr = {u: {"first": 24 * int(u), "last": 24 * int(u) + 10, "samples": iz([.2] * 3)["samples"]} for u in ham}
    an = {"fps": 24.0, "tracks": tr, "_elle_erkek": {"6"}}
    k = {"flagged_tracks": {"5": []}, "scenes": [{"start": 6.9, "end": 8.0, "action": "skip"}]}
    assert [z[0] for z in m.adaylar(ham, k, an, .3, .3, .6)] == ["1", "2"]


if __name__ == "__main__":
    n = 0
    for ad, f in sorted(globals().items()):
        if ad.startswith("test_") and callable(f):
            f()
            n += 1
            print("OK", ad)
    print(f"{n} test geçti")
