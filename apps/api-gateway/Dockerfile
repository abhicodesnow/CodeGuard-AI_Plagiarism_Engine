# apps/api-gateway/Dockerfile
# Multi-stage build: builder → runtime

FROM node:20-alpine AS builder
WORKDIR /app

# pnpm comes from corepack, at the version package.json pins (packageManager)
RUN corepack enable

# Copy package manifests for dependency install layer cache
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/api-gateway/package.json ./apps/api-gateway/

# Install dependencies exactly as locked (a stale lockfile fails the build)
RUN pnpm install --filter @codeguard/api-gateway --frozen-lockfile

# Copy source and build
COPY apps/api-gateway/src ./apps/api-gateway/src
COPY apps/api-gateway/tsconfig.json ./apps/api-gateway/

WORKDIR /app/apps/api-gateway
RUN pnpm build

# ── Runtime ────────────────────────────────────────────────────────────────────
FROM node:20-alpine AS runtime
WORKDIR /app

# pnpm comes from corepack, at the version package.json pins (packageManager)
RUN corepack enable

COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY apps/api-gateway/package.json ./apps/api-gateway/

# Production dependencies only
RUN pnpm install --filter @codeguard/api-gateway --prod --frozen-lockfile

COPY --from=builder /app/apps/api-gateway/dist ./apps/api-gateway/dist

WORKDIR /app/apps/api-gateway

RUN addgroup -S codeguard && adduser -S codeguard -G codeguard
USER codeguard

EXPOSE 4000

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
  CMD wget -qO- http://localhost:4000/health || exit 1

CMD ["node", "dist/index.js"]
