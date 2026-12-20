# syntax=docker/dockerfile:1
# CallMind AI web image: builds the React app, then serves it with Caddy, which also terminates
# HTTPS (automatic certificates) and proxies /api to the backend. Config: infrastructure/caddy.
FROM node:22-alpine AS build
WORKDIR /web
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM caddy:2-alpine AS runtime
COPY --from=build /web/dist /srv
EXPOSE 80 443
