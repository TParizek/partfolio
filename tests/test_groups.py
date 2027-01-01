"""Group imports preserve prompts and old projects; render guard prevents launches."""
from unittest import mock
from test_workshop import w, isolate
import unittest
import tempfile
import shutil
from pathlib import Path


class GroupTests(unittest.TestCase):
    def setUp(self):
        self.root = isolate(self)
        self.folder = w.new(self.root, 'alpha', 'Alpha')

    def test_batch_preflight_and_import_provenance(self):
        w.new_group(self.root, 'library', '<Library>')
        source = self.root / 'prompt.md'; source.write_text('# Right wall\n\nExactly one part.\n')
        with self.assertRaises(ValueError):
            w.import_group(self.root, 'library', [f'right={source}', f'alpha={source}'])
        self.assertFalse((self.root / 'projects/right').exists())
        w.import_group(self.root, 'library', [f'right={source}'])
        folder = self.root / 'projects/right'
        self.assertEqual((folder / 'BRIEF.md').read_text(), source.read_text())
        self.assertEqual(w.read(folder / 'prompt-source.json')['sha256'], w.digest(source))
        w.add_to_group(self.root, 'library', ['alpha', 'right'])
        self.assertEqual(w.load_group(self.root, 'library')['projects'], ['right', 'alpha'])
        self.assertEqual(w.group_summary(self.root, 'library')['components'][0]['numerical'], 'not-run')
        self.assertIn('&lt;Library&gt;', (self.root / 'index.html').read_text())
        with self.assertRaises(FileExistsError):
            w.new_group(self.root, 'library', 'overwrite')
        with self.assertRaises(ValueError):
            w.new_group(self.root, '../escape', 'escape')

    def test_group_build_records_completed_members_and_stops_on_failure(self):
        w.new_group(self.root, 'batch', 'Batch'); w.new(self.root, 'beta', 'Beta')
        w.add_to_group(self.root, 'batch', ['alpha', 'beta'])
        with mock.patch.object(w, 'build', side_effect=[self.folder / 'runs/example', ValueError('bad model')]) as build:
            with self.assertRaisesRegex(ValueError, 'bad model'):
                w.build_group(self.root, 'batch', no_render=True)
            self.assertEqual(build.call_count, 2)
        reports = list((self.root / 'groups/batch/builds').glob('*.json'))
        data = w.read(reports[0])
        self.assertEqual([x['result'] for x in data['components']], ['passed', 'failed'])
        self.assertEqual(data['components'][0]['run_id'], 'example')

    def test_sandbox_guard_prevents_blender_and_run_creation(self):
        with mock.patch.object(w.sys, 'platform', 'darwin'), mock.patch.dict(w.os.environ, {'CODEX_SANDBOX': 'seatbelt'}), mock.patch.object(w.subprocess, 'run') as run:
            with self.assertRaisesRegex(ValueError, 'approved host execution'):
                w.build(self.root, 'alpha')
            run.assert_not_called()
            self.assertFalse((self.folder / 'runs').exists())
            w.render_preflight(no_render=True)
        with mock.patch.object(w.sys, 'platform', 'darwin'), mock.patch.dict(w.os.environ, {}, clear=True):
            w.render_preflight()

    def test_export_pins_reviewed_revisions_and_rejects_changed_inputs(self):
        w.new_group(self.root, 'batch', 'Batch'); w.add_to_group(self.root, 'batch', ['alpha'])
        with self.assertRaises(ValueError):
            w.export_group(self.root, 'batch')
        run = self.folder / 'runs/20261020T120000Z-example'; run.mkdir(parents=True)
        (run / 'inputs').mkdir()
        (run / 'plate.stl').write_bytes(b'stl'); (run / 'plate.step').write_bytes(b'step')
        report = {'numerical': 'passed', 'render': 'passed', 'visual_review': 'accepted',
                  'input_sha256': w.fingerprint(self.root, self.folder),
                  'parts': {'plate': {'stl_sha256': w.digest(run / 'plate.stl'), 'step_sha256': w.digest(run / 'plate.step')}}}
        w.write_json(run / 'report.json', report)
        bundle = w.export_group(self.root, 'batch')
        with w.zipfile.ZipFile(bundle) as archive:
            self.assertIn('alpha/plate.stl', archive.namelist())
            self.assertIn(run.name, archive.read('manifest.json').decode())
        (run / 'plate.stl').write_bytes(b'modified')
        with self.assertRaisesRegex(ValueError, 'changed after validation'):
            w.export_group(self.root, 'batch')
        (run / 'plate.stl').write_bytes(b'stl')
        (self.folder / 'assembly-placement.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'inputs changed'):
            w.export_group(self.root, 'batch')
