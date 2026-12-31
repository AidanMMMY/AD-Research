#!/usr/bin/env bash
# A healthy standby serves requests but does not own the in-process scheduler.
# Leave the primary in place through infrequent dispatches, then probe Celery
# again. Never run a replacement job from the release process.
set -euo pipefail

dispatch_delay() {
    local weekday=$1 hour=$2 minute=$3 second=$4 slot delta
    local seconds=$((10#$hour * 3600 + 10#$minute * 60 + 10#$second))
    local slots=(390 420 480 510 540 570 930 960 990 1000 1020 1037 1140)
    if ((weekday <= 5)); then slots+=(1200); fi
    for slot in "${slots[@]}"; do
        delta=$((slot * 60 - seconds))
        if ((delta <= 150 && delta > -90)); then
            echo "$((delta + 90))"
            return
        fi
    done
    echo 0
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    read -r day hr min sec <<< "$(TZ=Asia/Shanghai date '+%u %H %M %S')"
    delay=$(dispatch_delay "$day" "$hr" "$min" "$sec")
    if ((delay > 0)); then
        echo "[INFO] Delaying primary handoff by ${delay}s for scheduled dispatch"
        sleep "$delay"
    fi
fi
