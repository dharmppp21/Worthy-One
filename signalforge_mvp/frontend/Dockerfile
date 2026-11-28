# SignalForge frontend — multi-stage build
# Stage 1: Build the React app with Vite
FROM node:20-alpine AS builder

WORKDIR /app

COPY package.json package-lock.json* ./
RUN npm ci --no-audit --no-fund

COPY . .
# The API key the dashboard sends (the VM deploy passes its own; empty falls
# back to the local demo key). Declared here so the npm ci layer stays cached.
ARG VITE_SIGNALFORGE_API_KEY
RUN npm run build

# Stage 2: Serve with nginx
FROM nginx:1.25-alpine

# Copy built assets from the builder stage
COPY --from=builder /app/dist /usr/share/nginx/html

# Copy custom nginx config
COPY nginx.conf /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
