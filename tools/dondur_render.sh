#!/bin/bash
# Bölüm render'ını kodun dondurulmuş kopyasından (git worktree, HEAD) çalıştırır, ölürse kaldığı yerden sürdürür.
#   systemd-run --user -u ks-render -p MemoryMax=7G -p OOMPolicy=continue -p WorkingDirectory=$PWD \
#     /usr/bin/bash $PWD/tools/dondur_render.sh "Breaking Bad" 1 4 tt0903747
# Neden: parça anahtarı kod tarihini içerir (video._ParcaYazici); render sürerken depo düzenlenirse devam edilemezdi.
# OOMPolicy=continue şart: yoksa bellek taşmasında systemd bu betiği de öldürür, yeniden deneme olmaz.
set -u
ANA="$(cd "$(dirname "$0")/.." && pwd)"
KOD="$ANA/out/render_kod"
cd "$ANA" || exit 1
if [ -d "$KOD" ]; then git -C "$KOD" checkout -q --detach "$(git rev-parse HEAD)"; else git worktree add -q --detach "$KOD" HEAD; fi || exit 1
for y in models data out research/gercek/korpus research/gercek/denetim research/gercek/disref/vs research/gercek/disref/katalog.json; do
  [ -e "$ANA/$y" ] && [ ! -e "$KOD/$y" ] && ln -s "$ANA/$y" "$KOD/$y"
done
echo "$(date +%T) kod: $(git -C "$KOD" log --oneline -1)"
gpu=$(systemctl --user is-active ks-gpu)
systemctl --user stop ks-gpu
cd "$KOD" || exit 1
for deneme in 1 2 3 4 5; do
  echo "$(date +%T) deneme $deneme"
  PYTHONPATH="$KOD" "$ANA/.venv/bin/python" tools/bolum_izle.py "$@"; c=$?
  echo "$(date +%T) çıkış $c"
  [ $c -eq 0 ] && break
  sleep 60
done
[ "$gpu" = active ] && systemctl --user start ks-gpu
exit $c
