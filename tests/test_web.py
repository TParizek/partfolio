import json
import io
import zipfile
from pathlib import Path
import shutil
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import terminal
from server import WorkshopApp, handler_for
from test_workshop import isolate, w


class TerminalTests(unittest.TestCase):
    def setUp(self):
        self.terminals = terminal.Terminals()
        self.addCleanup(self.terminals.close_all)
        environment = patch.dict('os.environ', {'SHELL': '/bin/sh'})
        environment.start(); self.addCleanup(environment.stop)

    def drain(self, session):
        listener, output = session.attach(), b''
        while (data := listener.get(timeout=10)) is not None: output += data
        return output

    def test_session_runs_in_folder_with_tty_and_replays_output(self):
        with tempfile.TemporaryDirectory() as folder:
            session = self.terminals.get(self.terminals.create('shell', 'alpha', folder, '/the-workshop')['id'])
            session.resize(100, 30)
            session.write(b'echo "$PARTFOLIO_HOME $PATH"; pwd; stty size; exit 4\n')
            output = self.drain(session).decode()
            self.assertIn('/the-workshop ', output)
            self.assertIn(terminal.APP + ':', output)
            self.assertIn(str(Path(folder).resolve()), output)
            self.assertIn('30 100', output)
            self.assertEqual(session.describe()['exit'], 4)
            self.assertFalse(self.terminals.running_in('alpha'))
            self.assertEqual(self.drain(session).decode(), output)
            session.write(b'ignored after exit')

    def test_only_known_commands_and_close_stops_the_process(self):
        with self.assertRaises(ValueError): self.terminals.create('python', None, '/tmp', '/x')
        created = self.terminals.create('shell', 'alpha', '/tmp', '/x')
        self.assertTrue(self.terminals.running_in('alpha'))
        session = self.terminals.get(created['id'])
        self.terminals.close(created['id'])
        self.assertIsNotNone(session.process.poll())
        self.assertEqual(self.terminals.list(), [])

    def test_socket_bridges_frames_to_the_session(self):
        def client(opcode, payload):
            mask = b'\x01\x02\x03\x04'
            size = bytes([0x80 | len(payload)]) if len(payload) < 126 else bytes([0x80 | 126]) + len(payload).to_bytes(2, 'big')
            return bytes([0x80 | opcode]) + size + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.assertEqual(terminal.read_frame(io.BytesIO(client(2, b'x' * 300))), (2, b'x' * 300))
        self.assertEqual(terminal.read_frame(io.BytesIO(terminal.frame(2, b'unmasked'))), (None, b''))
        self.assertEqual(terminal.accept_key('dGhlIHNhbXBsZSBub25jZQ=='), 's3pPLMBiTxaQ9kYGzzhZRbK+xOo=')
        session = types.SimpleNamespace(exit=None, written=[], sizes=[], attach=lambda: __import__('queue').Queue(), detach=lambda listener: None)
        session.write = session.written.append
        session.resize = lambda columns, rows: session.sizes.append((columns, rows))
        incoming = io.BytesIO(client(2, b'ls\r') + client(1, b'{"resize":[120,40]}') + client(8, b''))
        terminal.serve_socket(session, incoming, io.BytesIO())
        self.assertEqual((session.written, session.sizes), ([b'ls\r'], [(120, 40)]))


class WebTests(unittest.TestCase):
    def setUp(self):
        self.root=isolate(self)
        self.app=WorkshopApp(self.root)
        self.app.create('alpha','Alpha','A test part')

    def test_create_isolated_project_and_preserve_brief(self):
        self.assertIn('A test part',(self.root/'projects/alpha/BRIEF.md').read_text())
        with self.assertRaises(FileExistsError):self.app.create('alpha','Override','Bad')
        self.assertIn('A test part',(self.root/'projects/alpha/BRIEF.md').read_text())

    def test_invalid_brief_does_not_create_partial_project(self):
        with self.assertRaises(ValueError):self.app.create('invalid','Invalid',{'bad':'type'})
        self.assertFalse((self.root/'projects/invalid').exists())

    def test_overview_exposes_cli_group_membership_without_changing_project(self):
        original = (self.root/'projects/alpha/project.json').read_bytes()
        w.new_group(self.root, 'library', 'Library print')
        w.add_to_group(self.root, 'library', ['alpha'])
        self.assertEqual(self.app.overview()[0]['groups'], [{'slug':'library','title':'Library print'}])
        self.assertEqual((self.root/'projects/alpha/project.json').read_bytes(), original)

    def group_download_fixture(self):
        w.new(self.root, 'beta', 'Beta')
        w.new_group(self.root, 'batch', 'Batch')
        w.add_to_group(self.root, 'batch', ['alpha', 'beta'])
        for member in ('alpha', 'beta'):
            folder = self.root / 'projects' / member
            run = folder / 'runs/revision'; run.mkdir(parents=True)
            (run / 'inputs').mkdir()
            for extension in ('stl', 'step'):
                (run / f'part.{extension}').write_bytes(f'{member}-{extension}'.encode())
            w.write_json(run / 'report.json', {
                'numerical':'passed', 'render':'passed', 'visual_review':'accepted',
                'input_sha256':w.fingerprint(self.root, folder),
                'parts':{'part':{f'{ext}_sha256':w.digest(run / f'part.{ext}') for ext in ('stl','step')}}})

    def test_group_download_returns_all_members_with_pinned_evidence(self):
        self.group_download_fixture()
        handler = object.__new__(handler_for(self.app, 'secret'))
        handler.server = types.SimpleNamespace(server_port=8766)
        handler.path = '/api/groups/batch/download'
        handler.headers = {'Host':'127.0.0.1:8766', 'X-Workshop-Token':'secret', 'Content-Length':'2'}
        handler.rfile = io.BytesIO(b'{}'); handler.wfile = io.BytesIO()
        responses=[]; headers={}
        handler.send_response=responses.append
        handler.send_header=lambda key,value: headers.update({key:value})
        handler.end_headers=lambda: None
        handler.do_POST()
        self.assertEqual(responses, [200])
        self.assertEqual(headers['Content-Type'], 'application/zip')
        self.assertIn('attachment; filename="batch-', headers['Content-Disposition'])
        with zipfile.ZipFile(io.BytesIO(handler.wfile.getvalue())) as archive:
            for member in ('alpha', 'beta'):
                self.assertEqual(archive.read(f'{member}/part.stl'), f'{member}-stl'.encode())
            manifest=json.loads(archive.read('manifest.json'))
            self.assertEqual([p['project'] for p in manifest['components']], ['alpha','beta'])
            self.assertEqual(manifest['units'], 'mm')
        self.assertEqual(int(headers['Content-Length']), len(handler.wfile.getvalue()))

    def test_group_download_rejects_incomplete_stale_or_changed_members(self):
        w.new_group(self.root, 'empty', 'Empty')
        with self.assertRaisesRegex(ValueError, 'no projects'):
            self.app.download_group('empty')
        self.group_download_fixture()
        run=self.root/'projects/beta/runs/revision'
        report=w.read(run/'report.json')
        report['visual_review']='pending';w.write_json(run/'report.json',report)
        with self.assertRaisesRegex(ValueError, 'beta: latest run'):
            self.app.download_group('batch')
        report['visual_review']='accepted';w.write_json(run/'report.json',report)
        (run/'part.stl').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed after validation'):
            self.app.download_group('batch')
        (run/'part.stl').write_bytes(b'beta-stl')
        (self.root/'projects/beta/params.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'inputs changed'):
            self.app.download_group('batch')
        self.assertFalse((self.root/'groups/batch/exports').exists())

    def test_group_download_requires_authentication_and_rejects_traversal(self):
        handler=object.__new__(handler_for(self.app,'secret'))
        handler.server=types.SimpleNamespace(server_port=8766)
        handler.path='/api/groups/batch/download'
        handler.headers={'Host':'127.0.0.1:8766'}
        replies=[];handler.reply=lambda status,value: replies.append((status,value))
        handler.do_POST();self.assertEqual(replies[-1][0],403)
        handler.headers.update({'X-Workshop-Token':'secret','Origin':'https://foreign.example'})
        handler.do_POST();self.assertEqual(replies[-1][0],403)
        del handler.headers['Origin']
        handler.headers['Content-Length']='2';handler.rfile=io.BytesIO(b'{}')
        handler.path='/api/groups/%2E%2E%2Fescape/download'
        handler.do_POST();self.assertEqual(replies[-1][0],400)

    def test_file_containment_and_export_integrity(self):
        for path in ('../outside.json','scripts/server.py','projects/alpha/.web/session.json'):
            with self.assertRaises(ValueError):self.app.safe_file(path)
        folder=self.root/'projects/alpha/runs/test';folder.mkdir(parents=True)
        path=folder/'plate.stl';path.write_bytes(b'valid export')
        w.write_json(folder/'report.json',{'numerical':'passed','parts':{'plate':{'stl_sha256':w.digest(path)}}})
        self.assertEqual(self.app.safe_file('projects/alpha/runs/test/plate.stl'),path.resolve())
        path.write_bytes(b'modified export')
        with self.assertRaises(ValueError):self.app.safe_file('projects/alpha/runs/test/plate.stl')

    def test_api_requires_token_and_local_origin(self):
        handler=object.__new__(handler_for(self.app,'correct-token'))
        handler.server=types.SimpleNamespace(server_port=8766)
        handler.path='/api/projects'
        handler.headers={'Host':'127.0.0.1:8766'}
        self.assertFalse(handler.allowed())
        handler.headers['X-Workshop-Token']='correct-token'
        self.assertTrue(handler.allowed())
        handler.headers['Origin']='https://foreign.example'
        self.assertFalse(handler.allowed())
        del handler.headers['Origin'];handler.headers['Host']='rebinding.example:8766'
        self.assertFalse(handler.allowed())

    def test_printer_routes_read_and_save_the_profile(self):
        handler = object.__new__(handler_for(self.app, 'secret'))
        handler.server = types.SimpleNamespace(server_port=8766)
        replies = []
        handler.reply = lambda status, value: replies.append((status, value))
        handler.path = '/api/printer'
        handler.headers = {'Host': '127.0.0.1:8766', 'X-Workshop-Token': 'secret'}
        handler.do_GET()
        self.assertEqual(replies[-1], (200, {'profile': None}))
        body = json.dumps({'printer': 'Voron 2.4', 'bed': '350 mm cube'}).encode()
        handler.headers['Content-Length'] = str(len(body)); handler.rfile = io.BytesIO(body)
        handler.do_POST()
        handler.do_GET()
        self.assertEqual(replies[-1][1]['profile']['printer'], 'Voron 2.4')
        self.assertEqual(w.read(self.root / 'printer.json')['bed'], '350 mm cube')
        del handler.headers['X-Workshop-Token']
        handler.do_GET()
        self.assertEqual(replies[-1][0], 403)

    def test_export_download_needs_the_token_and_import_route_merges(self):
        handler = object.__new__(handler_for(self.app, 'secret'))
        handler.server = types.SimpleNamespace(server_port=8766)
        replies, status = [], []
        handler.reply = lambda code, value: replies.append((code, value))
        handler.send_response = status.append; handler.send_header = lambda *_: None; handler.end_headers = lambda: None
        handler.headers = {'Host': '127.0.0.1:8766'}
        handler.wfile = io.BytesIO()
        for path in ('/api/export', '/api/export?token=wrong'):
            handler.path = path; handler.do_GET()
            self.assertEqual(replies[-1][0], 403)
        handler.path = '/api/export?token=secret'; handler.do_GET()
        archive = handler.wfile.getvalue()
        self.assertEqual(status, [200])
        self.assertIn('projects/alpha/model.py', zipfile.ZipFile(io.BytesIO(archive)).namelist())
        shutil.rmtree(self.root / 'projects/alpha')
        handler.path = '/api/import'
        handler.headers = {'Host': '127.0.0.1:8766', 'X-Workshop-Token': 'secret', 'Content-Length': str(len(archive))}
        handler.rfile = io.BytesIO(archive)
        handler.do_POST()
        self.assertEqual(replies[-1][1]['projects'], ['alpha'])
        self.assertTrue((self.root / 'projects/alpha/model.py').is_file())

    def test_health_reports_a_missing_agent_alongside_other_prerequisites(self):
        with patch.object(w, 'missing_prerequisites', side_effect=lambda: [{'title': 'Blender is not installed.', 'text': '', 'command': 'x'}]), \
                patch('server.subprocess.run', return_value=types.SimpleNamespace(returncode=1)) as shell:
            titles = [problem['title'] for problem in self.app.health()]
            self.assertEqual(titles, ['Blender is not installed.', 'No coding agent was found.'])
            shell.return_value = types.SimpleNamespace(returncode=0)
            self.assertEqual(len(self.app.health()), 1)

    def test_version_changes_when_the_page_is_regenerated(self):
        before = self.app.version()
        w.set_status(self.root, 'alpha', 'paused')
        self.assertNotEqual(self.app.version(), before)

    def test_restart_marks_running_jobs_interrupted(self):
        w.write_json(self.app.jobs/'old.json',{'id':'old','status':'running','project':'alpha'})
        restarted=WorkshopApp(self.root)
        self.assertEqual(w.read(restarted.jobs/'old.json')['status'],'interrupted')

    def test_dropped_file_is_kept_under_a_safe_name(self):
        path=Path(self.app.save_upload('../../evil name.png',b'image')['path'])
        self.assertEqual(path.parent,self.app.root/'.web/uploads')
        self.assertRegex(path.name,r'^[0-9a-f]{8}-evil_name\.png$')
        self.assertEqual(path.read_bytes(),b'image')

    def test_terminal_socket_needs_same_origin_and_token(self):
        handler=object.__new__(handler_for(self.app,'correct-token'))
        handler.server=types.SimpleNamespace(server_port=8766)
        handler.headers={'Host':'127.0.0.1:8766'}
        self.assertFalse(handler.allowed(socket_token='correct-token'))
        handler.headers['Origin']='https://foreign.example'
        self.assertFalse(handler.allowed(socket_token='correct-token'))
        handler.headers['Origin']='http://127.0.0.1:8766'
        self.assertFalse(handler.allowed(socket_token='wrong'))
        self.assertTrue(handler.allowed(socket_token='correct-token'))

    def test_project_terminal_blocks_deletion_and_groups_can_be_created(self):
        self.addCleanup(self.app.terminals.close_all)
        with patch.dict('os.environ',{'SHELL':'/bin/sh'}):
            with self.assertRaises(ValueError):self.app.open_terminal('shell','missing')
            session=self.app.open_terminal('shell','alpha')
        with self.assertRaisesRegex(ValueError,'terminal'):self.app.delete('projects','alpha')
        self.app.terminals.close(session['id'])
        w.write_json(self.root/'projects/alpha/.web/session.json',{'state':'connected'})
        self.app.create_group('batch','Batch')
        self.assertEqual([g['slug'] for g in self.app.groups()],['batch'])
        with self.assertRaises(ValueError):self.app.create_group('Bad Slug','x')
        self.app.delete('projects','alpha')
        self.assertFalse((self.root/'projects/alpha').exists())


if __name__=='__main__':unittest.main()
