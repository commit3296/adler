# Multi-stage build for the `adler` CLI.
# Build:  docker build -t adler .
# Run:    docker run --rm adler alice

# Build the assets that rust-embed reads while compiling adler-server.
FROM node:24-bookworm-slim@sha256:57701ab7c5e907b8a28c043c4ae5dad66156fc2016bc05602f07d688cf2c0202 AS web
WORKDIR /web
COPY adler-server/web/package*.json ./
RUN npm ci
COPY adler-server/web/ ./
RUN npm run build

# Builder and runtime must share a Debian release so glibc versions match.
FROM rust:1-slim-bookworm@sha256:47145dcd375f5f2a29b245a79009b5a341c6001cf42e9bff5f5e5ab9f4abf16a AS builder
WORKDIR /src
# Copy the whole workspace; .dockerignore keeps target/ and the cache out.
COPY . .
COPY --from=web /web/dist ./adler-server/web/dist
RUN --mount=type=cache,id=adler-registry,target=/usr/local/cargo/registry,sharing=locked \
    --mount=type=cache,id=adler-target,target=/src/target,sharing=locked \
    cargo build --locked --release -p adler-cli && cp target/release/adler /usr/local/bin/adler

FROM debian:bookworm-slim@sha256:8fc23199a66929a35c183c2592c022cd5a99f07fd512fc0e1b9cee4b7329fe2c AS runtime
# reqwest uses rustls, but TLS still needs the system root certificates.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=builder /usr/local/bin/adler /usr/local/bin/adler
# Cache lives here; mount a volume to persist it across runs.
ENV XDG_CACHE_HOME=/tmp/cache
ENTRYPOINT ["adler"]
CMD ["--help"]
