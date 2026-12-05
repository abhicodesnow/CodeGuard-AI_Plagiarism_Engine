# apps/web/Dockerfile
# Build from the repository root (the app uses the @codeguard/types workspace package):
#   docker build -f apps/web/Dockerfile .
#
# NEXT_PUBLIC_* values are inlined into the browser bundle at build time. They
# are URLs the *browser* calls, so the defaults point at the gateway's published
# port on localhost. Override with --build-arg (or compose build args).

FROM node:20-alpine AS builder
WORKDIR /app

RUN corepack enable && corepack prepare pnpm@9.15.0 --activate

# Dependency layer: manifests only
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/web/package.json ./apps/web/
COPY shared/types/package.json ./shared/types/
RUN pnpm install --filter "@codeguard/web..." --frozen-lockfile \
  || pnpm install --filter "@codeguard/web..."

COPY shared/types ./shared/types
COPY apps/web ./apps/web

ARG NEXT_PUBLIC_API_URL=http://localhost:4000/graphql
ARG NEXT_PUBLIC_WS_URL=ws://localhost:4000/graphql
ARG NEXT_PUBLIC_UPLOAD_URL=http://localhost:4000/graphql
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL} \
    NEXT_PUBLIC_WS_URL=${NEXT_PUBLIC_WS_URL} \
    NEXT_PUBLIC_UPLOAD_URL=${NEXT_PUBLIC_UPLOAD_URL} \
    NEXT_TELEMETRY_DISABLED=1

WORKDIR /app/apps/web
RUN pnpm build

# ── Runtime ────────────────────────────────────────────────────────────────────
FROM node:20-alpine AS runtime
WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN addgroup -S codeguard && adduser -S codeguard -G codeguard

# Standalone server (mirrors the monorepo layout) + static assets
COPY --from=builder --chown=codeguard:codeguard /app/apps/web/.next/standalone ./
COPY --from=builder --chown=codeguard:codeguard /app/apps/web/.next/static ./apps/web/.next/static

USER codeguard

EXPOSE 3000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD wget -qO- http://127.0.0.1:3000/ > /dev/null || exit 1

CMD ["node", "apps/web/server.js"]
