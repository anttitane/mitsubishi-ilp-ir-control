#!/usr/bin/env bash
# Generate a private local Root CA and ECDSA server certificate for Mitsubishi ILP IR Control.
# Usage: sudo ./scripts/generate_certs.sh <TARGET_IP> [HOSTNAME] [OUT_DIR]
# Example: sudo ./scripts/generate_certs.sh 192.0.2.10 mitsubishi-ilp /etc/mitsubishi-ilp/tls

set -euo pipefail

if [[ $# -lt 1 || -z "${1:-}" ]]; then
  echo "Usage: $0 <TARGET_IP> [HOSTNAME] [OUT_DIR]" >&2
  echo "Example: sudo $0 192.0.2.10 mitsubishi-ilp /etc/mitsubishi-ilp/tls" >&2
  exit 1
fi

TARGET_IP="$1"
HOSTNAME_VAL="${2:-$(hostname -s)}"
OUT_DIR="${3:-/etc/mitsubishi-ilp/tls}"
SERVICE_GROUP="${SERVICE_GROUP:-ilp}"
CA_DAYS="${CA_DAYS:-18250}"
CERT_DAYS="${CERT_DAYS:-825}"

if ! command -v openssl >/dev/null 2>&1; then
  echo "Error: openssl is required." >&2
  exit 1
fi

umask 077
mkdir -p "${OUT_DIR}"

CA_KEY="${OUT_DIR}/ca.key"
CA_CRT="${OUT_DIR}/ca.crt"
SERVER_KEY="${OUT_DIR}/server.key"
SERVER_CSR="${OUT_DIR}/server.csr"
SERVER_CRT="${OUT_DIR}/server.crt"
EXT_FILE="$(mktemp)"
trap 'rm -f "${EXT_FILE}" "${SERVER_CSR}"' EXIT

if [[ ! -f "${CA_KEY}" || ! -f "${CA_CRT}" ]]; then
  echo "Generating local Root CA (ECDSA P-256, valid ${CA_DAYS} days)..."
  openssl ecparam -name prime256v1 -genkey -noout -out "${CA_KEY}"
  openssl req -x509 -new -nodes -key "${CA_KEY}" -sha256 -days "${CA_DAYS}" \
    -subj "/CN=Mitsubishi ILP Local CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out "${CA_CRT}"
else
  echo "Reusing existing local Root CA at ${CA_CRT}."
fi

echo "Generating server key & certificate for IP:${TARGET_IP}, DNS:${HOSTNAME_VAL} (valid ${CERT_DAYS} days)..."
openssl ecparam -name prime256v1 -genkey -noout -out "${SERVER_KEY}"
openssl req -new -key "${SERVER_KEY}" -subj "/CN=${HOSTNAME_VAL}" -out "${SERVER_CSR}"

cat > "${EXT_FILE}" <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature
extendedKeyUsage=serverAuth
subjectAltName=IP:${TARGET_IP},DNS:${HOSTNAME_VAL},DNS:${HOSTNAME_VAL}.local
EOF

openssl x509 -req -in "${SERVER_CSR}" \
  -CA "${CA_CRT}" -CAkey "${CA_KEY}" -CAcreateserial \
  -out "${SERVER_CRT}" -days "${CERT_DAYS}" -sha256 -extfile "${EXT_FILE}"

# Restrict permissions:
# - ca.key stays root-only (0600) — the web service never needs it
# - server.key is readable by the service group (0640)
# - public certs are 0644
chmod 750 "${OUT_DIR}"
chmod 600 "${CA_KEY}"
chmod 644 "${CA_CRT}" "${SERVER_CRT}"
chmod 640 "${SERVER_KEY}"

if getent group "${SERVICE_GROUP}" >/dev/null 2>&1; then
  chown root:"${SERVICE_GROUP}" "${OUT_DIR}" "${SERVER_KEY}"
  chown root:root "${CA_KEY}" "${CA_CRT}" "${SERVER_CRT}"
fi

echo ""
echo "Certificates generated in ${OUT_DIR}:"
echo "  CA cert (copy PEM into Home Assistant): ${CA_CRT}"
echo "  Server cert:                            ${SERVER_CRT}"
echo "  Server key:                             ${SERVER_KEY}"
echo ""
openssl x509 -in "${SERVER_CRT}" -noout -subject -dates -ext subjectAltName
