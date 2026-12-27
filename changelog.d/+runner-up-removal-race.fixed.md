`runner-up-maintain image` now ignores `docker rm --force` exit 1 when Docker reports only already-in-progress container removals, so `runner-up-image.service` succeeds after the image build.
