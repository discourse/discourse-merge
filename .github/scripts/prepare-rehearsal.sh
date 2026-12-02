#!/usr/bin/env bash
# Build the dependency trees consumed by bin/review-fixture, without a database.
set -euo pipefail

export BUNDLE_FROZEN=true BUNDLE_PATH=/src/vendor/bundle BUNDLE_WITH=generic_import
export RAILS_ENV=production SKIP_DB_AND_REDIS=1 DISCOURSE_HOSTNAME=merge.example.test
DISCOURSE_SECRET_KEY_BASE=$(openssl rand -hex 64)
export DISCOURSE_SECRET_KEY_BASE

bin/bundle install --jobs 4 --retry 3
pnpm install --frozen-lockfile
# Boot Rails to install locked plugin gems and compile the two runtime JS bundles.
bin/rake assets:precompile:asset_processor assets:precompile:pretty_text
