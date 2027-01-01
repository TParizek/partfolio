"""Deletion tests use disposable workshop roots, never repository projects."""
import fcntl
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import types
import unittest

from test_workshop import SOURCE, isolate, w
sys.path.insert(0, str(SOURCE / "scripts"))
from server import WorkshopApp, handler_for


class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.root = isolate(self)
        w.new(self.root, 'alpha', 'Alpha')
        w.new(self.root, 'beta', 'Beta')
        for group in ('one', 'two'):
            w.new_group(self.root, group, group)
            w.add_to_group(self.root, group, ['alpha', 'beta'])

    def cli(self, *args):
        return subprocess.run([sys.executable, str(SOURCE / 'scripts/gallery.py'), '--root', str(self.root), *args], capture_output=True, text=True)

    def test_project_hard_delete_unlinks_all_groups_and_removes_local_history(self):
        artifact = self.root / 'projects/alpha/runs/revision/part.stl'
        artifact.parent.mkdir(parents=True)
        artifact.write_text('disposable artifact')
        jobs = self.root / '.web/jobs'
        w.write_json(jobs / 'old.json', {'project': 'alpha', 'status': 'done'})
        (jobs / 'old.log').write_text('old output')
        w.write_json(jobs / 'other.json', {'project': 'beta', 'status': 'done'})
        # Historical bundles remain intact when a project is removed.
        bundle = self.root / 'groups/one/exports/old.zip'
        bundle.parent.mkdir()
        bundle.write_bytes(b'historical bundle')
        result = self.cli('delete', 'alpha', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / 'projects/alpha').exists())
        self.assertTrue((self.root / 'projects/beta').exists())
        self.assertFalse((jobs / 'old.json').exists())
        self.assertFalse((jobs / 'old.log').exists())
        self.assertTrue((jobs / 'other.json').exists())
        self.assertEqual(bundle.read_bytes(), b'historical bundle')
        for group in ('one', 'two'):
            self.assertEqual(w.load_group(self.root, group)['projects'], ['beta'])
        self.assertNotIn('projects/alpha', (self.root / 'index.html').read_text())

    def test_group_hard_delete_preserves_member_projects_and_other_groups(self):
        result = self.cli('group', 'delete', 'one', '--yes')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.root / 'groups/one').exists())
        for name in ('alpha', 'beta'):
            self.assertTrue((self.root / 'projects' / name / 'model.py').exists())
        self.assertEqual(w.load_group(self.root, 'two')['projects'], ['alpha', 'beta'])
        w.new_group(self.root, 'empty', 'Empty')
        w.delete_group(self.root, 'empty')
        self.assertFalse((self.root / 'groups/empty').exists())

    def test_cli_requires_explicit_yes(self):
        for args in (('delete', 'alpha'), ('group', 'delete', 'one')):
            self.assertNotEqual(self.cli(*args).returncode, 0)
        self.assertTrue((self.root / 'projects/alpha').exists())
        self.assertTrue((self.root / 'groups/one').exists())

    def test_refuses_active_sessions_jobs_and_other_process_mutations(self):
        session = self.root / 'projects/alpha/.web/session.json'
        w.write_json(session, {'state': 'creating'})
        with self.assertRaisesRegex(ValueError, 'session'):
            w.delete_project(self.root, 'alpha')
        session.unlink()
        job = self.root / '.web/jobs/active.json'
        w.write_json(job, {'project': 'alpha', 'status': 'queued'})
        with self.assertRaisesRegex(ValueError, 'operation'):
            w.delete_project(self.root, 'alpha')
        job.unlink()
        with (self.root / '.web/mutation.lock').open('a') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for args in (('delete', 'alpha', '--yes'), ('group', 'delete', 'one', '--yes')):
                result = self.cli(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('operation in progress', result.stderr)
        self.assertTrue((self.root / 'projects/alpha').exists())

    def test_unknown_traversal_and_symlinks_are_rejected(self):
        (self.root / 'projects/alias').symlink_to(self.root / 'projects/alpha', target_is_directory=True)
        for name in ('missing', '../alpha', 'alias'):
            with self.assertRaises(ValueError):
                w.delete_project(self.root, name)
        (self.root / 'groups/alias').symlink_to(self.root / 'groups/one', target_is_directory=True)
        for name in ('missing', '../one', 'alias'):
            with self.assertRaises(ValueError):
                w.delete_group(self.root, name)
        self.assertTrue((self.root / 'projects/alpha').exists())
        self.assertTrue((self.root / 'groups/one').exists())

    def test_authenticated_move_route(self):
        app = WorkshopApp(self.root)
        handler = object.__new__(handler_for(app, 'secret'))
        handler.server = types.SimpleNamespace(server_port=8766)
        replies = []
        handler.reply = lambda status, value: replies.append((status, value))

        def move(target, *moves, token='secret'):
            data = json.dumps({'projects': moves, 'to': target}).encode()
            handler.headers = {'Host': '127.0.0.1:8766', 'X-Workshop-Token': token, 'Content-Length': str(len(data))}
            handler.rfile = io.BytesIO(data)
            handler.path = '/api/move'
            handler.do_POST()
            return replies[-1][0]

        def members(*groups):
            return [w.load_group(self.root, group)['projects'] for group in groups]
        w.new_group(self.root, 'three', 'three')
        self.assertEqual(move('three', ['alpha', 'one'], token='wrong'), 403)
        self.assertEqual(move('three', ['alpha', 'one'], ['beta', 'two']), 200)
        self.assertEqual(members('one', 'two', 'three'), [['beta'], ['alpha'], ['alpha', 'beta']])
        self.assertEqual(move('two', ['alpha', 'three'], ['alpha', 'two']), 200)
        self.assertEqual(members('two', 'three'), [['alpha'], ['beta']])
        self.assertEqual(move(None, ['alpha', 'two']), 200)
        self.assertEqual(move('one', ['alpha', None]), 200)
        self.assertEqual(members('one', 'two'), [['beta', 'alpha'], []])
        for target, *moves in (('one', ['alpha', 'one']), ('two', ['alpha', 'three']), ('../x', ['alpha', 'one']), ('missing', ['alpha', 'one']), ('two', ['alpha', 'one'], ['nope', 'one']), ('two', 'alpha')):
            self.assertEqual(move(target, *moves), 400)
        self.assertEqual(members('one', 'two', 'three'), [['beta', 'alpha'], [], ['beta']])
        self.assertTrue((self.root / 'projects/alpha/project.json').is_file())

    def test_authenticated_delete_routes_and_busy_web_guard(self):
        app = WorkshopApp(self.root)
        handler = object.__new__(handler_for(app, 'secret'))
        handler.server = types.SimpleNamespace(server_port=8766)
        handler.headers = {'Host': '127.0.0.1:8766'}
        replies = []
        handler.reply = lambda status, value: replies.append((status, value))
        handler.path = '/api/projects/alpha'
        handler.do_DELETE()
        self.assertEqual(replies[-1][0], 403)
        handler.headers['X-Workshop-Token'] = 'secret'
        handler.headers['Origin'] = 'https://foreign.example'
        handler.do_DELETE()
        self.assertEqual(replies[-1][0], 403)
        del handler.headers['Origin']
        app.busy.add('alpha')
        handler.do_DELETE()
        self.assertEqual(replies[-1][0], 400)
        app.busy.clear()
        handler.do_DELETE()
        self.assertEqual(replies[-1][0], 200)
        self.assertFalse((self.root / 'projects/alpha').exists())
        handler.path = '/api/groups/one'
        handler.do_DELETE()
        self.assertEqual(replies[-1][0], 200)
        w.new_group(self.root, 'empty', 'Empty group')
        handler.path = '/api/groups'
        handler.do_GET()
        self.assertEqual(replies[-1][0], 200)
        self.assertIn('empty', [g['slug'] for g in replies[-1][1]])
        self.assertEqual([p['slug'] for p in app.overview()], ['beta'])
