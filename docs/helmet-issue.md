# helmet-issue

First-officer single-issue orchestration for Hermes Helmet.

## Follow an issue through acceptance

Give the first officer one GitHub issue URL. It uses the Captain GitHub
identity (`captain_github_login`) to adopt an existing worker task or
dispatch one, follow the linked pull request, review the current change, and
request repairs on that same pull request. Hermes implements and repairs
under `worker_github_login`. The human Captain's policy determines whether a
clean result may be merged. After an interruption, the first officer resumes
from its checkpoint and current GitHub state.

The two identities are two roles, not interchangeable credential profiles.
Hermes writes and repairs as the worker; the first officer independently reviews
the exact head as the Captain. The Captain host stores only the Captain `gh`
profile; preflight fails if it finds the worker login there. A run never
switches tokens, sessions, profiles, or browser state to manufacture the other
identity's approval. A PR authored by anyone other than the configured worker
makes the run terminally failed and is not adopted. Resume requires a compliant
worker-authored PR after conflicting external state is resolved.

```sh
helmet issue ISSUE_URL --config /path/to/policy.json
helmet status ISSUE_URL --config /path/to/policy.json
helmet merge ISSUE_URL --expected-head SHA --config /path/to/policy.json
```

Expected result: a checkpoint past preflight, a recorded root task or a
precise blocker, and later a discovered worker pull request. Next action:
review the current head from a checkout that is not the worker worktree.
When the host cannot stay in session, add `--host-continuation none
--one-pass-only` and stop after one truthful pass.

## Review, repair, and merge

`helmet-issue` drives this loop:

`PREFLIGHT → DISPATCH → WAIT_PR → REVIEW_HEAD → REQUEST_REPAIR → WAIT_REPAIR → … → READY → MERGE_GATE → optional MERGE → VERIFY_MERGED → DONE`

It adopts existing root tasks and pull requests, discovers worker PRs without a
human nudge, refuses to create a second root when a canonical worker PR already
exists without a recoverable root, treats an explicit blocked review as a hard
merge stop (clears clean authority), reviews each head from a separate
first-officer checkout, and posts formal GitHub review findings. The issue
poller (`github-issue-poller`) creates same-PR repair work. The worker never
merges. Default merge mode permits the Captain to merge that exact clean head
without another prompt, after the associated epic original-start window is
rechecked on the configured checkpoint directory (custom `--checkpoint-dir`
when used). An expired managed parent fails closed; standalone issues and
actually completed `DONE` truth stay as they are. A whole-line `Merge when
clean: no` on the issue (or an inheriting parent epic) requires separate
explicit approval. The supported operation is `helmet merge ISSUE_URL
--expected-head SHA`. It reads current required checks, including a configured
App and both a same-name check run and commit status when both exist, rather
than treating GitHub `mergeable_state=clean` as those checks. Neutral is a
passing conclusion. It re-reads the pull request before submitting, withholds
if that read is no longer mergeable, submits at most one SHA-bound request,
and reconciles a confirmed merge without a second task or queue.

Interactive session hosts ask once before dispatch when no valid persisted
choice exists. `helmet issue --merge-mode …` stores the choice, source, and
authority fingerprint; resumes do not ask again until an authority input
changes. Scheduled runs honor a valid persisted choice and otherwise use the
policy default without asking. An installation configured for explicit Captain
approval cannot be widened.

Canonical implementation selection requires repository + issue association
before DONE: the issue's canonical branch, a GitHub closing keyword aimed at
this issue (``Closes #N``, optional colon, ``owner/repo#N``, or
``Closes https://…/issues/N``), or an existing ledger/Kanban watch URL.
Timeline cross-references, bare ``#N`` mentions, and ordinary body/Markdown
issue links remain discovery leads only — not ownership. Timeline
cross-referenced pull requests are additionally validated against their
canonical repository identity before adoption: valid foreign references are
ignored, references with no usable identity grant no authority, and
contradictory metadata claiming the local repository fails closed.

An issue whose repository has a configured `issue_routes` entry and carries the
route label is a **routed tracking issue**: the tracking issue stays the
delivery identity, while the checkout, canonical branch, pull request, required
checks, and merge are in the configured implementation repository. Its public
pull request is associated by the canonical branch or exact ledger/Kanban URL
only (never by links or closing keywords), merged code waits in
`AWAIT_ACCEPTANCE`, and `helmet accept ISSUE_URL --expected-head SHA` records
acceptance explicitly. A tracking issue moved to another allowlisted repository
is adopted with `helmet adopt-transfer OLD NEW`. See
[issue-routing.md](issue-routing.md).

## Ask Hermes to review a pull request

Issue implementation uses the dispatch label. Reviewing an existing pull
request (for example one authored under the Captain's identity) uses GitHub's
native reviewer request instead, through the `helmet-review` skill:

```sh
gh pr edit PR_URL --add-reviewer WORKER_LOGIN
```

On the next successful poll cycle, the existing `github-issue-poller` finds
open pull requests in the policy repository allowlist whose pending reviewers
include `worker_github_login` and submits one ordinary Kanban task per request
(idempotency key: the repository, PR number, and GitHub's `review_requested`
event id). Repeated cycles reuse it. Closed pull requests, pull requests
without the request, and repositories outside the allowlist produce nothing.
Any request GitHub permits is accepted, including fork pull requests; the
poller adds no requester, author, or source-repository filter.

The task carries the packaged review contract and omits the PR-publication
completion contract. Hermes fetches and verifies the selected head, reviews the
full pull request with its currently configured model, and submits one formal
`APPROVE` or `REQUEST_CHANGES` review bound to the examined commit. Missing
prerequisites use the blocked/error path rather than a verdict. The closeout
records the review URL, verdict, reviewed commit, and six-question audit. The
review never commits, pushes, merges, or triggers a repair task; the Captain
keeps the merge decision.

The reviewer starts with the affected checks using the repository's documented
commands. Broader validation follows when required by the repository or needed
to assess the change. The reviewer verifies mandatory gates on the examined
commit and records the checks, results, and durations in the Kanban closeout.
For long checks, look on the same Kanban task for the validation underway and
any new results or blockers.

Repeating and recovering a review use the same path:

- A push while a request is pending does not create a second task. The task
  names the head selected when it was queued; the worker re-reads the live head
  at the start and before submitting, reviews the full current snapshot, and
  binds the review to the commit it actually examined.
- After a completed review, a push alone starts nothing. Remove and re-request
  the worker for a fresh full review, including at the same commit; each
  `review_requested` event id is a new request, so an earlier approval never
  satisfies it. The runtime's currently configured model is used.
- The poller records each observed request as its own Kanban task at once, so
  it survives GitHub clearing the pending request when an earlier review is
  submitted. Unfinished earlier tasks for the same pull request (running,
  queued, or blocked) are its Kanban parents, so only one attempt is
  executable at a time and an unblocked predecessor never runs beside it.
- An interrupted attempt recovers through the existing Kanban retry/unblock
  facilities. Each worker puts `Helmet-Review-Request: <request URL>` on its own
  line in the review body. A retried worker lists the pull request's reviews and
  adopts only a review by the worker identity that is APPROVED or
  CHANGES_REQUESTED, names a commit, and carries that line; it records the URL,
  verdict, and commit without posting again. A review for another request is
  never reused, regardless of its commit or submission time.

## Named-request repository enrollment

When the human Captain explicitly asks the first officer to work on or review
a named repository that is not in the static allowlist, that request is
authorization to enroll that exact repository:

```sh
helmet prepare-repo REQUEST_REF --config /path/to/policy.json --purpose work|review
```

`REQUEST_REF` is the exact `owner/name` slug, a canonical issue/PR URL, or a
credential-free Git origin URL; every accepted form is normalized to the exact
slug before the worker-runtime `prepare-repo` transport provisions the
checkout below the configured data root. The sanitized original reference is
retained only in the audit receipt. Enrollment is deterministic and
idempotent: existing allowlisted repositories are no-ops (explicit
`enrollment` restrictions govern new enrollments only and never affect the
static allowlist), receipts persist
atomically and recover after interruption, and repeats re-run the transport
seam so current access and clone validation are never skipped. Stored
receipts are re-validated against the current policy on every lookup, so
owner narrowing, Captain changes, or explicit `enrollment` restrictions
revoke stale receipts. Review-only enrollment never dispatches issues or
grants merge permission; read-only status never enrolls or clones. Optional
consultation is non-blocking here because the explicit named-repo request
already grants authority for that exact repository — not because silence is
consent.

### Review-only repositories and native review intake

A repository enrolled with `--purpose review` is admitted to the poller's
native requested-review intake and nowhere else. When GitHub shows a pending
reviewer request for the configured worker on an open pull request there, the
poller queues the same ordinary managed review task it queues for an
allowlisted repository (same task identity, `review/` branch, reviewer role,
packaged review contract, request-keyed idempotency, and formal exact-head
verdict). The review task body states `Repository scope: review-only` and that
the grant covers reading and reviewing that pull request only.

The grant is kept apart from implementation authority end to end. The policy
carries it in a separate `review_repositories` list (see
[authority-schema.md](authority-schema.md)); `repositories` is never widened.
Issue discovery, repair dispatch, routes, and the crew allowlist read only
`repositories`, so the repository stays denied there, and a review request is
re-checked against its claimed scope when the task is created. Unknown
repositories, owner-ceiling violations, and narrowed or disabled `enrollment`
still resolve to no scope. Text in a pull request body or URL grants nothing.

Integration contract for a deployment that projects policy and receipts into
the poller's runtime: either (a) write the accepted review-only repositories
into the projected policy's `review_repositories` (same `{slug, worktree}`
shape as `repositories`, worktree being the worker checkout the
`prepare-repo` transport provisioned), or (b) expose the receipt directory to
the poller with `--enrollment-dir DIR` or `HERMES_HELMET_ENROLLMENT_DIR`; the
poller then adds receipts whose effective purpose is still `review` under the
current policy (`repo_enroll.with_review_scope`). With neither, behavior is
unchanged. The poller never reads a default home directory.

## Non-goals

- No second watcher, webhook, repair relay, queue, or worker checkout
- No copy of review prose into Kanban
- No autonomous repair from CI failure alone
- No worker merge; first-officer merge only under explicit policy

## Package surfaces

| Surface | Role |
| --- | --- |
| `skills/helmet-issue/SKILL.md` | Portable skill (also packaged under `hermes_helmet/bundled_skills/`) |
| `helmet issue ISSUE_URL` | Deterministic preflight/adopt/discover pass + checkpoint |
| `helmet merge ISSUE_URL --expected-head SHA` | Captain exact-head merge through the existing gate; no second queue |
| `helmet accept ISSUE_URL --expected-head SHA` | Routed issues: explicit acceptance after the code merged; closes the tracking issue |
| `helmet adopt-transfer OLD_URL NEW_URL` | Re-key an existing finished or blocked root, watch, and checkpoint to a transferred tracking issue; never touches Kanban |
| `helmet status ISSUE_URL` | Read-only status |
| `helmet prepare-repo REQUEST_REF --purpose work\|review` | Named-request enrollment of one exact repository (Captain-authorized, idempotent) |
| `helmet artifact upload\|list\|download` | Task-owned DOCX/PPTX handoff through native attachments; see [task-artifacts.md](task-artifacts.md) |
| `helmet-compose` | Public reference worker-runtime adapter for a dedicated local Docker Compose worker: native `kanban ...` and the three `artifact-*` verbs only; see [task-artifacts.md](task-artifacts.md#reference-adapter-helmet-compose) |
| `helmet install-skills` | Install skill into host skill directories |
| `github-issue-poller` | Sole creator of repair Kanban tasks |

## Checkpoint

Non-secret JSON under `~/.hermes-helmet/checkpoints/` by default (override with
`HERMES_HELMET_CHECKPOINT_DIR` or `--checkpoint-dir`), keyed by issue URL digest.
Stores state, root task id, PR URL, reviewed/clean head SHAs, repair round count,
effective merge mode, persisted choice/source, authority fingerprint,
`merge_choice_required`, original `started_at`, and structured blocker/operation codes. Never stores tokens, raw
command stdout/stderr, or free-form review prose (GitHub remains the review
ledger). Optional first-officer→worker transport: `--worker-runtime` /
`HERMES_HELMET_WORKER_RUNTIME` (verbs: `ledger-root`, `ledger-watch`,
`dispatch-root`, `wait`, plus `prepare-repo` and the `artifact-*` verbs) so an
absent local ledger can still adopt worker truth without inventing a second
queue. These verbs are served by a deployment's own adapter. The exception is the
public reference adapter `helmet-compose`, which supports only native
`kanban ...` and `artifact-upload|artifact-list|artifact-download` for a dedicated
local Docker Compose worker and refuses the ledger, dispatch and wait verbs; a
deployment adapter keeps those and may delegate the supported verbs to it
([task-artifacts.md](task-artifacts.md#reference-adapter-helmet-compose)). `helmet wait ISSUE_URL` holds one bounded,
read-only worker-side wait and returns a secret-free cursor plus a wake reason.
Use it through a native background facility that automatically resumes the
First Officer on completion. A process handle requiring repeated output checks
does not provide that capability. Exit `2` is a clean timeout; exit `1` is a
transport or contract failure. Pass the returned cursor to the next wait after
every outcome so an observed terminal state does not wake repeatedly.

When completion delivery is unavailable, one native schedule resumes this
issue at the policy's `first_officer_check_interval_minutes` cadence (default
five minutes). An explicit per-run override is saved in that schedule. Each
wake reconciles once, continues actionable authorized work, and yields silently
when unchanged. The schedule replaces the process waiter and stops when the
run completes, is cancelled, exhausts its original budget, or needs human
action. Codex uses a same-chat heartbeat on its poll-only terminal surface.
Hosts with neither capability perform one pass and report the limitation. See
the bundled [host continuation procedure](../skills/helmet-issue/references/host-continuation.md).

## Legacy checkpoint compatibility

A previous terminal repair still named in the watch is not treated as delivery
for a fresh same-head `changes_requested` cycle; re-recording the same verified
formal review event is idempotent even if intermediate adoption cleared the
transient `pending_repair` flag. Version-1 checkpoints that only carry a
head-only `changes_requested` note still treat that already-counted formal
cycle as spent when watch/repair-body delivery evidence names the same review
event and the head has not yet been migrated to event-scoped history — unless
available checkpoint `updated_at` and formal-review `submitted_at` chronology
proves the review landed after the checkpoint was saved (a genuinely later
cycle the legacy marker cannot cover). Ordinary resume/adoption
(`issue --no-dispatch`) preserves that legacy `updated_at` cutoff while the
head still carries only the head-only marker, so a later formal review remains
distinguishable after adoption and before `record-review`. After migration the
head-only marker no longer exempts a later distinct first-officer
`changes_requested` on the same head (even when the poller has already updated
watch/body to that new event). A terminal repair bound to the currently
recorded review event returns for first-officer re-assessment even when the
worker delivered without changing the head.

## Install targets

| Target | Path |
| --- | --- |
| Codex | `~/.codex/skills/helmet-issue/` |
| Claude Code | `~/.claude/skills/helmet-issue/` |
| Hermes | `~/.hermes/skills/hermes-helmet/helmet-issue/` |

Installation and static validation cover all three targets. The preview's
runtime workflow has been exercised through Codex.

## Status fields

`helmet status` reports:

- root task id
- pull request URL
- reviewed head / clean head
- repair state (`none`, `awaiting-h1-poller`, `outstanding:<id>:<status>`)
- merge gate
- blocker
- terminal flag

## Related

- [issue-routing.md](issue-routing.md)
- [authority-schema.md](authority-schema.md)
- [control-loop.md](control-loop.md)
- [quickstart.md](quickstart.md)
