from __future__ import annotations

import copy
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from hermes_helmet import provider_selection as p
from hermes_helmet.cli import main


class SelectionTests(unittest.TestCase):
    def setUp(self):
        self.selection = p.configure(["sonnet=anthropic:claude-sonnet-test", "grok=provider-two:grok-test",
                                      "rescue=openrouter:vendor/model"])

    def test_ordered_auto_chain_and_manual_pin_then_restore(self):
        primary, backups = p.effective(self.selection)
        self.assertEqual(primary["name"], "sonnet")
        self.assertEqual([r["provider"] for r in backups], ["provider-two", "openrouter"])
        primary, backups = p.effective(p.choose(self.selection, "grok"))
        self.assertEqual(primary["provider"], "provider-two")
        self.assertEqual(backups, [])
        self.assertEqual(p.effective(p.choose(p.choose(self.selection, "grok"), "auto")), p.effective(self.selection))

    def test_manual_config_removes_legacy_routes_and_preserves_unrelated_settings(self):
        before = {"model": {"provider": "old", "default": "old"},
                  "fallback_model": {"provider": "unselected", "model": "old"},
                  "auxiliary": {"vision": {"model": "vision-model"}},
                  "agent": {"reasoning_overrides": {"other-model": "low"}}}
        frozen = copy.deepcopy(before)
        auto = p.project_config(before, self.selection, effort="high")
        self.assertEqual(before, frozen)
        self.assertNotIn("fallback_model", auto)
        self.assertNotIn("api_key", auto["model"])
        self.assertNotIn("base_url", auto["model"])
        self.assertEqual(auto["auxiliary"], before["auxiliary"])
        self.assertEqual(auto["agent"]["reasoning_overrides"]["grok-test"], "high")
        self.assertEqual(auto["agent"]["reasoning_overrides"]["other-model"], "low")
        manual = p.project_config(auto, p.choose(self.selection, "grok"))
        self.assertEqual(manual["fallback_providers"], [])
        self.assertNotIn("fallback_model", manual)

    def test_profile_endpoint_or_credential_override_is_preserved_and_rejected(self):
        config = {"model": {"base_url": "https://old.example/v1", "api_key": "old-secret"}}
        with self.assertRaisesRegex(p.ProviderSelectionError, "migrate"):
            p.project_config(config, self.selection)
        self.assertEqual(config["model"]["api_key"], "old-secret")

    def test_flat_hermes_model_config_can_switch(self):
        config = p.project_config({"model": "old-model"}, self.selection)
        self.assertEqual(config["model"]["default"], "claude-sonnet-test")

    def test_policy_projection_only_changes_executor(self):
        policy = {"inference_provider": "old", "inference_model": "old-model",
                  "repositories": [{"slug": "Example/repo"}], "github_identity": "company-worker",
                  "worker_roles": {"max_in_progress": 12}, "merge_mode": "captain"}
        projected = p.project_policy(policy, self.selection)
        self.assertEqual(projected["inference_provider"], "anthropic")
        for key in ("repositories", "github_identity", "worker_roles", "merge_mode"):
            self.assertEqual(projected[key], policy[key])
        self.assertEqual(policy["inference_provider"], "old")

    def test_reject_endpoint_bound_executor(self):
        with self.assertRaisesRegex(p.ProviderSelectionError, "endpoint-bound"):
            p.project_policy({"model_lanes": {"hermes_executor": {"base_url": "https://old.example"}}}, self.selection)

    def test_persistence_and_symlink_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "providers.json"
            self.assertIsNone(p.read_selection(path))
            p.write_selection(path, self.selection)
            self.assertEqual(p.read_selection(path), self.selection)
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            link = Path(tmp) / "link"
            link.symlink_to(path)
            with self.assertRaises(p.ProviderSelectionError):
                p.write_selection(link, self.selection)
            with self.assertRaises(p.ProviderSelectionError):
                p.read_selection(link)

    def test_openrouter_alias_survives_persistence_and_config_projection(self):
        selection = p.configure(["openrouter=openrouter:~z-ai/glm-latest"])
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "providers.json"
            p.write_selection(path, selection)
            config = p.project_config({}, p.read_selection(path))
        self.assertEqual(config["model"], {"provider": "openrouter", "default": "~z-ai/glm-latest"})

    def test_app_server_is_manual_only_and_existing_codex_routes_stay_native(self):
        selection = p.configure([
            "codex=openai-codex:gpt-5.4", "default=openrouter:vendor/model",
            "claude=anthropic:claude-sonnet-test", "native=openai-codex:other-model",
        ], codex_app_server=["codex"])
        primary, backups = p.effective(selection)
        self.assertEqual(primary["name"], "default")
        self.assertEqual([backup["provider"] for backup in backups], ["anthropic", "openai-codex"])
        pinned = p.choose(selection, "codex")
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "providers.json"
            p.write_selection(path, pinned)
            self.assertEqual(p.read_selection(path), pinned)
        cfg = p.project_config({"fallback_model": {"provider": "paid", "model": "old"}}, pinned)
        self.assertEqual(cfg["model"], {"provider": "openai-codex", "default": "gpt-5.4",
                                         "openai_runtime": "codex_app_server"})
        self.assertEqual(cfg["fallback_providers"], [])
        self.assertNotIn("fallback_model", cfg)
        cfg["model"]["codex_bin"] = "/example/worker/codex"
        self.assertEqual(p.project_config(cfg, p.choose(selection, "native"))["model"],
                         {"provider": "openai-codex", "default": "other-model"})

    def test_app_server_route_rejects_wrong_provider_and_unavailable_auto(self):
        with self.assertRaisesRegex(p.ProviderSelectionError, "requires provider openai-codex"):
            p.configure(["or=openrouter:vendor/model"], codex_app_server=["or"])
        with self.assertRaisesRegex(p.ProviderSelectionError, "must name a configured route"):
            p.configure(["or=openrouter:vendor/model"], codex_app_server=["missing"])
        with self.assertRaisesRegex(p.ProviderSelectionError, "auto requires a native route"):
            p.configure(["codex=openai-codex:gpt-5.4"], codex_app_server=["codex"])
        pinned = p.configure(["codex=openai-codex:gpt-5.4"], codex_app_server=["codex"], selected="codex")
        with self.assertRaisesRegex(p.ProviderSelectionError, "auto requires a native route"):
            p.choose(pinned, "auto")
        with self.assertRaisesRegex(p.ProviderSelectionError, "requires managed worker roles"):
            p.project_policy({}, pinned)

    def test_native_projection_keeps_inactive_codex_executable_setting(self):
        config = {"model": {"provider": "openai-codex", "default": "gpt-5.4",
                            "openai_runtime": "auto", "codex_bin": "/example/cli/codex"}}
        projected = p.project_config(config, self.selection)
        self.assertEqual(projected["model"]["openai_runtime"], "auto")
        self.assertEqual(projected["model"]["codex_bin"], "/example/cli/codex")

    def test_invalid_or_secret_bearing_routes_fail_closed(self):
        for specs in (["broken"], ["a=provider:model", "a=other:model"],
                      ["a=provider:model", "b=provider:model"], ["auto=p:m"], ["a=p:$(secret)"],
                      ["a=other:~vendor/model"], ["~a=openrouter:vendor/model"],
                      ["a=~openrouter:vendor/model"], ["a=openrouter:~vendor"],
                      ["a=openrouter:~vendor/$(secret)"]):
            with self.subTest(specs=specs), self.assertRaises(p.ProviderSelectionError):
                p.configure(specs)
        for selected in ([], {}, "missing"):
            with self.subTest(selected=selected), self.assertRaises(p.ProviderSelectionError):
                p.validate({**self.selection, "selected": selected})
        invalid = copy.deepcopy(self.selection)
        invalid["routes"][0]["api_key"] = "secret"
        with self.assertRaises(p.ProviderSelectionError):
            p.validate(invalid)

    def test_cli_forwards_quoted_transport_and_selection_without_a_shell(self):
        result = subprocess.CompletedProcess([], 0, '{"selection":null}', '')
        with patch("hermes_helmet.provider_selection.subprocess.run", return_value=result) as run, \
             patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(main(["providers", "configure", "--route", "one=p:m",
                                   "--worker-runtime", 'python3 "/some path/runtime.py"']), 0)
        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], ["python3", "/some path/runtime.py", "providers"])
        self.assertEqual(json.loads(argv[3])["selection"]["routes"][0]["name"], "one")
        self.assertNotIn("shell", run.call_args.kwargs)

    def test_failed_transport_never_reports_success_or_echoes_credentials(self):
        result = subprocess.CompletedProcess([], 1, '', 'secret=do-not-echo')
        with patch("hermes_helmet.provider_selection.subprocess.run", return_value=result), \
             patch("sys.stderr", new_callable=io.StringIO) as stderr:
            self.assertEqual(main(["providers", "auto", "--worker-runtime", "runtime"]), 1)
        self.assertNotIn("do-not-echo", stderr.getvalue())

    def test_cli_can_configure_and_pin_app_server_without_an_intermediate_switch(self):
        result = subprocess.CompletedProcess([], 0, '{"selection":null}', '')
        with patch.object(p.subprocess, "run", return_value=result) as run, \
             patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(main(["providers", "configure", "--route", "codex=openai-codex:gpt-5.4",
                                   "--codex-app-server", "codex", "--select", "codex",
                                   "--worker-runtime", "runtime"]), 0)
        selection = json.loads(run.call_args.args[0][2])["selection"]
        self.assertEqual(selection["selected"], "codex")
        self.assertEqual(selection["routes"][0]["openai_runtime"], "codex_app_server")


if __name__ == "__main__":
    unittest.main()
