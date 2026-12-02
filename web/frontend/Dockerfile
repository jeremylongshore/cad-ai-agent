# The local workstation uses Vite's development-only login.
FROM node:22-bookworm-slim

WORKDIR /home/node/workspace
RUN chown node:node .
USER node
COPY --chown=node:node package.json package-lock.json ./
RUN npm ci
COPY --chown=node:node index.html vite.config.js ./
COPY --chown=node:node public/ public/
COPY --chown=node:node src/ src/

EXPOSE 3000
CMD ["npm", "run", "dev", "--", "--host", "0.0.0.0", "--strictPort"]
