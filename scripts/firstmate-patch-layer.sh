#!/usr/bin/env bash
# Keep a Firstmate checkout on branch main at the target revision (the pin in
# nix/pkgs/pins.json) plus the patch layer in blueprint/patches/firstmate/
# (docs/dependencies.md#firstmate-patch-layer).
#
# usage: firstmate-patch-layer.sh [--local] apply|check|verify <checkout> <target> <patch-dir>
#        firstmate-patch-layer.sh refit <checkout> <target> <patch-dir>
#        firstmate-patch-layer.sh undo <checkout>
#   apply   move main to <target> + layer when needed; the last line is
#           "changed" or "unchanged"
#   check   the same decisions and refusals as apply, but move nothing
#   verify  exit 0 only when main is exactly <target> + layer
#   refit   build the layer on <target> like check, and rewrite each patch file
#           that applies there only three-way as the exact patch of its layer
#           commit, so the layer fits a <target> archive that has no history.
#           A refit file prints "refit: <name>". The checkout does not move.
#   undo    move the checkout back under the layer commits at its tip, the
#           ones with a Crewship-Patch trailer; nothing else is dropped
#   --local layer on the checkout's own HEAD (pass HEAD as <target>) and move
#           whatever HEAD is: a detached HEAD or any branch, with local commits
#           under it. That is for a fork, whose own commits are not upstream.
#
# The layer is built to one side, in a temporary index with git commit-tree, and
# the checkout moves only once the whole layer exists: a patch that stops the run
# leaves the checkout as it was. Each commit takes its author, committer, date and
# message from the patch file, plus a Crewship-Patch trailer naming it, so
# one target and one set of patches always give the same sha. That is what makes
# an unchanged host a no-op.
set -euo pipefail

local=0
if [ "${1:-}" = --local ]; then
  local=1
  shift
fi
mode=$1 dir=$2
g() { git -C "$dir" "$@"; }
layer_trailer() { g log -1 --format='%(trailers:key=Crewship-Patch,valueonly)%(trailers:key=Code-Factory-Patch,valueonly)' "$1"; }
# Move the checked-out branch, or a detached HEAD, to <commit>. Not forced: git
# still refuses to overwrite a local change, and the old tip stays in the reflog.
move() { # <commit>
  if branch=$(g symbolic-ref -q --short HEAD); then g checkout --quiet -B "$branch" "$1"; else g checkout --quiet --detach "$1"; fi
}
die() {
  printf '%s\n' "$*" >&2
  exit 1
}

if [ "$mode" = undo ]; then
  head=$(g rev-parse HEAD) base=$head
  while [ -n "$(layer_trailer "$base")" ]; do base=$(g rev-parse "$base^"); done
  [ "$base" != "$head" ] || die "$dir has no patch layer commit at its tip: nothing to undo."
  move "$base"
  echo "moved from $head to $base"
  echo changed
  exit 0
fi

target=$(g rev-parse --verify --quiet "$3^{commit}") || die "$3 is not a commit in $dir."
patch_dir=$(cd "$4" && pwd)
head=$(g rev-parse HEAD)
if [ "$local" = 1 ]; then
  [ "$target" = "$head" ] || die "--local builds the layer on the checkout's own HEAD. Pass HEAD as the target."
  # A re-run rebuilds the layer on what lies under the layer commits at the tip,
  # so an unchanged host is a no-op and an edited patch replaces its commit.
  while [ -n "$(layer_trailer "$target")" ]; do target=$(g rev-parse "$target^"); done
fi

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
gi() { GIT_INDEX_FILE=$tmp/index git -C "$dir" "$@"; }
# Print the tree of <patch> applied to <commit>. A three-way apply uses the blob
# ids the patch records, so upstream edits near a hunk do not break it.
apply_on() { # <commit> <patch>
  gi read-tree "$1" && gi apply --cached --3way "$2" 2>/dev/null && gi write-tree
}

shopt -s nullglob
patches=("$patch_dir"/*.patch)

# Build <target> + layer. A patch whose change upstream already has is skipped:
# applying it changes nothing, or it applies only in reverse. A patch that
# applies neither way stops the run. A patch for a file the checkout lacks is skipped.
layer=$target
for patch in "${patches[@]}"; do
  name=${patch##*/}
  # A patch for a file this checkout lacks (a second mate home) is skipped.
  made=$(git apply --summary "$patch" | sed -n 's/^ create mode [0-7]* //p')
  gone=
  while IFS= read -r f; do
    case $'\n'"$made"$'\n' in *$'\n'"$f"$'\n'*) continue ;; esac
    g cat-file -e "$layer:$f" 2>/dev/null && continue
    [ -z "$(g rev-list --all -- "$f")" ] && { gone=$f; break; }
  done < <(git apply --numstat "$patch" | cut -f3-)
  if [ -n "$gone" ]; then
    echo "skip $name: $gone is not in this checkout"
    continue
  fi
  exact=1
  gi read-tree "$layer" && gi apply --cached --check "$patch" 2>/dev/null || exact=0
  if tree=$(apply_on "$layer" "$patch") && [ "$tree" != "$(g rev-parse "$layer^{tree}")" ]; then
    info=$(g mailinfo "$tmp/msg" /dev/null <"$patch")
    field() { sed -n "s/^$1: //p" <<<"$info"; }
    export GIT_AUTHOR_NAME GIT_AUTHOR_EMAIL GIT_AUTHOR_DATE \
      GIT_COMMITTER_NAME GIT_COMMITTER_EMAIL GIT_COMMITTER_DATE
    GIT_AUTHOR_NAME=$(field Author) GIT_COMMITTER_NAME=$GIT_AUTHOR_NAME
    GIT_AUTHOR_EMAIL=$(field Email) GIT_COMMITTER_EMAIL=$GIT_AUTHOR_EMAIL
    GIT_AUTHOR_DATE=$(field Date) GIT_COMMITTER_DATE=$GIT_AUTHOR_DATE
    message() {
      field Subject
      if [ -s "$tmp/msg" ]; then
        echo
        cat "$tmp/msg"
      fi
    }
    if [ "$mode" = refit ] && [ "$exact" = 0 ]; then
      # The patch file gets the commit without the trailer, which apply adds.
      plain=$(message | g commit-tree --no-gpg-sign "$tree" -p "$layer")
      g format-patch -1 --stdout "$plain" >"$patch"
      echo "refit: $name"
    fi
    layer=$({
      message
      printf '\nCrewship-Patch: %s\n' "$name"
    } | g commit-tree --no-gpg-sign "$tree" -p "$layer")
    echo "applied: $name"
  elif [ -n "${tree:-}" ] ||
    { gi read-tree "$layer" && gi apply --cached --check --reverse "$patch" 2>/dev/null; }; then
    echo "skipped, upstream already has it: $name"
  else
    [ "$local" = 0 ] || fork_hint="This checkout is a fork: it has local commits that change the same code. Port the patch onto it as a local commit, then re-run (blueprint/patches/firstmate/README.md, Fork homes)."
    die "blueprint/patches/firstmate/$name no longer applies to the target revision ($target)." \
      "The checkout is unchanged. Update the patch for the new upstream code," \
      "or delete it if upstream fixed the problem another way, then re-run.${fork_hint:+ $fork_hint}"
  fi
done

branch=$(g symbolic-ref -q --short HEAD || true)
where=${branch:-detached HEAD}

if [ "$mode" = refit ]; then
  echo "$layer"
  exit 0
fi

if [ "$mode" = verify ]; then
  [ "$head" = "$layer" ] && { [ "$local" = 1 ] || [ "$branch" = main ]; } ||
    die "$dir is at $head on $where, not main at $layer: the target" \
      "revision ($target) plus the patch layer."
  echo "$layer"
  exit 0
fi

if [ "$head" = "$layer" ]; then
  [ "$local" = 1 ] || [ "$branch" = main ] ||
    echo "$dir matches the target revision plus the patch layer, but it is on $where." \
      "Firstmate expects a named branch and verification requires main; run" \
      "\`git checkout main\` there. Provisioning does not change the branch."
  echo unchanged
  exit 0
fi

if [ "$local" = 0 ]; then
  [ "$branch" = main ] ||
    die "$dir is checked out on $where instead of main. Switch to main yourself;" \
      "provisioning will not move another branch or a detached HEAD. A fork that" \
      "keeps its own commits layers on its own HEAD instead:" \
      "bash $0 --local apply $dir HEAD $patch_dir"

  # Every commit main has beyond upstream must be a layer commit, marked by its
  # Crewship-Patch trailer. The rebuilt layer replaces them all, so an edited,
  # added or dropped patch needs no manual reset and nothing else can be lost.
  # Migration: layers built before the Crewship rename carry Code-Factory-Patch;
  # the first apply replaces them with Crewship-Patch commits.
  upstream=$(g rev-parse --verify --quiet origin/main) || upstream=$target
  g merge-base "$head" "$target" "$upstream" >/dev/null ||
    die "$dir at $head shares no history with the target revision ($target)."
  for commit in $(g rev-list "$head" --not "$target" "$upstream"); do
    [ -n "$(layer_trailer "$commit")" ] ||
      die "$dir carries local commit $commit, which is not upstream and not a" \
        "patch layer commit (no Crewship-Patch trailer). Provisioning never" \
        "discards local work. Push or move that commit, then re-run. A fork that" \
        "keeps its own commits layers on its own HEAD instead:" \
        "bash $0 --local apply $dir HEAD $patch_dir"
  done
fi

if [ "$mode" = check ]; then
  echo "would move $where from $head to $layer"
  echo changed
  exit 0
fi

# Not a forced checkout: the tree is clean, git still refuses to overwrite a
# local change, and the old tip stays in the reflog. undo drops the layer commits.
move "$layer"
echo "moved $where from $head to $layer"
echo "undo: bash $0 undo $dir"
echo changed
