#!/bin/sh
# Local S3-compatible storage for development (SeaweedFS).
# Writes the S3 identity file from environment variables, so no credentials live in the repo.
set -eu
: "${S3_ACCESS_KEY_ID:?S3_ACCESS_KEY_ID is required}"
: "${S3_SECRET_ACCESS_KEY:?S3_SECRET_ACCESS_KEY is required}"

mkdir -p /etc/seaweedfs /data
cat > /etc/seaweedfs/s3.json <<EOF
{
  "identities": [
    {
      "name": "callmind",
      "credentials": [{"accessKey": "${S3_ACCESS_KEY_ID}", "secretKey": "${S3_SECRET_ACCESS_KEY}"}],
      "actions": ["Admin", "Read", "List", "Tagging", "Write"]
    }
  ]
}
EOF

exec weed server \
  -dir=/data \
  -ip.bind=0.0.0.0 \
  -master.volumeSizeLimitMB=1024 \
  -volume.max=0 \
  -s3 -s3.port=8333 -s3.config=/etc/seaweedfs/s3.json
