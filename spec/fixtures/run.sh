#!/usr/bin/env bash
# Inside a new network-isolated container; checkout/cache mounts are read-only.
set -euo pipefail
cd /var/www/discourse
if [[ -n ${FIXTURE_CORE_REVISION:-} ]]; then
  echo "Using Discourse core $FIXTURE_CORE_REVISION"
  git -c safe.directory=/fixture-core -C /fixture-core archive "$FIXTURE_CORE_REVISION" | tar -x
  printf '{"git_version":"%s"}\n' "$FIXTURE_CORE_REVISION" > config/git-utils-overrides.json
  export BUNDLE_PATH=/fixture-core/vendor/bundle BUNDLE_FROZEN=true
  cp -a /fixture-core/vendor/{plugin-gems,runtime_node_modules} vendor/
  mkdir -p tmp
  cp -a /fixture-core/tmp/{pretty-text-processor,asset-processor} tmp/
  find . -mindepth 1 -path ./plugins/discourse-merge -prune -o -exec chown -h discourse:discourse {} +
  ln -s /shared/uploads public/uploads
  ln -s /shared/backups public/backups
  # The dev image does not ship web/worker definitions. Use real runsv status
  # for permanently stopped services; no web or worker process is started.
  install -d /etc/service/{pitchfork,sidekiq}
fi
printf '127.0.0.1 %s\n' "$(hostname)" >> /etc/hosts
fixture=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [[ ! -x script/disco ]]; then
  echo "The fixture image must include the target Discourse core with script/disco." >&2
  exit 1
fi
export RAILS_ENV=production DISCOURSE_HOSTNAME=merge.example.test DISCOURSE_DB_HOST=/var/run/postgresql
export DISCOURSE_DISABLE_EMAILS=yes MERGE_FIXTURE=1
export DISCOURSE_REDIS_HOST=127.0.0.1 DISCOURSE_SERVE_STATIC_ASSETS=true
export DISCOURSE_SECRET_KEY_BASE=$(openssl rand -hex 64)
pg_bin=$(pg_config --bindir)
install -d -o postgres -g postgres /tmp/member-review-db /shared/postgres_run
install -d -o discourse -g discourse /shared/uploads/default /shared/log/rails /shared/backups/default /shared/tmp/backups /shared/tmp/restores
sudo -u postgres "$pg_bin/initdb" -D /tmp/member-review-db --auth-local=trust >/dev/null
sudo -u postgres "$pg_bin/pg_ctl" -D /tmp/member-review-db -l /tmp/member-review-db/log -o "-c listen_addresses= -c unix_socket_directories=/var/run/postgresql" -w start >/dev/null
redis-server --bind 127.0.0.1 --dir /tmp --dbfilename fixture-recovery.rdb --daemonize yes
for attempt in {1..30}; do
  if redis-cli ping | grep -qx PONG; then break; fi
  sleep 1
done
redis-cli ping | grep -qx PONG
sudo -u postgres createuser -s discourse
sudo -u postgres createdb -O discourse discourse
sudo -u discourse psql -Xq -v ON_ERROR_STOP=1 discourse -f db/structure.sql >/dev/null
sudo -HEu discourse env BUNDLE_WITH=generic_import bundle exec rake db:migrate db:seed >/dev/null
# Minimal images can omit the optional bot seed; both forums use the same canonical ID.
sudo -HEu discourse psql -Xq -v ON_ERROR_STOP=1 discourse <<'SQL'
INSERT INTO users (id, username, username_lower, trust_level, created_at, updated_at)
VALUES (-2, 'discobot', 'discobot', 4, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
ON CONFLICT (id) DO NOTHING;
SQL
sudo -u postgres createdb -T discourse -O discourse fixture_source
# Supervise the web/worker services in the stopped state used for a real apply.
for service in /etc/service/{unicorn,pitchfork,sidekiq}; do
  if [[ -d "$service" ]]; then
    touch "$service/down"
    runsv "$service" &
    for attempt in {1..50}; do
      if sv status "$service" | grep -q '^down:'; then break; fi
      sleep 0.1
    done
    chgrp discourse "$service/supervise" "$service/supervise/status" "$service/supervise/ok"
    chmod g+x "$service/supervise"
    chmod g+r "$service/supervise/status"
    chmod g+w "$service/supervise/ok"
  fi
done
bash "$fixture/project.sh"
sudo -u discourse pg_dump -Fc discourse >/tmp/member-review.dump
sudo -u postgres createdb -O discourse fixture_restored
sudo -u discourse pg_restore --single-transaction -d fixture_restored /tmp/member-review.dump
sudo -HEu discourse env BUNDLE_WITH=generic_import DISCOURSE_DB_NAME=fixture_restored FIXTURE_STAGE=verify bundle exec rails runner "$fixture/member_review.rb"

# Exercise actual image responses and the readiness endpoint on the restored database.
sudo -HEu discourse env BUNDLE_WITH=generic_import DISCOURSE_DB_NAME=fixture_restored bundle exec pitchfork -l 127.0.0.1:8391 > /tmp/fixture-web.log 2>&1 &
web_pid=$!
trap 'kill "$web_pid" 2>/dev/null || true' EXIT
request=(curl --silent --fail --max-time 10 --header "Host: merge.example.test")
for attempt in {1..60}; do
  if "${request[@]}" http://127.0.0.1:8391/srv/status > /dev/null; then break; fi
  if ! kill -0 "$web_pid" 2>/dev/null; then cat /tmp/fixture-web.log; exit 1; fi
  sleep 1
done
"${request[@]}" http://127.0.0.1:8391/srv/status > /dev/null
while IFS= read -r image; do
  "${request[@]}" "http://127.0.0.1:8391$image" > /tmp/fixture-avatar.png
  if cmp -s /tmp/fixture-avatar.png public/images/avatar.png; then echo "Unexpected blank avatar" >&2; exit 1; fi
  sudo -HEu discourse env BUNDLE_WITH=generic_import bundle exec ruby -rfastimage -e '
    abort "Invalid avatar response" unless FastImage.size(ARGV.fetch(0)) == [50, 50]
  ' /tmp/fixture-avatar.png
done < /tmp/fixture-image-paths
echo "PostgreSQL restore verified member data, readiness, and both avatar responses."

sudo -HEu discourse env BUNDLE_WITH=generic_import DISCOURSE_DB_NAME=fixture_source bundle exec rails runner "$fixture/media_review.rb"
echo "Synthetic media review assertions passed."

# SQL-only handoff: the dump retains URLs, and the two object prefixes supply the bytes.
hosted=/tmp/fixture-hosted
mkdir -p "$hosted"/{incoming,retained}
cp public/images/avatar.png "$hosted/incoming/photo.png"
cp public/images/default-favicon.png "$hosted/retained/photo.png"
python3 -m http.server 8392 --bind 127.0.0.1 --directory "$hosted" >/tmp/fixture-hosted.log 2>&1 &
object_pid=$!
trap 'kill "$web_pid" "$object_pid" 2>/dev/null || true' EXIT
for site in incoming retained; do
  media="$hosted/$site/photo.png"
  sha=$(sha1sum "$media" | cut -d" " -f1)
  sudo -u discourse psql -Xq -v ON_ERROR_STOP=1 -v site="$site" -v sha="$sha" -v size="$(stat -c %s "$media")" fixture_restored <<'SQL'
WITH attachment AS (
  INSERT INTO uploads (user_id, original_filename, filesize, sha1, extension, url, created_at, updated_at)
  VALUES (-1, 'fixture-' || :'site', :'size', :'sha', 'png', 'http://127.0.0.1:8392/' || :'site' || '/photo.png', now(), now())
  RETURNING id
)
INSERT INTO upload_references (upload_id,target_id,target_type,created_at,updated_at)
SELECT attachment.id,p.id,'Post',now(),now() FROM attachment,posts p
JOIN topics t ON t.id=p.topic_id WHERE t.title='Member review fixture' AND p.post_number=1;
SQL
done
sudo -HEu discourse env BUNDLE_WITH=generic_import DISCOURSE_DB_NAME=fixture_restored DISCOURSE_BACKUP_LOCATION=local \
  bundle exec ruby script/discourse backup --sql-only > /tmp/fixture-backup.log
backup=$(sed -n 's/^Output file is in: //p' /tmp/fixture-backup.log)
test -f "$backup" && [[ "$backup" == *.sql.gz ]]
printf "SQL-only backup: "; sha256sum "$backup"
handoff=/tmp/fixture-redirect-handoff
install -d -m 0700 "$handoff"
cp "$backup" "$handoff/"
plugins/discourse-merge/docker/merge-env redirect-handoff \
  --project /tmp/member-review-project --backup "$handoff/$(basename "$backup")"
(
  cd "$handoff"/redirects-*
  sha256sum --quiet -c SHA256SUMS
  post=$(python3 -c 'import json; print(json.load(open("/tmp/fixture-source-reply.json"))[1])')
  python3 resolve.py "https://merge.example.test/p/$post/55" --destination https://restore.example.test > /tmp/fixture-short-post-location
)
sudo -u postgres createdb -T discourse -O discourse fixture_handoff
restore_cli=(sudo -HEu discourse env BUNDLE_WITH=generic_import DISCOURSE_DB_NAME=fixture_handoff DISCOURSE_BACKUP_LOCATION=local bundle exec ruby script/discourse)
"${restore_cli[@]}" enable_restore
if ! timeout 90 "${restore_cli[@]}" restore --location local "$(basename "$backup")" >/tmp/fixture-restore.log 2>&1; then
  tail -40 /tmp/fixture-restore.log >&2
  exit 1
fi
for site in incoming retained; do
  url=$(sudo -u discourse psql -XAt fixture_handoff -c "SELECT u.url FROM uploads u JOIN upload_references r ON r.upload_id=u.id AND r.target_type='Post' JOIN posts p ON p.id=r.target_id WHERE u.original_filename='fixture-$site'")
  curl --silent --show-error --fail "$url" | cmp - "$hosted/$site/photo.png"
done
sudo -HEu discourse env BUNDLE_WITH=generic_import DISCOURSE_DB_NAME=fixture_handoff bundle exec rails runner '
  topic, = JSON.parse(File.read("/tmp/fixture-source-reply.json"))
  reply = Post.find_by!(raw: "Reply fixture")
  forwarded = URI(File.read("/tmp/fixture-short-post-location").strip)
  raise "Old short link lost its mapped reply" unless forwarded.host == "restore.example.test" && forwarded.path == "/fixture/t/#{topic}/7"
  [forwarded.path, "/fixture/t/stale/#{topic}/7"].each do |url|
    raise "SQL-only restore lost #{url}" unless Permalink.find_by_url(url)&.post_id == reply.id
  end
'
echo "SQL-only restore verified both hosted media prefixes."
