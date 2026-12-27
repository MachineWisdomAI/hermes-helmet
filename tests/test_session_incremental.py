import io
import json
from pathlib import Path
import sqlite3
import tempfile
import tracemalloc
import unittest
from unittest import mock

from hermes_helmet import session_incremental as inc


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name)/'state.db'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE system_prompts(hash TEXT PRIMARY KEY,prompt TEXT);
            CREATE TABLE sessions(id TEXT PRIMARY KEY,transcript_revision INTEGER DEFAULT 0,
                system_prompt TEXT,system_prompt_hash TEXT,started_at REAL,ended_at REAL,
                last_activity_at REAL,title TEXT);
            CREATE TABLE messages(id INTEGER PRIMARY KEY,session_id TEXT,role TEXT,content TEXT,
                timestamp REAL,tool_calls TEXT,reasoning TEXT,reasoning_content TEXT,reasoning_details TEXT);
            CREATE TRIGGER messages_transcript_revision_update
            AFTER UPDATE OF content,role,tool_calls,reasoning,reasoning_content,reasoning_details ON messages
            BEGIN UPDATE sessions SET transcript_revision=transcript_revision+1 WHERE id=new.session_id; END;
        ''')
        self.db.commit()

    def add(self, sid, content='synthetic'):
        self.db.execute('INSERT INTO sessions(id,started_at,ended_at) VALUES(?,1,2)',(sid,))
        if content is not None:
            self.db.execute('INSERT INTO messages(session_id,role,content,timestamp) VALUES(?,?,?,?)',(sid,'user',content,2))
        self.db.commit()

    def source(self, renderer=None, **kwargs):
        if renderer is None:
            def renderer(conn, sid):
                return {'id':sid,'started_at':1,'ended_at':2,'messages':[
                    dict(row) for row in conn.execute('SELECT role,content,timestamp FROM messages WHERE session_id=?',(sid,))]}
        source = inc.SQLiteSource(self.path,'rules',renderer=renderer,**kwargs)
        self.addCleanup(source.close)
        return source

    def test_inventory_never_loads_or_renders_message_bodies(self):
        self.add('a','body marker')
        render = mock.Mock(side_effect=AssertionError('body must not load'))
        source = self.source(render)
        queries=[];source.connection.set_trace_callback(queries.append)
        rows=list(source.inventory())
        self.assertEqual(len(rows),1)
        self.assertNotIn('body marker',json.dumps(rows))
        self.assertNotIn('messages',rows[0])
        render.assert_not_called()
        self.assertFalse(any('SELECT * FROM messages' in sql for sql in queries))

    def test_only_selected_session_is_materialized(self):
        for n in range(30):self.add(str(n))
        calls=[]
        def render(conn,sid):
            calls.append(sid)
            return {'id':sid,'messages':[]}
        source=self.source(render);rows=list(source.inventory());out=io.BytesIO()
        inc.produce(source,out,'selected',[rows[0]],identity_check=lambda:'rules')
        self.assertEqual(calls,[rows[0]['id']])
        self.assertEqual(json.loads(out.getvalue().split(b'\n')[1])['signature'],inc.canonical_hash({'id':rows[0]['id'],'messages':[]}))

    def test_same_length_edit_changes_revision_and_token(self):
        self.add('a','one');first=self.source();old=first.describe('a');first.close()
        self.db.execute("UPDATE messages SET content='two' WHERE session_id='a'");self.db.commit()
        new=self.source().describe('a')
        self.assertNotEqual(old['source_revision'],new['source_revision'])
        self.assertEqual(old['source_bytes'],new['source_bytes'])

    def test_read_transaction_does_not_load_a_concurrently_grown_body(self):
        self.add('a','old');source=self.source();before=source.describe('a')
        self.db.execute('UPDATE messages SET content=? WHERE session_id=?',('x'*(inc.MAX_SOURCE_BYTES+1),'a'));self.db.commit()
        self.assertEqual(source.export(before)['messages'][0]['content'],'old')
        self.assertTrue(self.source().describe('a').get('pending'))

    def test_oversized_body_stays_pending_and_small_session_progresses(self):
        self.add('a','x'*(inc.MAX_SOURCE_BYTES+1));self.add('b','small')
        calls=[]
        def render(conn,sid):
            calls.append(sid);return {'id':sid,'messages':[]}
        source=self.source(render);rows=list(source.inventory());out=io.BytesIO()
        self.assertTrue(rows[0].get('pending'))
        inc.produce(source,out,'selected',rows)
        result=[json.loads(line) for line in out.getvalue().split(b'\n') if line]
        self.assertEqual(calls,['b'])
        self.assertEqual([r['type'] for r in result],['header','pending','session','end'])

    def test_ordinary_multimegabyte_session_is_selected_with_bounded_output(self):
        self.add('large','synthetic '*220000)
        source=self.source();row=source.describe('large')
        self.assertGreater(row['source_bytes'],1024*1024)
        self.assertFalse(row.get('pending'))
        output=io.BytesIO();inc.produce(source,output,'selected',[row])
        rows=[json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([r['type'] for r in rows],['header','session','end'])
        self.assertLess(len(output.getvalue()),inc.MAX_OUTPUT_BYTES)

    def test_stricter_operator_message_bound_is_honored_before_body_loading(self):
        self.add('a','first')
        self.db.execute("INSERT INTO messages(session_id,role,content,timestamp) VALUES('a','user','second',2)")
        self.db.commit()
        render=mock.Mock(side_effect=AssertionError('message guard must precede bodies'))
        source=self.source(render,message_limit=1)
        row=source.describe('a')
        self.assertTrue(row.get('pending'))
        with self.assertRaises(inc.PendingSession):source.export(row)
        render.assert_not_called()

    def test_unknown_revision_guard_fails_closed(self):
        self.db.execute('DROP TRIGGER messages_transcript_revision_update');self.db.commit()
        with self.assertRaisesRegex(inc.IncrementalError,'revision guard'):inc.SQLiteSource(self.path,'rules')

    def test_failure_or_redaction_identity_change_emits_nothing(self):
        self.add('a');source=self.source();out=io.BytesIO()
        with self.assertRaises(inc.IncrementalError):
            inc.produce(source,out,'inventory',identity_check=lambda:'other rules')
        self.assertEqual(out.getvalue(),b'')
        source.renderer=mock.Mock(side_effect=ValueError('synthetic failure'))
        with self.assertRaises(ValueError):inc.produce(source,out,'selected',[source.describe('a')])
        self.assertEqual(out.getvalue(),b'')

    def test_changed_selection_token_stays_pending(self):
        self.add('a');source=self.source();row=source.describe('a');row['source_revision']='0'*64
        source.renderer=mock.Mock();out=io.BytesIO();inc.produce(source,out,'selected',[row])
        source.renderer.assert_not_called()
        self.assertEqual(json.loads(out.getvalue().split(b'\n')[1])['type'],'pending')

    def test_bounded_output_rolls_back_an_oversized_record(self):
        stream=io.BytesIO(b'prefix');stream.seek(6)
        with self.assertRaises(inc.PendingSession):inc.write_line(stream,{'body':'x'*1000},maximum=64,total=128)
        self.assertEqual(stream.getvalue(),b'prefix')

    def test_inventory_peak_memory_and_spool_are_bounded(self):
        self.db.executemany('INSERT INTO sessions(id,started_at,ended_at) VALUES(?,1,2)',((f's-{n:05}',) for n in range(2500)));self.db.commit()
        source=self.source(mock.Mock(side_effect=AssertionError('body load')))
        class Sink:
            size=0
            def write(self,data):self.size+=len(data)
        sink=Sink();tracemalloc.start()
        try:
            inc.produce(source,sink,'inventory')
            _,peak=tracemalloc.get_traced_memory()
        finally:tracemalloc.stop()
        self.assertLess(peak,3*1024*1024)
        self.assertLess(sink.size,inc.MAX_INVENTORY_BYTES)
        self.assertGreater(sink.size,2500*100)

    def test_inventory_byte_limit_fails_without_partial_output(self):
        self.add('a');source=self.source();out=io.BytesIO()
        with mock.patch.object(inc,'MAX_INVENTORY_BYTES',64),self.assertRaises(inc.PendingSession):
            inc.produce(source,out,'inventory')
        self.assertEqual(out.getvalue(),b'')

    def test_incremental_subset_never_prunes_any_cache(self):
        from hermes_helmet.session_snapshot import SnapshotCache
        self.add('a');source=self.source()
        with mock.patch.object(SnapshotCache,'prune',side_effect=AssertionError('subset is not full inventory')):
            inc.produce(source,io.BytesIO(),'selected',[source.describe('a')])

    def test_request_count_and_bytes_are_bounded(self):
        with self.assertRaises(inc.IncrementalError):inc.selected_request(io.BytesIO(b'x'*(inc.MAX_REQUEST_BYTES+1)))
        rows=[{'id':str(i),'source_revision':'a'*64} for i in range(inc.MAX_SELECTED+1)]
        with self.assertRaises(inc.IncrementalError):inc.selected_request(io.BytesIO(json.dumps({'sessions':rows}).encode()))


if __name__=='__main__':unittest.main()
