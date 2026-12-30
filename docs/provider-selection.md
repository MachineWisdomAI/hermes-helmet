# Operational provider selection

Set an ordered list once, then switch routes without editing the Git policy.
For an OpenRouter-first installation, name an OpenRouter model explicitly.

```sh
helmet providers configure \
  --route openrouter=openrouter:z-ai/glm-5
helmet providers status
```

These commands require a deployment transport configured through
`HERMES_HELMET_WORKER_RUNTIME` (or `--worker-runtime` on the subcommand).
By default `configure` selects automatic mode. The first native route is primary
and subsequent native routes are fallbacks in order. `use NAME` pins a route
without fallback. `auto` restores the native chain. Re-run `configure` to change
model IDs or add routes. `--select NAME` pins a route when saving the list.
Credentials remain in the existing worker setup. An OpenRouter installation
uses the native Hermes runtime and requires only its configured provider access.

Hermes Agent owns failover and primary recovery. Supported triggers and recovery
timing depend on its installed version and provider adapter. Validate the actual
subscription adapter's quota error and recovery before claiming live acceptance.
There is no Helmet retry loop or quota polling service.

## Codex App Server

An operator can register a manual-only route for the
[native Hermes Codex App Server runtime](https://github.com/NousResearch/hermes-agent/blob/v1.1.1/apps/docs/content/en/user-guide/features/codex-app-server-runtime.md).
Include any native routes you want to keep when you replace the list.

```sh
helmet providers configure \
  --route openrouter=openrouter:z-ai/glm-5 \
  --route claude=anthropic:claude-sonnet-4-6 \
  --route codex=openai-codex:gpt-5.4 \
  --codex-app-server codex
helmet providers use codex
helmet providers status
helmet providers use openrouter
```

A Codex App Server route uses the specified `openai-codex` model for every
managed worker role, with the configured effort for each role and an empty
fallback chain. The pinned setting applies to worker profiles. `auto` uses
the native routes in order, and a pin to a native provider restores native execution
and any applicable role-specific models from the deployment policy.

Provisioning and verification check `codex app-server --help` as the worker
only when this runtime is selected. An optional profile `model.codex_bin` points
to an executable instead of the `codex` on its `PATH`. Native routes need
neither the Codex executable nor Codex sign-in. The deployment supplies role
credentials, tool permissions, and the Hermes callback configuration. For App
Server, give each role its own `CODEX_HOME` and authorize the role's login there.
Verify actual worker identity, sandbox permissions, and callback behavior before
enabling dispatch. Provisioning keeps profile-local Codex state and does not copy
the builder's `.env` to specialists on this route.

## Deployment transport

The CLI invokes `<worker-runtime> providers JSON_REQUEST` using an argument
vector. Requests are `{"action":"status"}`, `{"action":"auto"}`,
`{"action":"use","name":"backup"}`, or
`{"action":"configure","selection":SELECTION}`. The response is a JSON
object on stdout; a nonzero exit indicates failure. Configuration is secret-free:

```json
{
  "version": 1,
  "selected": "auto",
  "routes": [
    {"name": "primary", "provider": "anthropic", "model": "claude-sonnet-4-6"},
    {"name": "backup", "provider": "openai", "model": "gpt-4.1"}
  ]
}
```

An App Server route adds `"openai_runtime": "codex_app_server"` to an
`openai-codex` route. This optional field keeps existing selections compatible.
A selection containing only App Server routes must name one explicitly.

The deployment must authenticate the operator before mutation, protect and
serialize its persistent selection record, require drained workers during
application, and preserve the selection in every reinstall and effective-policy
projection. Its committed authority still owns identities, repositories, merge
permissions and capacity. Selection only changes worker inference. Auxiliary
and embedding lanes remain separate. Endpoint-bound executor lanes require an
explicit migration rather than silently inheriting an old endpoint or API key.

`provider_selection` supplies validation, selection persistence, policy projection
and native Hermes config projection. A managed selection replaces the legacy
`fallback_model` entry; otherwise Hermes can append unselected legacy routes.
Manual mode projects an empty fallback list. Role provisioning applies each
role's configured effort to both primary and backup models while preserving
unrelated overrides and session stores.
