"""Real CAD/export integration; skipped when running with management-only Python."""
import importlib.util
import math
from pathlib import Path
import shutil
import tempfile
import unittest
from test_workshop import w, SOURCE, isolate


@unittest.skipUnless(importlib.util.find_spec('cadquery'), 'Run `partfolio self-test` for CAD integration tests')
class CADPipelineTests(unittest.TestCase):
    def test_build_snapshots_exports_and_preserves_failed_revision(self):
        if True:
            root = isolate(self)
            folder = w.new(root, 'test-plate', 'Integration fixture')
            for name in w.INPUTS:
                shutil.copy2(SOURCE / 'tests/fixtures/workflow-demo' / name, folder / name)
            first = w.build(root, 'test-plate', no_render=True)
            report = w.read(first / 'report.json')
            self.assertEqual(report['numerical'], 'passed')
            self.assertEqual(report['render'], 'not-run')
            self.assertTrue((first / 'plate.step').stat().st_size > 100)
            with self.assertRaises(ValueError):
                w.review(root, 'test-plate', first.name, 'accepted', 'Cannot accept an unrendered revision.')
            params = w.read(folder / 'params.json')
            params['width'] = 41
            w.write_json(folder / 'params.json', params)
            with self.assertRaisesRegex(ValueError, 'differ from contract'):
                w.build(root, 'test-plate', no_render=True)
            second, failed = w.latest(folder)
            self.assertNotEqual(first, second)
            self.assertEqual(failed['numerical'], 'failed')
            self.assertEqual(w.read(first / 'inputs/params.json')['width'], 40)
            self.assertEqual(w.read(first / 'report.json')['numerical'], 'passed')


    def test_spherical_corners_pass_the_closed_solid_check(self):
        root = isolate(self)
        folder = w.new(root, 'rounded-cube', 'Rounded cube')
        (folder / 'model.py').write_text("import cadquery as cq\ndef build(params):\n    return {'cube': cq.Workplane('XY').box(20, 20, 20, centered=(True, True, False)).edges().fillet(4)}\n")
        (folder / 'checks.py').write_text("def check(parts, params):\n    return ['one rounded cube']\n")
        w.write_json(folder / 'contract.json', {'parts': {'cube': {'dimensions_mm': [20, 20, 20]}}})
        run = w.build(root, 'rounded-cube', no_render=True)
        self.assertEqual(w.read(run / 'report.json')['numerical'], 'passed')


if __name__ == '__main__':
    unittest.main()
