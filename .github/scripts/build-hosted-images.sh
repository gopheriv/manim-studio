#!/usr/bin/env bash
# Build from the exact revision's tracked files, not an operator's mutable worktree.
set -euo pipefail
if [[ $# != 3 || ! $1 =~ ^[0-9a-f]{40}$ ]]; then
  echo "Usage: $0 FULL_CANDIDATE_COMMIT API_IMAGE_TAG WEB_IMAGE_TAG" >&2
  exit 2
fi

revision=$(git rev-parse --verify "$1^{commit}")
if [[ "$revision" != "$1" ]]; then
  echo "Candidate is not the exact source commit." >&2
  exit 2
fi

for kind in api web; do
  tag=$2
  if [[ "$kind" == web ]]; then
    tag=$3
  fi
  git archive --format=tar "$revision" |
    docker build --build-arg "MANIM_STUDIO_SOURCE_REVISION=$revision" -f "Dockerfile.$kind" -t "$tag" -
done
