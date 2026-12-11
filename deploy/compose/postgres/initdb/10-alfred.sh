#!/bin/sh
# Alfred's role and database, made once, when the cluster is new (the image runs
# what is in /docker-entrypoint-initdb.d on an empty volume, as the superuser).
#
# Alfred never signs in as the superuser. Its role owns its database, which is
# all its migrations need, the two trusted extensions included; vector is not a
# trusted extension, so the superuser creates it here, and m0001's own
# CREATE EXTENSION IF NOT EXISTS vector is then a no-op.
#
# The password goes from its secret to psql by \set and a backquoted cat: it is
# never an argument of a process, where ps would show it.
set -eu

psql --set=ON_ERROR_STOP=1 --username="$POSTGRES_USER" --dbname=postgres <<'SQL'
\set alfred_password `cat /run/secrets/alfred_password`
CREATE ROLE alfred LOGIN PASSWORD :'alfred_password';
CREATE DATABASE alfred OWNER alfred TEMPLATE template0;
SQL

psql --set=ON_ERROR_STOP=1 --username="$POSTGRES_USER" --dbname=alfred <<'SQL'
CREATE EXTENSION IF NOT EXISTS vector;
SQL
