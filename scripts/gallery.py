#!/usr/bin/env python3
"""Static gallery with per-part viewer data. Standard library only."""
from array import array
import base64
from datetime import datetime
import hashlib
import html
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from urllib.parse import quote

import workshop as w


def encode_mesh(data):
    """Binary STL bytes -> quantized triangle payload, or None when malformed."""
    if len(data) < 84:
        return None
    count = int.from_bytes(data[80:84], 'little')
    if not count or len(data) != 84 + 50 * count:
        return None
    coords = array('f', b''.join(data[i:i + 36] for i in range(96, len(data), 50)))
    if sys.byteorder == 'big':
        coords.byteswap()
    lo = [min(coords[axis::3]) for axis in range(3)]
    span = max(max(coords[axis::3]) - lo[axis] for axis in range(3)) or 1
    packed = array('H', bytes(2 * len(coords)))
    for axis in range(3):
        packed[axis::3] = array('H', [round((v - lo[axis]) / span * 65535) for v in coords[axis::3]])
    if sys.byteorder == 'big':
        packed.byteswap()
    return {'lo': lo, 'span': span, 'n': count, 'p': base64.b64encode(packed.tobytes()).decode()}


def mesh_url(root, stl, sha):
    if not re.fullmatch(r'[0-9a-f]{64}', sha or '') or not stl.is_file():
        return None
    url = f'.gallery/meshes/{sha}.js'
    if not (root / url).is_file():
        data = stl.read_bytes()
        mesh = encode_mesh(data) if hashlib.sha256(data).hexdigest() == sha else None
        if not mesh:
            return None
        w.write(root / url, f'partfolioMesh("{sha}",{json.dumps(mesh, separators=(",", ":"))})')
    return url


def matrices(folder, run_path):
    placement = next((path for path in (run_path / 'inputs/assembly-placement.json', folder / 'assembly-placement.json') if path.is_file()), None)
    placed = w.read(placement).get('parts', {}) if placement else {}
    return {part: [value for row in info['print_to_assembly_matrix'] for value in row]
            for part, info in placed.items() if info.get('print_to_assembly_matrix')}


def part_color(meta, part):
    color = meta.get('part_colors', {}).get(part)
    return color if isinstance(color, str) and re.fullmatch(r'#[0-9a-fA-F]{6}', color) else None


def tile_job(root, folder, meta):
    """(tile URL, parts to render) for the visually accepted run, or None without one."""
    if not (folder / 'preview.json').exists():
        return None
    preview = w.read(folder / 'preview.json')
    run_path = folder / 'runs' / preview['run_id']
    if not (run_path / 'report.json').is_file():
        return None
    report = w.read(run_path / 'report.json')
    placed = matrices(folder, run_path)
    assembled = [part for part in report['parts'] if part in placed]
    names = assembled if len(assembled) >= 2 else [preview['part']]
    parts = [{'stl': str(run_path / f'{part}.stl'), 'sha': report['parts'][part]['stl_sha256'],
              'color': part_color(meta, part), 'matrix': placed.get(part) if len(names) > 1 else None} for part in names]
    key = hashlib.sha256(json.dumps([[part['sha'], part['matrix'], part['color']] for part in parts]).encode()
                         + (w.APP / 'scripts/render_tile.py').read_bytes()).hexdigest()
    return f'.gallery/tiles/{key}.png', parts


def render_tile(root, output, parts):
    blender = os.environ.get('BLENDER', '/Applications/Blender.app/Contents/MacOS/Blender')
    with tempfile.TemporaryDirectory() as temporary:
        job = Path(temporary) / 'job.json'
        image = Path(temporary) / 'tile.png'
        w.write_json(job, {'output': str(image), 'parts': parts})
        command = [blender, '-b', '--python-exit-code', '1', '--python', str(w.APP / 'scripts/render_tile.py'), '--', str(job)]
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=180)
        if result.returncode or not image.is_file():
            raise ValueError('Blender failed: ' + ' | '.join(result.stdout.strip().splitlines()[-3:]))
        output.parent.mkdir(parents=True, exist_ok=True)
        image.replace(output)


@w.exclusive
def tiles(root):
    """Render every missing tile, refresh the gallery and return the failed project names."""
    w.render_preflight()
    failures = []
    for manifest in w.projects(root):
        folder = manifest.parent
        job = tile_job(root, folder, w.read(manifest))
        if not job:
            status = 'no reviewed preview'
        elif (root / job[0]).is_file():
            status = 'up to date'
        else:
            try:
                for part in job[1]:
                    if not Path(part['stl']).is_file() or w.digest(Path(part['stl'])) != part['sha']:
                        raise ValueError(f'{Path(part["stl"]).name} is missing or changed after validation')
                render_tile(root, root / job[0], job[1])
                status = 'rendered'
            except Exception as error:
                status = f'FAILED — {error}'
                failures.append(folder.name)
        print(f'{folder.name}: {status}', flush=True)
    gallery(root)
    return failures


def part_data(root, folder, meta, run_path, report):
    name = folder.name
    run_url = f'projects/{name}/runs/{run_path.name}'
    placed = matrices(folder, run_path)
    parts = []
    for part, info in report['parts'].items():
        def url(filename):
            return f'{run_url}/{filename}' if (run_path / filename).is_file() else None
        sha = info.get('stl_sha256')
        parts.append({
            'id': part,
            'size': [round(v, 1) for v in info.get('dimensions_mm', [])],
            'volume': round(info['volume_mm3'], 1) if 'volume_mm3' in info else None,
            'mesh': mesh_url(root, run_path / f'{part}.stl', sha),
            'meshKey': sha,
            'color': part_color(meta, part),
            'stl': url(f'{part}.stl'),
            'step': url(f'{part}.step'),
            'views': url(f'{part}-views/contact-sheet.png') if report.get('render') == 'passed' else None,
            'matrix': placed.get(part),
        })
    return parts


# Shown instead of the project grid in a workshop that has no projects yet.
BLANK = ('<div class="blank"><svg viewBox="0 0 100 100" aria-hidden="true"><polygon class="plate" points="6,64 50,89 94,64 50,39"/>'
         '<polygon class="side" points="24,31 50,46 50,76 24,61"/><polygon class="face" points="76,31 76,61 50,76 50,46"/><polygon class="top" points="50,16 76,31 50,46 24,31"/>'
         '<path class="layer" d="M24 41l26 15 26-15M24 51l26 15 26-15"/></svg><h2>No projects yet</h2>'
         '<p>A project is one part or assembly. Create one, then describe what you need to Claude or Codex in its terminal.</p>'
         '<button type="button" class="btn go">＋ Create your first project</button></div>')


def count(n, word):
    return f'{n} {word}{"" if n == 1 else "s"}'


@w.exclusive
def gallery(root):
    esc = html.escape
    cards = []
    tiles = {}
    meshes = set()
    wanted = set()
    groups = [w.read(path) for path in sorted((root / 'groups').glob('*/group.json'))]
    for manifest in w.projects(root):
        folder = manifest.parent
        meta = w.read(manifest)
        name = w.slug(folder.name)
        run_path, report = w.latest(folder)
        status = meta['status']
        preview = w.read(folder / 'preview.json') if (folder / 'preview.json').exists() else None
        # The accepted render is replaced in place, so its address names the run to defeat the browser's image cache.
        picture = f'projects/{name}/preview.png' + (f'?v={preview["run_id"]}' if preview else '')
        job = tile_job(root, folder, meta)
        if job:
            wanted.add(job[0])
            if (root / job[0]).is_file():
                picture = job[0]
        image = f'<img src="{picture}" alt="{esc(meta["title"], quote=True)} — last visually accepted render">' if preview else '<div class="placeholder">No reviewed preview yet</div>'
        updated = datetime.fromisoformat(meta['updated']) if meta.get('updated') else None
        day = f'{updated.day} {updated:%b}' if updated else ''
        pills = [('', 'Status', status)]
        links = ''
        viewer = f'<div class="preview">{image}</div>'
        current_hashes = w.fingerprint(root, folder)
        caption = f'Preview: {preview["run_id"]}' if preview else 'Build and inspect a revision to add its preview.'
        if preview and w.stale(preview.get('input_sha256'), current_hashes):
            caption += ' · older inputs'
        if report:
            stale = w.stale(report.get('input_sha256'), current_hashes)
            pills += [(' ok' if report[key] == good else ' warn', label, report[key]) for key, label, good in
                      (('numerical', 'Checks', 'passed'), ('render', 'Render', 'passed'), ('visual_review', 'Visual review', 'accepted'))]
            pills.append((' warn', 'Inputs', 'changed, rebuild needed') if stale else (' ok', 'Inputs', 'match this build'))
            caption = ' · '.join([count(len(list((folder / 'runs').glob('*/report.json'))), 'build'), *([f'updated {day}'] if day else []), caption])
            links = f'<a href="projects/{name}/runs/{run_path.name}/report.json">Latest report</a>'
            if report.get('numerical') == 'passed':
                parts = part_data(root, folder, meta, run_path, report)
                used = {part['mesh'] for part in parts if part['mesh']}
                if used:
                    meshes |= used
                    data = {'image': picture if preview else None, 'parts': parts}
                    viewer = f'<div class="parts" data-parts="{esc(json.dumps(data, ensure_ascii=False))}"></div>'
        else:
            pills.append(('', 'Builds', 'No builds yet'))
        pill_items = ''.join(f'<li class="pill{kind}"><b>{label}</b> {esc(str(value))}</li>' for kind, label, value in pills)
        packages = sorted(folder.rglob('*.3mf'), reverse=True)
        package_links = ''.join(f'<li><a href="{quote(str(path.relative_to(root)))}">{esc(str(path.relative_to(folder)))}</a></li>' for path in packages)
        detail = f'<section><h3>3MF packages</h3><ul>{package_links}</ul></section>' if packages else ''
        title = esc(meta['title'])
        summary = ' · '.join(filter(None, [count(len(report['parts']), 'part') if report and report['parts'] else esc(status), day]))
        tiles[name] = (image, title, esc(f'{meta["title"]} {meta["description"]}'.lower()), summary)
        cards.append(f'<article hidden id="detail-{name}"><div class="viewer">{viewer}</div><div class="about"><h1 tabindex="-1">{title}</h1><p>{esc(meta["description"])}</p><section><h3>Build status</h3><ul class="pills">{pill_items}</ul><p class="small">{esc(caption)}</p></section><section class="part-info" hidden></section><section><h3>Project notes</h3><div class="links"><a href="projects/{name}/STATE.md">Resume notes</a><a href="projects/{name}/BRIEF.md">Brief</a><a href="projects/{name}/PRINT_LOG.md">Print log</a>{links}</div></section>{detail}</div></article>')
    members = {name for group in groups for name in group['projects']}
    groups.append({'slug': '_ungrouped', 'title': 'Ungrouped projects', 'projects': sorted(tiles.keys() - members)})
    chips, sections = [], []
    for group in groups:
        key, title = group['slug'], esc(group['title'])
        names = [name for name in group['projects'] if name in tiles]
        if not names and key == '_ungrouped':
            continue
        chips.append(f'<button type="button" class="chip" data-group="{key}" aria-pressed="false">{title} <small>{len(names)}</small></button>')
        items = ''.join(f'<a class="tile" href="#/{key}/{name}" data-search="{search}"><span class="pic">{image}</span><strong>{label}</strong><small>{summary}</small></a>'
                        for name, (image, label, search, summary) in ((name, tiles[name]) for name in names))
        sections.append(f'<section class="group" id="group-{key}"><div class="group-head"><h2>{title}</h2><small>{count(len(names), "project")}</small></div><div class="grid">{items}</div></section>')
    document = f'''<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Partfolio</title><link rel="icon" href="/web/icon.svg"><link rel="stylesheet" href="/web/library.css"><script defer src="/web/library.js"></script></head><body><header><a class="brand" href="#" aria-label="Partfolio">{(w.APP / "web/brand.svg").read_text().strip()}</a><label class="search"><input id="search" type="search" placeholder="Search all projects" aria-label="Search all projects"></label></header><nav id="breadcrumbs" aria-label="Breadcrumb" hidden></nav><main><section id="overview"><div class="heading"><span id="count">{f'{count(len(tiles), "project")} in {count(len(sections), "group")}' if tiles else ""}</span></div><div class="jump" role="group" aria-label="Filter by group">{"".join(chips)}</div>{"".join(sections) or BLANK}<p class="empty" hidden>No matching projects.</p></section>{"".join(cards)}<section id="more" hidden><h3></h3><div class="grid"></div></section></main></body></html>'''
    w.write(root / 'index.html', document)
    for path in [*(root / '.gallery/meshes').glob('*.js'), *(root / '.gallery/tiles').glob('*.png')]:
        if str(path.relative_to(root)) not in meshes | wanted:
            path.unlink()


def main():
    if sys.argv[1:] != ['tiles']:
        return w.main()
    try:
        failures = tiles(w.home())
    except ValueError as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1
    if failures:
        print('Tiles not rendered: ' + ', '.join(failures), file=sys.stderr)
    return 1 if failures else 0


# workshop.py refreshes the page after each change through this hook.
w.gallery = gallery

if __name__ == '__main__':
    sys.exit(main())
