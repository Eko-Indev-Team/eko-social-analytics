#!/bin/sh
# NADIA: trust X-Forwarded-For only from the outer reverse proxy / load balancer in front of `web`.
#
# TRUSTED_PROXY_CIDRS (comma- or space-separated IPs/CIDRs) lists the addresses that proxy connects from. For each,
# nginx's realip module replaces $remote_addr with the right-most X-Forwarded-For entry that is NOT trusted, i.e. the
# address the outer proxy itself saw. nginx.conf then overwrites X-Forwarded-For with $remote_addr for the API, so the
# audit trail and login rate limits get the real client and never a value the client wrote.
#
# Empty (default): nothing is trusted and $remote_addr is the direct TCP peer. Runs from the image's
# /docker-entrypoint.d before nginx starts; the root filesystem is read-only, so the snippet goes to /tmp.
# An invalid or catch-all entry stops the container (the entrypoint runs with set -e): fail closed.
set -eu

out=/tmp/nadia-real-ip.conf
tmp="$out.tmp"
rm -f "$out" "$tmp"

cidrs=$(printf '%s' "${TRUSTED_PROXY_CIDRS:-}" | tr ',' ' ')
if [ -z "$(printf '%s' "$cidrs" | tr -d ' \t')" ]; then
    echo "nadia-real-ip: TRUSTED_PROXY_CIDRS is empty; the client IP is the direct peer of nginx"
    exit 0
fi

: > "$tmp"
for cidr in $cidrs; do
    case "$cidr" in
        *[!0-9A-Fa-f:./]*)
            echo "nadia-real-ip: invalid TRUSTED_PROXY_CIDRS entry '$cidr' (IP addresses or CIDR ranges only)" >&2
            rm -f "$tmp"; exit 1 ;;
        0.0.0.0/0|::/0|0.0.0.0|::)
            echo "nadia-real-ip: refusing to trust every address ('$cidr'): clients could forge their IP" >&2
            rm -f "$tmp"; exit 1 ;;
    esac
    printf 'set_real_ip_from %s;\n' "$cidr" >> "$tmp"
done
printf 'real_ip_header X-Forwarded-For;\nreal_ip_recursive on;\n' >> "$tmp"
mv "$tmp" "$out"
echo "nadia-real-ip: trusting X-Forwarded-For from: $cidrs"
