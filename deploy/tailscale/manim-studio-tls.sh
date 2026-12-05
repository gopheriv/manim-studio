#!/bin/sh
# Serve this node's Tailscale HTTPS certificate (Let's Encrypt, for its *.ts.net name) from nginx, and reload nginx
# when it changes. manim-studio-tls.timer runs it daily; `tailscale cert` renews the certificate before it expires.
#
# /etc/manim-studio/tls.env (root, 0600):
#   MANIM_STUDIO_TLS_DOMAIN=NODE.TAILNET.ts.net   # this node's MagicDNS name, without the trailing dot
#   MANIM_STUDIO_TLS_DIR=/etc/manim-studio/tls    # the same directory Compose mounts as MANIM_STUDIO_TLS_DIR
set -eu

domain=${MANIM_STUDIO_TLS_DOMAIN:?Set MANIM_STUDIO_TLS_DOMAIN to the ts.net name of this node}
dir=${MANIM_STUDIO_TLS_DIR:?Set MANIM_STUDIO_TLS_DIR to the directory nginx reads site.crt and site.key from}
dir=${dir%/}
nginx_gid=${MANIM_STUDIO_NGINX_GID:-101}                # the web image's unprivileged nginx group
min_seconds=${MANIM_STUDIO_TLS_MIN_SECONDS:-86400}      # never install a certificate with under a day left

umask 077
install -d -m 0755 "$dir"
work=$(mktemp -d "$dir/.renew.XXXXXX")
trap 'rm -rf "$work"' EXIT
trap 'exit 1' INT TERM

tailscale cert --cert-file "$work/site.crt" --key-file "$work/site.key" "$domain"

fingerprint() { openssl x509 -in "$1" -noout -fingerprint -sha256; }

# Check the pair before nginx can see it: the name, a chain the system trusts, time left, and a matching key.
openssl x509 -in "$work/site.crt" -noout -ext subjectAltName | tr ',' '\n' | sed 's/^ *//' | grep -Fqx "DNS:$domain" \
  || { echo "The certificate does not name $domain." >&2; exit 1; }
openssl verify -untrusted "$work/site.crt" "$work/site.crt" >/dev/null \
  || { echo "The certificate does not chain to a publicly trusted root." >&2; exit 1; }
openssl x509 -in "$work/site.crt" -noout -checkend "$min_seconds" >/dev/null \
  || { echo "The certificate expires within $min_seconds seconds; not installing it." >&2; exit 1; }
[ "$(openssl x509 -in "$work/site.crt" -noout -pubkey | openssl sha256)" = \
  "$(openssl pkey -in "$work/site.key" -pubout | openssl sha256)" ] \
  || { echo "The key does not match the certificate." >&2; exit 1; }

if cmp -s "$work/site.crt" "$dir/site.crt" && cmp -s "$work/site.key" "$dir/site.key"; then
  echo "Certificate for $domain unchanged: $(openssl x509 -in "$dir/site.crt" -noout -enddate)"
  changed=no
else
  chown "0:$nginx_gid" "$work/site.key" && chmod 0640 "$work/site.key"
  chown 0:0 "$work/site.crt" && chmod 0644 "$work/site.crt"
  # Same filesystem, so each rename is atomic; nginx reads neither until the reload below.
  mv -f "$work/site.key" "$dir/site.key"
  mv -f "$work/site.crt" "$dir/site.crt"
  echo "Installed the certificate for $domain: $(openssl x509 -in "$dir/site.crt" -noout -enddate)"
  changed=yes
fi

# Reload every running web container that mounts this directory (the staging stack and any restore-drill stack),
# then check that each one serves the installed certificate.
expected=$(fingerprint "$dir/site.crt")
status=0
for container in $(docker ps --filter label=com.docker.compose.service=web --format '{{.Names}}'); do
  docker inspect --format '{{range .Mounts}}{{println .Source}}{{end}}' "$container" | grep -Fqx "$dir" || continue
  [ "$changed" = yes ] && docker exec "$container" nginx -s reload
  address=$(docker port "$container" 8443/tcp | head -n 1)
  served=
  attempt=0
  while [ "$attempt" -lt 30 ]; do
    served=$(openssl s_client -connect "$address" -servername "$domain" </dev/null 2>/dev/null \
      | openssl x509 -noout -fingerprint -sha256 2>/dev/null || true)
    [ "$served" = "$expected" ] && break
    attempt=$((attempt + 1))
    sleep 1
  done
  if [ "$served" = "$expected" ]; then
    echo "$container serves the installed certificate at $address."
  else
    echo "$container at $address still serves another certificate after a reload." >&2
    status=1
  fi
done
exit "$status"
