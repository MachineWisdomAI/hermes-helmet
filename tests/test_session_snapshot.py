import json
from pathlib import Path
import tempfile
import unittest
from hermes_helmet.session_snapshot import SnapshotCache, SnapshotError

class SnapshotCacheTests(unittest.TestCase):
    def test_unchanged_history_is_not_redacted_again_and_changes_invalidate(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls=[]
            def redact(record):
                calls.append(record)
                return {**record,'messages':[{'content':'[REDACTED]'}]}
            cache=SnapshotCache(Path(tmp)/'cache',redact,'rules-v1')
            raw={'id':'s1','title':'example','messages':[{'content':'synthetic-secret'}]}
            self.assertEqual(cache.get(raw)['messages'],[{'content':'[REDACTED]'}])
            cache.get(raw)
            self.assertEqual(len(calls),1)
            cache.get({**raw,'title':'changed'})
            self.assertEqual(len(calls),2)
            SnapshotCache(Path(tmp)/'cache',redact,'rules-v2').get(raw)
            self.assertEqual(len(calls),3)
            for p in (Path(tmp)/'cache').iterdir():
                self.assertNotIn('synthetic-secret',p.read_text())
                self.assertEqual(p.stat().st_mode & 0o777,0o600)

    def test_symlink_cache_directory_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'link').symlink_to(p,target_is_directory=True)
            with self.assertRaises(SnapshotError):SnapshotCache(p/'link',lambda x:x,'rules')

    def test_corrupt_cache_is_recomputed_and_deleted_sessions_are_pruned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'cache'; cache=SnapshotCache(root,lambda x:x,'rules')
            a={'id':'a','messages':[]};b={'id':'b','messages':[]}
            cache.get(a);cache.get(b)
            for p in root.iterdir():p.write_text('broken')
            self.assertEqual(cache.get(a),a)
            cache.prune({'a'})
            self.assertEqual(len(list(root.iterdir())),1)

class SnapshotExportTests(unittest.TestCase):
    def test_full_snapshot_is_preserved_and_failure_emits_nothing(self):
        import io
        import types
        from unittest.mock import patch
        from hermes_helmet import session_snapshot as snapshot
        records = [{'id': 'old', 'messages': [{'content': 'old'}]},
                   {'id': 'new', 'messages': [{'content': 'new'}]}]
        class Database:
            def __init__(self, **kwargs):
                self.read_only = kwargs['read_only']
                assert self.read_only
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def search_sessions(self, **_): return records
            def assert_exports_safe(self, *_, **__): pass
            def export_all(self, **kwargs):
                assert kwargs == dict(source=None, include_compacted=False, include_inactive=True)
                return records
        state = types.ModuleType('hermes_state')
        state.SessionDB = Database
        state.resolved_max_export_messages = lambda: 100
        renderer = types.ModuleType('hermes_cli.session_export_md')
        renderer.redact_session_data = lambda r: r
        with tempfile.TemporaryDirectory() as tmp, patch.dict('sys.modules', {'hermes_state': state, 'hermes_cli.session_export_md': renderer}), patch.object(snapshot, 'redaction_identity', return_value='rules'):
            output = io.StringIO()
            self.assertEqual(snapshot.export_snapshot(Path(tmp)/'cache', output), 2)
            self.assertEqual([json.loads(s) for s in output.getvalue().splitlines()], records)
            # A later session failing cannot publish the earlier session alone.
            records[1]['messages'][0]['content'] = 'changed'
            renderer.redact_session_data = lambda _: (_ for _ in ()).throw(ValueError('sensitive error'))
            output = io.StringIO()
            with self.assertRaises(ValueError): snapshot.export_snapshot(Path(tmp)/'cache', output)
            self.assertEqual(output.getvalue(), '')

    def test_same_length_message_edit_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            calls = []
            def redact(record):
                calls.append(True)
                return record
            cache = SnapshotCache(Path(tmp)/'cache', redact, 'rules')
            cache.get({'id': 'a', 'messages': [{'content': 'one'}]})
            cache.get({'id': 'a', 'messages': [{'content': 'two'}]})
            self.assertEqual(len(calls), 2)

    def test_cache_entry_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = SnapshotCache(Path(tmp)/'cache', lambda x: x, 'rules')
            record = {'id': 'a', 'messages': []}
            cache.get(record)
            entry = next(cache.root.iterdir())
            entry.unlink()
            entry.symlink_to(Path(tmp)/'elsewhere')
            with self.assertRaises(SnapshotError): cache.get(record)

class RedactionIdentityTests(unittest.TestCase):
    def test_code_plugin_and_vault_changes_invalidate_identity(self):
        import types
        import threading
        from unittest.mock import patch
        from hermes_helmet.session_snapshot import redaction_identity
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/'redact.py'
            source.write_text('implementation v1')
            agent = types.ModuleType('agent')
            redact = types.ModuleType('agent.redact')
            renderer = types.ModuleType('hermes_cli.session_export_md')
            cli = types.ModuleType('hermes_cli')
            agent.redact = redact
            cli.session_export_md = renderer
            redact.__file__ = renderer.__file__ = str(source)
            redact._VAULT_REDACTION_LOCK = threading.Lock()
            redact._registry_lock = threading.Lock()
            redact._vault_scope = lambda: 'profile'
            redact._VAULT_REDACTION_VALUES = {}
            redact._PLUGIN_PREFIX_PATTERNS = {}
            with patch.dict('sys.modules', {'agent': agent, 'agent.redact': redact,
                    'hermes_cli': cli, 'hermes_cli.session_export_md': renderer}):
                keys = [redaction_identity()]
                redact._VAULT_REDACTION_VALUES['profile'] = {'synthetic-secret': None}
                keys.append(redaction_identity())
                redact._PLUGIN_PREFIX_PATTERNS['plugin'] = ['token_[a-z]+']
                keys.append(redaction_identity())
                source.write_text('implementation v2')
                keys.append(redaction_identity())
            self.assertEqual(len(set(keys)), 4)
            self.assertTrue(all('synthetic-secret' not in k for k in keys))


class CurrentRuntimeCompatibilityTests(unittest.TestCase):
    def test_moved_vault_and_secret_source_registries_invalidate_cache_identity(self):
        import types
        import threading
        from unittest.mock import patch
        from hermes_helmet.session_snapshot import redaction_identity
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'runtime.py'
            source.write_text('synthetic native runtime')
            agent = types.ModuleType('agent')
            redact = types.ModuleType('agent.redact')
            renderer = types.ModuleType('hermes_cli.session_export_md')
            cli = types.ModuleType('hermes_cli')
            vault = types.ModuleType('agent.redact_vault_values')
            secret_sources = types.ModuleType('agent.redact_secret_sources')
            constants = types.ModuleType('hermes_constants')
            for module in (redact, renderer, vault, secret_sources):
                module.__file__ = str(source)
            agent.redact = redact
            cli.session_export_md = renderer
            redact._registry_lock = threading.Lock()
            redact._PLUGIN_PREFIX_PATTERNS = {}
            vault_values = []
            source_values = []
            vault.vault_scope = lambda: 'profile'
            vault.vault_values = lambda scope: tuple(vault_values)
            secret_sources.secret_source_values = lambda home: list(source_values)
            constants.hermes_home_key = lambda: 'profile'
            def scrub_vault(text): return text
            def scrub_sources(text): return text
            scrub_vault.__module__ = vault.__name__
            scrub_sources.__module__ = secret_sources.__name__
            redact.redact_registered_vault_values = scrub_vault
            redact.redact_secret_source_values = scrub_sources
            modules = {module.__name__: module for module in
                       (agent, redact, renderer, cli, vault, secret_sources, constants)}
            with patch.dict('sys.modules', modules):
                identities = [redaction_identity()]
                vault_values.append('synthetic-vault-value')
                identities.append(redaction_identity())
                source_values.append('synthetic-source-value')
                identities.append(redaction_identity())
                redact._PLUGIN_PREFIX_PATTERNS['plugin'] = ['synthetic-pattern']
                identities.append(redaction_identity())
                self.assertEqual(len(set(identities)), 4)
                self.assertTrue(all('synthetic-' not in value for value in identities))
                del vault.vault_values
                with self.assertRaises(SnapshotError):
                    redaction_identity()

    def test_current_persistence_guard_runs_before_loading_complete_history(self):
        import io
        import types
        from unittest.mock import patch
        from hermes_helmet import session_snapshot as snapshot
        records = [{'id': 'session', 'messages': [{'content': 'synthetic-secret'}]}]
        calls = []
        class Database:
            def __init__(self, *, read_only):
                assert read_only
                sessions = types.SimpleNamespace(search_sessions=lambda **kwargs:
                    [types.SimpleNamespace(session=types.SimpleNamespace(session_id='session'))])
                self._store = types.SimpleNamespace(sessions=sessions)
            def __enter__(self): return self
            def __exit__(self, *_): pass
            def export_all(self, **kwargs):
                calls.append(('export', kwargs))
                return records
        state = types.ModuleType('hermes_state')
        state.SessionDB = Database
        state.resolved_max_export_messages = lambda: 100
        renderer = types.ModuleType('hermes_cli.session_export_md')
        renderer.redact_session_data = lambda r: {**r, 'messages': [{'content': '[REDACTED]'}]}
        export = types.ModuleType('hermes_cli.session_export')
        def guard(store, ids, *, max_messages):
            calls.append(('guard', ids, max_messages))
        export.assert_exports_safe = guard
        sessions = types.ModuleType('persistence.conversation.sessions')
        sessions.SessionWindow = lambda **kwargs: kwargs
        modules = {module.__name__: module for module in (state, renderer, export, sessions)}
        with tempfile.TemporaryDirectory() as tmp, patch.dict('sys.modules', modules), \
                patch.object(snapshot, 'redaction_identity', return_value='rules'):
            output = io.StringIO()
            self.assertEqual(snapshot.export_snapshot(Path(tmp) / 'cache', output), 1)
            self.assertEqual(calls[0], ('guard', ['session'], 100))
            self.assertEqual(calls[1][0], 'export')
            self.assertNotIn('synthetic-secret', output.getvalue())
            calls.clear()
            def too_large(*args, **kwargs): raise ValueError('over native export limit')
            export.assert_exports_safe = too_large
            output = io.StringIO()
            with self.assertRaises(ValueError):
                snapshot.export_snapshot(Path(tmp) / 'cache', output)
            self.assertEqual(output.getvalue(), '')
            self.assertEqual(calls, [])
