#!/bin/bash
# Install or update Fit as a systemd service. Run as root from a copy of this repo: bash deploy/install.sh
set -euo pipefail
SRC="$(cd "$(dirname "$0")/.." && pwd)"
id fit >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin fit
install -d -o root -g root -m 755 /opt/fit
install -o root -g root -m 644 "$SRC"/{app,store,whoop,analytics}.py /opt/fit/
rm -rf /opt/fit/static
cp -r "$SRC/static" /opt/fit/static
chown -R root:root /opt/fit/static
chmod -R u=rwX,go=rX /opt/fit/static
install -d -o root -g fit -m 750 /etc/fit
if [ ! -f /etc/fit/fit.env ]; then
  [ -f "$SRC/fit.env" ] || { echo "Copy fit.env.example to fit.env and fill it in first."; exit 1; }
  install -o root -g fit -m 640 "$SRC/fit.env" /etc/fit/fit.env
fi
install -o root -g root -m 644 "$SRC/deploy/fit.service" /etc/systemd/system/fit.service
systemctl daemon-reload
systemctl enable fit
systemctl restart fit
sleep 2
systemctl --no-pager -l status fit | head -6
