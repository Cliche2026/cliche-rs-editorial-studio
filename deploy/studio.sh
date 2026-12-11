#!/usr/bin/env bash
# Cliché Editorial Studio: server management. Run from the repository folder as root on the VPS.
#   bash deploy/studio.sh install            first install: Docker, firewall, secrets, start, n8n workflows, owner account
#   bash deploy/studio.sh owner              create the owner account or reset its password (typed hidden)
#   bash deploy/studio.sh secret NAME        enter one integration key, typed hidden (e.g. CANVA_CLIENT_ID)
#   bash deploy/studio.sh google-key FILE    store a Google service-account JSON key from a file (file is shredded)
#   bash deploy/studio.sh domain NAME        change the Studio domain (e.g. studio.cliche.rs)
#   bash deploy/studio.sh update             pull the latest version and restart
#   bash deploy/studio.sh autoupdate on|off  every 5 min: deploy automatically when a new version is pushed
#   bash deploy/studio.sh reset-content      empty test articles/topics/visuals/approvals (asks to type OBRIŠI)
#   bash deploy/studio.sh status | logs | errors | backup
# Everything starts in TEST mode: no AI calls, nothing is published. Live mode is switched on by the owner in the Studio.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT=$(pwd)
ENV="$ROOT/.env"
DC=(docker compose -f "$ROOT/deploy/docker-compose.yml" --env-file "$ENV")

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
rand() { openssl rand -hex 32; }
setenv() {  # setenv KEY VALUE: replace or append, file stays readable only by root
  local k="$1" v="$2" tmp
  touch "$ENV"; chmod 600 "$ENV"
  tmp=$(mktemp)
  grep -v "^${k}=" "$ENV" > "$tmp" || true
  printf '%s=%s\n' "$k" "$v" >> "$tmp"
  cat "$tmp" > "$ENV"; rm -f "$tmp"
}
getenv() { grep -E "^$1=" "$ENV" 2>/dev/null | tail -1 | cut -d= -f2- || true; }

ALLOWED_SECRETS="OPENAI_API_KEY ANTHROPIC_API_KEY WP_USERNAME WP_APP_PASSWORD META_PAGE_TOKEN CANVA_CLIENT_ID CANVA_CLIENT_SECRET GOOGLE_SERVICE_ACCOUNT_JSON GOOGLE_OAUTH_CLIENT_ID GOOGLE_OAUTH_CLIENT_SECRET TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID"

wait_api() {
  for _ in $(seq 1 60); do
    if "${DC[@]}" exec -T api python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/api/health')" >/dev/null 2>&1; then return 0; fi
    sleep 3
  done
  echo "Studio se nije pokrenuo. Pošalji izlaz komande: bash deploy/studio.sh logs"; exit 1
}

import_workflows() {
  say "Učitavam n8n tokove (dispečer, proizvodnja, objavljivanje, budžet...)"
  for _ in $(seq 1 40); do "${DC[@]}" exec -T n8n n8n --version >/dev/null 2>&1 && break; sleep 3; done
  "${DC[@]}" exec -T n8n n8n import:workflow --separate --input=/workflows
  for id in clicheStudioWF00 clicheStudioWF01 clicheStudioWF02 clicheStudioWF03 clicheStudioWF04 clicheStudioWF05; do
    "${DC[@]}" exec -T n8n n8n publish:workflow --id="$id" >/dev/null 2>&1 || echo "  (tok $id nije aktiviran)"
  done
  "${DC[@]}" restart n8n >/dev/null
}

case "${1:-}" in
install)
  [ "$(id -u)" = 0 ] || { echo "Pokreni kao root."; exit 1; }
  say "1/6 Sistem i Docker"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq && apt-get install -y -qq ca-certificates curl git openssl ufw >/dev/null
  if ! docker compose version >/dev/null 2>&1; then
    # Docker's official script first; on an Ubuntu release it does not support yet (e.g. 26.04), Ubuntu's own packages
    curl -fsSL https://get.docker.com | sh >/dev/null 2>&1 \
      || apt-get install -y -qq docker.io docker-compose-v2 >/dev/null 2>&1 \
      || apt-get install -y -qq docker.io docker-compose-plugin >/dev/null
    systemctl enable --now docker >/dev/null 2>&1 || true
  fi
  docker compose version >/dev/null 2>&1 || { echo "Docker se nije instalirao. Pošalji mi ovaj ekran."; exit 1; }
  if [ ! -f /swapfile ]; then fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null && swapon /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab; fi

  say "2/6 Zaštitni zid: otvoreni samo SSH, HTTP i HTTPS"
  ufw allow OpenSSH >/dev/null; ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; ufw --force enable >/dev/null

  say "3/6 Tajni ključevi servera (generišu se ovde i ne napuštaju server)"
  touch "$ENV"; chmod 600 "$ENV"
  for k in POSTGRES_PASSWORD STUDIO_JWT_SECRET STUDIO_SERVICE_TOKEN STUDIO_MEDIA_SECRET N8N_ENCRYPTION_KEY; do
    [ -n "$(getenv $k)" ] || setenv "$k" "$(rand)"
  done
  dom="${2:-$(getenv STUDIO_DOMAIN)}"; dom="${dom:-studio.cliche.rs}"
  setenv STUDIO_DOMAIN "$dom"; setenv STUDIO_PUBLIC_URL "https://$dom"
  setenv STUDIO_ENV production; setenv STUDIO_REQUIRE_OWNER_2FA true; setenv STUDIO_TZ Europe/Belgrade
  setenv STUDIO_INTERNAL_SCHEDULER false
  [ -n "$(getenv BACKUP_KEEP_DAYS)" ] || setenv BACKUP_KEEP_DAYS 14

  say "4/6 Pokrećem Studio (prvi put traje 3-6 minuta)"
  "${DC[@]}" up -d --build
  wait_api
  import_workflows

  say "5/6 Nalog vlasnika"
  "${DC[@]}" exec api python -m app.create_owner

  say "6/6 Provera adrese"
  ip=$(curl -fsS https://api.ipify.org || hostname -I | awk '{print $1}')
  dns=$(getent hosts "$dom" | awk '{print $1}' | head -1 || true)
  if [ "$dns" = "$ip" ]; then
    echo "Gotovo. Otvori https://$dom (sertifikat se pravi automatski u prvom minutu)."
  else
    echo "Studio radi, ali $dom još ne pokazuje na ovaj server ($ip; sada: ${dns:-nema zapisa})."
    echo "Kada DNS zapis proradi, https://$dom će se sam otvoriti. Ništa ne treba ponovo pokretati."
  fi
  echo "Sve je u TEST režimu: nema AI troškova i ništa se ne objavljuje."
  ;;
owner)
  "${DC[@]}" exec api python -m app.create_owner ;;
secret)
  name="${2:-}"
  case " $ALLOWED_SECRETS " in *" $name "*) ;; *) echo "Dozvoljeno: $ALLOWED_SECRETS"; exit 1 ;; esac
  read -r -s -p "Nalepi vrednost za $name (ne prikazuje se) i pritisni Enter: " val; echo
  [ -n "$val" ] || { echo "Prazno, ništa nije promenjeno."; exit 1; }
  setenv "$name" "$val"; unset val
  "${DC[@]}" up -d api >/dev/null
  echo "$name je sačuvan na serveru i Studio je ponovo pokrenut. U Studiju: Podešavanja → Integracije → Proveri vezu." ;;
google-key)
  # Safe entry: save the key to a file first (cat always exists, so a paste can never spill into the shell),
  # then: bash deploy/studio.sh google-key /root/gk.json   -> validated, stored as one base64 line, file shredded.
  f="${2:?primer: bash deploy/studio.sh google-key /root/gk.json}"
  [ -s "$f" ] || { echo "Fajl $f ne postoji ili je prazan."; exit 1; }
  if ! python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); assert d["private_key"] and d["client_email"]' "$f" 2>/dev/null; then
    echo "Fajl nije ispravan JSON ključ (možda paste nije ceo). Obriši ga: shred -u $f  pa ponovi."; exit 1
  fi
  email=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["client_email"])' "$f")
  setenv GOOGLE_SERVICE_ACCOUNT_JSON "$(base64 -w0 < "$f")"
  shred -u "$f" 2>/dev/null || rm -f "$f"
  "${DC[@]}" up -d api >/dev/null
  echo "Ključ je sačuvan na serveru, a privremeni fajl je obrisan. Servisni nalog: $email" ;;
domain)
  dom="${2:?primer: bash deploy/studio.sh domain studio.cliche.rs}"
  setenv STUDIO_DOMAIN "$dom"; setenv STUDIO_PUBLIC_URL "https://$dom"
  "${DC[@]}" up -d >/dev/null; echo "Adresa je sada https://$dom" ;;
update)
  git fetch -q origin main
  git reset -q --hard origin/main   # .env and data are not tracked by git, so nothing of the server's is lost
  echo "Verzija: $(git log --oneline -1)"
  "${DC[@]}" up -d --build
  wait_api; echo "Ažurirano." ;;
status)
  "${DC[@]}" ps ;;
update-if-new)
  # used by the auto-update timer: deploys only when main has a new commit
  exec 9>/var/lock/cliche-studio-update; flock -n 9 || exit 0
  git fetch -q origin main
  [ "$(git rev-parse HEAD)" = "$(git rev-parse origin/main)" ] && exit 0
  echo "$(date '+%F %T') nova verzija $(git rev-parse --short origin/main)"
  bash "$ROOT/deploy/studio.sh" update ;;
autoupdate)
  case "${2:-on}" in
    on)  printf '*/5 * * * * root cd %s && bash deploy/studio.sh update-if-new >> /var/log/cliche-studio-update.log 2>&1\n' "$ROOT" \
           > /etc/cron.d/cliche-studio-update
         chmod 644 /etc/cron.d/cliche-studio-update
         echo "Automatsko ažuriranje je uključeno: server na svakih 5 min proverava ima li nove verzije i sam je postavlja."
         echo "Isključenje: bash deploy/studio.sh autoupdate off   ·   Dnevnik: tail /var/log/cliche-studio-update.log" ;;
    off) rm -f /etc/cron.d/cliche-studio-update; echo "Automatsko ažuriranje je isključeno." ;;
  esac ;;
errors)
  "${DC[@]}" exec -T api python -c "
from app import db
for r in db.all(\"select created_at, title, body from notifications where level in ('error','warning') order by created_at desc limit 10\"):
    print(r['created_at'].strftime('%d.%m %H:%M'), r['title'], '|', r['body'])
for r in db.all(\"select status, last_error from tasks where last_error is not null and status <> 'done' order by updated_at desc limit 5\"):
    print('zadatak', r['status'], '|', r['last_error'])
" ;;
reset-content)
  "${DC[@]}" exec api python -m app.reset_content ;;
logs)
  "${DC[@]}" logs --tail=80 api n8n caddy ;;
backup)
  "${DC[@]}" exec -T backup sh /backup.sh ;;
*)
  sed -n 2,13p "$0" ;;
esac
