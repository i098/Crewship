#!/usr/bin/env bash
# Run the database service tests without access to the host Docker daemon.
set -euo pipefail
root=$(git rev-parse --show-toplevel)
lab="crewship-postgres-test-$$"
docker=(docker)
if [ ! -w /var/run/docker.sock ]; then docker=(sudo -n docker); fi
trap '"${docker[@]}" rm -f "$lab" >/dev/null 2>&1 || true' EXIT
# The lab and the images its tests pull come through mirror.gcr.io, Google's Docker Hub mirror: an anonymous
# Docker Hub pull can be refused, which failed every shard before a test ran.
# The lab daemon falls back to Docker Hub only for an image the mirror cannot serve.
# CI sets CREWSHIP_LAB_IMAGE to the image it loads from its Actions cache, so this run does not pull it.
"${docker[@]}" run --detach --rm --privileged --name "$lab" \
  --env DOCKER_TLS_CERTDIR= --volume "$root:/src:ro" \
  "${CREWSHIP_LAB_IMAGE:-mirror.gcr.io/library/docker:dind}" --storage-driver=vfs --registry-mirror=https://mirror.gcr.io >/dev/null
# CREWSHIP_TEST_SHARD=K/N runs one slice; each slice has its own lab, so fixed container names and ports never collide.
"${docker[@]}" exec ${CREWSHIP_TEST_SHARD:+--env CREWSHIP_TEST_SHARD="$CREWSHIP_TEST_SHARD"} "$lab" sh -ec '
  timeout 90 sh -c "until docker info >/dev/null 2>&1; do sleep 1; done"
  apk add --no-cache python3 py3-pip bash nodejs postgresql-client
  python3 -m venv /lab-venv
  /lab-venv/bin/pip install uv
  UV_PROJECT_ENVIRONMENT=/lab-venv /lab-venv/bin/uv sync --locked --group dev --project /src
  export PATH=/lab-venv/bin:$PATH CREWSHIP_POSTGRES_LAB=1
  python -m pytest -q -p no:cacheprovider /src/tests/test_project_databases.py /src/tests/test_removed_backend.py /src/tests/test_fleet_units.py /src/tests/test_configuration.py /src/tests/test_provisions.py /src/tests/test_readme.py
  ansible-playbook -i /src/blueprint/ansible/inventory.yml /src/blueprint/ansible/site.yml --syntax-check
'
