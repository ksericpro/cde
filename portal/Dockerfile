FROM node:20-alpine

WORKDIR /app

ENV UV_THREADPOOL_SIZE=32

# Copy application source (zero external npm dependencies required)
COPY src/ ./src/
COPY public/ ./public/

USER node

EXPOSE 8888

HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1:8888/health >/dev/null 2>&1 || exit 1

CMD ["node", "src/server.js"]
