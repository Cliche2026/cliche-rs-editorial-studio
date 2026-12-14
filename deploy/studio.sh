#!/usr/bin/env bash
# Cliché Editorial Studio: server management. Run from the repository folder as root on the VPS.
#   bash deploy/studio.sh install            first install: Docker, firewall, secrets, start, n8n workflows, owner account
#   bash deploy/studio.sh owner              create the owner account or reset its password (typed hidden)
#   bash deploy/studio.sh secret NAME        enter one integration key, typed hidden (e.g. CANVA_CLIENT_ID)
#   bash deploy/studio.sh google-key FILE    store a Google service-account JSON key from a file (file is shredded)
#   bash deploy/studio.sh domain NAME        change the Studio domain (e.g. studio.cliche.rs)
#   bash deploy/studio.sh update             install the newest approved version (tag v...) and restart
#   bash deploy/studio.sh autoupdate on|off  every 5 min: install automatically when a new version is APPROVED
#   bash deploy/studio.sh secure             once: own database users (no superuser) and n8n without access to keys
#   bash deploy/studio.sh reset-content      empty test articles/topics/visuals/approvals (asks to type OBRIŠI)
#   bash deploy/studio.sh status | connections | logs | errors | backup | n8n-reload
#   bash deploy/studio.sh poreklo [dana]    ko je pokrenuo svaki paket u Odobravanju (samo čita)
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

ALLOWED_SECRETS="OPENAI_API_KEY ANTHROPIC_API_KEY WP_USERNAME WP_APP_PASSWORD META_PAGE_TOKEN TIKTOK_CLIENT_KEY TIKTOK_CLIENT_SECRET CANVA_CLIENT_ID CANVA_CLIENT_SECRET GOOGLE_SERVICE_ACCOUNT_JSON GOOGLE_OAUTH_CLIENT_ID GOOGLE_OAUTH_CLIENT_SECRET TELEGRAM_BOT_TOKEN TELEGRAM_CHAT_ID PEXELS_API_KEY PIXABAY_API_KEY LNKBIO_CLIENT_ID LNKBIO_CLIENT_SECRET"

wait_api() {
  for _ in $(seq 1 60); do
    if "${DC[@]}" exec -T api python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/api/health')" >/dev/null 2>&1; then return 0; fi
    sleep 3
  done
  echo "Studio se nije pokrenuo. Pošalji izlaz komande: bash deploy/studio.sh logs"; exit 1
}

# Only an approved version is installed: a tag vYYYY.MM.DD-N is made on main after the owner's OK; plain pushes to
# main are never deployed by themselves (review 2, finding 10).
release_ref() {
  local t
  t=$(git ls-remote --tags --refs origin 'v*' 2>/dev/null | awk '{print $2}' | sed 's|refs/tags/||' | sort -V | tail -1)
  [ -n "$t" ] || { echo ""; return; }
  git fetch -q origin "refs/tags/$t:refs/tags/$t" 2>/dev/null || git fetch -q --tags origin
  echo "$t"
}

publishing_now() {  # publications that were sent to a channel and have not reported back yet
  "${DC[@]}" exec -T api python -c "from app import db; print(db.val(\"select count(*) from publication_jobs where state in ('claimed','submitted')\"))" 2>/dev/null | tail -1 || echo 0
}

wait_publishing() {  # never restart in the middle of a publication (it would end as "unknown outcome")
  local n
  for i in $(seq 1 60); do
    n=$(publishing_now)
    [ "${n:-0}" = "0" ] && return 0
    [ "$i" = 1 ] && echo "Čekam da se završi objava u toku ($n)..."
    sleep 10
  done
  echo "Objava i dalje traje posle 10 min; nastavljam (proverićete je dugmetom „Proveri na kanalu“)."
}

import_credential() {  # n8n stores it encrypted; the workflows use it instead of reading the environment
  local f=/tmp/studio-cred.json
  printf '[{"id":"clicheStudioCred","name":"Cliché Studio API","type":"httpHeaderAuth","data":{"name":"Authorization","value":"Bearer %s"}}]' \
    "$(getenv STUDIO_SERVICE_TOKEN)" | "${DC[@]}" exec -T n8n sh -c "umask 077; cat > $f"
  "${DC[@]}" exec -T n8n sh -c "n8n import:credentials --input=$f >/dev/null; rm -f $f"
}

import_workflows() {
  say "Učitavam n8n tokove (dispečer, proizvodnja, objavljivanje, budžet...)"
  for _ in $(seq 1 40); do "${DC[@]}" exec -T n8n n8n --version >/dev/null 2>&1 && break; sleep 3; done
  import_credential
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

  bash "$ROOT/deploy/studio.sh" secure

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
  ref="${2:-}"   # optional: a specific tag (e.g. to go back to an earlier version)
  if [ -n "$ref" ]; then git fetch -q origin "refs/tags/$ref:refs/tags/$ref"; else ref="$(release_ref)"; fi
  [ -n "$ref" ] || { echo "Nema odobrene verzije (nijedan tag v...). Ništa nije promenjeno."; exit 0; }
  wait_publishing
  git reset -q --hard "$ref"   # .env and data are not tracked by git, so nothing of the server's is lost
  echo "Verzija: $(git log --oneline -1)"
  "${DC[@]}" up -d --build
  wait_api
  import_workflows             # workflows change with the code: reload them every time
  echo "Ažurirano." ;;
status)
  "${DC[@]}" ps ;;
connections|veze)
  # what each connection looks like right now: no secret values are printed, only names, dates and states
  echo "Verzija: $(git describe --tags --always 2>/dev/null) | $(git log --oneline -1)"
  "${DC[@]}" exec -T api python -c "
import os, time
from app import db
from app.adapters.base import secrets_dir
for r in db.all(\"select key, mode::text, status, last_error, last_check_at from integrations order by key\"):
    t = r['last_check_at'].strftime('%d.%m %H:%M') if r['last_check_at'] else '-'
    print(f\"{r['key']:12} {r['mode']:5} {r['status'] or '-':20} {t}  {(r['last_error'] or '')[:90]}\")
d = secrets_dir()
print('Sačuvane prijave (', d, '):')
for n in sorted(os.listdir(d)) if d.exists() else []:
    if not n.startswith('.'):
        print('  ', n, time.strftime('%d.%m %H:%M', time.localtime(os.path.getmtime(d / n))))
r = db.one(\"select count(*) n, max(started_at) last from workflow_executions where started_at > now() - interval '24 hours'\")
print('n8n pozivi u 24h:', r['n'], 'poslednji:', r['last'])
"
  if [ "$("${DC[@]}" exec -T db psql -U studio -d n8n -tAc "select count(*) from credentials_entity where id = 'clicheStudioCred'" 2>/dev/null | tr -d '[:space:]')" = "1" ]; then
    echo "n8n pristup Studiju: postoji"
  else
    echo "n8n pristup Studiju: NEDOSTAJE -> pokreni: bash deploy/studio.sh n8n-reload"
  fi ;;
n8n-reload)
  import_workflows
  echo "n8n tokovi i pristup Studiju su ponovo učitani." ;;
update-if-new)
  # used by the auto-update timer: installs only a newer APPROVED version (tag), and only while nothing is publishing
  exec 9>/var/lock/cliche-studio-update; flock -n 9 || exit 0
  ref="$(release_ref)"
  [ -n "$ref" ] || exit 0
  [ "$(git rev-parse HEAD)" = "$(git rev-parse "$ref^{commit}")" ] && exit 0
  [ "$(publishing_now)" = "0" ] || { echo "$(date '+%F %T') $ref čeka: objava je u toku"; exit 0; }
  echo "$(date '+%F %T') nova odobrena verzija $ref"
  bash "$ROOT/deploy/studio.sh" update ;;
autoupdate)
  case "${2:-on}" in
    on)  printf '*/5 * * * * root cd %s && bash deploy/studio.sh update-if-new >> /var/log/cliche-studio-update.log 2>&1\n' "$ROOT" \
           > /etc/cron.d/cliche-studio-update
         chmod 644 /etc/cron.d/cliche-studio-update
         echo "Automatsko ažuriranje je uključeno: na svakih 5 min server postavlja novu ODOBRENU verziju (tag v...), samo kad nijedna objava nije u toku."
         echo "Isključenje: bash deploy/studio.sh autoupdate off   ·   Dnevnik: tail /var/log/cliche-studio-update.log" ;;
    off) rm -f /etc/cron.d/cliche-studio-update; echo "Automatsko ažuriranje je isključeno." ;;
  esac ;;
errors)
  if [ -n "${2:-}" ]; then   # `studio.sh errors <šifra>`: the full server log entry for an error id shown in the dashboard
    "${DC[@]}" logs --no-color --since 168h api 2>&1 | grep -F -A 40 "[$2]" | head -60 || echo "Šifra $2 nije nađena u logu (poslednjih 7 dana)."
    exit 0
  fi
  "${DC[@]}" exec -T api python -c "
from app import db
for r in db.all(\"select created_at, title, body from notifications where level in ('error','warning') order by created_at desc limit 10\"):
    print(r['created_at'].strftime('%d.%m %H:%M'), r['title'], '|', r['body'])
for r in db.all(\"select status, last_error from tasks where last_error is not null and status <> 'done' order by updated_at desc limit 5\"):
    print('zadatak', r['status'], '|', r['last_error'])
" ;;
poreklo)
  "${DC[@]}" exec -T api python -m app.origin_report "${2:-4}" ;;
reset-content)
  # needs the database owner (TRUNCATE): a one-off container with the owner login, not the running API
  "${DC[@]}" run --rm migrate python -m app.reset_content ;;
secure|secure-db)
  # Review 2, finding 9: the API and n8n stop using the superuser, and n8n stops seeing keys. Idempotent.
  [ "$(id -u)" = 0 ] || { echo "Pokreni kao root."; exit 1; }
  for k in STUDIO_APP_DB_PASSWORD N8N_DB_PASSWORD; do [ -n "$(getenv $k)" ] || setenv "$k" "$(rand)"; done
  say "1/3 Pravim korisnike baze: studio_app (Studio) i n8n_db (samo n8n baza)"
  "${DC[@]}" exec -T db psql -q -v ON_ERROR_STOP=1 -U studio -d studio \
      -v app_pw="$(getenv STUDIO_APP_DB_PASSWORD)" -v n8n_pw="$(getenv N8N_DB_PASSWORD)" <<'SQL'
select format('create role studio_app login') where not exists (select 1 from pg_roles where rolname = 'studio_app') \gexec
select format('create role n8n_db login') where not exists (select 1 from pg_roles where rolname = 'n8n_db') \gexec
alter role studio_app with login nosuperuser nocreatedb nocreaterole noreplication bypassrls password :'app_pw';
alter role n8n_db with login nosuperuser nocreatedb nocreaterole noreplication nobypassrls password :'n8n_pw';
revoke connect on database studio from public;
revoke connect on database n8n from public;
grant connect on database n8n to n8n_db;
alter database n8n owner to n8n_db;
\c n8n
do $$ declare r record; begin
  for r in select format('alter table %I.%I owner to n8n_db', schemaname, tablename) q from pg_tables where schemaname = 'public' loop execute r.q; end loop;
  for r in select format('alter sequence %I.%I owner to n8n_db', sequence_schema, sequence_name) q from information_schema.sequences where sequence_schema = 'public' loop execute r.q; end loop;
  for r in select format('alter view %I.%I owner to n8n_db', schemaname, viewname) q from pg_views where schemaname = 'public' loop execute r.q; end loop;
end $$;
alter schema public owner to n8n_db;
SQL
  setenv STUDIO_APP_DB_USER studio_app; setenv N8N_DB_USER n8n_db
  setenv N8N_BLOCK_ENV_ACCESS true; setenv N8N_ALLOW_BUILTIN ""; setenv N8N_SERVICE_TOKEN_ENV ""
  say "2/3 Dodeljujem prava i ponovo pokrećem Studio i n8n sa novim korisnicima"
  "${DC[@]}" up -d
  wait_api
  import_workflows
  say "3/3 Provera"
  "${DC[@]}" exec -T api python -c "
from app import db
u = db.one('select current_user u, (select rolsuper from pg_roles where rolname = current_user) s')
print('Studio radi kao', u['u'], '(superuser)' if u['s'] else '(bez superuser prava)')
assert not u['s']
" && echo "Gotovo. Studio i n8n više ne koriste glavnog korisnika baze, a n8n ne vidi ključeve." ;;
logs)
  "${DC[@]}" logs --tail=80 api n8n caddy ;;
backup)
  "${DC[@]}" exec -T backup sh /backup.sh ;;
*)
  sed -n 2,13p "$0" ;;
esac
