# Changelog

All notable changes to Hermes Helmet are recorded here. The project follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## Unreleased

- Install the bundled first-officer skills for Google Antigravity with
  `helmet install-skills --target antigravity`.
- Pin an optional Codex App Server route for managed workers, with per-role
  reasoning effort and fallback disabled. Existing native routes remain
  available for defaults and deliberate switches.

- Permit bounded multi-megabyte incremental sessions with a 16 MiB stored-source
  ceiling while retaining independent encoded-output and message limits.

- Bound incremental telemetry discovery and selected export before message materialization; retain native redaction, accepted fingerprints, and pending records.

- Restore complete, redacted session snapshots on Hermes Agent 1.1.1 by following
  its moved profile-scoped redaction registries and native persistence export guards.

- Pin the Docker runtime base to Hermes Agent 1.1.1 and use its bundled
  Microsoft Office skill in the writing image.
- Update the runtime image to GitHub CLI 2.108.0, built with Go 1.27.5 and
  x/net 0.64.0.
- Verify the company contract using the worker model's context window or its
  explicit context-file limit.

- Consume review-only enrollments in native requested-review intake. A repository
  accepted through `prepare-repo --purpose review` now has its pending reviewer
  request queued as the ordinary managed review task, without becoming eligible
  for issue dispatch, repair, routes, or the implementation allowlist. The grant
  lives in a separate policy `review_repositories` list (or is projected from
  still-authorized review receipts via `--enrollment-dir` /
  `HERMES_HELMET_ENROLLMENT_DIR`), is re-validated against the enrollment
  ceilings and owners, carries a distinct `review-only` scope through task
  creation and the task body, and survives policy serialization.

- Update the pinned Docker runtime base to Hermes Agent v0.23.3.

- Update the runtime image to GitHub CLI 2.105.0 (Go 1.27.4 and x/net 0.62.0)
  for CVE-2026-78661 and CVE-2026-97054.

- Expose Captain's Bridge walkthrough limits and report precise nested errors.
  `present_chat_work` and `deliver_walkthrough_update` now publish every nested text
  limit (including the 120-character change text and 80-character disposition labels),
  the evidence and item counts, the enums, and which leading steps, relations and links
  are processed (later entries are ignored, not rejected). The schema and the runtime
  validator read one shared source, `mcp/captains-bridge/walkthrough_contract.py`, so
  numerical limits, normalization, evidence grounding and extra-property handling are
  unchanged. Errors name the exact field with zero-based indices, the expected
  constraint and the actual length, never echo source text, and a wrongly typed item,
  change, disposition or entry is a normal tool error. The overall guard remains
  `len(json.dumps(account)) <= 100000`, now described as serialized characters rather
  than UTF-8 bytes. One checked-in synthetic example,
  `mcp/captains-bridge/example-walkthrough.json`, is validated by the tests; the README
  and the observe-chat skill point to it. A non-array `steps`, `relations` or `links`
  value (previously an empty string slipped through, other values crashed) is now rejected.
  The published schema is standard JSON Schema and never excludes a payload the runtime
  accepts: only the processed leading steps, relations and links are constrained
  (`prefixItems`), the empty or null optional `reported`, `disposition` and `change`
  values the runtime treats as absent are allowed, and a link URL may carry the
  surrounding whitespace the runtime trims. The tests check the schema with a
  standard-semantics checker and assert acceptance parity with the runtime.

- Require version bumps only for product changes, while preserving versioning
  for shipped writing guidance and notices. Refresh the image's checksum-pinned
  GitHub CLI to 2.103.0, built with Go 1.27.3 and x/net 0.60.0, to resolve
  CVE-2026-111943 and retire the earlier CLI vulnerability exceptions.

- Route a tracking issue to a different allowlisted implementation repository
  with operator-configured `issue_routes`. The tracking issue stays the delivery
  and acceptance identity; the checkout, opaque canonical branch, pull request,
  required checks, repair, and SHA-bound merge use the implementation
  repository, and the public pull request carries no link to the tracking
  issue. Merged routed code waits in `AWAIT_ACCEPTANCE`; `helmet accept`
  records acceptance explicitly. `helmet adopt-transfer` re-keys a finished or
  blocked root, watch, and checkpoint when a tracking issue moves to another
  allowlisted repository, without a second root or a reset budget. See
  [issue-routing.md](docs/issue-routing.md). Same-repository behavior is
  unchanged.
- Clarify review supervision and truthful continuation in the bundled skills. The shared
  host continuation reference gains one "Supervise pending work" section: pending work
  yields on host delivery or one native schedule; drift (a loop, repeated use of an
  unavailable tool, unrelated investigation) gets one same-task `hermes kanban comment`
  and, if needed, authorized `hermes kanban reclaim`, or a stated blocker. Both were
  checked against Hermes source: a comment is stored and appears in later task context
  (current source also steers a running worker, version dependent), and `reclaim` is an
  authorized same-card retry: termination is best-effort and host-local, the outcome is
  read from the `reclaimed` event, and the task becomes runnable again, so it is not a
  stop or a hold. `helmet-review` and `helmet-write` link to that section instead of
  copying it; `helmet-write` adds its own progress guidance and says plainly that
  `supersede` does not retire the old card and reclaim does not substitute for that,
  so a missing hold is reported as a blocker with artifacts preserved. Instructions
  only: no new command, observer, deadline or authority, and installed copies are
  unchanged.

- Expose **Hermes Helmet: Helmet Write** through the installed plugin and prove the
  writing walkthrough. The Codex and Claude manifests and the marketplace entry now name
  `hermes-helmet:helmet-write` beside `hermes-helmet:helmet-epic`; the canonical
  `skills/helmet-write/` tree is unchanged in layout (no second copy). The skill now runs
  from the assignment alone, checks readiness of every selected profile (including a
  replacement), gives each contributor only its assigned sources, neighboring passages and
  authoritative decisions, never promotes a raw unaccepted review to a requirement, and
  reports structural checks apart from its source-based editorial assessment. The editor
  card now requires reading the complete assembled artifact before submitting.
  `examples/writing/` adds synthetic sources and DOCX (two contributions plus editor) and
  PPTX (one contribution plus editor) plans. `docs/writing-setup.md` gains the runnable
  walkthrough, capacity notes and format/diagram limits. `tests/test_writing_walkthrough.py`
  runs both plans on the real native Kanban CLI with scripted workers and, when
  `HELMET_CODEX_BIN` is set, installs and updates the plugin in an isolated Codex home and
  asks that host which skills it discovers. This PR takes 0.23.4 through
  `Version-Override`.

- Fix `helmet write request-changes` reporting `request_changes_unverified` when the
  correct writer claimed the card immediately after the native reopen. A `running` card
  now verifies as delivered only when the native record correlates it: the profile that
  submitted the reviewed run holds it, a `review_reopened` event follows that run's
  review request, every later run is by that profile and was claimed after the reopen,
  and exactly one feedback comment names the reviewed token. Wrong-profile, earlier,
  unclaimed, duplicate-feedback and intervening-submission cases still fail, and the
  command never replays feedback. Partial fix; editor replacement for #122 is deferred
  (Refs #122).

- Make the YAML parser part of the normal installation. `pyproject.toml` now declares
  PyYAML as a runtime dependency (the `worker` extra remains for compatibility), so a
  coordinator that installs only the wheel can run `helmet write profile-check`. The
  clean-wheel test in `tests/test_packaged_release.py` now installs the wheel with its
  declared dependencies and runs the installed command against valid and invalid
  synthetic profiles outside the checkout.

- Add a fresh, isolated writing worker for Docker Compose. `deploy/Dockerfile` gains a
  `writing` target (a plain build is unchanged) that installs hash-locked `python-docx`
  and `python-pptx` into all three image Pythons at build time and stages the offline
  gstack Mermaid render bundle, fetched at a full pinned commit with its SHA-256 verified,
  beside a small reusable adapter that renders Mermaid to SVG and PNG. Build-time smoke
  checks drive the bundled `docx` and `powerpoint` skills with each interpreter. Provenance,
  lockfiles and notices ship in the image and in `NOTICE`. The standalone
  `deploy/writing.compose.yaml` needs no GitHub token, policy, poller, bind mount or
  published port and sets no global names. `python -m hermes_helmet.writing_setup
  configure|verify` configures the native `default` coordinator and one `writing` profile
  (memory off, `session_search` disabled, the writing-context plugin, the fixed
  `kanban.dispatch_profiles: ["writing"]`, and a neutral guidance pack imported through the
  company-skill importer), refuses unknown or used state before any change, and reports
  Office visual rendering as unavailable without failing. `helmet-write` now says only the
  coordinator must differ from the writers and editor. See `docs/writing-setup.md`.

- Add a narrow, documented `Version-Override: X.Y.Z` PR-body line to the
  repository-local version updater so a Captain can select a lower standard
  increment for one PR (for example patch for a `feat` PR). It can never raise the
  increment, lower a breaking change, or apply to release promotion; without it the
  default rules are unchanged. This PR (#121) takes 0.23.1 this way.

- Add `helmet-compose`, the public reference worker-runtime adapter for a native
  Hermes worker in a dedicated Docker Compose project. It supports native
  `kanban ...` and the existing `artifact-upload`, `artifact-list` and
  `artifact-download` verbs through `docker compose exec -T` into service
  `hermes`, requires explicit `COMPOSE_FILE` and `COMPOSE_PROJECT_NAME`, pins the
  in-container actor to `default`, keeps binary stdin/stdout, the 25 MiB cap,
  size/SHA-256 checks and exit statuses 3/4/5 unchanged, and refuses the ledger,
  dispatch and wait verbs. The reusable helper `hermes_helmet.native_artifacts`
  stores attachments through the runtime's own attachment functions, so
  deployment adapters can delegate to it. The ownership rule in
  `helmet_issue.py` and the adapter documentation now name this one public
  exception; follow-up to epic #106's deployment boundary.

- Add `helmet write` and the `helmet-write` first-officer skill, a portable
  workflow for multi-part writing. A coordinator plans one native Kanban card per
  contribution plus a held editor card, reviews each submission as an exact
  revision (task, review run, attachment id, SHA-256), and sends concrete
  feedback back to the same writing profile with the native reopen-review
  operation. Stale feedback or acceptance is refused, historical revisions stay
  readable, and the editor is released only from revisions a different profile
  accepted, receiving those exact files and the editorial decisions. Superseding
  an accepted part re-gates the editor. A native plugin
  (`helmet write context-plugin`) drops unrelated role history from writing-card
  context, and `helmet write profile-check` reports the profile memory settings
  Hermes cannot scope per task, including native `session_search`. `plan`
  creates held cards, attaches and verifies sources, then releases them, and
  refuses a changed plan; review commands verify the coordinator identity and
  the reviewed run around the native call. See [helmet-write.md](docs/helmet-write.md) for
  the guarantees, the remaining native gaps, and integration instructions.

- Add `helmet artifact upload|list|download`, a coordinator handoff for DOCX,
  PPTX, and other files through native Kanban task attachments. References carry
  board, task, attachment id, media type, size, and SHA-256, so review and
  acceptance bind to an exact revision. Transfer is binary-safe over the existing
  worker-runtime seam (new `artifact-upload`, `artifact-list`, `artifact-download`
  verbs), honors the 25 MiB attachment cap, keeps the original editable file
  separate from any preview or extracted text, and fails with fixed,
  content-free errors. See [task-artifacts.md](docs/task-artifacts.md) for the
  adapter contract a deployment implements.

- Deliver the accepted company contract to an unchanged stock builder persona,
  and fail verification when that delivery is missing or stale. Custom personas
  and unexpected symlinks stay unchanged and report action required. Replaced
  stock identities are backed up outside discovery paths and can be restored
  while drained; recovery stages and validates the replacement before swapping,
  so an occupied temporary path or failed write leaves the prior identity intact.

- Add `helmet providers configure/status/use/auto` for ordered native Hermes
  fallbacks and manual selection through deployment-owned persistent state.
  Provision role effort for backup models and remove obsolete inherited legacy
  fallbacks when the canonical chain replaces them.

- Add `helmet merge ISSUE_URL --expected-head SHA`, a Captain exact-head merge
  that reuses the existing gate and SHA-bound merge helper, reads current
  required checks (configured App, both same-name check and status sources,
  and neutral as a passing conclusion), withholds if the final pull-request
  read is no longer mergeable, and reconciles a confirmed merge without a
  second queue.

- Add a consolidated writing profile and per-role reasoning policy that survives
  provisioning. Keep documentation/media declarations as writing aliases, retain
  four-profile policies, and verify managed model-specific effort alongside capacity.

- Prefer automatic background completion delivery for First Officer waits;
  use one native schedule when the host exposes only pollable process handles.
  Add `first_officer_check_interval_minutes` with a five-minute default,
  per-run schedule overrides, and truthful continuation status. Issue and epic
  skills share the same continuation procedure.

### 0.17.3

- Release the epic slot of a child explicitly reviewed BLOCKED at its unchanged
  live pull-request head
  ([#88](https://github.com/MachineWisdomAI/hermes-helmet/issues/88)). Status
  reports it terminal so the epic lists it as awaiting human, without marking it
  clean, approved, mergeable, or a satisfied dependency. A changed head, live-read
  uncertainty, or an outstanding repair stays nonterminal.

### 0.17.0

- Add optional worker roles, shared capacity configuration, drained transactional
  provisioning, and identity verification. Route issues and native reviews
  through the existing poller, with deployment adapters consuming one core.

### 0.16.1

- Correct the quickstart's package label for the published Claude-capable
  preview image to `0.2.0`.

### 0.16.0

- Repeat and recover requested pull-request reviews
  ([#80](https://github.com/MachineWisdomAI/hermes-helmet/issues/80), part of
  [#77](https://github.com/MachineWisdomAI/hermes-helmet/issues/77)). A push
  while a request is pending keeps a single task and the worker reviews the
  live head, binding the review to the commit it examined; a push after a
  completed review starts nothing; a renewed request (including at the same
  commit) is a fresh full review that no earlier approval satisfies. A renewed
  request is recorded when observed, as a Kanban child of any unfinished
  (running, queued, or blocked-but-recoverable) attempt for the same pull
  request, so it survives GitHub clearing the pending request and never runs
  beside a recovered predecessor. A retried worker adopts only a submitted
  APPROVED/CHANGES_REQUESTED review whose body carries that request's
  correlation line, never one chosen by timestamp. No new dispatcher, queue,
  ledger, retry controller, or hook.

### 0.15.0

- Assign a requested Hermes review of a pull request through the existing
  poller and Kanban runtime
  ([#79](https://github.com/MachineWisdomAI/hermes-helmet/issues/79), part of
  [#77](https://github.com/MachineWisdomAI/hermes-helmet/issues/77)). On each
  poll cycle the `github-issue-poller` lists open pull requests in the policy
  repository allowlist whose pending reviewers include `worker_github_login`
  and submits one ordinary Kanban task per request, keyed by the repository,
  pull-request number, and GitHub's native `review_requested` event id, so
  repeated cycles reuse the assignment and a renewed request at the same commit
  is a distinct review. The task carries the packaged review contract
  (verify the selected head, full review with the runtime's configured model,
  one formal `APPROVE` or `REQUEST_CHANGES` review bound to the examined
  commit, blocked/error path for missing prerequisites, review URL and audit in
  the closeout) and omits the PR-publication completion contract. Closed pull
  requests, pull requests without the request, and repositories outside the
  allowlist produce nothing; any request GitHub permits, including a fork pull
  request, uses the same path. The thin `helmet-review` first-officer skill
  requests the worker through GitHub's reviewer interface and reads the formal
  result; it ships through both first-officer plugins and the skill installer.
  The review does not commit, push, merge, change providers, or trigger a
  repair task, and the Captain keeps the merge decision.

### 0.14.0

- Document the Claude Code Captain's Bridge and prepare its version update
  ([#72](https://github.com/MachineWisdomAI/hermes-helmet/issues/72), part of
  [#55](https://github.com/MachineWisdomAI/hermes-helmet/issues/55)).
  `docs/first-officer-plugins.md` now states that the Claude plugin includes a
  mod running code inside sessions (the Codex track is unchanged), the tested
  Claude Code 2.1.296 and minimum 2.1.293, the reachable `helmet` CLI and
  absolute `helmetCommand` for Desktop, the organization mod policy,
  `/captains-bridge` with the pane versus the text fallback, existing skills
  staying available when mods are disabled, the public install commands and the
  one update path, one model call per Update billed to the session's own
  credentials with cancellation and the time limit, the five `userConfig`
  fields and defaults, optional Show Me and Retro, missing states, this-session
  records, no direct Docker collection, and that a source-bound explanation is
  not independent delivery verification. The version moves to 0.14.0 across
  `pyproject.toml`, the Python package and both plugin manifests via
  `scripts/mw-version.py`. No tag, release, publication or installed-host
  acceptance is claimed.

### 0.13.0

- Prepare and cancel a source-bound explanation in the background from the
  Claude Captain's Bridge mod
  ([#70](https://github.com/MachineWisdomAI/hermes-helmet/issues/70), part of
  [#55](https://github.com/MachineWisdomAI/hermes-helmet/issues/55)).
  **Update explanation** takes one record snapshot with the reader, then makes
  exactly one tool-less `$.model.complete` request started off the press
  dispatch with `$.clock.after(0, …)`: the configured model,
  `explanationTimeoutSeconds` × 1000, 16000 tokens, the fixed instructions with
  `cache: true`, the walkthrough schema and the record summary. It starts no
  turn, submits no prompt, calls no tool or subagent, sends nothing, polls
  nothing and never retries. The pane shows Cancel and Keep preparing while it
  prepares; a duplicate press is ignored. Cancel cuts the in-flight call
  through the call's own `{ signal }` option (never a request field, which the
  engine ignores), and a Cancel or a superseding instruction that lands while
  the reader is still running is re-checked before the deferred start, so it
  launches no request and never replaces a newer request's controller. The
  result installs only when the request generation still matches under
  compare-and-set, so a late, cancelled or superseded result is discarded
  silently. A person's prompt supersedes the request unless Keep preparing is
  on, and always passes through unchanged. The engine resolves an outcome
  rather than rejecting over what the provider did: `aborted` (the time limit,
  or the call cut) becomes timed-out; `api-error` becomes failed, naming the
  HTTP status and classified kind; `empty-reply` becomes failed and empty; only
  an engine refusal rejects. A non-JSON or wrongly shaped reply, empty
  top-level or item evidence, an unknown ref, or a link absent from a cited
  record becomes failed with "The explanation didn't match the records",
  keeping the last walkthrough. A plugin reload that leaves a preparing request
  with no live controller becomes failed with "Interrupted by a plugin
  reload". Tests drive `claude plugin test` seams with synthetic delayed model
  stand-ins on the mocked clock, and CI keeps the mod's calls inside the
  read-only allowlist.

### 0.12.0

- Verify and document installing and updating the complete Captain’s Bridge
  from the existing Codex plugin distribution
  ([#61](https://github.com/MachineWisdomAI/hermes-helmet/issues/61), part of
  [#53](https://github.com/MachineWisdomAI/hermes-helmet/issues/53)): Codex
  update/activation (one new session, no restart loop), host/storage
  compatibility and failure states in `docs/first-officer-plugins.md`. The
  background “Update walkthrough” stays the measured unsupported-host
  boundary on installed Codex.
- The wrapper scan gate accepts the two additional records for the vendor
  `gh` 2.101.0 finding CVE-2026-78669 (Go stdlib v1.27.1 and
  golang.org/x/net v0.58.0, GO-2026-6611) until 2026-11-08, through the
  existing exact-match `WRAPPER_EXCEPTIONS`; remove on a fixed `gh`. A test
  runs the gate against retained real arm64 base/derived reports when
  `HERMES_HELMET_TRIVY_REPORTS` points at them (not committed).


### 0.11.0

- Show the Captain’s Bridge Changes First view in the Claude mod
  ([#69](https://github.com/MachineWisdomAI/hermes-helmet/issues/69), part of
  [#55](https://github.com/MachineWisdomAI/hermes-helmet/issues/55)). The pane
  runs `helmet bridge read` for the bound session (30 s limit, exact session ID,
  known transcript path when present), validates the schema major and session
  before adopting it, and draws one element tree for terminal and desktop:
  objective and outcome, then What changed, What remains unresolved and Other
  recorded activity, with the completion report and the disposition as separate
  labeled boxes. Item detail adds actor-labeled steps, View before and after
  only where supported, evidence-bound links, elapsed time from cited records,
  collapsed supporting records and Back with its place restored. Refresh records
  rereads saved records only, keeps the view stack and selection, never restamps
  the walkthrough’s `readAt`, and shows “Explanation read records at {readAt};
  {n} newer records since.” Reader failures name the cause and fix and keep the
  last useful view. The reader answer must carry the expected schema, valid
  records, coverage counts and warnings before it replaces anything. Long
  explanations and supporting records are drawn as word-wrapped pieces, so
  scrolling never skips a whole long block, and Back stays in the fixed header.
  Each overview item button now carries its title and status as one string
  label, which the advertised minimum Claude Code 2.1.293 requires to draw the
  pane. The call-allowlist parser accepts Claude Code’s `(via helper)` tag. No model
  is called and nothing is sent.

### 0.10.0

- Captain’s Bridge Show Me and Retro now state a portable skill-discovery path
  (`$CODEX_HOME/skills`, `.agents/skills`, plugin skills), require the
  originating chat identity to match, and stop with a clear message rather than
  substitute a skill when one is missing. The panel separates “delivered to this
  chat” from skill completion, and optional setup is documented.

### 0.9.0

Show Me and Retro in the Claude Bridge.

- Run the Captain’s installed Show Me and Retro commands from the Claude
  Bridge pane
  ([#71](https://github.com/MachineWisdomAI/hermes-helmet/issues/71), part of
  [#55](https://github.com/MachineWisdomAI/hermes-helmet/issues/55)).
  Availability comes from `$.command.list()` when the Bridge opens and on each
  refresh, for `showMeCommand`/`retroCommand` or `<plugin>:<name>`. A missing
  command is a disabled action with the install wording and sends nothing; an
  unknown-name rejection returns to that state. A present command calls
  `$.command.run` once with the scope “this session” or the selected item’s
  title, evidence refs and cited timestamps, relying on the host’s queue to wait
  for an idle first officer. `pending` ignores repeat presses until settlement.
  No prompt, subagent or cross-session send is used and neither skill is
  bundled. The CI allowlist check now accepts the `(via helper)` annotation that
  `claude plugin validate` adds to calls made in helper functions, while still
  checking every call name.

### 0.8.0

- Add the Captain’s Bridge mod skeleton to the Claude plugin
  ([#68](https://github.com/MachineWisdomAI/hermes-helmet/issues/68), part of
  [#55](https://github.com/MachineWisdomAI/hermes-helmet/issues/55)). A hooks
  module registers `/captains-bridge` (immediate) and opens a pane bound to the
  exact `$.session.id()` without starting a turn or messaging the first
  officer; non-drawing surfaces get a text status. `clear`, `resume`, `fork`
  and session end end the binding and show “This conversation changed. Run
  /captains-bridge to open the Bridge for it.” Claude Code older than 2.1.293
  is told which version is needed. The manifest names a `PluginState`/
  `BridgeState` type contract and `userConfig` (`helmetCommand`,
  `explanationModel`, `explanationTimeoutSeconds`, `showMeCommand`,
  `retroCommand`). CI installs an exact, checksum-verified Claude Code 2.1.296,
  runs `claude plugin validate` and `claude plugin test` without credentials,
  and fails on any call outside the read-only allowlist. MCP packaging and the skills
  are unchanged. The version moves to 0.8.0 in `pyproject.toml`, the Python
  package and both plugin manifests (the Codex manifest changes only its
  version field), synchronized by `scripts/mw-version.py`.

### 0.7.0

Claude Code record reader.

- `helmet bridge read --session ID [--transcript PATH] [--max-bytes N]` reads
  one Claude Code session's saved transcript and its subagent transcripts
  read-only and prints a bounded `hermes-helmet.bridge.records/1` summary with
  stable refs, origins (`person`, `hook`, `plugin`, `meta`, `assistant`,
  `agent`), coverage and warnings. Thinking is dropped, every record's session
  ID is verified, an incomplete final line sets `pendingTail`, and the summary
  budget keeps every person prompt and assistant text while excerpting and
  then dropping the oldest tool results. `--max-bytes` bounds the exact stdout
  bytes. Failures exit 2 with `session-not-found`, `ambiguous-session`,
  `session-mismatch`, `unsupported-format` or `unreadable`; malformed core
  text blocks or an unsupported version on any record return
  `unsupported-format`.
- Each ref is the record's full 32-hex UUID-derived identity, computed from that
  record's own UUID only. It does not depend on other records, timestamps or
  presentation order, so appends, partial-tail completion and subagent growth
  never change an existing ref or `parentRef`. When one source UUID expands
  into several output records, the first keeps the UUID and later blocks get a
  deterministic 32-hex identity from the UUID and block index.

### 0.6.0

- Captain’s Bridge can prepare an updated walkthrough in the background. The
  panel captures the originating chat and a verifiable snapshot (delivery is
  rejected if captured records changed or digests are inconsistent), asks the first
  officer to dispatch one bounded read-only agent without waiting, and keeps the
  current walkthrough visible. A timeout asks the first officer to stop the agent
  and reports the stop as requested, not confirmed. Cancel, supersession, timeout, failure, duplicate
  submission and late completion preserve the last useful view. Verified with
  synthetic protocol and panel tests only; acceptance in an installed Codex host
  is recorded separately in the pull request. Measured Codex limit: after the
  parent turn finishes, the originating panel does not render a delivery, so a
  request on the installed host now ends with an unsupported-boundary message
  (no capture, dispatch or timer) unless the host advertises background delivery.

### 0.5.0

- Captain’s Bridge Refresh records now rereads the exact bound chat directly
  through its read-only app tool, with no agent message, background explanation
  or project task. Selection and navigation are kept, cited records are
  validated against the chat as it is now, and “Records read” is shown apart
  from “Explanation prepared from records read”. New records mark the
  explanation older without changing its conclusions or restamping it. Read
  errors, unsupported formats, missing evidence, timeouts, foreign and
  out-of-order responses keep the last useful view and report the limitation;
  a partially written final record is flagged rather than shown as a complete
  chat.

### 0.4.0

- Captain’s Bridge now presents the Changes First layout: purpose and outcome
  in prose, grouped work items, and details for handoffs, review, evidence and
  before/after changes. Evidence opens the original referenced records, Back
  restores selection, scroll and focus, and elapsed time and gaps are collapsed
  on the overview. Explicit handoff and wakeup relations are recorded without
  implying causation or stalls; Hermes steps and readable names are validated
  against the selected chat. The panel paints its own foreground and
  background and follows the host's light or dark theme, so headings, strong
  text and buttons stay readable in a dark Codex panel.

### 0.3.0

- Add Captain’s Bridge to the Codex plugin: a read-only panel for the invoking
  chat that explains recorded work and opens its supporting records. It uses the
  plugin's own MCP server (`codex.mcp.json`) and the `observe-chat` skill, reads
  only the exact `CODEX_THREAD_ID`'s saved records, and writes nothing. The
  Claude plugin and the setup, issue, and epic skills are unchanged. Background
  preparation and cancellation are not included.

### 0.2.1

- Point the quickstart, private-overlay examples, and Claude subscription guide
  at the published 0.2.0 preview image from `80726d2`, including its immutable
  digest and build record.
- Clarify the bootstrap token comment and remove a time-sensitive claim from
  the existing dated `gh` scan exception reason.

### 0.2.0

- Bundle the Claude Code CLI 2.1.286 (sha256-pinned per architecture) and the
  experimental Claude Subscription DirectSDK model-provider plugin 0.3.3 in the
  worker image, so the assignee profile can run on Claude Sonnet 5.5 through a
  Claude Pro or Max subscription. See
  [Claude subscription workers](docs/claude-subscription.md).
- Accept an optional `HERMES_CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token`.
  The entrypoint moves it to the tmpfs runtime directory and clears it before
  Hermes starts; `/usr/local/bin/claude` hands it to each CLI run, matching the
  worker PAT's handling. The image smoke test checks both tokens stay out of
  process environments.
- Unblock the preview image build on Hermes 0.21.6: the smoke readiness probe
  now matches the 0.21.6 gateway process, and the wrapper scan gate accepts
  two Go 1.27.1 standard-library denial-of-service CVEs in the pinned `gh`
  binary (CVE-2026-78667, CVE-2026-97031) until 2026-11-08. No `gh` release is
  built with the fixed Go 1.27.2 yet.

### 0.1.7

- Update the immutable Hermes Agent runtime base to v0.21.6, including the upstream October 8 security fixes.

### 0.1.0rc5 candidate

- Default Captain issue and epic windows to 8,640 minutes (6 days) from the
  original durable start, including managed waits. Explicit operator limits
  stay in force; existing checkpoints are not rewritten.
- Default each worker attempt to 24 hours wall-clock and 2,000 turns, and pass
  `--max-runtime` on native Kanban create for root and same-PR repair tasks.
- Announce effective Captain windows, worker quotas, repair limit, merge mode,
  and continuation at issue/epic startup, and expose start/deadline provenance
  in text and JSON status. These are bounded elapsed windows, not uninterrupted
  CPU or unlimited model spend.
- Package and plugin candidate versions are `0.1.0rc5` / `0.1.0-rc.5`.

### 0.1.0rc4 candidate

- Add named-request repository enrollment: when the human Captain explicitly
  asks the first officer to work on or review a named repository, that request
  authorizes enrolling that exact repo. `helmet prepare-repo` validates the
  request against current authority (Captain identity, allowed owners, and
  explicit `enrollment` ceilings in the policy), calls the worker-runtime
  `prepare-repo` transport verb with the normalized exact slug or canonical
  issue/PR reference, and persists a sanitized atomic receipt. Existing
  allowlisted repositories remain no-ops; read-only status never enrolls.
- Re-validate stored enrollment receipts against the current policy on every
  lookup, so owner narrowing, Captain changes, or disabled/restricted
  enrollment revoke stale receipts; repeat requests re-run the transport seam
  so access and clone validation are never skipped.
- Enforce review-only enrollment ceilings: review-enrolled repositories are
  never dispatched and never granted merge authority in issue or epic flows.
- Continue unattended after named-request enrollment instead of stopping at a
  fresh merge-mode question: the effective permitted policy default is used
  and persisted as merge source `named_request`. Explicit manual choices and
  installation ceilings are never overwritten or widened.
- Validate the canonical repository identity of timeline cross-referenced pull
  requests before adopting their number: valid foreign references are ignored,
  references with no usable identity grant no authority, and contradictory
  metadata claiming the local repository fails closed. Fixes a terminal
  failed run when a foreign PR cross-references a managed issue.
- Give the follow-up package and plugin cache a distinct candidate version;
  the published rc2 artifacts remain unchanged.

- Record explicit, durable Captain consent for configured Hermes model/provider
  use and honor existing task-specific consent without repeated prompts. This
  is instruction-level consent, not a runtime egress guard or host override.
- Require source-first repairs, independent review, and supported reinstall
  instead of patching installed skill bundles or approval records.

## 0.1.0rc2 — 2026-09-29

### Fixed

- Ask interactive Captains for merge mode once per issue or epic, persist the
  answer with an authority fingerprint, and reuse it across managed waits and
  restarts instead of repeatedly blocking for merge approval.
- Default new and omitted policies to unattended merge after exact-head Captain
  approval, required checks, and live mergeability, while preserving an
  explicitly configured approval policy as an installation-wide ceiling.
- Propagate epic choices to children, expose choice state in status output, and
  use policy defaults without prompting in scheduled or non-interactive runs.

### Added

- Claude Code and Codex first-officer plugin marketplace at the repository
  root, packaging the existing `setup-helmet`, `helmet-issue`, and
  `helmet-epic` skills. See [first-officer-plugins.md](docs/first-officer-plugins.md).
- Optional first-officer env file and local launcher pattern for repeatable
  Claude Code and Codex sessions. See
  [first-officer-plugins.md](docs/first-officer-plugins.md#starting-a-first-officer-session).
- Short `helmet` CLI command, with `hermes-helmet` retained as a compatible
  alias.
- Agent discovery index (`llms.txt`) with task routing, a README documentation
  link, and package `[project.urls]` for the public repository, documentation,
  and issue tracker.
- Manual preview publication of verified `linux/amd64` and `linux/arm64`
  runtime images to `ghcr.io/machinewisdomai/hermes-helmet/runtime` using tag
  `preview-<full-sha>`.

### Changed

- Advance the pinned upstream Hermes Agent base to the supported stable
  v2026.9.24 tag (Hermes Agent 0.21.5), still pinned by immutable tag+digest,
  across the image build, Compose default, preview workflow platform refs,
  quickstart and tests.
- Collect OpenViking/FAVA answers before `helmet setup` writes policy, require
  host checkout roots before doctor, keep host and Compose policies separate
  when worktree paths differ, make `deploy/.env` owner-only before the token,
  and replace the remaining milestone shorthand with version 1/2 names.
  See [quickstart.md](docs/quickstart.md) and
  [setup-helmet.md](docs/setup-helmet.md).
- Correct the fresh-install sequence, Captain/first-officer/worker wording,
  first-officer plugin guide, setup-skill order, and `llms.txt` routing.
  See [quickstart.md](docs/quickstart.md) and
  [first-officer-plugins.md](docs/first-officer-plugins.md).
- Document the published GHCR preview runtime and a company deployment overlay
  that mounts policy and state without forking core source. Image selection
  uses `deploy/.env` with `docker compose ... pull hermes`; development builds
  select `hermes-helmet:local` explicitly. Image replacement pauses the
  `github-issue-poller` cron job and leaves the worker running.
- Introduce Hermes Helmet as an open-source software factory for teams using
  coding agents, with a walkthrough of delegation, review, repair, and
  acceptance.
- Complete the fresh-install quickstart for the worker checkout, Git identity,
  GitHub credentials, and named worker profile.
- Focus the public repository on the reusable product. Machine Wisdom's private
  release-candidate promotion and runtime-dogfood evidence remain in its private
  operations repository.
- Replace the internal validation dossier in the public preview notes with a
  product-focused description of what ships, how it works, and how to install
  it.

### Removed

- Private release-candidate packaging, image-promotion gates, dogfood receipts,
  and their internal CLI and CI surfaces.

## Public preview — September 23, 2026

### Added

- Docker-hosted Hermes worker with a separate GitHub identity, credentials, and
  checkout.
- GitHub issue intake, worker-authored pull requests, trusted review, repair on
  the same pull request, and Captain-side merge authority.
- Persistent single-issue and epic orchestration with resumable status and
  managed waits.
- `setup-helmet`, `helmet-issue`, and `helmet-epic` Captain skills.
- One authority policy for identities, repositories, budgets, model selection,
  and merge rules.
- Optional company skills, OpenViking working context, FAVA Trails governed
  records, and separate model lanes.
- Source-build instructions, tests, Apache-2.0 license, and third-party notices.

### Changed

- Advance the pinned upstream Hermes Agent base to the accepted 0.21.3 release.
- Install the GitHub CLI from the official architecture-specific archive with
  SHA-256 verification.
- Keep company-specific deployment values in private overlays rather than the
  public product.

## 0.0.0.dev0

Incubation baseline extracted from the proven GitHub-to-Hermes control loop:

- issue and review poller with same-PR repair
- adopter-owned authority policy and crew contract
- single-issue and epic Captain orchestration
- portable company skill import
- optional OpenViking and FAVA Trails integrations
- provider and model configuration
- deterministic setup and doctor
