#!/bin/sh
# Point this repo's git at the versioned hook folder.
# Run once after cloning.
set -e
cd "$(git rev-parse --show-toplevel)"
git config core.hooksPath .githooks
chmod +x .githooks/*
echo "hooks active: $(git config --get core.hooksPath)"
