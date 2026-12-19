#!/bin/bash
set -euo pipefail
cd /opt/fit-cloud
test ! -e /etc/nginx/fit-cloud.conf
test ! -e /etc/systemd/system/fit-cloud.service
cp -a /etc/nginx/nginx.conf nginx.before
cp -a /srv/www/ecs-quick-nav.js nav.before
id fit-cloud >/dev/null 2>&1 || useradd -r -s /sbin/nologin fit-cloud
install -d -m700 -o fit-cloud -g fit-cloud /var/lib/fit-cloud
umask 077
test ! -e /var/lib/fit-cloud/key
openssl rand -hex 32 > /var/lib/fit-cloud/key
chown fit-cloud /var/lib/fit-cloud/key
umask 022
cat >/etc/systemd/system/fit-cloud.service <<'END'
[Unit]
Description=Simulation queue
After=network.target site-auth.service
[Service]
User=fit-cloud
WorkingDirectory=/opt/fit-cloud
StateDirectory=fit-cloud
StateDirectoryMode=0700
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStart=/opt/cover-fits/current/env/bin/gunicorn --bind 127.0.0.1:8857 --workers 1 --threads 4 --timeout 90 service:app
Restart=on-failure
PrivateTmp=true
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
UMask=0077
MemoryMax=384M
[Install]
WantedBy=multi-user.target
END
systemctl daemon-reload
systemctl enable --now fit-cloud
sleep 2
test "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8857/fit-cloud/)" = 401
cat >/etc/nginx/fit-cloud.conf <<'END'
location ^~ /fit-cloud/ {
 auth_request /_site_auth;
 proxy_set_header Host $http_host;
 proxy_pass http://127.0.0.1:8857;
}
location = /fit-cloud/device {
 auth_request off;
 client_max_body_size 16m;
 proxy_pass http://127.0.0.1:8857;
}
END
cmp nginx.before /etc/nginx/nginx.conf
sed -i '/include \/etc\/nginx\/cover-fits.conf;/a\        include /etc/nginx/fit-cloud.conf;' /etc/nginx/nginx.conf
if ! nginx -t || ! systemctl reload nginx; then cp -a nginx.before /etc/nginx/nginx.conf; exit 1; fi
runuser -u fit-cloud -- /opt/cover-fits/current/env/bin/python accept.py seed
