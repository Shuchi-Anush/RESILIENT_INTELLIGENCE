FROM node:24.24.0-bookworm-slim
ENV NEXT_TELEMETRY_DISABLED=1 RI_LAUNCH_BUILD=1
WORKDIR /ri/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN node -e "if(process.versions.node!==require('./package.json').engines.node)process.exit(1)" \
    && npm ci --no-fund --no-audit
COPY frontend/next.config.ts frontend/postcss.config.mjs frontend/next-env.d.ts frontend/tsconfig.json ./
COPY frontend/src ./src
RUN npm run build && chown -R node:node .next
ENV NODE_ENV=production RI_API_BACKEND_URL=http://127.0.0.1:8153
USER node
CMD ["node", "node_modules/next/dist/bin/next", "start", "--hostname", "0.0.0.0", "--port", "3000"]
