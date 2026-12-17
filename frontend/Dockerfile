FROM node:20-alpine AS build
WORKDIR /fe
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

FROM caddy:2-alpine
COPY --from=build /fe/dist /srv
COPY Caddyfile /etc/caddy/Caddyfile
