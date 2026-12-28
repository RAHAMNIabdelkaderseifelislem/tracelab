# TraceLab dashboard image (Next.js standalone output).
# Build from the repository root:
#   docker build -f docker/web.Dockerfile -t tracelab/web:local .
FROM node:20-slim AS build
WORKDIR /repo

COPY package.json package-lock.json ./
COPY apps/web/package.json ./apps/web/
# `npm install`, not `npm ci`: this build context only carries apps/web's
# manifest, so there is no workspace lockfile to install from. hadolint's DL3016
# (pin versions) does not apply for the same reason - the manifest pins them.
# hadolint ignore=DL3016
RUN npm install --workspace @tracelab/web --include-workspace-root --ignore-scripts

COPY apps/web ./apps/web
RUN npm run build --workspace @tracelab/web

FROM node:20-slim AS runtime
ENV NODE_ENV=production
ENV PORT=3000
WORKDIR /app
RUN useradd --system --uid 10002 tracelab

COPY --from=build /repo/apps/web/.next/standalone ./
COPY --from=build /repo/apps/web/.next/static ./apps/web/.next/static
COPY --from=build /repo/apps/web/public ./apps/web/public

USER tracelab
EXPOSE 3000
CMD ["node", "apps/web/server.js"]
