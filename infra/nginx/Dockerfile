FROM nginx:1.27-alpine

RUN apk add --no-cache curl gettext \
    && rm -rf /var/cache/apk/*

COPY infra/nginx/nginx.conf /etc/nginx/nginx.conf
COPY infra/nginx/conf.d/ /etc/nginx/templates-confd/

# envsubst-render the site template into conf.d at container start
COPY infra/nginx/docker-entrypoint.sh /docker-entrypoint.d/40-render-aether-conf.sh
RUN chmod +x /docker-entrypoint.d/40-render-aether-conf.sh \
    && mkdir -p /etc/nginx/conf.d && rm -f /etc/nginx/conf.d/default.conf

EXPOSE 80 443
