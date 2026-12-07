# infra/minio/Dockerfile
#
# MinIO server + client (mc), built from upstream source at pinned releases.
# MinIO no longer publishes images (minio/minio and minio/mc are gone from
# Docker Hub), so docker compose builds this on the first `up` — a few minutes,
# then cached. Both the minio and minio-init services run this image.
#
# Bumping a release here? Change the image tag in docker-compose.yml too, so
# existing machines rebuild instead of reusing the old image.

FROM golang:1.24-alpine AS build

ARG MINIO_RELEASE=RELEASE.2024-06-04T19-20-08Z
ARG MC_RELEASE=RELEASE.2024-06-01T15-03-35Z

# Static binaries without debug info (-s -w): about a third smaller
ENV CGO_ENABLED=0
RUN go install -trimpath -ldflags="-s -w" github.com/minio/minio@${MINIO_RELEASE} \
 && go install -trimpath -ldflags="-s -w" github.com/minio/mc@${MC_RELEASE}

FROM alpine:3.20

COPY --from=build /go/bin/minio /go/bin/mc /usr/local/bin/

EXPOSE 9000 9001
ENTRYPOINT ["minio"]
CMD ["server", "/data"]
