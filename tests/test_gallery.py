"""Gallery part data and viewer meshes; all writes use isolated folders."""
import base64
import html
import io
import json
from pathlib import Path
import re
import shutil
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / 'scripts'))
import gallery
import workshop as w
from server import WorkshopApp, handler_for
from test_workshop import isolate

TRIANGLES = [((0, 0, 0), (10, 0, 0), (0, 5, 0)), ((0, 0, 0), (0, 5, 0), (0, 0, 2.5))]


def stl(triangles=TRIANGLES):
    body = b''.join(struct.pack('<12f2x', 0, 0, 0, *(v for vertex in triangle for v in vertex)) for triangle in triangles)
    return bytes(80) + struct.pack('<I', len(triangles)) + body


class GalleryTests(unittest.TestCase):
    def setUp(self):
        self.root = isolate(self)
        self.folder = w.new(self.root, 'alpha', '<Alpha>')
        self.run = self.folder / 'runs/20260101T120000Z-aabbcc'

    def build(self, parts=None, **report):
        self.run.mkdir(parents=True, exist_ok=True)
        info = {}
        for part, data in (parts or {'plate': stl()}).items():
            (self.run / f'{part}.stl').write_bytes(data)
            info[part] = {'dimensions_mm': [10.04, 5, 2.5], 'volume_mm3': 20.8333, 'stl_sha256': w.digest(self.run / f'{part}.stl')}
        w.write_json(self.run / 'report.json', {'numerical': 'passed', 'render': 'passed', 'visual_review': 'pending',
                     'parts': info, 'input_sha256': w.fingerprint(self.root, self.folder), **report})
        return info

    def page(self):
        w.gallery(self.root)
        return (self.root / 'index.html').read_text()

    def data(self):
        found = re.search(r'<div class="parts" data-parts="([^"]*)"></div>', self.page())
        return json.loads(html.unescape(found.group(1))) if found else None

    def test_a_workshop_without_projects_invites_the_first_one(self):
        self.assertNotIn('class="blank"', self.page())
        shutil.rmtree(self.folder)
        page = self.page()
        self.assertIn('<div class="blank">', page)
        self.assertIn('Create your first project', page)
        self.assertIn('<span id="count"></span>', page)

    def test_import_rebinds_workshop_gallery(self):
        self.assertIs(w.gallery, gallery.gallery)

    def test_mesh_encoding_round_trip(self):
        mesh = gallery.encode_mesh(stl())
        self.assertEqual((mesh['lo'], mesh['span'], mesh['n']), ([0, 0, 0], 10, 2))
        values = struct.unpack('<18H', base64.b64decode(mesh['p']))
        decoded = [mesh['lo'][i % 3] + v / 65535 * mesh['span'] for i, v in enumerate(values)]
        expected = [v for triangle in TRIANGLES for vertex in triangle for v in vertex]
        for got, want in zip(decoded, expected, strict=True):
            self.assertAlmostEqual(got, want, delta=10 / 65535)
        self.assertEqual(values[3], 65535)

    def test_malformed_stl_has_no_mesh(self):
        for data in (b'solid ascii', stl()[:-1], stl() + b'x', stl([])):
            self.assertIsNone(gallery.encode_mesh(data))
        self.build({'plate': b'not a binary stl'})
        page = self.page()
        self.assertNotIn('data-parts', page)
        self.assertIn('<div class="preview">', page)

    def test_contract_fields_and_mesh_file(self):
        info = self.build()
        sha = info['plate']['stl_sha256']
        (self.run / 'plate.step').write_text('step')
        (self.run / 'plate-views').mkdir()
        (self.run / 'plate-views/contact-sheet.png').write_bytes(b'png')
        w.write_json(self.folder / 'assembly-placement.json', {'parts': {'plate': {'print_to_assembly_matrix': [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 36], [0, 0, 0, 1]]}}})
        meta = w.read(self.folder / 'project.json')
        w.write_json(self.folder / 'project.json', {**meta, 'part_colors': {'plate': '#bd4533'}})
        base = f'projects/alpha/runs/{self.run.name}'
        self.assertEqual(self.data(), {'image': None, 'parts': [{
            'id': 'plate', 'size': [10.0, 5, 2.5], 'volume': 20.8, 'mesh': f'.gallery/meshes/{sha}.js', 'meshKey': sha,
            'color': '#bd4533', 'stl': f'{base}/plate.stl', 'step': f'{base}/plate.step',
            'views': f'{base}/plate-views/contact-sheet.png', 'matrix': [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 36, 0, 0, 0, 1]}]})
        text = (self.root / f'.gallery/meshes/{sha}.js').read_text()
        self.assertTrue(text.startswith(f'partfolioMesh("{sha}",{{') and text.endswith('})'))
        self.assertEqual(json.loads(text[len(sha) + 17:-1]), gallery.encode_mesh(stl()))
        page = (self.root / 'index.html').read_text()
        self.assertNotIn('plate STL', page)
        self.assertNotIn('<div class="preview">', page)
        self.assertIn('Latest report</a>', page)

    def test_run_snapshot_placement_wins_and_unlisted_part_has_no_matrix(self):
        self.build({'plate': stl(), 'ring': stl(TRIANGLES[:1])})
        row = [[2, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        w.write_json(self.run / 'inputs/assembly-placement.json', {'parts': {'plate': {'print_to_assembly_matrix': row}}})
        w.write_json(self.folder / 'assembly-placement.json', {'parts': {'ring': {'print_to_assembly_matrix': row}}})
        parts = {part['id']: part for part in self.data()['parts']}
        self.assertEqual(parts['plate']['matrix'][0], 2)
        self.assertIsNone(parts['ring']['matrix'])
        self.assertIsNone(parts['ring']['step'])
        self.assertIsNone(parts['ring']['views'])

    def test_preview_div_without_passed_run(self):
        self.assertIn('<div class="preview"><div class="placeholder">', self.page())
        self.build(numerical='failed')
        page = self.page()
        self.assertNotIn('data-parts', page)
        self.assertIn('<div class="preview">', page)
        self.assertFalse(list((self.root / '.gallery').rglob('*.js')))

    def test_changed_export_is_not_trusted(self):
        self.build()
        (self.run / 'plate.stl').write_bytes(stl(TRIANGLES[:1]))
        self.assertNotIn('data-parts', self.page())

    def test_part_colors_must_be_hex(self):
        self.build()
        meta = w.read(self.folder / 'project.json')
        for color in ('red', '#fff', '#bd4533"', 7, None):
            w.write_json(self.folder / 'project.json', {**meta, 'part_colors': {'plate': color}})
            self.assertIsNone(self.data()['parts'][0]['color'])

    def test_unreferenced_meshes_are_pruned(self):
        old = self.build()['plate']['stl_sha256']
        stale = self.root / '.gallery/meshes' / ('0' * 64 + '.js')
        w.write(stale, 'stale')
        self.page()
        self.assertFalse(stale.exists())
        new = self.build({'plate': stl(TRIANGLES[:1])})['plate']['stl_sha256']
        self.page()
        self.assertEqual([p.name for p in (self.root / '.gallery/meshes').iterdir()], [f'{new}.js'])
        self.assertNotEqual(old, new)

    def test_json_attribute_is_escaped(self):
        self.build()
        report = w.read(self.run / 'report.json')
        report['parts'] = {'a"><script>&': report['parts']['plate']}
        w.write_json(self.run / 'report.json', report)
        shutil.copy2(self.run / 'plate.stl', self.run / 'a"><script>&.stl')
        page = self.page()
        self.assertNotIn('<script>&', page)
        self.assertEqual(self.data()['parts'][0]['id'], 'a"><script>&')
        self.assertIn('&lt;Alpha&gt;', page)

    def test_nested_call_shares_the_mutation_lock(self):
        self.build()
        w.set_status(self.root, 'alpha', 'paused')
        self.assertIn('data-parts', (self.root / 'index.html').read_text())

    def test_overview_sections_chips_and_shared_project(self):
        w.new(self.root, 'beta', 'Beta')
        w.new(self.root, 'gamma', 'Gamma')
        w.new_group(self.root, 'desk', '<Desk>')
        w.new_group(self.root, 'wall', 'Wall')
        w.new_group(self.root, 'void', 'Void')
        w.add_to_group(self.root, 'desk', ['alpha', 'beta'])
        w.add_to_group(self.root, 'wall', ['alpha'])
        page = self.page()
        self.assertIn('<span id="count">3 projects in 4 groups</span>', page)
        self.assertEqual(re.findall(r'<button type="button" class="chip" data-group="([^"]+)" aria-pressed="false">([^<]+) <small>(\d+)</small></button>', page),
                         [('desk', '&lt;Desk&gt;', '2'), ('void', 'Void', '0'), ('wall', 'Wall', '1'), ('_ungrouped', 'Ungrouped projects', '1')])
        self.assertEqual(re.findall(r'<section class="group" id="group-([^"]+)"><div class="group-head"><h2>[^<]+</h2><small>([^<]+)</small>', page),
                         [('desk', '2 projects'), ('void', '0 projects'), ('wall', '1 project'), ('_ungrouped', '1 project')])
        self.assertEqual(re.findall(r'<a class="tile" href="#/([^"]+)"', page), ['desk/alpha', 'desk/beta', 'wall/alpha', '_ungrouped/gamma'])
        self.assertEqual(page.count('<article hidden id="detail-alpha">'), 1)
        self.assertTrue(page.endswith('<section id="more" hidden><h3></h3><div class="grid"></div></section></main></body></html>'))

    def test_tile_search_text_and_meta(self):
        meta = w.read(self.folder / 'project.json')
        w.write_json(self.folder / 'project.json', {**meta, 'description': 'Holds "Two" & <B>', 'updated': '2026-12-02T23:59:00+00:00'})
        page = self.page()
        self.assertIn('data-search="&lt;alpha&gt; holds &quot;two&quot; &amp; &lt;b&gt;"><span class="pic"><div class="placeholder">', page)
        self.assertIn(f'<small>{meta["status"]} · 2 Dec</small></a>', page)
        self.build({'plate': stl(), 'ring': stl(TRIANGLES[:1])})
        self.assertIn('<small>2 parts · 2 Dec</small></a>', self.page())
        w.write_json(self.folder / 'project.json', {key: value for key, value in meta.items() if key != 'updated'})
        self.build()
        self.assertIn('<small>1 part</small></a>', self.page())

    def test_build_status_pills(self):
        status = w.read(self.folder / 'project.json')['status']
        self.assertIn(f'<ul class="pills"><li class="pill"><b>Status</b> {status}</li><li class="pill"><b>Builds</b> No builds yet</li></ul>'
                      '<p class="small">Build and inspect a revision to add its preview.</p>', self.page())
        self.build()
        page = self.page()
        self.assertIn('<li class="pill ok"><b>Checks</b> passed</li><li class="pill ok"><b>Render</b> passed</li>'
                      '<li class="pill warn"><b>Visual review</b> pending</li><li class="pill ok"><b>Inputs</b> match this build</li></ul>', page)
        self.assertRegex(page, r'<p class="small">1 build · updated \d+ [A-Z][a-z]{2} · Build and inspect')
        self.build(numerical='failed', render='not-run', visual_review='accepted', input_sha256='old')
        self.assertIn('<li class="pill warn"><b>Checks</b> failed</li><li class="pill warn"><b>Render</b> not-run</li>'
                      '<li class="pill ok"><b>Visual review</b> accepted</li><li class="pill warn"><b>Inputs</b> changed, rebuild needed</li></ul>', self.page())

    def accept(self, parts=None, part='plate'):
        info = self.build(parts)
        w.write_json(self.folder / 'preview.json', {'run_id': self.run.name, 'part': part, 'stl_sha256': info[part]['stl_sha256']})
        (self.folder / 'preview.png').write_bytes(b'png')
        return info

    def job(self):
        return gallery.tile_job(self.root, self.folder, w.read(self.folder / 'project.json'))

    def place(self, **matrices):
        w.write_json(self.folder / 'assembly-placement.json', {'parts': {part: {'print_to_assembly_matrix': [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, z], [0, 0, 0, 1]]} for part, z in matrices.items()}})

    def test_tile_job_is_single_preview_part_unless_two_parts_are_placed(self):
        self.assertIsNone(self.job())
        self.accept({'plate': stl(), 'ring': stl(TRIANGLES[:1]), 'coupon': stl(TRIANGLES[1:])}, part='ring')
        self.place(plate=0)
        parts = self.job()[1]
        self.assertEqual([(Path(p['stl']).name, p['matrix']) for p in parts], [('ring.stl', None)])
        self.place(plate=0, ring=36)
        parts = self.job()[1]
        self.assertEqual([Path(p['stl']).name for p in parts], ['plate.stl', 'ring.stl'])
        self.assertEqual(parts[1]['matrix'][11], 36)

    def test_tile_key_follows_colour_matrix_script_and_geometry(self):
        self.accept({'plate': stl(), 'ring': stl(TRIANGLES[:1])})
        self.place(plate=0, ring=36)
        keys = [self.job()[0]]
        self.assertRegex(keys[0], r'^\.gallery/tiles/[0-9a-f]{64}\.png$')
        self.assertEqual(self.job()[0], keys[0])
        meta = w.read(self.folder / 'project.json')
        w.write_json(self.folder / 'project.json', {**meta, 'part_colors': {'ring': '#bd4533'}})
        keys.append(self.job()[0])
        self.place(plate=0, ring=40)
        keys.append(self.job()[0])
        with (w.APP / 'scripts/render_tile.py').open('a') as stream:
            stream.write('\n# restyled\n')
        keys.append(self.job()[0])
        self.accept({'plate': stl(TRIANGLES[1:]), 'ring': stl(TRIANGLES[:1])})
        keys.append(self.job()[0])
        self.assertEqual(len(set(keys)), 5)

    def test_gallery_uses_tile_only_when_rendered_and_prunes_old_ones(self):
        self.accept()
        url = self.job()[0]
        page = self.page()
        self.assertIn('<img src="projects/alpha/preview.png?v=20260101T120000Z-aabbcc"', page)
        self.assertEqual(self.data()['image'], 'projects/alpha/preview.png?v=20260101T120000Z-aabbcc')
        w.write(self.root / url, 'tile')
        stale = self.root / '.gallery/tiles' / ('0' * 64 + '.png')
        w.write(stale, 'stale')
        page = self.page()
        self.assertEqual(page.count(f'<span class="pic"><img src="{url}"'), 1)
        self.assertNotIn('<img src="projects/alpha/preview.png?v=20260101T120000Z-aabbcc"', page)
        self.assertEqual(self.data()['image'], url)
        self.assertFalse(stale.exists())
        self.assertTrue((self.root / url).exists())

    def test_tiles_command_renders_missing_and_skips_changed_exports(self):
        self.accept()
        url = self.job()[0]
        with patch.object(gallery, 'render_tile', side_effect=lambda root, output, parts: w.write(output, 'tile')) as render:
            self.assertEqual(gallery.tiles(self.root), [])
            self.assertEqual(gallery.tiles(self.root), [])
            self.assertEqual(render.call_count, 1)
            self.assertIn(f'<img src="{url}"', (self.root / 'index.html').read_text())
            (self.root / url).unlink()
            (self.run / 'plate.stl').write_bytes(stl(TRIANGLES[:1]))
            self.assertEqual(gallery.tiles(self.root), ['alpha'])
            (self.run / 'plate.stl').unlink()
            self.assertEqual(gallery.tiles(self.root), ['alpha'])
            self.assertEqual(render.call_count, 1)
        self.assertFalse((self.root / url).exists())
        self.assertIn('<img src="projects/alpha/preview.png?v=20260101T120000Z-aabbcc"', (self.root / 'index.html').read_text())

    def test_server_serves_only_cached_meshes(self):
        sha = self.build()['plate']['stl_sha256']
        self.page()
        handler = object.__new__(handler_for(WorkshopApp(self.root), 'secret'))
        handler.server = types.SimpleNamespace(server_port=8766)
        handler.headers = {'Host': '127.0.0.1:8766'}
        handler.wfile = io.BytesIO()
        status, headers = [], {}
        handler.send_response = status.append
        handler.send_header = headers.__setitem__
        handler.end_headers = lambda: None
        handler.reply = lambda code, value: status.append(code)
        handler.path = f'/files/.gallery/meshes/{sha}.js'
        handler.do_GET()
        self.assertEqual((status, headers['Content-Type']), ([200], 'text/javascript'))
        self.assertTrue(handler.wfile.getvalue().startswith(b'partfolioMesh('))
        tile = '/files/.gallery/tiles/' + 'a' * 64 + '.png'
        w.write(self.root / tile[7:], 'tile')
        handler.path = tile
        handler.do_GET()
        self.assertEqual((status[-1], headers['Content-Type']), (200, 'image/png'))
        (self.root / 'index.html').write_text('<head></head><header></header><img src=".gallery/tiles/x.png"><img src="projects/a/preview.png">')
        handler.wfile = io.BytesIO()
        handler.path = '/'
        handler.do_GET()
        page = handler.wfile.getvalue()
        self.assertIn(b'<script defer src="/terminal.js"></script></head>', page)
        self.assertTrue(page.startswith(b'<head><meta name="workshop-token" content="secret"><meta name="workshop-version" content="%s">' % WorkshopApp(self.root).version().encode()))
        self.assertTrue(page.endswith(b'</head><header></header><img src="/files/.gallery/tiles/x.png"><img src="/files/projects/a/preview.png">'))
        for path in ('/files/.gallery/tiles/x.png', f'/files/.gallery/tiles/{sha}.js', '/files/.gallery/meshes/../../scripts/server.js', f'/files/.gallery/meshes/{sha}.json', f'/files/.gallery/meshes/{"0" * 64}.js', '/files/.gallery/x.js'):
            handler.path = path
            handler.do_GET()
            self.assertEqual(status[-1], 400)


if __name__ == '__main__':
    unittest.main()
