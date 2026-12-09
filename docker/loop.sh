#!/bin/sh
# Run a command every N seconds until stopped.
# Usage: loop.sh <seconds> <command...>
# A failing run is logged and the loop continues (the watchdog detects stale tasks).
# SIGTERM / SIGINT stop the loop: the current run is terminated and we exit 0.
set -u

if [ "$#" -lt 2 ]; then
    echo "usage: loop.sh <seconds> <command...>" >&2
    exit 64
fi

interval=$1
shift
case "$interval" in
    '' | *[!0-9]*)
        echo "loop.sh: interval must be a whole number of seconds, got '$interval'" >&2
        exit 64
        ;;
esac

stop=0
child=0

on_signal() {
    stop=1
    if [ "$child" -ne 0 ]; then
        kill -TERM "$child" 2>/dev/null
    fi
}
trap on_signal TERM INT

while [ "$stop" -eq 0 ]; do
    "$@" &
    child=$!
    wait "$child"
    rc=$?
    child=0
    if [ "$stop" -eq 0 ] && [ "$rc" -ne 0 ]; then
        echo "loop.sh: '$*' exited with status $rc" >&2
    fi
    [ "$stop" -eq 0 ] || break

    sleep "$interval" &
    child=$!
    wait "$child"
    child=0
done

# Let a terminated run finish cleaning up.
wait
exit 0
