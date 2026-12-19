#!/usr/bin/env bash
# kolaysansur.zerohidz.com yayını: optiway (Plesk) subdomain klasörüne kopyalar.
set -euo pipefail
cd "$(dirname "$0")"
DEST=/var/www/vhosts/zerohidz.com/kolaysansur.zerohidz.com
tar --exclude=deploy.sh -czf - . | ssh optiway "set -e
  find $DEST -mindepth 1 -delete
  tar -xzf - -C $DEST
  chown -R zerohidz.com_r5mcqx2ir5o:psacln $DEST/*
  chown zerohidz.com_r5mcqx2ir5o:psaserv $DEST && chmod 750 $DEST
  restorecon -R $DEST"
echo "yayında: https://kolaysansur.zerohidz.com"
