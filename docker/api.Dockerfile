# TraceLab API image.
# Build from the repository root:
#   docker build -f docker/api.Dockerfile -t tracelab/api:local .
FROM node:20-slim AS build
WORKDIR /repo

COPY package.json package-lock.json ./
COPY tsconfig.base.json tsconfig.json ./
COPY packages/core/package.json packages/core/
COPY packages/evaluators/package.json packages/evaluators/
COPY packages/sdk/package.json packages/sdk/
COPY apps/api/package.json apps/api/
COPY apps/web/package.json apps/web/

RUN npm ci --ignore-scripts

COPY packages ./packages
COPY apps/api ./apps/api

RUN npm run build --workspace @tracelab/core \
 && npm run build --workspace @tracelab/evaluators \
 && npm run build --workspace @tracelab/api

FROM node:20-slim AS runtime
ENV NODE_ENV=production
WORKDIR /app
RUN useradd --system --uid 10001 tracelab

COPY --from=build /repo/node_modules ./node_modules
COPY --from=build /repo/packages/core/dist ./packages/core/dist
COPY --from=build /repo/packages/core/package.json ./packages/core/
COPY --from=build /repo/packages/evaluators/dist ./packages/evaluators/dist
COPY --from=build /repo/packages/evaluators/package.json ./packages/evaluators/
COPY --from=build /repo/apps/api/dist ./apps/api/dist
COPY --from=build /repo/apps/api/package.json ./apps/api/
COPY db ./db

USER tracelab
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
  CMD node -e "fetch('http://127.0.0.1:8787/health').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"

CMD ["node", "apps/api/dist/serve.js"]
