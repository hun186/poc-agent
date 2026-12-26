#!/usr/bin/env bash
set -euo pipefail
# 
# Unified SRA runtime supervisor. Normal runtime logs are capped at 10 MB;
# the port-kill audit is permanent and is never truncated here.
BASE_DIR="${BASE_DIR:-/mntCZJ/TopicClassification/poc-agent}"
PORT="${PORT:-9002}"
export ES_STARTUP_MAPPING_CHECK="${ES_STARTUP_MAPPING_CHECK:-1}"
# Explicit shell-only opt-in: preserve the existing Uvicorn HTTP launcher
# unless the operator selects the single-process handoff-capable launcher.
SRAF_HANDOFF_SUPERVISED_LAUNCH="${SRAF_HANDOFF_SUPERVISED_LAUNCH:-0}"
case "$SRAF_HANDOFF_SUPERVISED_LAUNCH" in
  0|1) ;;
  *) echo "[run_sra_api] Invalid SRAF_HANDOFF_SUPERVISED_LAUNCH (expected 0 or 1)." >&2; exit 2 ;;
esac
MAX_SIZE_KB=$((10 * 1024))
MAX_SIZE=$((MAX_SIZE_KB * 1024))
API_LOG="${API_LOG:-SRA-API_output.txt}"
SCHEDULE_LOG="${SCHEDULE_LOG:-SRA-ScheduleWorker_output.txt}"
HANDOFF_LOG="${HANDOFF_LOG:-SRA-HandoffWorker_output.txt}"
KILL_AUDIT_LOG="${KILL_AUDIT_LOG:-SRA-API_kill_audit.log}"
LOCK_FILE="${LOCK_FILE:-$BASE_DIR/.run_sra_api.lock}"
LAUNCHER_IDENTITY_FILE="${LAUNCHER_IDENTITY_FILE:-$BASE_DIR/.run_sra_api_launcher.identity}"
TAKEOVER_LOCK_FILE="${TAKEOVER_LOCK_FILE:-$BASE_DIR/.run_sra_api_takeover.lock}"
SHUTDOWN_TIMEOUT_SECONDS="${SHUTDOWN_TIMEOUT_SECONDS:-10}"
PORT_RELEASE_TIMEOUT_SECONDS="${PORT_RELEASE_TIMEOUT_SECONDS:-10}"
API_IDENTITY_FILE="${API_IDENTITY_FILE:-$BASE_DIR/.run_sra_api_api.identity}"
SCHEDULE_IDENTITY_FILE="${SCHEDULE_IDENTITY_FILE:-$BASE_DIR/.run_sra_api_schedule.identity}"
HANDOFF_IDENTITY_FILE="${HANDOFF_IDENTITY_FILE:-$BASE_DIR/.run_sra_api_handoff.identity}"
HANDOFF_STATE_FILE=""
REQUIREMENT_RUNTIME_DIR=""
export SRAF_MANAGED_REQUIREMENT_RUNTIME=""
export SRAF_REQUIREMENT_LAUNCHER_PID="$$"
API_READINESS_TIMEOUT_SECONDS="${API_READINESS_TIMEOUT_SECONDS:-90}"
LAUNCHER_UID="$(id -u)"
RUNTIME_HOSTNAME="$(hostname)"
INVOCATION_START_TIME="$(awk '{print $22}' "/proc/$$/stat")"
# Clock for a future restart's diagnostic audit only. No readiness decisions
# depend on this clock, and neither endpoint nor credentials are logged.
startup_clock_ms() {
  # /proc/uptime is monotonic across wall-clock/NTP adjustments.
  # Linux provides centisecond precision, sufficient for startup diagnosis.
  local uptime seconds centiseconds
  IFS=' ' read -r uptime _ < /proc/uptime || { printf 'unavailable'; return 0; }
  if [[ "$uptime" =~ ^([0-9]{1,12})\.([0-9]{2})$ ]]; then
    seconds="${BASH_REMATCH[1]}"
    centiseconds="${BASH_REMATCH[2]}"
    printf '%s' "$((10#$seconds * 1000 + 10#$centiseconds * 10))"
  else
    printf 'unavailable'
  fi
}
STARTUP_CLOCK_MS="$(startup_clock_ms)"

cd "$BASE_DIR"

# Opening read/write is deliberately non-truncating: a restart contender must not
# destroy the current owner's evidence before it has proved lock ownership.
exec 9<>"$LOCK_FILE"
exec 8<>"$TAKEOVER_LOCK_FILE"

audit() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*" >> "$KILL_AUDIT_LOG"
}

startup_elapsed_ms() {
  # Keep timing independent of wall-clock changes; invalid clocks only affect logs.
  local now
  now="$(startup_clock_ms)"
  if [[ "$now" =~ ^[0-9]{1,15}$ && "$1" =~ ^[0-9]{1,15}$ ]] && [ "$now" -ge "$1" ]; then
    printf '%s' "$((now - $1))"
  else
    printf 'unavailable'
  fi
}

process_start_time() {
  local pid="$1"
  [[ "$pid" =~ ^[0-9]{1,7}$ ]] || return 1
  # /proc/<pid>/stat field 2 (comm) is parenthesized and may contain spaces.
  # Strip through the LAST ') ' before counting from field 3 (state).
  # Field 22 (starttime) is the 20th field of the remainder.
  awk '{
    suffix = $0
    if (!sub(/^.*[)] /, "", suffix)) exit 1
    n = split(suffix, fields, /[[:space:]]+/)
    if (n < 20 || fields[20] !~ /^[0-9]+$/) exit 1
    print fields[20]
  }' "/proc/$pid/stat" 2>/dev/null
}

process_is_live() {
  local pid="$1" state
  kill -0 "$pid" 2>/dev/null || return 1
  state="$(awk '/^State:/{print $2; exit}' "/proc/$pid/status" 2>/dev/null || true)"
  [[ -n "$state" && "$state" != Z && "$state" != X ]]
}

process_effective_uid() {
  awk '/^Uid:/{print $3; exit}' "/proc/$1/status" 2>/dev/null || true
}

launcher_cmdline_matches() {
  local pid="$1" resolved=""; local -a args=()
  mapfile -d '' -t args < "/proc/$pid/cmdline" 2>/dev/null || return 1
  [ "${#args[@]}" -ge 2 ] && [ "${args[0]##*/}" = bash ] || return 1
  if [[ "${args[1]}" = /* ]]; then resolved="$(readlink -f "${args[1]}" 2>/dev/null || true)"
  else resolved="$(readlink -f "/proc/$pid/cwd/${args[1]}" 2>/dev/null || true)"; fi
  [ "$resolved" = "$(readlink -f "$0")" ]
}

read_launcher_identity() {
  local key value count=0 record_pid="" record_start="" record_uid="" record_cwd="" record_path=""
  [ -f "$LAUNCHER_IDENTITY_FILE" ] && [ ! -L "$LAUNCHER_IDENTITY_FILE" ] || return 1
  [ "$(stat -c%u "$LAUNCHER_IDENTITY_FILE" 2>/dev/null || true)" = "$LAUNCHER_UID" ] || return 1
  [ "$(stat -c%a "$LAUNCHER_IDENTITY_FILE" 2>/dev/null || true)" = 600 ] || return 1
  while IFS='=' read -r key value; do
    count=$((count + 1)); case "$key" in
      pid) record_pid="$value";; process_start_time) record_start="$value";;
      effective_uid) record_uid="$value";; cwd) record_cwd="$value";; launcher_path) record_path="$value";;
      *) return 1;;
    esac
  done < "$LAUNCHER_IDENTITY_FILE"
  [ "$count" -eq 5 ] && [[ "$record_pid" =~ ^[0-9]+$ ]] && [[ "$record_start" =~ ^[0-9]+$ ]] || return 1
  [ "$record_uid" = "$LAUNCHER_UID" ] && [ "$record_cwd" = "$(readlink -f "$BASE_DIR")" ] || return 1
  [ "$record_path" = "$(readlink -f "$0")" ] || return 1
  LAUNCHER_RECORD_PID="$record_pid"; LAUNCHER_RECORD_START="$record_start"
}

launcher_process_matches() {
  local pid="$1" start="$2"
  process_is_live "$pid" && [ "$(process_start_time "$pid")" = "$start" ] &&
    [ "$(process_effective_uid "$pid")" = "$LAUNCHER_UID" ] &&
    [ "$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)" = "$(readlink -f "$BASE_DIR")" ] &&
    launcher_cmdline_matches "$pid"
}

write_launcher_identity() {
  local start tmp
  start="$(process_start_time "$$")"; [ -n "$start" ] || return 1
  tmp="${LAUNCHER_IDENTITY_FILE}.tmp.$$"
  (umask 077; printf 'pid=%s\nprocess_start_time=%s\neffective_uid=%s\ncwd=%s\nlauncher_path=%s\n' \
    "$$" "$start" "$LAUNCHER_UID" "$(readlink -f "$BASE_DIR")" "$(readlink -f "$0")" > "$tmp")
  mv -f "$tmp" "$LAUNCHER_IDENTITY_FILE"
  OWNED_LAUNCHER_START="$start"
}

remove_owned_launcher_identity() {
  local pid="" start=""
  [ -n "${OWNED_LAUNCHER_START:-}" ] || return 0
  if read_launcher_identity; then pid="$LAUNCHER_RECORD_PID"; start="$LAUNCHER_RECORD_START"; fi
  [ "$pid" = "$$" ] && [ "$start" = "$OWNED_LAUNCHER_START" ] && rm -f "$LAUNCHER_IDENTITY_FILE"
}

pid_is_listener() {
  local expected="$1" pid
  while IFS= read -r pid; do
    [ "$pid" = "$expected" ] && return 0
  done < <(port_pids)
  return 1
}

import_handoff_state() {
  local key value count=0 version=""
  declare -A seen=() values=()
  [ -f "$HANDOFF_STATE_FILE" ] && [ ! -L "$HANDOFF_STATE_FILE" ] || return 1
  [ "$(stat -c%u "$HANDOFF_STATE_FILE" 2>/dev/null || true)" = "$LAUNCHER_UID" ] || return 1
  [ "$(stat -c%a "$HANDOFF_STATE_FILE" 2>/dev/null || true)" = 600 ] || return 1
  while IFS='=' read -r key value; do
    [ -n "$key" ] && [ -z "${seen[$key]:-}" ] || return 1
    case "$key" in
      SRA_BOOTSTRAP_STATE_VERSION) version="$value" ;;
      SRA_BOOTSTRAP_HANDOFF_KEY_ID) : ;;
      REQUIREMENT_HANDOFF_API_BASE_URL|REQUIREMENT_HANDOFF_ALLOW_INSECURE_LOCALHOST|REQUIREMENT_HANDOFF_LOGICAL_PRINCIPAL|REQUIREMENT_HANDOFF_OUTPUT_ROOT|REQUIREMENT_HANDOFF_CREDENTIAL_ENV|REQUIREMENT_HANDOFF_CREDENTIAL)
        values["$key"]="$value" ;;
      *) return 1 ;;
    esac
    seen[$key]=1; count=$((count + 1))
  done < "$HANDOFF_STATE_FILE"
  [ "$count" -eq 8 ] && [ "$version" = 1 ] || return 1
  for key in "${!values[@]}"; do
    printf -v "$key" '%s' "${values[$key]}"
    export "$key"
  done
}

worker_identity_file() {
  case "$1" in schedule) printf '%s' "$SCHEDULE_IDENTITY_FILE";; handoff) printf '%s' "$HANDOFF_IDENTITY_FILE";; *) return 1;; esac
}

worker_process_matches() {
  local role="$1" pid="$2" start="$3" cmd cwd expected
  process_is_live "$pid" || return 1
  [ "$(process_start_time "$pid")" = "$start" ] || return 1
  [ "$(process_effective_uid "$pid")" = "$LAUNCHER_UID" ] || return 1
  cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
  [ "$cwd" = "$(readlink -f "$BASE_DIR")" ] || return 1
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
  expected="$role-worker"
  [[ "$cmd" == *"requirement_scheduler.cli"* && "$cmd" == *"$expected"* ]]
}

reclaim_worker() {
  local role="$1" file key value record_role="" pid="" start="" count=0 deadline
  file="$(worker_identity_file "$role")"
  [ -e "$file" ] || return 0
  [ -f "$file" ] && [ ! -L "$file" ] && [ "$(stat -c%u "$file" 2>/dev/null || true)" = "$LAUNCHER_UID" ] || {
    echo "[run_sra_api] Invalid $role worker identity record; no signal sent." >&2; return 1; }
  while IFS='=' read -r key value; do
    count=$((count + 1)); case "$key" in role) record_role="$value";; pid) pid="$value";; process_start_time) start="$value";; *) return 1;; esac
  done < "$file"
  [ "$count" -eq 3 ] && [ "$record_role" = "$role" ] && [[ "$pid" =~ ^[0-9]+$ ]] && [[ "$start" =~ ^[0-9]+$ ]] || return 1
  if ! process_is_live "$pid"; then rm -f "$file"; return 0; fi
  worker_process_matches "$role" "$pid" "$start" || {
    echo "[run_sra_api] Recorded $role worker is live but unverified; no signal sent." >&2; return 1; }
  audit "Sending SIGTERM to verified stale $role worker PID=$pid start=$start"
  kill -TERM "$pid" || { ! process_is_live "$pid" || return 1; }
  deadline=$((SECONDS + SHUTDOWN_TIMEOUT_SECONDS))
  while [ "$SECONDS" -lt "$deadline" ] && process_is_live "$pid"; do sleep 0.1; done
  if process_is_live "$pid"; then
    worker_process_matches "$role" "$pid" "$start" || return 1
    audit "Sending SIGKILL to verified stale $role worker PID=$pid start=$start"
    kill -KILL "$pid" || { ! process_is_live "$pid" || return 1; }
    deadline=$((SECONDS + SHUTDOWN_TIMEOUT_SECONDS))
    while [ "$SECONDS" -lt "$deadline" ] && process_is_live "$pid"; do sleep 0.1; done
    ! process_is_live "$pid" || return 1
  fi
  rm -f "$file"
}

write_worker_identity() {
  local role="$1" pid="$2" file start tmp
  file="$(worker_identity_file "$role")"; start="$(process_start_time "$pid")"; [ -n "$start" ] || return 1
  tmp="${file}.tmp.$$"; (umask 077; printf 'role=%s\npid=%s\nprocess_start_time=%s\n' "$role" "$pid" "$start" > "$tmp") || return 1
  mv -f "$tmp" "$file"
}

identity_record_matches() {
  local pid="$1" start="$2" key value record_pid="" record_start="" record_port="" count=0
  [ -f "$API_IDENTITY_FILE" ] && [ ! -L "$API_IDENTITY_FILE" ] || return 1
  [ "$(stat -c%u "$API_IDENTITY_FILE" 2>/dev/null || true)" = "$LAUNCHER_UID" ] || return 1
  while IFS='=' read -r key value; do
    count=$((count + 1))
    case "$key" in
      api_pid) record_pid="$value" ;;
      api_start_time) record_start="$value" ;;
      port) record_port="$value" ;;
      *) return 1 ;;
    esac
  done < "$API_IDENTITY_FILE"
  [ "$count" -eq 3 ] && [ "$record_pid" = "$pid" ] && [ "$record_start" = "$start" ] && [ "$record_port" = "$PORT" ]
}

runtime_title_matches() {
  local pid="$1" cmd="$2" prefix suffix title_port title_pid title_host model
  prefix="SRA-API | port="
  [[ "$cmd" == "$prefix"* ]] || return 1
  suffix="${cmd#"$prefix"}"
  title_port="${suffix%% | *}"
  [ "$suffix" != "$title_port" ] || return 1
  suffix="${suffix#* | }"
  if [[ "$suffix" == pid=* ]]; then
    model=""
  else
    model="${suffix%% | *}"
    [ -n "$model" ] && [ "$suffix" != "$model" ] || return 1
    suffix="${suffix#* | }"
  fi
  [[ "$suffix" == pid=*" | "* ]] || return 1
  title_pid="${suffix#pid=}"
  title_pid="${title_pid%% | *}"
  title_host="${suffix#* | }"
  [[ "$title_port" =~ ^[0-9]+$ ]] || return 1
  [[ "$title_pid" =~ ^[0-9]+$ ]] || return 1
  [ "$title_port" = "$PORT" ] && [ "$title_pid" = "$pid" ] && [ "$title_host" = "$RUNTIME_HOSTNAME" ]
}

is_expected_sra_api() {
  local pid="$1" cmd cwd start identity=""
  [ -r "/proc/$pid/cmdline" ] || return 1
  cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline")"
  cmd="${cmd% }"
  cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
  [ "$cwd" = "$(readlink -f "$BASE_DIR")" ] || return 1
  [ "$(process_effective_uid "$pid")" = "$LAUNCHER_UID" ] || return 1
  pid_is_listener "$pid" || return 1
  start="$(process_start_time "$pid")"
  [ -n "$start" ] || return 1
  if identity_record_matches "$pid" "$start"; then
    identity="launcher-record"
  elif [[ "$cmd" == *"uvicorn"* ]] && [[ "$cmd" == *"api.main:app"* ]] &&
       [[ "$cmd" == *"--port $PORT"* || "$cmd" == *"--port=$PORT"* ]]; then
    identity="startup-argv"
  elif runtime_title_matches "$pid" "$cmd"; then
    identity="runtime-title"
  else
    return 1
  fi
  VERIFIED_IDENTITY="$identity"
}

port_pids() {
  lsof -t -nP -iTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | sort -u || true
}

inspect_port() {
  local pids pid cmd cwd start deadline remaining
  declare -A verified_start=()
  pids="$(port_pids)"
  [ -n "$pids" ] || { audit "Port $PORT is free"; return 0; }

  audit "Port $PORT collision detected"
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >> "$KILL_AUDIT_LOG" 2>&1 || true
  lsof -nP -iTCP:"$PORT" -sTCP:LISTEN >&2 2>/dev/null || true

  for pid in $pids; do
    cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
    cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
    start="$(process_start_time "$pid")"
    audit "PID=$pid start=$start cwd=$cwd cmd=$cmd"
    VERIFIED_IDENTITY=""
    if ! is_expected_sra_api "$pid"; then
      audit "ABORT unverified port owner PID=$pid; no signal sent"
      echo "[run_sra_api] Port $PORT has an unrelated or unverified owner (PID $pid); refusing to kill it." >&2
      return 1
    fi
    [ "$start" = "$(process_start_time "$pid")" ] || {
      audit "ABORT PID=$pid start time changed during verification; no signal sent"
      return 1
    }
    audit "Verified stale SRA API PID=$pid identity=$VERIFIED_IDENTITY"
    verified_start["$pid"]="$start"
  done

  for pid in $pids; do
    start="$(process_start_time "$pid")"
    if ! is_expected_sra_api "$pid" || [ -z "$start" ] || [ "$start" != "${verified_start[$pid]:-}" ]; then
      audit "ABORT port owner changed or became unverified PID=$pid before SIGTERM; no signal sent"
      return 1
    fi
    audit "Sending SIGTERM to verified stale SRA API PID=$pid start=$start"
    kill -TERM "$pid"
  done

  deadline=$((SECONDS + PORT_RELEASE_TIMEOUT_SECONDS))
  while [ "$SECONDS" -lt "$deadline" ] && [ -n "$(port_pids)" ]; do sleep 0.1; done
  remaining="$(port_pids)"
  for pid in $remaining; do
    start="$(process_start_time "$pid")"
    if is_expected_sra_api "$pid" && [ -n "$start" ] && [ "$start" = "${verified_start[$pid]:-}" ]; then
      audit "Sending SIGKILL to verified unresponsive SRA API PID=$pid start=$start"
      kill -KILL "$pid"
    else
      audit "ABORT port owner changed or became unverified PID=$pid; no SIGKILL sent"
      return 1
    fi
  done
  deadline=$((SECONDS + PORT_RELEASE_TIMEOUT_SECONDS))
  while [ "$SECONDS" -lt "$deadline" ] && [ -n "$(port_pids)" ]; do sleep 0.1; done
  if [ -n "$(port_pids)" ]; then
    audit "ABORT Port $PORT was not released"
    return 1
  fi
  audit "Port $PORT released after verified stale SRA API shutdown"
}

write_api_identity() {
  local pid="$1" start tmp deadline
  deadline=$((SECONDS + 2))
  start="$(process_start_time "$pid")"
  while [ -z "$start" ] && [ "$SECONDS" -lt "$deadline" ]; do sleep 0.02; start="$(process_start_time "$pid")"; done
  [ -n "$start" ] || { audit "Unable to capture API child start time PID=$pid"; return 1; }
  tmp="${API_IDENTITY_FILE}.tmp.$$"
  umask 077
  printf 'api_pid=%s\napi_start_time=%s\nport=%s\n' "$pid" "$start" "$PORT" > "$tmp"
  mv -f "$tmp" "$API_IDENTITY_FILE"
  OWNED_API_START="$start"
}

remove_owned_api_identity() {
  local pid="${1:-}"
  [ -n "$pid" ] || return 0
  if [ "${OWNED_API_PID:-}" = "$pid" ] && [ -n "${OWNED_API_START:-}" ] &&
     identity_record_matches "$pid" "$OWNED_API_START"; then
    rm -f "$API_IDENTITY_FILE"
  fi
}

cap_log() {
  local file="$1" line size tmp
  while IFS= read -r line || [ -n "$line" ]; do
    printf '%s\n' "$line" >> "$file"
    size="$(stat -c%s "$file" 2>/dev/null || printf 0)"
    if [ "$size" -gt "$MAX_SIZE" ]; then
      tmp="${file}.cap.$$"
      tail -c "$MAX_SIZE" "$file" > "$tmp"
      mv -f "$tmp" "$file"
    fi
  done
}

declare -a CHILD_PIDS=()
CLEANED_UP=0

stop_children() {
  local pid deadline any
  for pid in "$@"; do
    process_is_live "$pid" && kill -TERM "$pid" 2>/dev/null || true
  done
  deadline=$((SECONDS + SHUTDOWN_TIMEOUT_SECONDS))
  while [ "$SECONDS" -lt "$deadline" ]; do
    any=0
    for pid in "$@"; do process_is_live "$pid" && any=1; done
    [ "$any" -eq 1 ] || break
    sleep 0.1
  done
  for pid in "$@"; do
    process_is_live "$pid" && kill -KILL "$pid" 2>/dev/null || true
  done
  for pid in "$@"; do wait "$pid" 2>/dev/null || true; done
}

withdraw_requirement_dispatch() {
  if [ -n "$REQUIREMENT_RUNTIME_DIR" ]; then
    rm -f -- "$REQUIREMENT_RUNTIME_DIR/dispatch" || audit "Requirement dispatch record removal failed"
  fi
}

cleanup() {
  [ "$CLEANED_UP" -eq 0 ] || return 0
  CLEANED_UP=1
  trap - INT TERM
  withdraw_requirement_dispatch
  stop_children "${CHILD_PIDS[@]}"
  remove_owned_api_identity "${OWNED_API_PID:-}"
  [ -z "${OWNED_SCHEDULE_PID:-}" ] || rm -f "$SCHEDULE_IDENTITY_FILE" || true
  [ -z "${OWNED_HANDOFF_PID:-}" ] || rm -f "$HANDOFF_IDENTITY_FILE" || true
  if [ -n "$REQUIREMENT_RUNTIME_DIR" ]; then
    rm -f -- "$REQUIREMENT_RUNTIME_DIR"/{api.ready,api.failed,schedule.ready,handoff.ready,dispatch.tmp} || true
    rmdir -- "$REQUIREMENT_RUNTIME_DIR" || true
  fi
  remove_owned_launcher_identity
}

handle_signal() {
  cleanup
  exit 0
}
trap handle_signal INT TERM
trap cleanup EXIT

requirement_unavailable() {
  echo "[run_sra_api] Requirement scheduler unavailable ($1); core API remains independent." >&2
  audit "Requirement scheduler unavailable reason=$1"
}

if bootstrap_result="$(python -m config.deployment_bootstrap launcher-plan --project-root "$BASE_DIR" --port "$PORT" 8>&- 9>&-)"; then
  case "$bootstrap_result" in
    requirement_scheduler_disabled) ;;
    deployment_bootstrap_state_path=*)
      HANDOFF_STATE_FILE="${bootstrap_result#deployment_bootstrap_state_path=}"
      if [ -z "$HANDOFF_STATE_FILE" ] || [[ "$HANDOFF_STATE_FILE" == *$'\n'* ]] || ! import_handoff_state; then
        SRAF_MANAGED_REQUIREMENT_RUNTIME=blocked
        requirement_unavailable handoff_state_invalid
      fi ;;
    *)
      SRAF_MANAGED_REQUIREMENT_RUNTIME=blocked
      requirement_unavailable bootstrap_response_invalid ;;
  esac
else
  bootstrap_status=$?
  if [ "$bootstrap_status" -eq 2 ]; then
    echo "[run_sra_api] Core preflight failed before runtime takeover." >&2
    exit 1
  fi
  SRAF_MANAGED_REQUIREMENT_RUNTIME=blocked
  requirement_unavailable bootstrap_failed
fi
audit "STARTUP_TIMING phase=deployment_bootstrap_complete elapsed_ms=$(startup_elapsed_ms "$STARTUP_CLOCK_MS")"

if flock -n 9; then
  write_launcher_identity
else
  if ! read_launcher_identity || ! launcher_process_matches "$LAUNCHER_RECORD_PID" "$LAUNCHER_RECORD_START"; then
    audit "ABORT launcher lock is busy but owner identity is unverified; no signal sent"
    echo "[run_sra_api] Launcher lock owner cannot be safely verified; no signal sent." >&2
    exit 1
  fi
  if [ "$LAUNCHER_RECORD_START" -gt "$INVOCATION_START_TIME" ]; then
    audit "Restart already completed by newer launcher PID=$LAUNCHER_RECORD_PID start=$LAUNCHER_RECORD_START"
    echo "[run_sra_api] Restart already completed by another contender."
    exit 0
  fi
  takeover_pid="$LAUNCHER_RECORD_PID"; takeover_start="$LAUNCHER_RECORD_START"
  if ! flock -n 8; then
    deadline=$((SECONDS + SHUTDOWN_TIMEOUT_SECONDS))
    while [ "$SECONDS" -lt "$deadline" ] && ! flock -n 8; do sleep 0.1; done
    if ! flock -n 8; then
      audit "ABORT timed out waiting for concurrent restart contender"
      echo "[run_sra_api] Concurrent restart coordination timed out; no signal sent." >&2
      exit 1
    fi
    if ! read_launcher_identity || [ "$LAUNCHER_RECORD_PID" != "$takeover_pid" ] ||
       [ "$LAUNCHER_RECORD_START" != "$takeover_start" ]; then
      audit "Restart already completed while waiting for takeover coordination"
      echo "[run_sra_api] Restart already completed by another contender."
      flock -u 8
      exit 0
    fi
  fi
  echo "[run_sra_api] Existing verified launcher detected PID=$takeover_pid."
  # Close the PID-reuse/TOCTOU window immediately before granting signal authority.
  if ! read_launcher_identity || [ "$LAUNCHER_RECORD_PID" != "$takeover_pid" ] ||
     [ "$LAUNCHER_RECORD_START" != "$takeover_start" ] ||
     ! launcher_process_matches "$takeover_pid" "$takeover_start"; then
    audit "ABORT launcher identity changed before SIGTERM; no signal sent"
    echo "[run_sra_api] Launcher identity changed before shutdown; no signal sent." >&2
    exit 1
  fi
  audit "Sending SIGTERM to verified launcher PID=$takeover_pid start=$takeover_start"
  echo "[run_sra_api] Requesting graceful restart..."
  kill -TERM "$takeover_pid"
  if flock -w "$SHUTDOWN_TIMEOUT_SECONDS" 9; then
    echo "[run_sra_api] Previous runtime stopped."
    write_launcher_identity
    TAKEOVER_COORDINATION_HELD=1
  else
    audit "ABORT verified launcher PID=$takeover_pid shutdown timed out; no escalation"
    echo "[run_sra_api] Graceful launcher shutdown timed out; no escalation or replacement attempted." >&2
    exit 1
  fi
  echo "[run_sra_api] Starting replacement runtime..."
fi

for role in schedule handoff; do
  if ! reclaim_worker "$role"; then
    SRAF_MANAGED_REQUIREMENT_RUNTIME=blocked
    requirement_unavailable "${role}_identity_unverified"
  fi
done
inspect_port
audit "STARTUP_TIMING phase=old_runtime_checked elapsed_ms=$(startup_elapsed_ms "$STARTUP_CLOCK_MS")"

# The directory belongs to this launch. Stale readiness from another launch cannot authorize dispatch.
if [ -n "$HANDOFF_STATE_FILE" ] && [ "$SRAF_MANAGED_REQUIREMENT_RUNTIME" != blocked ]; then
  if REQUIREMENT_RUNTIME_DIR="$(mktemp -d -- "$PWD/.run_sra_api.requirements.XXXXXXXX")"; then
    SRAF_MANAGED_REQUIREMENT_RUNTIME="$REQUIREMENT_RUNTIME_DIR"
  else
    SRAF_MANAGED_REQUIREMENT_RUNTIME=blocked
    requirement_unavailable readiness_directory_failed
  fi
fi

: > "$API_LOG"
echo "[run_sra_api] Starting core API"
echo "[run_sra_api] Base directory: $BASE_DIR; port: $PORT; runtime log cap: 10 MB"

if [ "$SRAF_HANDOFF_SUPERVISED_LAUNCH" = 1 ]; then
  python -m api.run_api --public --http --port "$PORT" 8>&- 9>&- > >(cap_log "$API_LOG" 8>&- 9>&- >/dev/null 2>&1) 2>&1 &
else
  uvicorn api.main:app --host 0.0.0.0 --port "$PORT" 8>&- 9>&- > >(cap_log "$API_LOG" 8>&- 9>&- >/dev/null 2>&1) 2>&1 &
fi
CHILD_PIDS+=("$!");
OWNED_API_PID="$!"
write_api_identity "$OWNED_API_PID"
audit "STARTUP_TIMING phase=api_process_spawned elapsed_ms=$(startup_elapsed_ms "$STARTUP_CLOCK_MS")"

API_READINESS_STARTED_MS="$(startup_clock_ms)"
API_READINESS_POLLS=0
API_READINESS_MATCHED_IN_LOOP=0
deadline=$((SECONDS + API_READINESS_TIMEOUT_SECONDS))
while [ "$SECONDS" -lt "$deadline" ]; do
  process_is_live "$OWNED_API_PID" || { audit "STARTUP_TIMING phase=api_process_exited polls=$API_READINESS_POLLS wait_ms=$(startup_elapsed_ms "$API_READINESS_STARTED_MS")"; echo "[run_sra_api] API exited before readiness." >&2; exit 1; }
  API_READINESS_POLLS=$((API_READINESS_POLLS + 1))
  if pid_is_listener "$OWNED_API_PID" && [ "$(process_start_time "$OWNED_API_PID")" = "$OWNED_API_START" ]; then
    API_READINESS_MATCHED_IN_LOOP=1
    break
  fi
  sleep 0.1
done
# The final post-deadline check must use the SAME start-tick authority as
# the polling loop; a matching socket PID alone is not sufficient.
if ! pid_is_listener "$OWNED_API_PID" ||
   [ "$(process_start_time "$OWNED_API_PID")" != "$OWNED_API_START" ]; then
  audit "STARTUP_TIMING phase=api_readiness_timeout polls=$API_READINESS_POLLS wait_ms=$(startup_elapsed_ms "$API_READINESS_STARTED_MS")"
  echo "[run_sra_api] API readiness timed out." >&2; exit 1
fi
audit "STARTUP_TIMING phase=api_listener_verified in_loop=$API_READINESS_MATCHED_IN_LOOP polls=$API_READINESS_POLLS wait_ms=$(startup_elapsed_ms "$API_READINESS_STARTED_MS") elapsed_ms=$(startup_elapsed_ms "$STARTUP_CLOCK_MS")"

[ "${TAKEOVER_COORDINATION_HELD:-0}" -eq 0 ] || { flock -u 8; TAKEOVER_COORDINATION_HELD=0; }

start_requirement_workers() {
  local role pid log deadline start schedule_start handoff_start
  deadline=$((SECONDS + API_READINESS_TIMEOUT_SECONDS))
  while [ ! -f "$REQUIREMENT_RUNTIME_DIR/api.ready" ]; do
    if [ -f "$REQUIREMENT_RUNTIME_DIR/api.failed" ] || ! process_is_live "$OWNED_API_PID" ||
       [ "$SECONDS" -ge "$deadline" ]; then
      requirement_unavailable api_extension_not_ready
      return 1
    fi
    sleep 0.1
  done

  local worker_bootstrap='from config.bootstrap import bootstrap_env; bootstrap_env(); import sys; from requirement_scheduler.cli import main; raise SystemExit(main([sys.argv[1]]))'
  for role in schedule handoff; do
    case "$role" in schedule) log="$SCHEDULE_LOG";; handoff) log="$HANDOFF_LOG";; esac
    if ! : > "$log"; then
      requirement_unavailable "${role}_log_unavailable"
      return 1
    fi
    python -c "$worker_bootstrap" "$role-worker" 8>&- 9>&- > >(cap_log "$log" 8>&- 9>&- >/dev/null 2>&1) 2>&1 &
    pid="$!"
    CHILD_PIDS+=("$pid")
    case "$role" in schedule) OWNED_SCHEDULE_PID="$pid";; handoff) OWNED_HANDOFF_PID="$pid";; esac
    if ! write_worker_identity "$role" "$pid"; then
      requirement_unavailable "${role}_identity_unavailable"
      return 1
    fi
    start="$(process_start_time "$pid")"
    if [ -z "$start" ]; then
      requirement_unavailable "${role}_worker_exited"
      return 1
    fi
    case "$role" in schedule) schedule_start="$start";; handoff) handoff_start="$start";; esac
    audit "STARTUP_TIMING phase=${role}_spawned elapsed_ms=$(startup_elapsed_ms "$STARTUP_CLOCK_MS")"
  done

  deadline=$((SECONDS + API_READINESS_TIMEOUT_SECONDS))
  while [ ! -f "$REQUIREMENT_RUNTIME_DIR/schedule.ready" ] || [ ! -f "$REQUIREMENT_RUNTIME_DIR/handoff.ready" ]; do
    if ! process_is_live "$OWNED_API_PID" || ! process_is_live "$OWNED_SCHEDULE_PID" ||
       ! process_is_live "$OWNED_HANDOFF_PID" || [ "$SECONDS" -ge "$deadline" ]; then
      requirement_unavailable worker_startup_failed
      return 1
    fi
    sleep 0.1
  done
  # Publish all four exact process identities in one rename after both workers initialize.
  if ! printf '%s %s\n' "$$" "$OWNED_LAUNCHER_START" "$OWNED_API_PID" "$OWNED_API_START" \
       "$OWNED_SCHEDULE_PID" "$schedule_start" "$OWNED_HANDOFF_PID" "$handoff_start" \
       > "$REQUIREMENT_RUNTIME_DIR/dispatch.tmp" ||
     ! mv -f "$REQUIREMENT_RUNTIME_DIR/dispatch.tmp" "$REQUIREMENT_RUNTIME_DIR/dispatch"; then
    requirement_unavailable dispatch_state_unavailable
    return 1
  fi
}

stop_requirement_workers() {
  withdraw_requirement_dispatch
  stop_children "${CHILD_PIDS[@]:1}"
  [ -z "${OWNED_SCHEDULE_PID:-}" ] || rm -f "$SCHEDULE_IDENTITY_FILE" || true
  [ -z "${OWNED_HANDOFF_PID:-}" ] || rm -f "$HANDOFF_IDENTITY_FILE" || true
  OWNED_SCHEDULE_PID=""
  OWNED_HANDOFF_PID=""
  CHILD_PIDS=("$OWNED_API_PID")
}

if [ -n "$REQUIREMENT_RUNTIME_DIR" ]; then
  if start_requirement_workers; then
    while process_is_live "$OWNED_API_PID"; do
      if ! process_is_live "$OWNED_SCHEDULE_PID"; then
        requirement_unavailable schedule_worker_exited
        break
      fi
      if ! process_is_live "$OWNED_HANDOFF_PID"; then
        requirement_unavailable handoff_worker_exited
        break
      fi
      sleep 0.2
    done
  fi
  stop_requirement_workers
fi

status=0
wait "$OWNED_API_PID" || status=$?
echo "[run_sra_api] SRA API exited unexpectedly with status $status; stopping the runtime." >&2
exit 1
