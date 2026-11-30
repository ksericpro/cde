# Stage 1: Build static Go binary (zero external dependencies)
FROM golang:1.23-alpine AS builder

WORKDIR /build
COPY go.mod ./
COPY *.go ./

RUN CGO_ENABLED=0 GOOS=linux go build -ldflags="-s -w" -o /build/cde-portal .

# Stage 2: Minimal runtime image
FROM alpine:3.20

RUN apk add --no-cache ca-certificates tzdata \
 && addgroup -S portal && adduser -S portal -G portal

WORKDIR /app
COPY --from=builder /build/cde-portal ./cde-portal
COPY public/ ./public/

RUN chown -R portal:portal /app
USER portal

EXPOSE 8888

HEALTHCHECK --interval=15s --timeout=3s --start-period=5s --retries=3 \
  CMD wget -qO- http://127.0.0.1:8888/health >/dev/null 2>&1 || exit 1

CMD ["./cde-portal"]
