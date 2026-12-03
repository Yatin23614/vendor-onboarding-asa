#!/usr/bin/env bash
# One-shot deploy for an Oracle Cloud Always Free A1 (ARM64) Ubuntu 24.04 server.
# Run it ON THE SERVER, after SSH:
#
#   curl -fsSL https://raw.githubusercontent.com/Yatin23614/vendor-onboarding-asa/main/deploy/oracle-a1.sh -o deploy.sh
#   DOMAIN=onboarding.example.com CONTACT=you@example.com bash deploy.sh
#
# Options (environment variables):
#   DOMAIN   required. A DNS A record for it must already point at this server's public IP.
#   CONTACT  required. Procurement contact email shown to vendors.
#   DEMO=1   turns on the one-click demo accounts (Reviewer, Vendor). Only for a private demo URL.
#   VERIFIERS=fake|off   outside checks: fake (default, fixed answers, IFSC fill-in works) or off.
#   ADMIN_EMAIL, ADMIN_PASSWORD (and optional ADMIN_NAME)  create an admin account at deploy time. Pass them on the command line; never commit them.
#
# Also open TCP 80 and 443 in the Oracle network security list (the script opens them on the host firewall).
set -euo pipefail

: "${DOMAIN:?set DOMAIN, for example DOMAIN=onboarding.example.com}"
: "${CONTACT:?set CONTACT, for example CONTACT=you@example.com}"
DEMO="${DEMO:-0}"
VERIFIERS="${VERIFIERS:-fake}"
REPO=https://github.com/Yatin23614/vendor-onboarding-asa.git

sudo apt-get update -y
sudo apt-get install -y docker.io git caddy curl
sudo systemctl enable --now docker

# Oracle's Ubuntu image ships iptables rules that block 80/443 even when the cloud rule allows them.
sudo iptables -C INPUT -p tcp --dport 80 -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 5 -p tcp --dport 80 -j ACCEPT
sudo iptables -C INPUT -p tcp --dport 443 -j ACCEPT 2>/dev/null || sudo iptables -I INPUT 5 -p tcp --dport 443 -j ACCEPT
sudo apt-get install -y iptables-persistent >/dev/null 2>&1 && sudo netfilter-persistent save >/dev/null 2>&1 || true

[ -d vendor-onboarding-asa ] && git -C vendor-onboarding-asa pull --ff-only || git clone "$REPO"
cd vendor-onboarding-asa
sudo docker build -t vendor-onboarding \
  --build-arg VITE_POLICY_CONTACT_EMAIL="$CONTACT" .

sudo docker rm -f vendor-onboarding 2>/dev/null || true
sudo docker run -d --name vendor-onboarding --restart unless-stopped --network host \
  -v vendor-onboarding-data:/data \
  -e VO_DEMO_USERS="$DEMO" \
  -e VO_COOKIE_SECURE=1 \
  -e VO_LLM=off \
  -e VO_VERIFIERS="$VERIFIERS" \
  -e VO_PUBLIC_URL="https://$DOMAIN" \
  -e VO_PROCUREMENT_CONTACT="$CONTACT" \
  vendor-onboarding \
  uvicorn app.main:app --host 127.0.0.1 --port 8000 --proxy-headers --forwarded-allow-ips 127.0.0.1

printf '%s {\n    reverse_proxy 127.0.0.1:8000\n}\n' "$DOMAIN" | sudo tee /etc/caddy/Caddyfile >/dev/null
sudo systemctl enable --now caddy
sudo systemctl reload caddy

for i in $(seq 1 30); do
  curl -fsS http://127.0.0.1:8000/api/health >/dev/null 2>&1 && break
  sleep 2
done
curl -fsS http://127.0.0.1:8000/api/health && echo
echo
echo "Running at https://$DOMAIN (the certificate can take a minute)."
# Optional admin account, made from environment variables so the password never lives in the repo.
if [ -n "${ADMIN_EMAIL:-}" ] && [ -n "${ADMIN_PASSWORD:-}" ]; then
  sudo docker exec -e ADMIN_EMAIL -e ADMIN_PASSWORD -e ADMIN_NAME="${ADMIN_NAME:-Admin}" vendor-onboarding python - <<'PY'
import os
from app import auth
email = os.environ["ADMIN_EMAIL"]
if auth.find_user(email):
    print(f"{email} already exists")
else:
    try:
        u = auth.create_user(email, os.environ["ADMIN_NAME"], "admin", os.environ["ADMIN_PASSWORD"], actor="cli")
        print(f"Created {u['role']} {u['email']}")
    except auth.AuthError as e:
        print(f"Admin not created: {e}")
PY
elif [ "$DEMO" != "1" ]; then
  echo "Create your admin account:"
  echo "  sudo docker exec -it vendor-onboarding python -m scripts.create_user $CONTACT 'Your Name' admin"
fi
