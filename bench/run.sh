#!/usr/bin/env bash
# The agent benchmark, all of it: just bench
#
# Builds the containers, tries them, runs each task by each arm one after another, scores
# every board and renders the pairs. Stopped, or out of usage, it carries on where it was
# when run again. RUNS=3 just bench is three attempts at each. All it says is kept in
# build/attempts/log.txt. bench/README.md says what it is for.
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
runs=$root/build/attempts
model=claude-opus-5-6
effort=high
limit=3h
tasks=(usb-parallel motor-driver)
arms=(free pkidl)
me=(--userns "keep-id:uid=1000,gid=1000")

mkdir -p "$runs"
exec > >(tee -a "$runs/log.txt") 2>&1
say() { echo "[$(date '+%F %T')] $*"; }
trap 'say "stopped at line $LINENO: $BASH_COMMAND"' ERR
trap 'podman rm -f -i -t 2 board-bench-proxy board-bench-agent > /dev/null' EXIT

checker() {
    podman run --rm --network none "${me[@]}" -v "$root:/repo:ro" -v "$runs:/runs" \
        board-bench-pkidl python /repo/bench/bench.py "$@"
}

# What an attempt runs in: no network but the proxy's.
agent() { # <arm> <how many podman options> <those options> <command>
    local arm=$1 n=$2
    shift 2
    podman run --rm --init --name board-bench-agent --network board-bench "${me[@]}" \
        -e HTTPS_PROXY=http://board-bench-proxy:8888 -e CLAUDE_CONFIG_DIR=/home/agent/.claude \
        -e CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 -e CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 \
        "${@:1:n}" "board-bench-$arm" "${@:n+1}"
}

login() {
    if [ -n "${CLAUDE_CODE_OAUTH_TOKEN:-}" ]; then
        printf %s "$CLAUDE_CODE_OAUTH_TOKEN" |
            podman secret create --replace board-bench-token - > /dev/null
        return
    fi
    podman secret inspect board-bench-token > /dev/null 2>&1 && return
    say "logging in, this once: approve it in the browser"
    local seen token
    seen=$(mktemp)
    # Wide, so that the token is on one line. It goes to the terminal and not to the log.
    script -qec "stty cols 500; claude setup-token" "$seen" < /dev/tty > /dev/tty
    token=$(grep -aoE 'sk-ant-oat[A-Za-z0-9_-]{20,}' "$seen" | tail -n 1 || true)
    rm -f "$seen"
    [ -n "$token" ] || { say "claude setup-token gave no token"; exit 1; }
    printf %s "$token" | podman secret create board-bench-token - > /dev/null
}

try_out() { # each thing an attempt needs, before one is spent on finding it missing
    local arm=$1 pkidl='! python -c "import pkidl" 2> /dev/null'
    [ "$arm" = pkidl ] && pkidl='python -c "import pkidl"'
    say "trying the $arm container"
    agent "$arm" 0 bash -ec "
        kicad-cli version
        python3 -c 'import pcbnew'
        python -c 'import numpy, shapely'
        test -x /usr/local/bin/freerouting && /opt/java/bin/java -version 2>&1 | head -n 1
        claude --version
        $pkidl
        curl -sS -m 20 -o /dev/null https://api.anthropic.com/
        ! curl -sS -m 20 -o /dev/null https://github.com/ 2> /dev/null
        ! curl -sS -m 20 --noproxy '*' -o /dev/null https://github.com/ 2> /dev/null"
}

attempt() {
    local task=$1 arm=$2 name=$1-$2-$3 code=0
    local at=$runs/$name
    [ -f "$at/check/score.json" ] && { say "$name is done already"; return; }
    # One that was cut short is kept, and is not counted.
    [ -e "$at" ] && mv "$at" "$at.void-$(date +%s)"
    mkdir -p "$at/claude"
    checker prepare "$task" "$arm" "/runs/$name/work"
    say "$name: started, for $limit at the most"
    agent "$arm" 6 --secret "board-bench-token,type=env,target=CLAUDE_CODE_OAUTH_TOKEN" \
        -v "$at/work:/work" -v "$at/claude:/home/agent/.claude" \
        timeout "$limit" claude -p "Read TASK.md and do what it says." \
        --model "$model" --effort "$effort" --dangerously-skip-permissions \
        --strict-mcp-config --disallowedTools "WebFetch,WebSearch" \
        --output-format stream-json --verbose \
        < /dev/null > "$at/events.jsonl" 2> "$at/stderr.txt" || code=$?
    # 124 is the time limit, which is the attempt's own end.
    if [ "$code" != 124 ] && ! checker ended "/runs/$name/events.jsonl"; then
        tail -n 5 "$at/stderr.txt"
        say "$name was cut short and does not count. Run it again to carry on."
        exit 1
    fi
    checker check "$task" "/runs/$name/work/finished.kicad_pcb" "/runs/$name/check" || true
    checker usage "/runs/$name/claude"
    say "$name: finished"
}

say "building the containers"
for target in proxy free pkidl; do
    podman build -q --target "$target" -t "board-bench-$target" -f "$root/bench/Containerfile" "$root"
done
login
podman network exists board-bench || podman network create --internal board-bench
podman network exists board-bench-out || podman network create board-bench-out
podman run -d --rm --replace --name board-bench-proxy --network board-bench-out,board-bench \
    board-bench-proxy
sleep 2
for arm in "${arms[@]}"; do try_out "$arm"; done

for n in $(seq "${RUNS:-1}"); do
    for task in "${tasks[@]}"; do
        for arm in "${arms[@]}"; do attempt "$task" "$arm" "$n"; done
        pair=$runs/pair-$task-$n
        if [ -f "$runs/$task-free-$n/check/finished.kicad_pcb" ] \
            && [ -f "$runs/$task-pkidl-$n/check/finished.kicad_pcb" ] && [ ! -e "$pair" ]; then
            checker pair "$task" "/runs/$task-free-$n/check/finished.kicad_pcb" \
                "/runs/$task-pkidl-$n/check/finished.kicad_pcb" "/runs/pair-$task-$n"
        fi
    done
done
say "all done"
