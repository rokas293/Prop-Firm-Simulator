# syntax=docker/dockerfile:1
# propbt viz frontend: Vite build served by nginx, which also proxies /api to the backend service.
# Build from the REPO ROOT (app/frontend depends on "propbt-viz": "file:../.." , a link to the root package.json):
#   docker build -f docker/frontend.Dockerfile .

# ---- build (glibc image on purpose: the lock file's native rollup binaries are the glibc ones) -----------
FROM node:22-slim AS build
WORKDIR /src
COPY package.json ./package.json
COPY app/frontend/package.json app/frontend/package-lock.json ./app/frontend/
WORKDIR /src/app/frontend
RUN npm ci --no-audit --no-fund
COPY app/frontend/ ./
RUN npm run build

# ---- runtime: nginx's official non-root image (listens on 8080) ------------------------------------------
FROM nginxinc/nginx-unprivileged:alpine AS runtime
COPY docker/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/app/frontend/dist /usr/share/nginx/html
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "-q", "--spider", "http://127.0.0.1:8080/"]
