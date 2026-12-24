#!/bin/sh
# Render the aether site template with envsubst on container start.
set -e
SITE_HOST=$(echo "$SITE_URL" | sed -E 's#^https?://##; s#[:/].*##')
export SITE_HOST
DJANGO_ADMIN_URL="${DJANGO_ADMIN_URL:-django-admin}"
export DJANGO_ADMIN_URL
envsubst '${SITE_HOST} ${CUSTOM_DOMAINS} ${DJANGO_ADMIN_URL}' \
  < /etc/nginx/templates-confd/aether.conf.template \
  > /etc/nginx/conf.d/aether.conf
