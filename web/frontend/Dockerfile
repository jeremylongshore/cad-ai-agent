FROM node:22-bookworm-slim AS build

WORKDIR /home/node/workspace
RUN chown node:node .
USER node
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci
COPY --chown=node:node index.html vite.config.js ./
COPY --chown=node:node public/ public/
COPY --chown=node:node src/ src/

RUN npm run build:workstation

FROM caddy:2-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY --chown=1000:1000 Caddyfile /etc/caddy/Caddyfile
COPY --from=build /home/node/workspace/dist/ /srv/workstation/
USER 1000:1000
EXPOSE 3000
