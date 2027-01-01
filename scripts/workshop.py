#!/usr/bin/env python3
"""Local, multi-project CAD workshop. Management commands need only Python's stdlib."""
from __future__ import annotations
import argparse
from functools import wraps
import fcntl
import threading
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import uuid
import zipfile

APP = Path(__file__).resolve().parents[1]
CONFIG = Path.home() / '.config/partfolio/workshop'
# Bump only when a change here alters what a build produces; every reviewed revision then needs a rebuild.
BUILD_VERSION = '1'
# What the runner recorded for itself before it became this app. Those runs are build version 1 too.
LEGACY_RUNNER = {'scripts/workshop.py': 'a9dea06f99f6438007de1d9071dabc1799b0b98a50d08da406d4d23e74a040b6',
                 'scripts/render.py': '0087d39e7f7600b1bd32f94105d9df4e87bf4edcf01882b41225241f2df14e63',
                 'requirements.lock.txt': '703229a44dfcb6f36925d9a7ad52e82684d3fd081581d34f98d7da009cef4430'}
VERSION = '1.0.0'
REPOSITORY = 'TParizek/partfolio'
STATUSES = ('idea', 'designing', 'ready-for-slicer', 'print-testing', 'paused', 'complete', 'archived')
INPUTS = ('model.py', 'checks.py', 'params.json', 'contract.json')


_LOCKS = threading.local()


def exclusive(function):
    """Serialize CLI/web mutations across processes; nested operations share the lock."""
    @wraps(function)
    def locked(root, *args, **kwargs):
        key = str(root.resolve())
        held = getattr(_LOCKS, 'held', set())
        if key in held:
            return function(root, *args, **kwargs)
        lock_path = root / '.web' / 'mutation.lock'
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open('a') as stream:
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ValueError('Workshop operation in progress. Wait for it to finish and retry.') from None
            _LOCKS.held = held | {key}
            try:
                return function(root, *args, **kwargs)
            finally:
                _LOCKS.held = held
                fcntl.flock(stream, fcntl.LOCK_UN)
    return locked


def deletion_folder(root, category, name):
    folder = root / category / slug(name)
    if folder.is_symlink() or folder.resolve().parent != root.resolve() / category:
        raise ValueError('Refusing deletion through a symlink or outside this workshop.')
    if not (folder / ('project.json' if category == 'projects' else 'group.json')).is_file():
        raise ValueError(f'Unknown {category}: {name}')
    return folder


@exclusive
def delete_project(root, name):
    folder = deletion_folder(root, 'projects', name)
    session = folder / '.web/session.json'
    if session.exists() and read(session):
        raise ValueError('End the project agent session before deleting it.')
    job_folder = root / '.web/jobs'
    if job_folder.resolve() != root.resolve() / '.web/jobs':
        raise ValueError('Refusing deletion through a symlinked web history folder.')
    jobs = [p for p in job_folder.glob('*.json') if read(p).get('project') == name]
    if any(read(p).get('status') in ('queued', 'running') for p in jobs):
        raise ValueError('Wait for the project operation to finish before deleting it.')
    updates = []
    for path in sorted((root / 'groups').glob('*/group.json')):
        data = read(path)
        if name in data['projects']:
            deletion_folder(root, 'groups', path.parent.name)
            if path.is_symlink():
                raise ValueError('Refusing to modify a symlinked group manifest.')
            original = path.read_text()
            data['projects'] = [member for member in data['projects'] if member != name]
            data['updated'] = now()
            updates.append((path, original, data))
    # Update memberships first, restoring them if removal fails.
    try:
        for path, _, data in updates:
            write_json(path, data)
        shutil.rmtree(folder)
    except Exception:
        for path, original, _ in updates:
            write(path, original)
        raise
    for path in jobs:
        path.with_suffix('.log').unlink(missing_ok=True)
        path.unlink()
    gallery(root)
    return {'deleted_project': name, 'unlinked_groups': [p.parent.name for p, _, _ in updates]}


@exclusive
def delete_group(root, name):
    folder = deletion_folder(root, 'groups', name)
    members = read(folder / 'group.json')['projects']
    shutil.rmtree(folder)
    gallery(root)
    return {'deleted_group': name, 'retained_projects': members}


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def read(path):
    return json.loads(path.read_text())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as stream:
        stream.write(value)
        temporary = Path(stream.name)
    temporary.replace(path)


def write_json(path, value):
    write(path, json.dumps(value, indent=2, ensure_ascii=False) + '\n')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def slug(value):
    if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', value):
        raise ValueError('Use a lowercase slug with letters, numbers and hyphens.')
    return value


def project(root, name):
    path = root / 'projects' / slug(name)
    if not path.is_dir() or not (path / 'project.json').is_file():
        raise ValueError(f'Unknown project: {name}')
    if not path.resolve().is_relative_to((root / 'projects').resolve()):
        raise ValueError('Project must be inside this workshop.')
    return path


def projects(root):
    return sorted((root / 'projects').glob('*/project.json'))


def fingerprint(root, folder):
    paths = [folder / name for name in INPUTS]
    if (folder / 'assembly-placement.json').is_file():
        paths.append(folder / 'assembly-placement.json')
    return {**{str(p.relative_to(root)): digest(p) for p in paths}, 'build_version': BUILD_VERSION,
            **{name: digest(APP / name) for name in ('scripts/render.py', 'requirements.lock.txt')}}


def stale(recorded, current):
    """Whether a run's recorded inputs differ from the project's current fingerprint."""
    if recorded and 'build_version' not in recorded and current['build_version'] == '1':
        current = {**{key: value for key, value in current.items() if key.startswith('projects/')}, **LEGACY_RUNNER}
    return recorded != current


def latest(folder):
    reports = sorted((folder / 'runs').glob('*/report.json'))
    return (reports[-1].parent, read(reports[-1])) if reports else (None, None)


@exclusive
def new(root, name, title, brief=None):
    slug(name)
    source = Path(brief).resolve(strict=True) if brief is not None else None
    if source is not None:
        source.read_text()  # Validate before creating the project.
    destination = root / 'projects' / name
    # copytree deliberately refuses to overwrite any existing project.
    shutil.copytree(APP / 'templates' / 'project', destination)
    write_json(destination / 'project.json', {
        'schema_version': 1, 'slug': name, 'title': title,
        'description': 'New project — brief needed.', 'status': 'idea',
        'created': now(), 'updated': now(),
    })
    if brief is not None:
        shutil.copy2(source, destination / 'BRIEF.md')
        write_json(destination / 'prompt-source.json', {
            'path': str(source), 'sha256': digest(source), 'imported': now(),
        })
        write(destination / 'STATE.md', '# Resume here\n\nPrompt imported into BRIEF.md. No geometry generated yet.\n'
              '\nNext action: read the brief, confirm critical interfaces, implement model and checks, then build and inspect.\n'
              '\nSlicer and physical tests: NOT RUN.\n')
    gallery(root)
    return destination


def group_path(root, name):
    folder = root / 'groups' / slug(name)
    if not folder.resolve().is_relative_to((root / 'groups').resolve()):
        raise ValueError('Group must remain inside this workshop.')
    return folder


def load_group(root, name):
    return read(group_path(root, name) / 'group.json')


@exclusive
def new_group(root, name, title):
    folder = group_path(root, name)
    folder.mkdir(parents=True, exist_ok=False)
    write_json(folder / 'group.json', {'schema_version': 1, 'slug': name,
               'title': title, 'projects': [], 'created': now(), 'updated': now()})
    write(folder / 'STATE.md', '# Print group\n\nOne planned print; component revisions remain independent.\n'
          '\nNext action: import prompts or add existing projects. No physical validation.\n')
    return folder


@exclusive
def add_to_group(root, name, members):
    data = load_group(root, name)
    for member in members:
        project(root, member)
    data['projects'] = list(dict.fromkeys(data['projects'] + members))
    data['updated'] = now()
    write_json(group_path(root, name) / 'group.json', data)
    gallery(root)


@exclusive
def import_group(root, name, specifications):
    """Preflight the whole batch before creating anything; never overwrite a project."""
    load_group(root, name)
    prepared = []
    names = set()
    for spec in specifications:
        member, separator, filename = spec.partition('=')
        if not separator:
            raise ValueError('Use PROJECT_SLUG=/path/to/prompt.md for each prompt.')
        slug(member)
        if member in names or (root / 'projects' / member).exists():
            raise ValueError(f'Project already exists or is repeated: {member}')
        names.add(member)
        source = Path(filename).resolve(strict=True)
        content = source.read_text()
        if not content.strip():
            raise ValueError(f'Empty prompt: {source}')
        heading = next((line[2:].strip() for line in content.splitlines() if line.startswith('# ')), member)
        prepared.append((member, source, heading))
    for member, source, title in prepared:
        new(root, member, title, source)
        # Persist membership after each completed import if a later I/O operation fails.
        add_to_group(root, name, [member])
    return [item[0] for item in prepared]


def group_summary(root, name):
    data = load_group(root, name)
    result = dict(data, components=[])
    for member in data['projects']:
        folder = project(root, member)
        path, report = latest(folder)
        result['components'].append({
            'project': member, 'status': read(folder / 'project.json')['status'],
            'latest_run': path.name if path else None,
            'numerical': report.get('numerical') if report else 'not-run',
            'render': report.get('render') if report else 'not-run',
            'visual': report.get('visual_review') if report else 'pending',
            'inputs_changed': stale(report.get('input_sha256'), fingerprint(root, folder)) if report else False,
            'physical': report.get('physical', 'not-tested') if report else 'not-tested',
        })
    return result


def environment_preflight():
    """`partfolio setup` leaves the lock it installed in its environment; an app update can move past it."""
    installed = Path(sys.prefix) / 'partfolio.lock'
    if installed.is_file() and digest(installed) != digest(APP / 'requirements.lock.txt'):
        raise ValueError('This Partfolio version pins different Python packages than the ones installed. Run: partfolio setup')


def missing_prerequisites():
    """What a full build needs and this machine lacks, in words for the person: [{'title', 'text', 'command'}]."""
    problems = []
    try:
        environment_preflight()
        packages = all(importlib.util.find_spec(module) for module in ('cadquery', 'trimesh', 'PIL'))
    except ValueError:
        packages = False
    if not packages:
        problems.append({'title': 'The CAD packages are not installed.', 'text': 'Builds cannot run without them. Install them, then restart Partfolio.', 'command': 'partfolio setup'})
    blender = os.environ.get('BLENDER', '/Applications/Blender.app/Contents/MacOS/Blender')
    if not Path(blender).is_file() and not shutil.which(blender):
        problems.append({'title': 'Blender is not installed.', 'text': 'Builds are checked but cannot be rendered or reviewed without it.', 'command': 'brew install --cask blender'})
    return problems


def render_preflight(no_render=False):
    if not no_render and sys.platform == 'darwin' and os.environ.get('CODEX_SANDBOX') == 'seatbelt':
        raise ValueError('Blender rendering is blocked in the macOS agent sandbox to prevent startup crashes. '
                         'Use --no-render for numerical checks, or rerun with approved host execution.')


@exclusive
def build_group(root, name, no_render=False):
    render_preflight(no_render)
    members = load_group(root, name)['projects']
    if not members:
        raise ValueError('Group has no projects.')
    for member in members:
        project(root, member)
    batch = group_path(root, name) / 'builds' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.json')
    result = {'created': now(), 'group': name, 'requested_projects': members,
              'no_render': no_render, 'components': [], 'physical': 'not-tested'}
    write_json(batch, result)
    for member in members:
        try:
            path = build(root, member, no_render)
            result['components'].append({'project': member, 'run_id': path.name, 'result': 'passed'})
        except Exception as error:
            result['components'].append({'project': member, 'result': 'failed', 'error': str(error)})
            write_json(batch, result)
            raise
        write_json(batch, result)
    return batch


@exclusive
def export_group(root, name):
    """Bundle reviewed current revisions, not mutable 'latest' pointers."""
    data = load_group(root, name)
    if not data['projects']:
        raise ValueError('Group has no projects.')
    selected = []
    for member in data['projects']:
        folder = project(root, member)
        run, report = latest(folder)
        if not report or any(report.get(key) != value for key, value in
                             [('numerical', 'passed'), ('render', 'passed'), ('visual_review', 'accepted')]):
            raise ValueError(f'{member}: latest run must pass checks, render and visual review before export.')
        if stale(report['input_sha256'], fingerprint(root, folder)):
            raise ValueError(f'{member}: inputs changed; rebuild and inspect before group export.')
        for part, info in report['parts'].items():
            for extension in ('stl', 'step'):
                if digest(run / f'{part}.{extension}') != info[f'{extension}_sha256']:
                    raise ValueError(f'{member}: {extension} export changed after validation.')
        selected.append((member, run, report))
    target = group_path(root, name) / 'exports' / (datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '.zip')
    target.parent.mkdir(parents=True, exist_ok=True)
    manifest = {'group': data, 'created': now(), 'units': 'mm', 'physical': 'not-tested',
                'components': [{'project': member, 'run_id': run.name, 'parts': report['parts']}
                               for member, run, report in selected]}
    with zipfile.ZipFile(target, 'x', compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('manifest.json', json.dumps(manifest, indent=2))
        archive.writestr('README.txt', 'Import STL files as millimeters. Each part is in its own print orientation.\n'
                         'These are not a packed build plate or printer instructions. Visual acceptance is not physical print readiness.\n'
                         'Check each brief for supports, bridging, adhesion and fit requirements. Actual slicer/physical tests remain separate.\n')
        for member, run, report in selected:
            for part in report['parts']:
                for extension in ('stl', 'step'):
                    archive.write(run / f'{part}.{extension}', f'{member}/{part}.{extension}')
            for file in (run / 'inputs').iterdir():
                if file.is_file():
                    archive.write(file, f'{member}/inputs/{file.name}')
            for filename in ('report.json', 'review.md', 'dimensioned-preview.png',
                             'support-review.png', 'underside.png', 'underside-iso.png'):
                if (run / filename).is_file():
                    archive.write(run / filename, f'{member}/{filename}')
    return target


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def validate_contract(contract):
    parts = contract.get('parts')
    if not isinstance(parts, dict) or not parts:
        raise ValueError('contract.json must define at least one expected part.')
    for name, expected in parts.items():
        slug(name)
        dimensions = expected.get('dimensions_mm')
        if not isinstance(dimensions, list) or len(dimensions) != 3 or not all(isinstance(n, (int, float)) and not isinstance(n, bool) and math.isfinite(n) and n > 0 for n in dimensions):
            raise ValueError(f'{name}: dimensions_mm must be three finite positive numbers.')
        for key in ('volume_mm3',):
            if key in expected and (not isinstance(expected[key], (float, int)) or not math.isfinite(expected[key]) or expected[key] <= 0):
                raise ValueError(f'{name}: invalid {key}.')
    return parts


@exclusive
def build(root, name, no_render=False):
    environment_preflight()
    render_preflight(no_render)
    folder = project(root, name)
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ') + '-' + uuid.uuid4().hex[:6]
    output = folder / 'runs' / run_id
    output.mkdir(parents=True, exist_ok=False)
    snapshot = output / 'inputs'
    snapshot.mkdir()
    report = {'run_id': run_id, 'created': now(), 'numerical': 'pending',
              'render': 'not-run', 'visual_review': 'pending', 'physical': 'not-tested', 'parts': {}}
    write_json(output / 'report.json', report)
    try:
        hashes = fingerprint(root, folder)
        report['input_sha256'] = hashes
        for filename in INPUTS:
            shutil.copy2(folder / filename, snapshot / filename)
        if (folder / 'assembly-placement.json').is_file():
            shutil.copy2(folder / 'assembly-placement.json', snapshot / 'assembly-placement.json')
        for filename in ('workshop.py', 'render.py'):
            shutil.copy2(APP / 'scripts' / filename, snapshot / filename)
        for filename in ('project.json', 'BRIEF.md', 'AGENTS.md', 'STATE.md'):
            shutil.copy2(folder / filename, snapshot / filename)
        shutil.copy2(APP / 'requirements.lock.txt', snapshot / 'requirements.lock.txt')
        # Detect concurrent input edits instead of claiming a consistent snapshot.
        for relative, expected_hash in hashes.items():
            if relative != 'build_version' and digest(snapshot / Path(relative).name) != expected_hash:
                raise ValueError('Inputs changed during snapshot creation; rerun with stable source.')
        import cadquery as cq
        import numpy as np
        import trimesh
        from PIL import Image
        report['versions'] = {'python': sys.version, 'cadquery': cq.__version__, 'trimesh': trimesh.__version__}
        params = read(snapshot / 'params.json')
        expected_parts = validate_contract(read(snapshot / 'contract.json'))
        model = load_module(snapshot / 'model.py', 'workshop_model_' + uuid.uuid4().hex)
        parts = model.build(params)
        if not isinstance(parts, dict) or set(parts) != set(expected_parts):
            raise ValueError('Generated part names do not match contract.json.')
        shapes = {key: value.val() if isinstance(value, cq.Workplane) else value for key, value in parts.items()}
        for part_name, shape in shapes.items():
            expected = expected_parts[part_name]
            if not shape.isValid() or len(shape.Solids()) != 1:
                raise ValueError(f'{part_name}: require one valid CAD solid per part.')
            box = shape.BoundingBox()
            dimensions = [box.xlen, box.ylen, box.zlen]
            if not np.allclose(dimensions, expected['dimensions_mm'], atol=0.05, rtol=0):
                raise ValueError(f'{part_name}: CAD dimensions {dimensions} differ from contract.')
            if abs(box.zmin) > 0.05:
                raise ValueError(f'{part_name}: bottom must be on Z=0 in print orientation.')
            volume = shape.Volume()
            if volume <= 0 or not math.isfinite(volume):
                raise ValueError(f'{part_name}: invalid CAD volume.')
            if 'volume_mm3' in expected and not math.isclose(volume, expected['volume_mm3'], rel_tol=0.001, abs_tol=0.01):
                raise ValueError(f'{part_name}: CAD volume differs from contract.')
            stl = output / f'{part_name}.stl'
            cq.exporters.export(shape, str(output / f'{part_name}.step'))
            shape.exportStl(str(stl), tolerance=0.015, angularTolerance=0.05, relative=False)
            mesh = trimesh.load_mesh(stl, process=True)
            if not isinstance(mesh, trimesh.Trimesh) or not len(mesh.faces):
                raise ValueError(f'{part_name}: empty mesh.')
            # The CAD kernel meshes the pole of a sphere or cone with zero-area triangles. They enclose nothing,
            # but they make a closed surface look open, so the check ignores them.
            mesh.update_faces(mesh.nondegenerate_faces())
            if not np.isfinite(mesh.vertices).all() or not mesh.is_watertight or not mesh.is_winding_consistent or mesh.volume <= 0 or len(mesh.split()) != 1:
                raise ValueError(f'{part_name}: STL failed closed-solid checks.')
            cad_bounds = [[box.xmin, box.ymin, box.zmin], [box.xmax, box.ymax, box.zmax]]
            if not np.allclose(mesh.bounds, cad_bounds, atol=0.05, rtol=0) or not math.isclose(mesh.volume, volume, rel_tol=0.01):
                raise ValueError(f'{part_name}: STL bounds/volume disagree with CAD.')
            report['parts'][part_name] = {'dimensions_mm': dimensions, 'volume_mm3': volume,
                'stl_sha256': digest(stl), 'step_sha256': digest(output / f'{part_name}.step')}
        checks = load_module(snapshot / 'checks.py', 'workshop_checks_' + uuid.uuid4().hex)
        report['feature_checks'] = checks.check(shapes, params)
        if not isinstance(report['feature_checks'], list) or not report['feature_checks'] or not all(isinstance(x, str) and x for x in report['feature_checks']):
            raise ValueError('checks.py must perform checks and return nonempty descriptions.')
        report['numerical'] = 'passed'
        if not no_render:
            report['render'] = 'running'
            blender = os.environ.get('BLENDER', '/Applications/Blender.app/Contents/MacOS/Blender')
            for part_name in shapes:
                views = output / f'{part_name}-views'
                command = [blender, '-b', '--python', str(snapshot / 'render.py'), '--', str(output / f'{part_name}.stl'), str(views), '--resolution', '480', '--samples', '8']
                with (output / f'{part_name}-render.log').open('w') as log:
                    subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=180)
                for view in ('iso', 'front', 'right', 'top', 'bottom', 'contact-sheet'):
                    with Image.open(views / f'{view}.png') as img:
                        img.verify()
                metadata = read(views / 'render.json')
                if not np.allclose(metadata['dimensions_mm'], report['parts'][part_name]['dimensions_mm'], atol=0.05, rtol=0):
                    raise ValueError(f'{part_name}: render bounds disagree with export.')
            report['render'] = 'passed'
        report['finished'] = now()
    except Exception as error:
        report['error'] = f'{type(error).__name__}: {error}'
        if report['numerical'] != 'passed':
            report['numerical'] = 'failed'
        elif report['render'] == 'running':
            report['render'] = 'failed'
        raise
    finally:
        write_json(output / 'report.json', report)
        gallery(root)
        print(f'Run report: {output / "report.json"}')
    return output


@exclusive
def review(root, name, run_id, decision, notes):
    folder = project(root, name)
    if not re.fullmatch(r'[a-zA-Z0-9-]+', run_id):
        raise ValueError('Invalid run ID.')
    output = folder / 'runs' / run_id
    if not output.resolve().is_relative_to((folder / 'runs').resolve()):
        raise ValueError('Run must remain inside the project.')
    report = read(output / 'report.json')
    if report['numerical'] != 'passed' or report['render'] != 'passed':
        raise ValueError('Visual review requires a numerically valid, fully rendered run.')
    for part_name, info in report['parts'].items():
        if digest(output / f'{part_name}.stl') != info['stl_sha256']:
            raise ValueError('Export changed after validation. Build a new revision.')
    if len(notes.strip()) < 20:
        raise ValueError('Record specific inspection observations, not just a pass label.')
    # Append review events; retain earlier judgments and frozen geometry.
    events = report.setdefault('reviews', [])
    events.append({'time': now(), 'decision': decision, 'notes': notes})
    report['visual_review'] = decision
    write_json(output / 'report.json', report)
    write(output / 'review.md', '\n\n'.join(f"## {event['time']} — {event['decision']}\n{event['notes']}" for event in events) + '\n')
    if decision == 'accepted':
        first = sorted(report['parts'])[0]
        shutil.copy2(output / f'{first}-views/iso.png', folder / 'preview.png')
        write_json(folder / 'preview.json', {'run_id': run_id, 'part': first, 'stl_sha256': report['parts'][first]['stl_sha256'], 'input_sha256': report['input_sha256']})
    elif (folder / 'preview.json').exists() and read(folder / 'preview.json')['run_id'] == run_id:
        (folder / 'preview.json').unlink()
        (folder / 'preview.png').unlink(missing_ok=True)
    gallery(root)


def gallery(root):
    """Refresh the generated page. gallery.py installs the real implementation when it is imported."""


def home():
    """The workshop folder: PARTFOLIO_HOME, else the folder remembered by `partfolio init`."""
    value = os.environ.get('PARTFOLIO_HOME') or (CONFIG.read_text().strip() if CONFIG.is_file() else '')
    if not value:
        raise ValueError('No workshop folder yet. Run: partfolio init [FOLDER]')
    return Path(value).expanduser().resolve()


def settings():
    """Preferences of this person on this machine, beside the workshop pointer."""
    path = CONFIG.parent / 'settings.json'
    return read(path) if path.is_file() else {}


def save_settings(changes):
    allowed = {key: value for key, value in changes.items()
               if (key == 'update_check' and isinstance(value, bool)) or (key == 'dismissed' and isinstance(value, str) and re.fullmatch(r'\d+\.\d+\.\d+', value))}
    if not allowed:
        raise ValueError('Unknown setting.')
    write_json(CONFIG.parent / 'settings.json', {**settings(), **allowed})
    return settings()


def version_number(version):
    return tuple(int(part) for part in version.split('.'))


def changelog_sections(text):
    """CHANGELOG.md as [{'version', 'lines'}], newest first as written."""
    sections = []
    for line in text.splitlines():
        heading = re.fullmatch(r'## (\d+\.\d+\.\d+)', line.strip())
        if heading:
            sections.append({'version': heading[1], 'lines': []})
        elif sections and line.strip():
            sections[-1]['lines'].append(line.strip().removeprefix('- '))
    return sections


def fetch(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'partfolio'})
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.read().decode()


def update_notice():
    """A newer release and what changed since this version, or None. Asks GitHub at most once a day; never raises."""
    preferences = settings()
    if preferences.get('update_check') is False:
        return None
    cache = CONFIG.parent / 'update.json'
    known = read(cache) if cache.is_file() else {}
    if known.get('checked', '') < (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec='seconds'):
        try:
            tag = json.loads(fetch(f'https://api.github.com/repos/{REPOSITORY}/releases/latest'))['tag_name']
            if re.fullmatch(r'v\d+\.\d+\.\d+', tag):
                known = {'latest': tag[1:], 'sections': changelog_sections(fetch(f'https://raw.githubusercontent.com/{REPOSITORY}/{tag}/CHANGELOG.md'))}
        except Exception:
            pass  # offline, rate limited or no release yet: keep what was known and ask again tomorrow
        known['checked'] = now()
        write_json(cache, known)
    latest = known.get('latest')
    if not latest or version_number(latest) <= version_number(VERSION) or preferences.get('dismissed') == latest:
        return None
    return {'current': VERSION, 'latest': latest, 'url': f'https://github.com/{REPOSITORY}/releases/tag/v{latest}',
            'notes': [section for section in known.get('sections', []) if version_number(section['version']) > version_number(VERSION)]}


def printer(root):
    """The person's printer details from the web app, or None before they answered the first-run questions."""
    path = root / 'printer.json'
    return read(path) if path.is_file() else None


def save_printer(root, data):
    """Keep the known fields, bounded; an empty profile records that the questions were skipped."""
    if not isinstance(data, dict):
        raise ValueError('Printer details must be an object.')
    def text(source, key, limit):
        return str(source.get(key) or '').strip()[:limit]
    profile = {'printer': text(data, 'printer', 120), 'nozzle': text(data, 'nozzle', 40), 'bed': text(data, 'bed', 60),
               'notes': text(data, 'notes', 2000), 'updated': now()}
    write_json(root / 'printer.json', profile)
    return profile


def printer_summary(root):
    profile = printer(root) or {}
    lines = [f'{label}: {value}' for label, value in (('Printer', profile.get('printer')), ('Max print volume', profile.get('bed')),
             ('Nozzle', profile.get('nozzle')), ('Other info', profile.get('notes'))) if value]
    if not lines:
        return 'Printer: not set in the web app. Ask before assuming one.'
    return 'Printer (set by the person in the web app, printer.json):\n' + '\n'.join('  ' + line for line in lines)


# Generated or tied to this machine: an export leaves these out and an import never writes them.
LOCAL_STATE = {'.web', '.gallery', '.git', '__pycache__', '.DS_Store'}
EXPORT_MARK = 'partfolio-export.json'


def export_workshop(root, target):
    """Write everything the person owns in the workshop to one ZIP; target is a path or a writable binary file."""
    with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as archive:
        archive.writestr(EXPORT_MARK, json.dumps({'format': 1, 'app_version': VERSION, 'created': now()}))
        for folder, names, files in os.walk(root):
            folder = Path(folder)
            names[:] = sorted(name for name in names if name not in LOCAL_STATE and not (folder / name).is_symlink())
            for name in sorted(files):
                path = folder / name
                if name in LOCAL_STATE or path.is_symlink() or path in (root / 'index.html', root / EXPORT_MARK):
                    continue
                archive.write(path, path.relative_to(root).as_posix())
    return target


@exclusive
def import_workshop(root, source):
    """Add what an export holds and this workshop lacks. Nothing here is overwritten: an existing project or group is skipped whole."""
    result = {'projects': [], 'groups': [], 'files': 0, 'skipped_projects': [], 'skipped_groups': [], 'skipped_files': 0}
    with zipfile.ZipFile(source) as archive:
        if EXPORT_MARK not in archive.namelist():
            raise ValueError('This is not a Partfolio export.')
        members = []
        for info in archive.infolist():
            parts = Path(info.filename).parts
            if info.is_dir() or info.filename in (EXPORT_MARK, 'index.html') or LOCAL_STATE & set(parts):
                continue
            if not parts or info.filename.startswith('/') or '..' in parts or '\\' in info.filename or (info.external_attr >> 16) & 0o170000 == 0o120000:
                raise ValueError(f'Unsafe entry in the export: {info.filename}')
            if parts[0] in ('projects', 'groups') and len(parts) > 2:
                slug(parts[1])
            members.append((info, parts))
        present = {}
        for info, parts in members:
            whole = parts[0] in ('projects', 'groups') and len(parts) > 2
            unit = parts[:2] if whole else parts
            if unit not in present:
                present[unit] = os.path.lexists(root.joinpath(*unit))
                if whole:
                    result[('skipped_' if present[unit] else '') + parts[0]].append(parts[1])
            if present[unit]:
                result['skipped_files'] += not whole
                continue
            destination = root.joinpath(*parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as stream, destination.open('xb') as output:
                shutil.copyfileobj(stream, output)
            result['files'] += not whole
    gallery(root)
    return result


def sync_skill(root):
    """The skill belongs to the app: refresh the workshop's copy so agents started there find the current one."""
    skill = root / '.agents/skills/print-project'
    shutil.rmtree(skill, ignore_errors=True)
    shutil.copytree(APP / 'skills/print-project', skill)
    link = root / '.claude/skills/print-project'
    if not link.exists() and not link.is_symlink():
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to('../../.agents/skills/print-project')


def init(root):
    """Create or adopt a workshop folder and remember it. Existing files are kept."""
    for name in ('projects', 'groups'):
        (root / name).mkdir(parents=True, exist_ok=True)
    for source in (APP / 'templates/workshop').iterdir():
        if not (root / source.name).exists():
            shutil.copy2(source, root / source.name)
    sync_skill(root)
    CONFIG.parent.mkdir(parents=True, exist_ok=True)
    write(CONFIG, str(root) + '\n')
    return root


@exclusive
def set_status(root, name, status):
    folder = project(root, name)
    data = read(folder / 'project.json')
    data.update(status=status, updated=now())
    write_json(folder / 'project.json', data)
    gallery(root)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version=VERSION)
    parser.add_argument('--root', type=Path, help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('list', 'gallery', 'doctor', 'self-test'):
        commands.add_parser(name)
    commands.add_parser('export', help='Save the whole workshop as one ZIP').add_argument('file', nargs='?', type=Path)
    commands.add_parser('import', help='Add what an export holds; never overwrites').add_argument('file', type=Path)
    commands.add_parser('init', help='Create or adopt a workshop folder').add_argument('folder', nargs='?', type=Path, default=Path.home() / 'Partfolio')
    create = commands.add_parser('new'); create.add_argument('slug'); create.add_argument('--title', required=True)
    create.add_argument('--brief', type=Path, help='Import a local prompt as BRIEF.md; does not generate CAD.')
    group = commands.add_parser('group', help='Manage linked projects for one planned print')
    group_commands = group.add_subparsers(dest='group_command', required=True)
    group_commands.add_parser('list')
    for action in ('new', 'show', 'add', 'import', 'build', 'export', 'delete'):
        sub = group_commands.add_parser(action)
        sub.add_argument('slug')
        if action == 'delete':
            sub.add_argument('--yes', action='store_true', required=True, help='Permanently delete the group and its bundles; keep member projects')
        if action == 'new':
            sub.add_argument('--title', required=True)
        if action == 'add':
            sub.add_argument('projects', nargs='+')
        if action == 'import':
            sub.add_argument('prompts', nargs='+', metavar='PROJECT=FILE')
        if action == 'build':
            sub.add_argument('--no-render', action='store_true')
    for name in ('context', 'status', 'build', 'review', 'delete'):
        command = commands.add_parser(name); command.add_argument('slug')
        if name == 'delete': command.add_argument('--yes', action='store_true', required=True, help='Permanently delete all project files and unlink group memberships')
        if name == 'status': command.add_argument('status', choices=STATUSES)
        if name == 'build': command.add_argument('--no-render', action='store_true')
        if name == 'review':
            command.add_argument('run_id'); command.add_argument('--decision', choices=('accepted', 'needs-changes'), required=True); command.add_argument('--notes', required=True)
    args = parser.parse_args()
    try:
        if args.command == 'init':
            print(init(args.folder.expanduser().resolve()))
            return 0
        if args.command == 'self-test':
            subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', str(APP / 'tests'), '-v'], check=True)
            return 0
        if args.command == 'doctor':
            missing = []
            print(f'Python: {sys.executable}')
            for module in ('cadquery', 'trimesh', 'PIL'):
                available = importlib.util.find_spec(module) is not None
                print(f'{module}: {"available" if available else "missing"}')
                if not available: missing.append(module)
            blender = os.environ.get('BLENDER', '/Applications/Blender.app/Contents/MacOS/Blender')
            print(f'Blender: {blender}')
            if not Path(blender).is_file() and not shutil.which(blender): missing.append('Blender')
            environment_preflight()
            if missing: raise ValueError('Missing: ' + ', '.join(missing) + '. Run `partfolio setup` for the Python packages; install Blender separately.')
            return 0
        root = (args.root or home()).resolve()
        if args.command == 'new': print(new(root, args.slug, args.title, args.brief))
        elif args.command == 'delete': print(json.dumps(delete_project(root, args.slug)))
        elif args.command == 'group':
            if args.group_command == 'delete':
                print(json.dumps(delete_group(root, args.slug)))
            elif args.group_command == 'new':
                print(new_group(root, args.slug, args.title))
            elif args.group_command == 'list':
                for path in sorted((root / 'groups').glob('*/group.json')):
                    data = read(path)
                    print(f'{data["slug"]:28} {len(data["projects"]):3} parts  {data["title"]}')
            elif args.group_command == 'add':
                add_to_group(root, args.slug, args.projects)
            elif args.group_command == 'import':
                print('\n'.join(import_group(root, args.slug, args.prompts)))
            elif args.group_command == 'show':
                print(json.dumps(group_summary(root, args.slug), indent=2))
            elif args.group_command == 'build':
                print(build_group(root, args.slug, args.no_render))
            elif args.group_command == 'export':
                print(export_group(root, args.slug))
        elif args.command == 'gallery': gallery(root); print(root / 'index.html')
        elif args.command == 'export': print(export_workshop(root, (args.file or Path(f'partfolio-export-{datetime.now():%Y%m%d-%H%M%S}.zip')).resolve()))
        elif args.command == 'import': print(json.dumps(import_workshop(root, args.file.resolve(strict=True)), indent=2))
        elif args.command == 'build': build(root, args.slug, args.no_render)
        elif args.command == 'review': review(root, args.slug, args.run_id, args.decision, args.notes)
        elif args.command == 'list':
            for manifest in projects(root):
                data = read(manifest); print(f'{manifest.parent.name:28} {data["status"]:18} {data["title"]}')
        elif args.command == 'status':
            set_status(root, args.slug, args.status)
        elif args.command == 'context':
            folder = project(root, args.slug)
            print(f'Project: {folder}\nShared instructions: {root / "AGENTS.md"}\nSkill: {root / ".agents/skills/print-project/SKILL.md"}')
            print(printer_summary(root))
            print((folder / 'STATE.md').read_text())
            path, report = latest(folder)
            if report: print(f'Latest report: {path / "report.json"}\nNumerical: {report["numerical"]}; visual: {report["visual_review"]}')
    except Exception as error:
        print(f'Error: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
