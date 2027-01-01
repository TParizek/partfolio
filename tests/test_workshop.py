"""Management invariants need no CAD dependencies; all writes use isolated folders."""
import importlib.util
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / 'scripts'))
import gallery  # noqa: F401  installs the page refresh that workshop commands call
import workshop as w


def isolate(case):
    """An empty workshop beside a private copy of the app, so a test may alter shared scripts."""
    temp = tempfile.TemporaryDirectory()
    case.addCleanup(temp.cleanup)
    app = Path(temp.name).resolve() / 'app'
    for name in ('scripts', 'templates', 'skills', 'web'):
        shutil.copytree(SOURCE / name, app / name, ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copy2(SOURCE / 'requirements.lock.txt', app)
    patcher = patch.object(w, 'APP', app)
    patcher.start()
    case.addCleanup(patcher.stop)
    # No test may read or write this person's own settings.
    config = patch.object(w, 'CONFIG', app.parent / 'config/workshop')
    config.start()
    case.addCleanup(config.stop)
    root = app.parent / 'workshop'
    root.mkdir()
    return root


class WorkshopTests(unittest.TestCase):
    def setUp(self):
        self.root = isolate(self)
        self.folder = w.new(self.root, 'alpha', '<Alpha>')

    def rendered_run(self, run_id='20260101T120000Z-aabbcc'):
        path = self.folder / 'runs' / run_id
        path.mkdir(parents=True)
        (path / 'plate.stl').write_bytes(b'unchanged export')
        (path / 'plate-views').mkdir()
        (path / 'plate-views/iso.png').write_bytes(b'preview fixture')
        report = {'run_id': run_id, 'numerical': 'passed', 'render': 'passed', 'visual_review': 'pending',
                  'parts': {'plate': {'stl_sha256': w.digest(path / 'plate.stl')}},
                  'input_sha256': w.fingerprint(self.root, self.folder)}
        w.write_json(path / 'report.json', report)
        return path, report

    def test_new_refuses_overwrite_and_path_traversal(self):
        (self.folder / 'STATE.md').write_text('important notes')
        with self.assertRaises(FileExistsError):
            w.new(self.root, 'alpha', 'Overwrite')
        self.assertEqual((self.folder / 'STATE.md').read_text(), 'important notes')
        for name in ('../escape', '/absolute', 'Bad Name', 'a/b'):
            with self.assertRaises(ValueError):
                w.new(self.root, name, 'Invalid')

    def test_projects_are_isolated_and_context_is_explicit(self):
        beta = w.new(self.root, 'beta', 'Beta')
        (self.folder / 'params.json').write_text('{"a": 1}')
        self.assertEqual(w.read(beta / 'params.json'), {})
        self.assertEqual(w.project(self.root, 'beta'), beta)

    def test_gallery_escapes_text_and_marks_changed_inputs(self):
        path, report = self.rendered_run()
        w.review(self.root, 'alpha', path.name, 'accepted', 'Inspected example silhouette and central opening.')
        index = (self.root / 'index.html').read_text()
        self.assertIn('&lt;Alpha&gt;', index)
        self.assertNotIn('<h2><Alpha>', index)
        self.assertNotIn('changed, rebuild needed', index)
        (self.folder / 'params.json').write_text('{"changed": true}')
        w.gallery(self.root)
        index = (self.root / 'index.html').read_text()
        self.assertIn('changed, rebuild needed', index)
        self.assertIn('older inputs', index)

    def test_init_adopts_a_folder_and_keeps_what_is_there(self):
        folder = self.root.parent / 'fresh'
        (folder / 'projects').mkdir(parents=True)
        (folder / 'AGENTS.md').write_text('my printer notes')
        with patch.object(w, 'CONFIG', self.root.parent / 'config/workshop'), patch.dict('os.environ', {}, clear=False) as environment:
            environment.pop('PARTFOLIO_HOME', None)
            with self.assertRaisesRegex(ValueError, 'partfolio init'): w.home()
            w.init(folder)
            w.init(folder)
            self.assertEqual(w.home(), folder)
            environment['PARTFOLIO_HOME'] = str(self.root)
            self.assertEqual(w.home(), self.root)
        self.assertEqual((folder / 'AGENTS.md').read_text(), 'my printer notes')
        self.assertIn('.gallery/', (folder / '.gitignore').read_text())
        self.assertTrue((folder / '.claude/skills/print-project/SKILL.md').is_file())
        w.new(folder, 'beta', 'Beta')
        self.assertTrue((folder / 'projects/beta/model.py').is_file())

    def test_printer_profile_is_bounded_and_reaches_agents_through_context(self):
        self.assertIsNone(w.printer(self.root))
        self.assertIn('not set', w.printer_summary(self.root))
        with self.assertRaises(ValueError): w.save_printer(self.root, ['not', 'an', 'object'])
        saved = w.save_printer(self.root, {'printer': ' Voron 2.4 ', 'nozzle': '0.4 mm', 'unknown': 'dropped', 'notes': 'x' * 5000,
                                           'bed': '350 × 350 × 340 mm', 'filaments': [{'material': 'PETG'}]})
        self.assertEqual((saved['printer'], len(saved['notes'])), ('Voron 2.4', 2000))
        self.assertNotIn('filaments', saved)
        self.assertNotIn('unknown', saved)
        self.assertEqual(w.printer(self.root), saved)
        summary = w.printer_summary(self.root)
        self.assertIn('Printer: Voron 2.4', summary)
        self.assertIn('Max print volume: 350 × 350 × 340 mm', summary)
        self.assertEqual(w.save_printer(self.root, {})['printer'], '')
        self.assertIn('not set', w.printer_summary(self.root))
        self.assertIsNotNone(w.printer(self.root))

    def test_export_then_import_adds_what_is_missing_and_overwrites_nothing(self):
        w.new_group(self.root, 'batch', 'Batch'); w.add_to_group(self.root, 'batch', ['alpha'])
        w.save_printer(self.root, {'printer': 'Voron 2.4'})
        (self.folder / 'runs/r1').mkdir(parents=True); (self.folder / 'runs/r1/plate.stl').write_bytes(b'solid')
        (self.root / 'guides').mkdir(); (self.root / 'guides/index.html').write_text('my notes')
        (self.root / '.web/uploads').mkdir(parents=True); (self.root / '.web/uploads/secret').write_text('local')
        (self.root / 'link').symlink_to(self.root / 'guides')
        archive = w.export_workshop(self.root, self.root.parent / 'export.zip')
        with w.zipfile.ZipFile(archive) as packed:
            names = set(packed.namelist())
        self.assertLessEqual({'partfolio-export.json', 'printer.json', 'projects/alpha/model.py', 'projects/alpha/runs/r1/plate.stl', 'groups/batch/group.json', 'guides/index.html'}, names)
        self.assertFalse([name for name in names if name.startswith(('.web', '.gallery', 'link')) or name == 'index.html'])
        other = self.root.parent / 'other'
        w.new(other, 'alpha', 'Mine'); (other / 'projects/alpha/model.py').write_text('keep me')
        w.save_printer(other, {'printer': 'Mine'})
        result = w.import_workshop(other, archive)
        self.assertEqual((result['projects'], result['skipped_projects'], result['groups'], result['skipped_files']), ([], ['alpha'], ['batch'], 1))
        self.assertEqual((other / 'projects/alpha/model.py').read_text(), 'keep me')
        self.assertFalse((other / 'projects/alpha/runs/r1').exists())
        self.assertEqual(w.printer(other)['printer'], 'Mine')
        self.assertEqual((other / 'guides/index.html').read_text(), 'my notes')
        empty = self.root.parent / 'empty'; empty.mkdir()
        self.assertEqual(w.import_workshop(empty, archive)['projects'], ['alpha'])
        self.assertEqual((empty / 'projects/alpha/runs/r1/plate.stl').read_bytes(), b'solid')
        self.assertIn('Alpha', (empty / 'index.html').read_text())

    def test_import_rejects_foreign_and_unsafe_archives(self):
        for name, entries in (('plain.zip', {'a.txt': 'x'}), ('escape.zip', {'partfolio-export.json': '{}', '../outside.txt': 'x'}), ('slug.zip', {'partfolio-export.json': '{}', 'projects/Bad Name/model.py': 'x'})):
            path = self.root.parent / name
            with w.zipfile.ZipFile(path, 'w') as packed:
                for entry, text in entries.items(): packed.writestr(entry, text)
            with self.assertRaises(ValueError): w.import_workshop(self.root, path)
        self.assertFalse((self.root.parent / 'outside.txt').exists())

    def test_missing_prerequisites_name_the_fix(self):
        with patch.dict('os.environ', {'BLENDER': '/no/such/blender'}), patch.object(importlib.util, 'find_spec', return_value=None):
            problems = w.missing_prerequisites()
        self.assertEqual([problem['command'] for problem in problems], ['partfolio setup', 'brew install --cask blender'])
        with patch.dict('os.environ', {'BLENDER': sys.executable}), patch.object(importlib.util, 'find_spec', return_value=True):
            self.assertEqual(w.missing_prerequisites(), [])

    def test_update_notice_lists_changes_since_this_version_and_asks_github_once_a_day(self):
        pages = {'releases/latest': '{"tag_name": "v9.1.0"}', 'v9.1.0/CHANGELOG.md': '# Changelog\n\n## 9.1.0\n\n- Faster builds.\n\n## 9.0.0\n- New viewer.\n\n## 0.1.0\n- First.\n'}
        calls = []
        def fetch(url):
            calls.append(url)
            return next(text for key, text in pages.items() if url.endswith(key))
        with patch.object(w, 'CONFIG', self.root / 'config/workshop'), patch.object(w, 'fetch', fetch):
            notice = w.update_notice()
            self.assertEqual((notice['current'], notice['latest']), (w.VERSION, '9.1.0'))
            self.assertEqual(notice['notes'], [{'version': '9.1.0', 'lines': ['Faster builds.']}, {'version': '9.0.0', 'lines': ['New viewer.']}])
            w.update_notice()
            self.assertEqual(len(calls), 2)
            with patch.object(w, 'VERSION', '9.1.0'): self.assertIsNone(w.update_notice())
            w.save_settings({'dismissed': '9.1.0'})
            self.assertIsNone(w.update_notice())
            w.save_settings({'dismissed': '9.0.0', 'update_check': False})
            self.assertIsNone(w.update_notice())
            with self.assertRaises(ValueError): w.save_settings({'update_check': 'yes', 'other': 1})
            self.assertEqual(len(calls), 2)

    def test_update_check_survives_being_offline(self):
        def offline(url): raise OSError('no network')
        with patch.object(w, 'CONFIG', self.root / 'config/workshop'), patch.object(w, 'fetch', offline) as fetch:
            self.assertIsNone(w.update_notice())
            self.assertIn('checked', w.read(self.root / 'config/update.json'))

    def test_doctor_needs_no_workshop_folder(self):
        with patch.object(w, 'CONFIG', self.root / 'missing'), patch.dict('os.environ', {'BLENDER': sys.executable}) as environment, \
                patch.object(sys, 'argv', ['partfolio', 'doctor']), patch.object(importlib.util, 'find_spec', return_value=True):
            environment.pop('PARTFOLIO_HOME', None)
            self.assertEqual(w.main(), 0)

    def test_fingerprint_ignores_app_code_but_not_build_version(self):
        before = w.fingerprint(self.root, self.folder)
        self.assertEqual(sorted(before), ['build_version', 'projects/alpha/checks.py', 'projects/alpha/contract.json', 'projects/alpha/model.py', 'projects/alpha/params.json', 'requirements.lock.txt', 'scripts/render.py'])
        with (w.APP / 'scripts/workshop.py').open('a') as stream:
            stream.write('\n# refactor\n')
        self.assertEqual(w.fingerprint(self.root, self.folder), before)
        with patch.object(w, 'BUILD_VERSION', '2'):
            self.assertNotEqual(w.fingerprint(self.root, self.folder), before)

    def test_runs_from_before_the_app_stay_current_until_their_inputs_change(self):
        current = w.fingerprint(self.root, self.folder)
        recorded = {**{key: value for key, value in current.items() if key.startswith('projects/')}, **w.LEGACY_RUNNER}
        self.assertFalse(w.stale(recorded, current))
        self.assertTrue(w.stale({**recorded, 'scripts/workshop.py': 'an older runner'}, current))
        self.assertTrue(w.stale({**recorded, 'projects/alpha/model.py': 'edited since'}, current))
        self.assertTrue(w.stale(recorded, {**current, 'build_version': '2'}))
        self.assertTrue(w.stale(None, current))

    def test_build_refuses_an_environment_installed_from_another_lock(self):
        with tempfile.TemporaryDirectory() as prefix, patch.object(sys, 'prefix', prefix):
            w.environment_preflight()
            (Path(prefix) / 'partfolio.lock').write_text('older pins')
            with self.assertRaisesRegex(ValueError, 'partfolio setup'): w.build(self.root, 'alpha', no_render=True)
        self.assertEqual(list((self.folder / 'runs').glob('*')), [])

    def test_shared_script_change_marks_existing_run_stale(self):
        self.rendered_run()
        with (w.APP / 'scripts/render.py').open('a') as stream:
            stream.write('\n# shared improvement\n')
        w.gallery(self.root)
        self.assertIn('changed, rebuild needed', (self.root / 'index.html').read_text())

    def test_review_refuses_failed_run_and_mutated_export(self):
        path, report = self.rendered_run()
        report['render'] = 'failed'
        w.write_json(path / 'report.json', report)
        with self.assertRaises(ValueError):
            w.review(self.root, 'alpha', path.name, 'accepted', 'This must not be accepted.')
        report['render'] = 'passed'
        w.write_json(path / 'report.json', report)
        (path / 'plate.stl').write_bytes(b'changed')
        with self.assertRaises(ValueError):
            w.review(self.root, 'alpha', path.name, 'accepted', 'This must not be accepted.')
        self.assertFalse((self.folder / 'preview.png').exists())

    def test_reviews_preserve_history_and_rejection_removes_current_preview(self):
        path, _ = self.rendered_run()
        w.review(self.root, 'alpha', path.name, 'accepted', 'Inspected all views and central opening.')
        self.assertTrue((self.folder / 'preview.png').exists())
        w.review(self.root, 'alpha', path.name, 'needs-changes', 'Second inspection found an incorrect opening.')
        self.assertFalse((self.folder / 'preview.png').exists())
        self.assertEqual(len(w.read(path / 'report.json')['reviews']), 2)

    def test_latest_failed_run_is_not_hidden_by_old_success(self):
        first, _ = self.rendered_run()
        second = self.folder / 'runs/20260102T120000Z-cccccc'
        second.mkdir()
        w.write_json(second / 'report.json', {'numerical': 'failed', 'render': 'not-run', 'visual_review': 'pending', 'parts': {}})
        path, report = w.latest(self.folder)
        self.assertEqual(path, second)
        w.gallery(self.root)
        self.assertIn('<b>Checks</b> failed', (self.root / 'index.html').read_text())

    def test_contract_rejects_empty_nan_and_unsafe_names(self):
        for contract in ({'parts': {}}, {'parts': {'../bad': {'dimensions_mm': [1, 2, 3]}}},
                         {'parts': {'plate': {'dimensions_mm': [1, float('nan'), 3]}}},
                         {'parts': {'plate': {'dimensions_mm': [0, 2, 3]}}}):
            with self.assertRaises(ValueError):
                w.validate_contract(contract)
        w.validate_contract({'parts': {'plate': {'dimensions_mm': [1, 2, 3]}}})


if __name__ == '__main__':
    unittest.main()
