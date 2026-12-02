# Discourse Merge agent guide

Read [README.md](README.md) and [the maintainer guide](docs/MAINTAINERS.md) first.
Follow the host Discourse checkout's `AGENTS.md` and applicable `.skills/` when
changing Ruby, CLI behavior, or specs. Keep this plugin separate from core and
from the generic converter/importer. Use a compatible pinned core for tests.

Use synthetic backups and a disposable environment. Preserve existing transfer
and access semantics unless an intentional change is covered by regression
proof. Keep mapping review, explicit S3 writes, exact-plan approval, verified
handoff, and explicit recovery after mutation as distinct boundaries.
