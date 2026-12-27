# Bounded incremental session telemetry

Owner: the native Hermes Helmet adapter owns source discovery and bounded redaction; the profile wrapper owns policy and collision validation; the scheduled recipient owns eligible selection, accepted fingerprints and receiver acknowledgment state.

Existing recovery receipts remain authoritative. This source change never reruns accepted recovery work, stops an installed hourly job, changes runtime pins, or prunes raw histories, backups, pending memory outboxes, or an existing redacted cache. No merge or deployment is included.

Reproduction: a synthetic normal sync with max-items=1 builds events for all 1,000 Hermes records before choosing one. The wrapper also captures full profile stdout, and the installed Hermes Agent v1.1.1 export_all returns an eager list. Increasing timeout or adding output spooling cannot bound source discovery.

Implement a versioned metadata/selected-session protocol. Metadata discovery must not load message bodies or previews. Source tokens include native transcript revision and source metadata, redaction identity, and source-store identity; unknown API/schema/guard coverage fails closed. Use a consistent read-only source view and preflight message counts and stored byte lengths before selected body conversion. Retain native export representation and force-mode redaction. A changed source token is compared with the accepted content fingerprint; unchanged accepted fingerprints must not cause replay.

Use explicit fixed ceilings for metadata inventory, request bytes/count, per-session messages/raw bytes/encoded bytes, total selected output, process time, and scratch disk. Only one selected body/events set may reside in the importer at a time. Parent subprocess stdout goes to bounded owner-only scratch, stderr is withheld. Validate a complete response before advancing any state. Never silently fall back to the legacy full export.

Across profiles, inventory every identity before body selection; detect collisions and compare selected duplicate records safely, deduplicating only identical snapshots. Bounded selection is not a complete inventory and must never drive cache pruning. This incremental path creates no persistent body cache and performs no pruning.

The scheduled recipient discovers lightweight Codex/Claude file descriptors and Hermes metadata, chooses within its item/byte limits, then loads only selected bodies. Preserve the existing lock and stable IDs. Oversized/malformed/changed records stay pending, with smaller eligible records still able to progress. Receiver acknowledgment failures retain the existing stop/checkpoint semantics.

Synthetic acceptance checks: selected-body call count; unchanged bodies never loaded; same-length edits invalidate source tokens; strict memory/output/scratch bounds; large records do not starve small ones; profile collision rejection; complete-inventory-only pruning; timeout/malformed/partial response/receiver failures do not advance state; retries preserve accepted fingerprints and IDs. Exercise the user entry point against synthetic native SQLite/profile fixtures, with no model call and no live full export. Keep synthetic diagnostics small on hosts with limited free disk.

Delivery spans the native adapter, profile wrapper and scheduled recipient. Obtain review bound to the exact source heads and exercise their protocol together. Changes remain unmerged and undeployed for operator review.

Acceptance adjustment: a metadata-only deployment check found ordinary sessions exceeding the initial 1 MiB stored-source ceiling. Raise that fixed ceiling to 16 MiB, retaining the independent 2,000-message, 32 KiB metadata, 8 MiB encoded-record, 16 MiB total-output and timeout bounds. A synthetic multi-megabyte session must export successfully; a source above 16 MiB must remain pending before body loading and must not block smaller records. This changes no identities, redaction, receiver checkpoints or historical replay rules.
