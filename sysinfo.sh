#!/usr/bin/env bash
# sysinfo.sh - one-shot Linux health snapshot using only /proc and standard tools.
#
# Usage:   ./sysinfo.sh
#          CPU_LIMIT=50 MEM_LIMIT=70 DISK_LIMIT=80 ./sysinfo.sh
#          DISK_PATH=/home ./sysinfo.sh
#
# Exit status: 0 = healthy, 2 = at least one limit exceeded.
# Useful in shell scripts:  ./sysinfo.sh || echo "needs attention"

set -euo pipefail

CPU_LIMIT="${CPU_LIMIT:-85}"
MEM_LIMIT="${MEM_LIMIT:-85}"
DISK_LIMIT="${DISK_LIMIT:-90}"
DISK_PATH="${DISK_PATH:-/}"

if [[ -t 1 ]]; then
  RED=$'\033[31m'; GREEN=$'\033[32m'; BOLD=$'\033[1m'; RESET=$'\033[0m'
else
  RED=""; GREEN=""; BOLD=""; RESET=""
fi

# CPU usage: compare /proc/stat counters one second apart.
cpu_usage() {
  local _ u1 n1 s1 i1 w1 q1 sq1 st1 u2 n2 s2 i2 w2 q2 sq2 st2
  read -r _ u1 n1 s1 i1 w1 q1 sq1 st1 _ < /proc/stat
  sleep 1
  read -r _ u2 n2 s2 i2 w2 q2 sq2 st2 _ < /proc/stat
  local idle=$(( (i2 + w2) - (i1 + w1) ))
  local total=$(( (u2+n2+s2+i2+w2+q2+sq2+st2) - (u1+n1+s1+i1+w1+q1+sq1+st1) ))
  if (( total <= 0 )); then
    echo "0.0"
  else
    awk -v t="$total" -v i="$idle" 'BEGIN { printf "%.1f", (t - i) * 100 / t }'
  fi
}

# Memory in use as a percentage (MemTotal - MemAvailable) / MemTotal.
mem_usage() {
  awk '/^MemTotal:/ {t=$2} /^MemAvailable:/ {a=$2} END { printf "%.1f", (t - a) * 100 / t }' /proc/meminfo
}

disk_usage() {
  df -P "$DISK_PATH" | awk 'NR==2 { gsub("%", "", $5); print $5 }'
}

# exceeds VALUE LIMIT -> success when VALUE > LIMIT (works with decimals)
exceeds() { awk -v v="$1" -v l="$2" 'BEGIN { exit !(v > l) }'; }

status() {  # status NAME VALUE LIMIT UNIT
  local name="$1" value="$2" limit="$3" unit="$4"
  if exceeds "$value" "$limit"; then
    printf '  %-8s %s%6s%s  %sALERT%s (limit %s%s)\n' "$name" "$BOLD" "${value}${unit}" "$RESET" "$RED" "$RESET" "$limit" "$unit"
    ALERTS=$((ALERTS + 1))
  else
    printf '  %-8s %s%6s%s  %sok%s    (limit %s%s)\n' "$name" "$BOLD" "${value}${unit}" "$RESET" "$GREEN" "$RESET" "$limit" "$unit"
  fi
}

ALERTS=0
CPU="$(cpu_usage)"
MEM="$(mem_usage)"
DISK="$(disk_usage)"

printf '%sSystem snapshot%s  %s  (%s)\n' "$BOLD" "$RESET" "$(hostname)" "$(date '+%Y-%m-%d %H:%M:%S')"
printf '  Uptime : %s\n' "$(uptime -p 2>/dev/null || uptime)"
printf '  Load   : %s (1, 5, 15 min)   CPU cores: %s\n\n' "$(cut -d' ' -f1-3 /proc/loadavg)" "$(nproc)"

status "CPU"    "$CPU"  "$CPU_LIMIT"  "%"
status "Memory" "$MEM"  "$MEM_LIMIT"  "%"
status "Disk"   "$DISK" "$DISK_LIMIT" "%"

printf '\n%sTop 5 processes by CPU%s\n' "$BOLD" "$RESET"
ps -eo pid,comm,%cpu,%mem --sort=-%cpu | head -n 6

if (( ALERTS > 0 )); then
  printf '\n%s%d limit(s) exceeded.%s\n' "$RED" "$ALERTS" "$RESET"
  exit 2
fi
printf '\n%sAll checks passed.%s\n' "$GREEN" "$RESET"
