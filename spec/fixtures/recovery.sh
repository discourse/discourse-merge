# Sourced by project.sh after plan review, before the successful apply.
rehearse_recovery() {
  local snapshot=/tmp/fixture-recovery
  mkdir -m 0700 "$snapshot"
  cp -a "$project" /shared/uploads/default "$snapshot/"
  sudo -u discourse pg_dump -Fc discourse > "$snapshot/destination.dump"
  test "$(redis-cli --raw SAVE)" = OK
  cp /tmp/fixture-recovery.rdb "$snapshot/redis.rdb"

  local -a sql=(sudo -u discourse psql -XqAt -v ON_ERROR_STOP=1 discourse)
  local merged="SELECT count(*) FROM users WHERE username_lower='unrelated_2'"
  local reply="SELECT count(*) FROM posts WHERE raw='Reply fixture'"
  test "$("${sql[@]}" -c "$merged")" = 0
  # Reject the synthetic topic after copy_users has committed the new account.
  "${sql[@]}" -c "ALTER TABLE topics ADD CONSTRAINT fixture_reject_topic CHECK (title <> 'Member review fixture')"
  local rc=0
  cli apply --plan-sha256 "$reviewed" > "$snapshot/failed-apply.log" 2>&1 || rc=$?
  test "$rc" -eq 1 && grep -q fixture_reject_topic "$snapshot/failed-apply.log" || {
    cat "$snapshot/failed-apply.log" >&2; return 1;
  }
  python3 - "$project/active-run.json" "$reviewed" <<'PY'
import json
import sys

with open(sys.argv[1]) as f:
    state = json.load(f)
assert state['status'] == 'failed' and state['mutation_started'] is True, state
assert state['plan_sha256'] == sys.argv[2], state
assert state['last_stage'] == 'topics and posts' and 'fixture_reject_topic' in state['error'], state
PY
  test "$("${sql[@]}" -c "$merged")" = 1
  test "$("${sql[@]}" -c "$reply")" = 0
  rc=0
  cli apply --plan-sha256 "$reviewed" > "$snapshot/blocked-retry.log" 2>&1 || rc=$?
  test "$rc" -eq 1 && grep -q 'This project already has an active run' "$snapshot/blocked-retry.log" || {
    cat "$snapshot/blocked-retry.log" >&2; return 1;
  }
  echo 'Recovery fault: apply exited 1 at topics and posts after creating one account; retry exited 1 (active run).'

  sudo -u postgres dropdb discourse
  sudo -u postgres createdb -O discourse discourse
  sudo -u discourse pg_restore --single-transaction -d discourse < "$snapshot/destination.dump"
  mv "$project" "$snapshot/failed-project"
  cp -a "$snapshot/member-review-project" "$project"
  mv /shared/uploads/default "$snapshot/failed-uploads"
  cp -a "$snapshot/default" /shared/uploads/default
  redis-cli shutdown nosave
  cp "$snapshot/redis.rdb" /tmp/fixture-recovery.rdb
  redis-server --bind 127.0.0.1 --dir /tmp --dbfilename fixture-recovery.rdb --daemonize yes
  redis-cli --raw ping | grep -qx PONG
  test ! -e "$project/active-run.json"
  test "$(sha256sum "$project/plan.json" | cut -d' ' -f1)" = "$reviewed"
  test "$("${sql[@]}" -c "$merged")" = 0
  test "$("${sql[@]}" -c "$reply")" = 0
  rc=0
  cli apply --plan-sha256 "$reviewed" > "$snapshot/stale-apply.log" 2>&1 || rc=$?
  test "$rc" -eq 1 && grep -q 'Plan inputs or database evidence changed' "$snapshot/stale-apply.log" || {
    cat "$snapshot/stale-apply.log" >&2; return 1;
  }
  test ! -e "$project/active-run.json"
  echo 'Recovery restored the baseline; the old plan was rejected after logical restore changed the database identity.'
}
