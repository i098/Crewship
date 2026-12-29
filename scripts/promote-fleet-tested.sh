#!/usr/bin/env bash
set -euo pipefail

REMOTE="${REMOTE:-origin}"
BRANCH_REF="${BRANCH_REF:-refs/heads/fleet-tested}"
MAIN_REF="${MAIN_REF:-refs/remotes/origin/main}"
MIN_COMMIT="${MIN_COMMIT:-426b185b32f7197c238af642f8a91d9f6f348902}"
EVENT_NAME="${EVENT_NAME:-}"
TARGET_SHA="${TARGET_SHA:-}"
WR_EVENT="${WR_EVENT:-}"
WR_HEAD_BRANCH="${WR_HEAD_BRANCH:-}"
WR_CONCLUSION="${WR_CONCLUSION:-}"
GITHUB_REPOSITORY="${GITHUB_REPOSITORY:-}"

SHA_RE='^[0-9a-f]{40}$'

case "$EVENT_NAME" in
  workflow_run)
    if [[ "$WR_EVENT" != "push" || "$WR_HEAD_BRANCH" != "main" || "$WR_CONCLUSION" != "success" ]]; then
      echo "Skipping workflow_run (event=${WR_EVENT}, branch=${WR_HEAD_BRANCH}, conclusion=${WR_CONCLUSION})."
      exit 0
    fi
    ;;
  workflow_dispatch)
    if [[ -z "$TARGET_SHA" ]]; then
      TARGET_SHA="$(git rev-parse "$MAIN_REF")"
    fi
    ;;
  *)
    echo "Unsupported event: ${EVENT_NAME}" >&2
    exit 1
    ;;
esac

if [[ ! "$TARGET_SHA" =~ $SHA_RE ]]; then
  echo "Invalid target SHA: ${TARGET_SHA}" >&2
  exit 1
fi

if [[ ! "$MIN_COMMIT" =~ $SHA_RE ]]; then
  echo "Invalid minimum commit SHA: ${MIN_COMMIT}" >&2
  exit 1
fi

if [[ -z "$GITHUB_REPOSITORY" ]]; then
  echo "GITHUB_REPOSITORY must be set." >&2
  exit 1
fi

if ! git cat-file -e "${TARGET_SHA}^{commit}" 2>/dev/null; then
  echo "Target commit ${TARGET_SHA} is not present in this checkout." >&2
  exit 1
fi

if ! git merge-base --is-ancestor "$TARGET_SHA" "$MAIN_REF"; then
  echo "Target commit ${TARGET_SHA} is not on ${MAIN_REF}." >&2
  exit 1
fi

if ! git merge-base --is-ancestor "$MIN_COMMIT" "$TARGET_SHA"; then
  echo "Target commit ${TARGET_SHA} precedes minimum baseline ${MIN_COMMIT}." >&2
  exit 1
fi

handle_not_ready() {
  local message="$1"
  if [[ "$EVENT_NAME" == "workflow_run" ]]; then
    echo "$message"
    exit 0
  fi
  echo "$message" >&2
  exit 1
}

check_workflow() {
  local workflow="$1"
  local runs_json
  runs_json="$(gh api --paginate --slurp "repos/${GITHUB_REPOSITORY}/actions/workflows/${workflow}/runs?head_sha=${TARGET_SHA}&branch=main&event=push&per_page=100")"
  local latest_json
  latest_json="$(printf '%s' "$runs_json" | jq -c --arg sha "$TARGET_SHA" '
    [
      (if type == "array" then .[] else . end)
      | (.workflow_runs // [])[]
      | select(.head_sha == $sha and .head_branch == "main" and .event == "push")
    ]
    | sort_by(.id)
    | last // empty
  ')"
  if [[ -z "$latest_json" ]]; then
    handle_not_ready "Waiting: ${workflow} has no push run on main for ${TARGET_SHA}."
  fi
  local run_id status conclusion
  run_id="$(printf '%s' "$latest_json" | jq -r '.id')"
  status="$(printf '%s' "$latest_json" | jq -r '.status')"
  conclusion="$(printf '%s' "$latest_json" | jq -r '.conclusion // ""')"
  if [[ "$status" != "completed" || "$conclusion" != "success" ]]; then
    handle_not_ready "Not promoting: ${workflow} run ${run_id} for ${TARGET_SHA} has status=${status}, conclusion=${conclusion}."
  fi
  if [[ "$workflow" == "nix.yml" ]]; then
    local jobs_json missing_jobs
    jobs_json="$(gh api --paginate --slurp "repos/${GITHUB_REPOSITORY}/actions/runs/${run_id}/jobs?per_page=100")"
    missing_jobs="$(printf '%s' "$jobs_json" | jq -r '
      (
        [
          (if type == "array" then .[] else . end)
          | (.jobs // [])[]
        ]
      ) as $jobs
      | ["build", "cache"]
      | map(select(. as $name | any($jobs[]; .name == $name and .status == "completed" and .conclusion == "success") | not))
      | join(", ")
    ')"
    if [[ -n "$missing_jobs" ]]; then
      handle_not_ready "Not promoting: nix.yml run ${run_id} did not succeed for job(s): ${missing_jobs}."
    fi
  fi
}

check_workflow "ci.yml"
check_workflow "nix.yml"

remote_lines="$(git ls-remote --heads "$REMOTE" "$BRANCH_REF")"
if [[ -n "$remote_lines" ]]; then
  line_count="$(printf '%s\n' "$remote_lines" | wc -l | tr -d ' ')"
  if [[ "$line_count" -ne 1 ]]; then
    echo "Unexpected multiple remote refs for ${BRANCH_REF}: ${remote_lines}" >&2
    exit 1
  fi
  current_sha="$(printf '%s' "$remote_lines" | awk '{print $1}')"
  current_ref="$(printf '%s' "$remote_lines" | awk '{print $2}')"
  if [[ "$current_ref" != "$BRANCH_REF" || ! "$current_sha" =~ $SHA_RE ]]; then
    echo "Malformed remote ref output for ${BRANCH_REF}: ${remote_lines}" >&2
    exit 1
  fi
  if [[ "$current_sha" == "$TARGET_SHA" ]]; then
    echo "Already promoted: ${BRANCH_REF} is at ${TARGET_SHA}."
    exit 0
  fi
  if ! git cat-file -e "${current_sha}^{commit}" 2>/dev/null; then
    echo "Current ${BRANCH_REF} commit ${current_sha} is not present in this checkout." >&2
    exit 1
  fi
  if git merge-base --is-ancestor "$TARGET_SHA" "$current_sha"; then
    echo "Skipping stale commit ${TARGET_SHA}; ${BRANCH_REF} is already at newer commit ${current_sha}."
    exit 0
  fi
  if ! git merge-base --is-ancestor "$current_sha" "$TARGET_SHA"; then
    echo "Refusing non-fast-forward update of ${BRANCH_REF} from ${current_sha} to ${TARGET_SHA}." >&2
    exit 1
  fi
fi

git push "$REMOTE" "${TARGET_SHA}:${BRANCH_REF}"
echo "Promoted ${BRANCH_REF} to ${TARGET_SHA}."
