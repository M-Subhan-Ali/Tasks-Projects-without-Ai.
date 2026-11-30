# User Management frontend: builds the React app and serves it on port 5173.
#
# VITE_API_URL is baked into the JavaScript at BUILD time (Vite replaces
# import.meta.env.VITE_* when it bundles), so it is a build argument, not a
# runtime setting. It is the URL the BROWSER uses to reach the API, so it is
# http://localhost:8000, not the container name.

FROM node:24-alpine

WORKDIR /app

# Dependencies first, exactly as in package-lock.json (npm ci).
COPY package.json package-lock.json ./
RUN npm ci

COPY . .

ARG VITE_API_URL=http://localhost:8000
ENV VITE_API_URL=$VITE_API_URL

# Type-checks and builds into dist/ (test files are excluded by tsconfig.app.json).
RUN npm run build

EXPOSE 5173

# `vite preview` serves the built dist/ folder and sends every page route
# (/departments...) to index.html. --host 0.0.0.0: reachable from outside
# the container. Port 5173 so the origin matches FRONTEND_URL in the API's CORS.
CMD ["npx", "vite", "preview", "--host", "0.0.0.0", "--port", "5173", "--strictPort"]
