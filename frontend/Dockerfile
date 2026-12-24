# ---- Stage 1: build the React SPA + widget bundle --------------------
FROM node:20-alpine AS build

WORKDIR /build
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund 2>/dev/null || npm install --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- Stage 2: static SPA served by nginx ------------------------------
FROM nginx:1.27-alpine

COPY frontend/nginx-static.conf /etc/nginx/conf.d/default.conf
COPY --from=build /build/dist /usr/share/nginx/html

EXPOSE 8080
