#!/usr/bin/env bash
# End-to-end test of the MediaMTX gateway: camera delivery, read/publish
# permissions, RTSP and SRT ingest. Prints PASS/FAIL per check and never
# prints credentials.
#
#   scripts/test-gateway.sh                    # all pulled cameras + push tests
#   scripts/test-gateway.sh --cameras livingroom,kitchen
#   scripts/test-gateway.sh --no-cameras       # permissions/push only (CI, no camera)
#   scripts/test-gateway.sh --host 100.x.y.z   # a gateway on another machine
#
# Reads GATEWAY_* credentials from the environment; values missing there are
# taken from .env (like docker compose: exported variables win).
# Needs: curl, ffmpeg, ffprobe, python3. Exit: 0 all passed, 1 a check failed,
# 2 setup problem.
set -uo pipefail

HOST=localhost
RTSP_PORT=8554
SRT_PORT=8890
API_PORT=9997
CAMERAS=""
CHECK_CAMERAS=1
TIMEOUT=15

usage() { sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'; }

while (($#)); do
    case "$1" in
        --host) HOST="$2"; shift 2 ;;
        --cameras) CAMERAS="$2"; shift 2 ;;
        --no-cameras) CHECK_CAMERAS=0; shift ;;
        --api-port) API_PORT="$2"; shift 2 ;;
        -h | --help) usage; exit 0 ;;
        *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
    esac
done

cd "$(dirname "$0")/.." || exit 2
if [[ -f .env ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
        [[ "$line" =~ ^[[:space:]]*([A-Za-z_][A-Za-z0-9_]*)=(.*)$ ]] || continue
        key="${BASH_REMATCH[1]}" value="${BASH_REMATCH[2]}"
        [[ -n "${!key+x}" ]] && continue # already exported: keep it
        if [[ "$value" =~ ^\"(.*)\"$ || "$value" =~ ^\'(.*)\'$ ]]; then value="${BASH_REMATCH[1]}"; fi
        export "$key=$value"
    done <.env
fi

for tool in curl ffmpeg ffprobe python3; do
    command -v "$tool" >/dev/null || { echo "missing tool: $tool" >&2; exit 2; }
done
for var in GATEWAY_READ_USERNAME GATEWAY_READ_PASSWORD GATEWAY_PUBLISH_USERNAME GATEWAY_PUBLISH_PASSWORD; do
    [[ -n "${!var:-}" ]] || { echo "$var is not set (see .env.example)" >&2; exit 2; }
done

# --------------------------------------------------------------------- helpers
urlenc() { python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe=""))' "$1"; }
READ="$(urlenc "$GATEWAY_READ_USERNAME"):$(urlenc "$GATEWAY_READ_PASSWORD")"
PUBLISH="$(urlenc "$GATEWAY_PUBLISH_USERNAME"):$(urlenc "$GATEWAY_PUBLISH_PASSWORD")"
RTSP="rtsp://$HOST:$RTSP_PORT"
API="http://$HOST:$API_PORT/v3"
SUFFIX="$(python3 -c 'import secrets; print(secrets.token_hex(3))')"

redact() {
    sed -e "s|$GATEWAY_READ_PASSWORD|***|g" -e "s|$GATEWAY_PUBLISH_PASSWORD|***|g" \
        -e "s|$READ|***|g" -e "s|$PUBLISH|***|g" -E -e 's#(rtsp|srt)://[^ ]*@#\1://***@#g'
}

PASSED=0
FAILED=0
if [[ -t 1 ]]; then OK=$'\033[32mPASS\033[0m' BAD=$'\033[31mFAIL\033[0m'; else OK=PASS BAD=FAIL; fi
pass() { printf '  %s %s\n' "$OK" "$1"; PASSED=$((PASSED + 1)); }
fail() { printf '  %s %s%s\n' "$BAD" "$1" "${2:+ — $2}" | redact; FAILED=$((FAILED + 1)); }
section() { printf '\n%s\n' "$1"; }

# probe URL -> prints "codec,width,height" of the first video stream, or the error
probe() {
    timeout "$TIMEOUT" ffprobe -v error -rtsp_transport tcp -select_streams v:0 \
        -show_entries stream=codec_name,width,height -of csv=p=0 "$1" 2>&1 | head -1
}

# api PATH [auth] -> body; HTTP status in $API_STATUS
api() {
    local out
    if [[ -n "${2:-}" ]]; then
        out=$(curl -s -m 10 -u "$2" -w '\n%{http_code}' "$API$1")
    else
        out=$(curl -s -m 10 -w '\n%{http_code}' "$API$1")
    fi
    API_STATUS="${out##*$'\n'}"
    printf '%s' "${out%$'\n'*}"
}
api_auth() { api "$1" "$GATEWAY_READ_USERNAME:$GATEWAY_READ_PASSWORD"; }

PIDS=()
cleanup() { for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null; done; wait 2>/dev/null; }
trap cleanup EXIT

# push a 15 fps test pattern in the background; $1 = output args
push_bg() {
    ffmpeg -v error -re -f lavfi -i testsrc2=size=640x360:rate=15 -c:v libx264 \
        -preset veryfast -tune zerolatency -g 15 "$@" >/dev/null 2>&1 &
    PIDS+=($!)
}

# try a short push that should be refused; succeed (return 0) if it was refused
push_refused() {
    local out
    out=$(timeout 10 ffmpeg -v error -re -f lavfi -i testsrc2=size=320x240:rate=5 -t 3 \
        -c:v libx264 -f rtsp -rtsp_transport tcp "$1" 2>&1)
    [[ $? -ne 0 || -n "$out" ]]
}

wait_available() { # path -> 0 when available within ~10 s
    for _ in $(seq 1 20); do
        [[ "$(api_auth "/paths/get/$1" | python3 -c 'import sys,json; print(json.load(sys.stdin).get("available"))' 2>/dev/null)" == True ]] && return 0
        sleep 0.5
    done
    return 1
}

echo "Gateway test: $HOST (RTSP $RTSP_PORT, SRT $SRT_PORT, API $API_PORT)"

# --------------------------------------------------------------------- API
section "Control API"
api /paths/list >/dev/null
if [[ "$API_STATUS" == 401 ]]; then pass "rejects requests without login"; else fail "rejects requests without login" "HTTP $API_STATUS"; fi
api_auth /paths/list >/dev/null
if [[ "$API_STATUS" == 200 ]]; then
    pass "read login can query status"
else
    fail "read login can query status" "HTTP $API_STATUS"
    echo "API unreachable or credentials wrong; is the gateway running? (docker compose up -d mediamtx)" >&2
    exit 2
fi

# --------------------------------------------------------------------- cameras
if ((CHECK_CAMERAS)); then
    PULLED=$(api_auth /config/paths/list | python3 -c '
import sys, json
items = json.load(sys.stdin)["items"]
print(",".join(i["name"] for i in items
               if i.get("source") not in (None, "", "publisher") and not i["name"].startswith("~")))')
    CAMERAS="${CAMERAS:-$PULLED}"
    IFS=, read -ra CAMERA_LIST <<<"$CAMERAS"
    if ((${#CAMERA_LIST[@]} == 0)); then
        section "Cameras"
        fail "at least one pulled camera is configured" "none found; use --no-cameras to skip"
    fi
    for cam in "${CAMERA_LIST[@]}"; do
        section "Camera '$cam'"
        if [[ ",$PULLED," != *",$cam,"* ]]; then
            fail "is a configured camera" "not a pulled path in mediamtx.yml (configured: ${PULLED:-none})"
            continue
        fi
        info=$(api_auth "/paths/get/$cam")
        if [[ "$API_STATUS" != 200 ]]; then
            fail "path exists" "HTTP $API_STATUS"
            continue
        fi
        available=$(python3 -c 'import sys,json; print(json.load(sys.stdin).get("available"))' <<<"$info")
        if [[ "$available" == True ]]; then
            pass "camera is delivering video to the gateway"
        else
            fail "camera is delivering video to the gateway" \
                "not available: is the camera app/server running? see: docker compose logs mediamtx"
        fi
        result=$(probe "$RTSP/$cam" | redact)
        if [[ "$result" == *401* ]]; then pass "no login: refused"; else fail "no login: refused" "$result"; fi
        result=$(probe "rtsp://$PUBLISH@$HOST:$RTSP_PORT/$cam" | redact)
        if [[ "$result" == *401* ]]; then pass "publish login cannot watch"; else fail "publish login cannot watch" "$result"; fi
        if [[ "$available" == True ]]; then
            result=$(probe "rtsp://$READ@$HOST:$RTSP_PORT/$cam" | redact)
            if [[ "$result" =~ ^[a-z0-9]+,[0-9]+,[0-9]+$ ]]; then
                pass "read login can watch ($result)"
            else
                fail "read login can watch" "$result"
            fi
        fi
        if push_refused "rtsp://$PUBLISH@$HOST:$RTSP_PORT/$cam"; then
            pass "publishers cannot hijack a pulled camera"
        else
            fail "publishers cannot hijack a pulled camera"
        fi
    done
fi

# --------------------------------------------------------------------- publishing
section "Publishing (test pattern, temporary paths)"
rtsp_path="gwtest-rtsp-$SUFFIX"
srt_path="gwtest-srt-$SUFFIX"

if push_refused "rtsp://$READ@$HOST:$RTSP_PORT/gwtest-denied-$SUFFIX"; then
    pass "read login cannot publish"
else
    fail "read login cannot publish"
fi

push_bg -f rtsp -rtsp_transport tcp "rtsp://$PUBLISH@$HOST:$RTSP_PORT/$rtsp_path"
if wait_available "$rtsp_path"; then
    result=$(probe "rtsp://$READ@$HOST:$RTSP_PORT/$rtsp_path" | redact)
    if [[ "$result" == h264,640,360 ]]; then pass "RTSP push, read back ($result)"; else fail "RTSP push, read back" "$result"; fi
else
    fail "RTSP push accepted" "path never became available"
fi

srt_user=$(urlenc "$GATEWAY_PUBLISH_USERNAME")
srt_pass=$(urlenc "$GATEWAY_PUBLISH_PASSWORD")
push_bg -f mpegts "srt://$HOST:$SRT_PORT?streamid=publish:$srt_path:$srt_user:$srt_pass&pkt_size=1316"
if wait_available "$srt_path"; then
    result=$(probe "rtsp://$READ@$HOST:$RTSP_PORT/$srt_path" | redact)
    if [[ "$result" == h264,640,360 ]]; then pass "SRT push, read back ($result)"; else fail "SRT push, read back" "$result"; fi
else
    fail "SRT push accepted" "path never became available (UDP $SRT_PORT reachable?)"
fi

cleanup
PIDS=()
sleep 2
leftover=$(api_auth /paths/list | python3 -c "
import sys, json
print(','.join(i['name'] for i in json.load(sys.stdin)['items'] if i['name'].endswith('$SUFFIX')))")
if [[ -z "$leftover" ]]; then pass "test paths removed after pushes stop"; else fail "test paths removed" "$leftover"; fi

# --------------------------------------------------------------------- summary
printf '\n%d passed, %d failed\n' "$PASSED" "$FAILED"
((FAILED == 0))
