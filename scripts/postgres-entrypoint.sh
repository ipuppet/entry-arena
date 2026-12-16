#!/bin/sh
# The official postgres image initialises the cluster from POSTGRES_USER /
# POSTGRES_PASSWORD / POSTGRES_DB.  Entry Arena keeps a single DATABASE_URL as
# the source of truth, so derive those variables from it before handing off to
# the image's own entrypoint.
set -eu

url="${DATABASE_URL:?DATABASE_URL is required}"

case "$url" in
  postgresql+psycopg://*) ;;
  *)
    echo "DATABASE_URL must start with postgresql+psycopg://" >&2
    exit 1
    ;;
esac

rest="${url#*://}"
userinfo="${rest%%@*}"
hostpart="${rest#*@}"
user="${userinfo%%:*}"
password="${userinfo#*:}"
db_part="${hostpart%%\?*}"
db="${db_part##*/}"

# Reject a missing password separator or a missing "/database" segment.
if [ -z "$user" ] || [ -z "$password" ] || [ -z "$db" ] \
  || [ "$user" = "$userinfo" ] || [ "$db" = "$db_part" ]; then
  echo "Invalid DATABASE_URL: expected postgresql+psycopg://user:password@host:port/database" >&2
  exit 1
fi

export POSTGRES_USER="$user"
export POSTGRES_PASSWORD="$password"
export POSTGRES_DB="$db"

exec docker-entrypoint.sh postgres
