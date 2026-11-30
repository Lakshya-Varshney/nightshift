# The NightShift dashboard (web/): a Next.js app in live mode. It is the only dashboard; the control plane serves no page.
# Build context is the repository root, because the app imports ../design/ (tokens). Pinned to the multi-arch index digest of
# node:22-slim (amd64 and arm64 both resolve from it), for the same reason as the main Dockerfile. To move forward on purpose:
# `docker buildx imagetools inspect node:22-slim`. Debian (glibc), not Alpine: Tailwind's and lightningcss's native packages
# are the glibc ones in package-lock.json.
FROM node:22-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb

# Both are fixed at build time: Next bakes the proxy destination into its routes and NEXT_PUBLIC_* into the bundle.
ARG NS_CONTROL_URL=http://control:8088
ENV NS_CONTROL_URL=${NS_CONTROL_URL} \
    NEXT_PUBLIC_DATA_MODE=live \
    NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production

WORKDIR /app
COPY design ./design
COPY web/package.json web/package-lock.json ./web/
WORKDIR /app/web
# devDependencies are needed to build (Tailwind, TypeScript); NODE_ENV=production would skip them.
RUN NODE_ENV=development npm ci --no-audit --no-fund
COPY web ./
RUN npm run build && chown -R node:node /app

USER node
EXPOSE 3000
CMD ["npx", "next", "start", "-H", "0.0.0.0", "-p", "3000"]
