"""Bounded, metadata-first telemetry for the pinned native Hermes SQLite store.

Protocol 2 never calls export_all, caches bodies, or prunes a snapshot cache.
Only selected, preflighted sessions are rendered with the native export format
and force-mode redactor. Unknown revision/schema contracts fail closed.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import signal
import sqlite3
import sys
import tempfile
from urllib.parse import quote

from .session_snapshot import redaction_identity

PROTOCOL = 2
MAX_INVENTORY_ROWS = 100_000
MAX_INVENTORY_BYTES = 8 * 1024 * 1024
MAX_REQUEST_BYTES = 1024 * 1024
MAX_SELECTED = 100
MAX_MESSAGES = 2000
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_METADATA_BYTES = 32 * 1024
MAX_RECORD_BYTES = 8 * 1024 * 1024
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
PAGE_SIZE = 128


class IncrementalError(RuntimeError):
    pass


class PendingSession(IncrementalError):
    pass


def canonical_hash(value):
    digest = hashlib.sha256()
    # Match WisdomLoop's accepted legacy content fingerprint exactly.
    for part in json.JSONEncoder(sort_keys=True, separators=(',', ':')).iterencode(value):
        digest.update(part.encode())
    return digest.hexdigest()


def _name(value):
    if not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*', value):
        raise IncrementalError('unsupported source schema')
    return '"' + value + '"'


def _size(columns, alias=''):
    prefix = alias + '.' if alias else ''
    return '+'.join(f'COALESCE(octet_length({prefix}{_name(c)}),0)' for c in columns) or '0'


def _epoch(value):
    try:
        value = float(value)
        return value if math.isfinite(value) and value > 0 else 0
    except (ValueError, TypeError, OverflowError):
        return 0


class SQLiteSource:
    """One consistent read-only view; no source text is loaded in discovery."""
    def __init__(self, path, identity, *, renderer=None, message_limit=MAX_MESSAGES):
        self.path = Path(path)
        self.identity = identity
        self.renderer = renderer or render_native
        info = self.path.stat()
        self.store_identity = (info.st_dev, info.st_ino)
        self.connection = sqlite3.connect('file:' + quote(str(self.path.resolve())) + '?mode=ro', uri=True)
        try:
            self.connection.row_factory = sqlite3.Row
            # octet_length reads stored cell sizes without pulling oversized text
            # into SQLite/Python memory; the hard cell cap is a second defense.
            try:
                self.connection.execute("SELECT octet_length('')")
                self.connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, MAX_SOURCE_BYTES+MAX_METADATA_BYTES)
            except (AttributeError, sqlite3.Error):
                self.close()
                raise IncrementalError('bounded SQLite byte preflight unavailable') from None
            self.connection.execute('PRAGMA query_only=ON')
            self.connection.execute('PRAGMA cache_size=-1024')
            self.connection.execute('PRAGMA mmap_size=0')
            self.connection.execute('PRAGMA temp_store=FILE')
            self.connection.execute('BEGIN')
            self.session_columns = [row[1] for row in self.connection.execute('PRAGMA table_info(sessions)')]
            self.message_columns = [row[1] for row in self.connection.execute('PRAGMA table_info(messages)')]
            required = {'id', 'transcript_revision', 'system_prompt', 'system_prompt_hash', 'started_at', 'ended_at'}
            if not required.issubset(self.session_columns) or not {'id', 'session_id', 'timestamp', 'content'}.issubset(self.message_columns):
                self.close()
                raise IncrementalError('unsupported source schema')
            # Hermes 1.1.1's write-side revision contract catches in-place edits,
            # including same-length content edits; append/delete are covered by
            # count and high-water marks. Do not silently downgrade to row lengths.
            triggers = '\n'.join(row[0] or '' for row in self.connection.execute(
                "SELECT sql FROM sqlite_master WHERE type='trigger' AND tbl_name='messages' "
                "AND name IN ('messages_transcript_revision_update','messages_display_revision_update') LIMIT 2"))
            needed = {'content', 'tool_calls', 'reasoning', 'reasoning_content', 'reasoning_details'}
            if not re.search(r'transcript_revision\s*=\s*transcript_revision\s*\+\s*1', triggers, re.I) or not all(re.search(r'\b' + key + r'\b', triggers) for key in needed):
                self.close()
                raise IncrementalError('native transcript revision guard unavailable')
            self.message_limit = message_limit
            if not isinstance(message_limit, int) or not 1 <= message_limit <= MAX_MESSAGES:
                raise IncrementalError('invalid message bound')
            if renderer is None:
                from hermes_cli.session_export import resolved_max_export_messages
                configured_limit = resolved_max_export_messages()
                if not isinstance(configured_limit, int) or configured_limit < 0:
                    raise IncrementalError('native export message guard unavailable')
                if configured_limit:
                    self.message_limit = min(self.message_limit, configured_limit)
            self.format_identity = 'synthetic-v1' if renderer is not None else native_format_identity()
            self.metadata_columns = [c for c in self.session_columns if c != 'system_prompt']
            self.metadata_size = _size(self.metadata_columns, 's')
            self.session_size = _size(self.session_columns, 's')
            self.message_size = _size(self.message_columns)
        except BaseException:
            self.connection.close()
            raise

    def close(self):
        self.connection.close()

    def describe(self, session_id):
        if not isinstance(session_id, str) or not session_id or len(session_id.encode()) > 256:
            raise IncrementalError('invalid session identity')
        row = self.connection.execute(
            f'SELECT s.id,s.started_at,s.ended_at,s.transcript_revision,({self.metadata_size}) AS metadata_bytes,'
            f'({self.session_size}) AS session_bytes,(s.system_prompt IS NULL) AS prompt_null,COALESCE(octet_length(sp.prompt),0) AS prompt_bytes '
            'FROM sessions s LEFT JOIN system_prompts sp ON sp.hash=s.system_prompt_hash WHERE s.id=?',
            (session_id,)).fetchone()
        if row is None:
            raise PendingSession('source changed')
        stats = self.connection.execute(
            f'SELECT COUNT(*) AS count,COALESCE(MAX(id),0) AS last_id,COALESCE(MAX(timestamp),0) AS last_time,'
            f'COALESCE(SUM(({self.message_size})+128),0) AS bytes FROM messages WHERE session_id=?',
            (session_id,)).fetchone()
        source_bytes = row['session_bytes'] + row['prompt_bytes'] + stats['bytes']
        pending = row['metadata_bytes'] > MAX_METADATA_BYTES or source_bytes > MAX_SOURCE_BYTES or stats['count'] > self.message_limit
        # Even oversized entries have a bounded descriptor and remain pending.
        # Their bodies and unbounded metadata fields are never fetched.
        if pending:
            metadata = {'id': session_id, 'revision': row['transcript_revision'], 'metadata_bytes': row['metadata_bytes']}
        else:
            selected = ','.join('s.' + _name(c) for c in self.metadata_columns)
            metadata = dict(self.connection.execute('SELECT ' + selected + ' FROM sessions s WHERE s.id=?', (session_id,)).fetchone())
            metadata['_inline_prompt_null'] = bool(row['prompt_null'])
            if metadata.get('system_prompt_hash') is None and row['prompt_bytes'] + (row['session_bytes'] - row['metadata_bytes']) > 0:
                # Native current writers address prompts by immutable hash.
                # An unversioned legacy inline prompt cannot be skipped safely.
                pending = True
        activity = max(_epoch(metadata.get(k)) for k in ('last_activity_at', 'started_at', 'ended_at'))
        activity = max(activity, _epoch(stats['last_time']))
        token = canonical_hash(['native-sqlite-v1', self.store_identity, self.identity, self.format_identity, metadata, dict(stats)])
        result = {'type': 'inventory', 'id': session_id, 'source_revision': token,
                  'activity': activity, 'source_bytes': source_bytes, 'message_count': stats['count']}
        if pending:
            result['pending'] = 'source exceeds safe bounds or lacks a prompt revision'
        if not activity:
            result['pending'] = 'source activity unavailable'
        return result

    def inventory(self):
        after = ''
        count = 0
        while True:
            ids = self.connection.execute('SELECT CASE WHEN octet_length(id)<=256 THEN id ELSE NULL END AS id FROM sessions WHERE id>? ORDER BY id LIMIT ?', (after, PAGE_SIZE)).fetchall()
            if not ids:
                return
            for row in ids:
                count += 1
                if count > MAX_INVENTORY_ROWS:
                    raise IncrementalError('inventory limit reached')
                yield self.describe(row['id'])
                after = row['id']

    def export(self, expected):
        current = self.describe(expected['id'])
        if current['source_revision'] != expected['source_revision']:
            raise PendingSession('source changed')
        if current.get('pending'):
            raise PendingSession('source exceeds safe bounds')
        record = self.renderer(self.connection, expected['id'])
        if not isinstance(record, dict) or record.get('id') != expected['id'] or not isinstance(record.get('messages'), list):
            raise IncrementalError('native export shape unavailable')
        return record


def native_format_identity():
    """Changes in native format/hydration code invalidate metadata skip tokens."""
    digest = hashlib.sha256(b'bounded-native-format-v1')
    own_path = globals().get('__file__')
    if own_path and Path(own_path).is_file():
        with Path(own_path).open('rb') as stream:
            while True:
                part = stream.read(65536)
                if not part:break
                digest.update(part)
    for name in ('hermes_cli.session_export', 'persistence.sqlite.conversation._store.sessions',
                 'persistence.sqlite.conversation._store.messages', 'persistence.sqlite.conversation.messages',
                 'persistence.sqlite.housekeeping._portability'):
        module = importlib.import_module(name)
        path = Path(module.__file__)
        if path.stat().st_size > 2 * 1024 * 1024:
            raise IncrementalError('native format source exceeds safe bounds')
        with path.open('rb') as stream:
            while True:
                part = stream.read(65536)
                if not part:break
                digest.update(part)
        digest.update(b'\0')
    return digest.hexdigest()


def render_native(connection, session_id):
    """The pinned 1.1.1 bulk representation, for exactly one guarded session.

    Use native row conversion and force-mode redaction. In particular bulk
    export retains stored tool_names and supplies last_active; export_session
    alone resolves tool_names differently and would churn accepted hashes.
    """
    from persistence.sqlite.conversation._store.sessions import _session_row_dict, _sql_session_last_active
    from persistence.sqlite.conversation._store.messages import _row_to_message_dict
    from persistence.sqlite.conversation.messages import _transcript_row
    from persistence.sqlite.housekeeping._portability import _export_row
    from persistence.housekeeping.maintenance import SessionExport
    from hermes_cli.session_export import to_legacy_export_dict
    from hermes_cli.session_export_md import redact_session_data
    row = connection.execute(
        'SELECT s.*,COALESCE(sp.prompt,s.system_prompt) AS _system_prompt_resolved,'
        + _sql_session_last_active('s') + ' AS last_active FROM sessions s '
        'LEFT JOIN system_prompts sp ON sp.hash=s.system_prompt_hash WHERE s.id=?', (session_id,)).fetchone()
    session = _session_row_dict(row)
    messages = tuple(_transcript_row(_row_to_message_dict(None, r, warn_context='bounded telemetry', summary_flag=True))
                     for r in connection.execute('SELECT * FROM messages WHERE session_id=? ORDER BY id', (session_id,)))
    native = to_legacy_export_dict(SessionExport(session=_export_row(session), messages=messages))
    return redact_session_data(native)


def write_line(stream, value, *, maximum=MAX_RECORD_BYTES, total=MAX_OUTPUT_BYTES):
    start = stream.tell()
    try:
        for part in json.JSONEncoder(ensure_ascii=False, separators=(',', ':')).iterencode(value):
            encoded = part.encode()
            if stream.tell() - start + len(encoded) + 1 > maximum or stream.tell() + len(encoded) + 1 > total:
                raise PendingSession('encoded output exceeds safe bounds')
            stream.write(encoded)
        stream.write(b'\n')
    except BaseException:
        stream.seek(start)
        stream.truncate()
        raise


def selected_request(stream):
    data = stream.read(MAX_REQUEST_BYTES + 1)
    if len(data) > MAX_REQUEST_BYTES:
        raise IncrementalError('request limit reached')
    request = json.loads(data)
    sessions = request.get('sessions') if isinstance(request, dict) else None
    if not isinstance(sessions, list) or len(sessions) > MAX_SELECTED:
        raise IncrementalError('selection limit reached')
    seen = set()
    for item in sessions:
        if (not isinstance(item, dict) or not isinstance(item.get('id'), str) or not item['id']
                or len(item['id'].encode()) > 256 or item['id'] in seen
                or not re.fullmatch('[a-f0-9]{64}', str(item.get('source_revision', '')))):
            raise IncrementalError('invalid selection')
        seen.add(item['id'])
    return sessions


def produce(source, output, mode, selected=(), *, identity_check=None):
    count = 0
    cap = MAX_INVENTORY_BYTES if mode == 'inventory' else MAX_OUTPUT_BYTES
    with tempfile.TemporaryFile() as spool:
        write_line(spool, {'type': 'header', 'protocol': PROTOCOL, 'mode': mode}, total=cap)
        if mode == 'inventory':
            for entry in source.inventory():
                write_line(spool, entry, maximum=2048, total=cap)
                count += 1
        else:
            for item in selected:
                try:
                    record = source.export(item)
                    row = {'type': 'session', 'id': item['id'], 'source_revision': item['source_revision'],
                           'signature': canonical_hash(record), 'record': record}
                    write_line(spool, row, total=cap-(MAX_SELECTED*512+4096))
                    record = row = None
                except PendingSession:
                    write_line(spool, {'type': 'pending', 'id': item['id'], 'reason': 'source changed or exceeds safe bounds'}, total=cap)
                count += 1
        if identity_check and identity_check() != source.identity:
            raise IncrementalError('redaction identity changed')
        write_line(spool, {'type': 'end', 'protocol': PROTOCOL, 'count': count}, total=cap)
        spool.seek(0)
        shutil.copyfileobj(spool, output, length=64*1024)
    return count


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--mode', choices=('inventory', 'selected'), default='inventory')
    parser.add_argument('--timeout', type=float, default=150)
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        parser.error('timeout must be positive')
    from hermes_constants import get_hermes_home
    source = None
    def deadline(*_):
        raise IncrementalError('deadline exceeded')
    previous = signal.signal(signal.SIGALRM, deadline)
    signal.setitimer(signal.ITIMER_REAL, args.timeout)
    try:
        identity = redaction_identity()
        source = SQLiteSource(Path(get_hermes_home())/'state.db', identity)
        selected = selected_request(sys.stdin.buffer) if args.mode == 'selected' else ()
        produce(source, sys.stdout.buffer, args.mode, selected, identity_check=redaction_identity)
        return 0
    except Exception:
        print('Bounded Hermes telemetry unavailable; no complete response emitted.', file=sys.stderr)
        return 1
    finally:
        if source:
            source.close()
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


if __name__ == '__main__':
    raise SystemExit(main())
