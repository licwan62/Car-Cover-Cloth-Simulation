#!/bin/bash
set -euo pipefail
cd /opt/fit-cloud
sha256sum -c <<'END'
ee90f934d92ed53fe28e9d25037be6ce7512ac9bee73858d73554b2e776c67fe  /srv/www/ecs-quick-nav.js
369b133ce69952a0acc6356be4aec6811343a9517cce5dd302b379b57565b64d  /srv/www/site-navigation.html
f9c220a63594029b071952324fb33fdf58c46d4ff97b03383974ddcb2318a0d5  /etc/nginx/site-return-navigation.conf
b983502e2a987519899ede172536db649fef1676418f74a424bcfd6acf185170  /etc/nginx/fit-cloud.conf
f17a725768c689310a1d114e673dacbfbce0925f1c21d944b3f6dd4da6af0bee  assets.json
END
mkdir pre-ui
cp -a /srv/www/{ecs-quick-nav.js,site-navigation.html} /etc/nginx/{site-return-navigation.conf,fit-cloud.conf} service.py accept.py index.html pre-ui/
rollback(){
 cp -a pre-ui/{ecs-quick-nav.js,site-navigation.html} /srv/www/
 cp -a pre-ui/{site-return-navigation.conf,fit-cloud.conf} /etc/nginx/
 cp -a pre-ui/{service.py,accept.py,index.html} .
 systemctl restart fit-cloud
 nginx -t && systemctl reload nginx
}
trap rollback ERR
cp staged/{service.py,handoff.py,accept.py,index.html} .
systemctl restart fit-cloud
sleep 2
test "$(curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8857/fit-cloud/)" = 401
runuser -u fit-cloud -- /opt/cover-fits/current/env/bin/python accept.py
sed -i '/auth_request \/_site_auth;/a\ include /etc/nginx/site-return-navigation.conf;' /etc/nginx/fit-cloud.conf
sed -i 's/ee90f934d92e/ece15d832f25/g' /etc/nginx/site-return-navigation.conf
nginx -t
for n in ecs-quick-nav.js site-navigation.html;do
 cmp pre-ui/$n /srv/www/$n
 install -m644 staged/$n /srv/www/.$n.fit
 mv /srv/www/.$n.fit /srv/www/$n
done
systemctl reload nginx
sha256sum /srv/www/{ecs-quick-nav.js,site-navigation.html} /etc/nginx/{site-return-navigation.conf,fit-cloud.conf} > deployed.sha256
trap - ERR
