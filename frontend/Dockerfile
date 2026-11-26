# ---- build stage ----
FROM node:20-alpine AS build
WORKDIR /app
# The lockfile pins every package (and its integrity hash): each build installs exactly the same code
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
RUN npm run build

# ---- serve stage ----
FROM nginx:alpine
COPY --from=build /app/dist /usr/share/nginx/html
COPY nginx.conf /etc/nginx/conf.d/default.conf
EXPOSE 80
