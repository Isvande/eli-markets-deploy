#!/usr/bin/env bash
# Start several demo bots at once, each logging to logs/demoNN.log.
# Ctrl-C stops every bot this script started.
#
# Usage: scripts/run_bots.sh FIRST LAST [--with-dan] [options passed to bot.py]
#
# Local concurrency test (run gunicorn with several workers first):
#   scripts/run_bots.sh 1 5 --market 1 --min-wait 0 --max-wait 1 --actions 40
#
# Live site, one round of five plus Handsome Dan:
#   caffeinate -i env ELI_BASE_URL=https://eli-markets-deploy.onrender.com \
#       scripts/run_bots.sh 1 5 --with-dan --min-wait 30 --max-wait 120 --actions 40

set -u

if [ $# -lt 2 ]; then
    echo "usage: $0 FIRST LAST [--with-dan] [bot.py options]" >&2
    exit 1
fi
first=$1
last=$2
shift 2

with_dan=0
if [ "${1:-}" = "--with-dan" ]; then
    with_dan=1
    shift
fi

cd "$(dirname "$0")/.." || exit 1
mkdir -p logs
trap 'kill 0' INT TERM

demo_pids=()
for n in $(seq "$first" "$last"); do
    nn=$(printf "%02d" "$n")
    python3 scripts/bot.py --email "elimarkets-demo$nn@yale.edu" "$@" >> "logs/demo$nn.log" 2>&1 &
    demo_pids+=($!)
    echo "started demo$nn (log: logs/demo$nn.log)"
done

if [ "$with_dan" = 1 ]; then
    # Dan keeps his own slow pace, so only the base URL from the environment applies
    python3 scripts/bot.py --email elimarkets-dan@yale.edu --mode dan >> logs/dan.log 2>&1 &
    dan_pid=$!
    echo "started dan (log: logs/dan.log)"
fi

# Wait for the demo bots only. Dan has no action limit, so waiting on him
# would mean the round never finishes
wait "${demo_pids[@]}"
echo "demo bots $first to $last finished"
if [ "$with_dan" = 1 ]; then
    echo "Dan is still running (pid $dan_pid). Stop him with: kill $dan_pid"
fi
