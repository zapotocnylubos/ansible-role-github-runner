# Changelog

## 1.0.0 (2026-12-29)

- Self-hosted GitHub Actions runners on a machine of their own: GitHub's runner controller on a single-node k3s, a fresh
  runner for every job, none when there is nothing to do.
- Docker in every job, mirrors of Docker Hub and ghcr.io, and a BuildKit whose cache the jobs share.
- When the runners must be replaced, running jobs finish first and queued ones wait at GitHub.
- A k3s the role did not make is refused.
