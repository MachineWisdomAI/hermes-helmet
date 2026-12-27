# Session monitoring

## Bounded hourly telemetry (protocol 2)

`python -m hermes_helmet.session_incremental --mode inventory` reads a complete
metadata inventory without loading message bodies or previews. The selected
mode accepts a bounded JSON request on stdin and exports only named revisions.
The profile wrapper reconciles every configured identity before selecting
bodies; the scheduled recipient retains accepted content fingerprints and
receiver-acknowledgment state. See [the protocol plan](incremental-telemetry-plan.md).

The adapter targets the installed Hermes Agent 1.1.1 SQLite contract. It opens a
consistent read-only view, validates native transcript revision guards, and
uses SQLite `octet_length` plus a hard cell-size limit for byte preflight.
The [SQLite reference](https://www.sqlite.org/lang_corefunc.html#octet_length)
documents that this primitive measures stored text/blob cells from metadata.
Unknown schema, revision guards, byte primitives, or format APIs fail closed.
Native format/hydration code and redaction identity participate in skip tokens.
Same-length edits invalidate them. The selected renderer preserves the native
bulk representation, including inactive rows, and applies the existing native
force-mode redactor; no raw fallback is available.

Fixed ceilings are 100,000 inventory identities, 8 MiB inventory output, 100
selected sessions, 1 MiB request input, 2,000 messages and 16 MiB stored bytes per
selected session (or a stricter configured native message guard), 32 KiB session metadata, 8 MiB per encoded record, and 16 MiB
selected output. Selection and byte preflight happen before body conversion.
Oversized or changed sessions return bounded pending descriptors while smaller
selected sessions can proceed. A complete frame is emitted only after success
and an unchanged redaction identity. Scratch is owner-only, bounded, and removed
on exit. The new path creates no persistent body cache and never prunes any
cache; a bounded selection must never masquerade as a complete inventory.

The three source owners must be installed together through their approved
release/deployment workflow. Protocol 2 never falls back to the old full export.
This source change does not deploy, repin, stop an hourly job, reupload the
completed recovery backlog, or authorize pruning local histories or backups.

## Explicit legacy complete snapshots

The following utility is retained for explicitly scoped manual work. It is not
the hourly discovery path and must not be run to diagnose hourly memory use.

`python -m hermes_helmet.session_snapshot` runs inside one Hermes profile. It
reads the native read-only SessionDB API and applies Hermes's force-mode session
redactor. It retains the complete native transfer projection, including inactive
sessions. It never copies or writes a session database.

Unchanged sessions reuse owner-only, redacted JSON cache entries under
`$HERMES_HOME/cache/helmet-session-snapshots`. The cache key hashes the complete
source record, redaction implementation, registered plugin patterns and scoped
vault redaction values. Source records and vault values are never persisted in
the cache. Changed messages, metadata or redaction rules invalidate the entry.
Deleted sessions are pruned after a complete successful pass. Unsafe cache
permissions or symlinks fail closed.

The default deadline is 20 seconds; `--timeout` overrides it. A cold cache may
need a longer first pass, for example `--timeout 180`, redirected to `/dev/null`
inside each profile during deployment acceptance. A failed pass retains only
completed redacted cache entries, allowing subsequent passes to continue warming.
Callers must check the exit status and discard all stdout on failure. A
multi-profile consumer should buffer and validate all results before publishing
one snapshot, with a single overall deadline. No history window or raw fallback
is used to meet the deadline.

Measured on the deployment's 535-session builder history, initial preparation
took 65 seconds and a subsequent full snapshot took 6.5 seconds. Export across
all five configured homes, including transferring the complete JSONL output,
took 16.9 seconds. These measurements are workload-specific, not a latency SLA.

Cron installation optionally accepts `delivery_target_env` in its reconciliation
and validation program builders. The generated program resolves the existing
target inside the worker and persists an explicit `platform:target` route on the
same job. A missing target aborts before mutation. It does not print the target
or embed it in source. This avoids relying on a gateway environment variable
remaining visible in a later profile-scoped cron execution.
