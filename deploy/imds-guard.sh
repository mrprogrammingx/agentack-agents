#!/bin/sh
# Only one Docker subnet may reach the instance metadata service (169.254.169.254), which serves the
# instance role's credentials; traffic to it from every other container is dropped. The host itself is
# not affected (its own requests don't pass Docker's forwarding chain).
#
#   imds-guard.sh <subnet>    e.g. 10.203.0.0/28 (AGENT_EGRESS_SUBNET): add or refresh the rules
#   imds-guard.sh --remove    take them away again
#
# The rules sit in a chain of their own, jumped to from DOCKER-USER: Docker creates that chain and never
# flushes it. Running this again replaces the rules instead of adding copies. Run it after Docker has
# started (the systemd unit in deploy/RUNBOOK.md, section 11a, does).
set -eu

CHAIN=AGENTS-IMDS-GUARD
IMDS=169.254.169.254/32

remove() {
    while iptables -D DOCKER-USER -d "$IMDS" -j "$CHAIN" 2>/dev/null; do :; done
    iptables -F "$CHAIN" 2>/dev/null || true
    iptables -X "$CHAIN" 2>/dev/null || true
}

if [ "${1:-}" = "--remove" ]; then
    remove
    echo "metadata guard removed"
    exit 0
fi

SUBNET="${1:-}"
if ! printf '%s' "$SUBNET" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}/([0-9]|[12][0-9]|3[0-2])$'; then
    echo "usage: imds-guard.sh <IPv4 subnet, e.g. 10.203.0.0/28> | --remove" >&2
    exit 2
fi

iptables -n -L DOCKER-USER >/dev/null # Docker must be running: it creates DOCKER-USER
iptables -N "$CHAIN" 2>/dev/null || true
# Build the new rules first, then drop the old ones, so there is never a moment with no DROP.
iptables -A "$CHAIN" -s "$SUBNET" -j RETURN
iptables -A "$CHAIN" -j DROP
while [ "$(iptables -S "$CHAIN" | grep -c -- '-A ')" -gt 2 ]; do
    iptables -D "$CHAIN" 1
done
iptables -C DOCKER-USER -d "$IMDS" -j "$CHAIN" 2>/dev/null || iptables -I DOCKER-USER 1 -d "$IMDS" -j "$CHAIN"
echo "metadata guard: only $SUBNET may reach $IMDS"
