#!/usr/bin/env python3
"""Loopback-only Partfolio web app. Run through `partfolio serve`."""
from __future__ import annotations
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
import signal
from pathlib import Path
import re
import secrets
import subprocess
import shutil
import sys
import tempfile
import threading
from urllib.parse import parse_qs, unquote, urlsplit
import uuid
import webbrowser

import workshop as w
import gallery
import terminal


class WorkshopApp:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.terminals = terminal.Terminals()
        self.lock = threading.RLock()
        self.busy = set()
        self.jobs = self.root / '.web/jobs'
        self.jobs.mkdir(parents=True, exist_ok=True)
        for path in self.jobs.glob('*.json'):
            data = w.read(path)
            if data['status'] in ('queued', 'running'):
                data.update(status='interrupted', error='Server restarted. Check the build output before retrying.')
                w.write_json(path, data)

    def overview(self):
        result = []
        groups = [w.read(path) for path in sorted((self.root / 'groups').glob('*/group.json'))]
        for path in w.projects(self.root):
            folder = path.parent
            meta = w.read(path)
            current = w.fingerprint(self.root, folder)
            runs = []
            for report_path in sorted((folder / 'runs').glob('*/report.json'), reverse=True)[:20]:
                report = w.read(report_path)
                report['stale'] = w.stale(report.get('input_sha256'), current)
                report['files'] = []
                if report.get('numerical') == 'passed':
                    for part in report['parts']:
                        for suffix in ('stl', 'step'):
                            relative = f'projects/{folder.name}/runs/{report_path.parent.name}/{part}.{suffix}'
                            if (self.root / relative).is_file():
                                report['files'].append({'name': f'{part}.{suffix}', 'url': '/files/' + relative})
                report['views'] = ['/files/' + str(p.relative_to(self.root)) for p in sorted(report_path.parent.glob('*-views/contact-sheet.png'))]
                runs.append(report)
            jobs = [w.read(p) for p in self.jobs.glob('*.json')]
            jobs = sorted((j for j in jobs if j['project'] == folder.name), key=lambda j: j['created'], reverse=True)[:10]
            result.append({**meta, 'runs': runs, 'state': (folder / 'STATE.md').read_text(),
                'groups': [{'slug': g['slug'], 'title': g['title']} for g in groups if folder.name in g['projects']],
                'preview': f'/files/projects/{folder.name}/preview.png' if (folder / 'preview.png').exists() else None,
                'jobs': jobs})
        return result

    def version(self):
        """Changes whenever the generated page is rewritten; the open page polls it to refresh itself."""
        return str((self.root / 'index.html').stat().st_mtime_ns)

    def health(self):
        """Missing prerequisites, for the notice at the top of the page."""
        problems = w.missing_prerequisites()
        # Agents are found the way a terminal here finds them: through the person's login shell.
        shell = os.environ.get('SHELL', '/bin/zsh')
        found = subprocess.run([shell, '-l', '-i', '-c', 'command -v claude || command -v codex'], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20, start_new_session=True).returncode == 0
        if not found:
            problems.append({'title': 'No coding agent was found.', 'text': 'Install Claude Code or Codex and sign in; the terminals here start them.', 'command': ''})
        return problems

    def create(self, name, title, prompt):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise ValueError('Enter a project title (1–120 characters).')
        if not isinstance(prompt, str) or len(prompt) > 16000:
            raise ValueError('Brief must be text up to 16000 characters.')
        @w.exclusive
        def create_files(root):
            folder = w.new(root, name, title.strip())
            if prompt:
                self.record(name, 'brief', prompt)
                (folder / 'BRIEF.md').write_text('# Initial request\n\n' + prompt + '\n\nDimensions and assumptions must be confirmed before modeling.\n')
            return {'slug': name}
        with self.lock:
            return create_files(self.root)

    def groups(self):
        return [w.read(p) for p in sorted((self.root / 'groups').glob('*/group.json'))]

    def create_group(self, name, title):
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise ValueError('Enter a group title (1–120 characters).')
        @w.exclusive
        def create_files(root):
            w.new_group(root, w.slug(name), title.strip())
            w.gallery(root)
            return {'slug': name}
        with self.lock:
            return create_files(self.root)

    def save_upload(self, name, data):
        folder = self.root / '.web/uploads'
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{uuid.uuid4().hex[:8]}-{re.sub(r'[^A-Za-z0-9._-]', '_', Path(name).name)[-80:] or 'file'}"
        path.write_bytes(data)
        return {'path': str(path)}

    def open_terminal(self, kind, name):
        cwd = w.project(self.root, name) if name else self.root
        return self.terminals.create(kind, name or None, cwd, self.root)

    def download_group(self, name):
        @w.exclusive
        def bundle(root):
            path = w.export_group(root, name)
            return f'{name}-{path.name}', path.read_bytes()
        with self.lock:
            return bundle(self.root)

    def delete(self, kind, name):
        with self.lock:
            if kind == 'projects':
                if name in self.busy:
                    raise ValueError('Wait for the project operation to finish before deleting it.')
                if self.terminals.running_in(name):
                    raise ValueError('Close the project terminal sessions before deleting it.')
                # Left behind by the retired Orca integration; workshop.py still refuses deletion while it exists.
                (w.deletion_folder(self.root, 'projects', name) / '.web/session.json').unlink(missing_ok=True)
                return w.delete_project(self.root, name)
            if kind == 'groups':
                return w.delete_group(self.root, name)
            raise ValueError('Unknown deletion target.')

    def import_data(self, stream):
        with self.lock:
            return w.import_workshop(self.root, stream)

    def move(self, moves, target):
        with self.lock:
            return move_projects(self.root, moves, target)

    def record(self, name, kind, text):
        folder = w.project(self.root, name) / '.web'
        folder.mkdir(exist_ok=True)
        with (folder / 'conversation.jsonl').open('a') as stream:
            stream.write(json.dumps({'time': w.now(), 'kind': kind, 'text': text}, ensure_ascii=False) + '\n')

    def job(self, name, action, payload):
        with self.lock:
            w.project(self.root, name)
            if name in self.busy:
                raise ValueError('Another workshop operation is running for this project.')
            identifier = uuid.uuid4().hex
            data = {'id': identifier, 'project': name, 'action': action, 'created': w.now(), 'status': 'queued'}
            @w.exclusive
            def enqueue(root):
                w.project(root, name)
                w.write_json(self.jobs / f'{identifier}.json', data)
            enqueue(self.root)
            self.busy.add(name)
            threading.Thread(target=self.execute, args=(data, payload), daemon=True).start()
            return data

    def execute(self, job, payload):
        name = job['project']
        path = self.jobs / f"{job['id']}.json"
        job['status'] = 'running'
        w.write_json(path, job)
        try:
            with (self.jobs / f"{job['id']}.log").open('w') as log:
                process = subprocess.Popen([sys.executable, str(w.APP / 'scripts/gallery.py'), '--root', str(self.root), 'build', name], cwd=self.root,
                                           stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
                try:
                    process.wait(timeout=600)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise ValueError('Build timed out after 10 minutes. Inspect the build log.')
            if process.returncode:
                raise ValueError('Build failed. See the latest revision report and build log.')
            job['result'] = 'Build finished. Inspect its renders before accepting the revision.'
            job['status'] = 'done'
        except Exception as error:
            job.update(status='failed', error=str(error))
        finally:
            job['finished'] = w.now()
            w.write_json(path, job)
            with self.lock:
                self.busy.discard(name)

    def safe_file(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to((self.root / 'projects').resolve()) or '.web' in path.parts:
            raise ValueError('File is outside project artifacts.')
        if path.suffix not in ('.png', '.stl', '.step', '.3mf', '.json', '.md') or not path.is_file():
            raise ValueError('Unsupported or missing artifact.')
        if path.suffix in ('.stl', '.step'):
            report = w.read(path.parent / 'report.json')
            part = report.get('parts', {}).get(path.stem, {})
            if report.get('numerical') != 'passed' or w.digest(path) != part.get(path.suffix[1:] + '_sha256'):
                raise ValueError('Export is unvalidated or changed after validation.')
        return path


@w.exclusive
def move_projects(root, moves, target):
    moves = [(name, source) for name, source in moves if source != target]
    if not moves:
        raise ValueError('Choose a different group.')
    groups = {key: w.load_group(root, key) for key in {target, *(source for _, source in moves)} if key}
    for name, source in moves:
        w.project(root, name)
        if source and name not in groups[source]['projects']:
            raise ValueError(f'{name} is not in group {source}.')
    for name, source in moves:
        if source:
            groups[source]['projects'] = [member for member in groups[source]['projects'] if member != name]
        if target and name not in groups[target]['projects']:
            groups[target]['projects'].append(name)
    for key in sorted(groups, key=lambda key: key != target):
        groups[key]['updated'] = w.now()
        w.write_json(w.group_path(root, key) / 'group.json', groups[key])
    w.gallery(root)
    return {'moved_projects': [name for name, _ in moves], 'to': target}


def handler_for(app, token):
    class Handler(BaseHTTPRequestHandler):
        def allowed(self, mutate=False, socket_token=None):
            host = self.headers.get('Host', '')
            if host not in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}'):
                return False
            origin = self.headers.get('Origin')
            if socket_token is not None:
                # Browsers cannot set headers on a WebSocket and do not apply CORS to it.
                return origin == 'http://' + host and hmac.compare_digest(socket_token, token)
            if origin and origin != 'http://' + host:
                return False
            if self.path.startswith('/api/') or mutate:
                return hmac.compare_digest(self.headers.get('X-Workshop-Token', ''), token)
            return True

        def reply(self, status, value):
            data = json.dumps(value, ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def socket(self, identifier, query):
            key = self.headers.get('Sec-WebSocket-Key')
            if not self.allowed(socket_token=parse_qs(query).get('token', [''])[0]) or not key:
                return self.reply(403, {'error': 'Local authenticated workshop requests only.'})
            try:
                session = app.terminals.get(identifier)
            except ValueError as error:
                return self.reply(404, {'error': str(error)})
            self.send_response(101)
            self.send_header('Upgrade', 'websocket')
            self.send_header('Connection', 'Upgrade')
            self.send_header('Sec-WebSocket-Accept', terminal.accept_key(key))
            self.end_headers()
            self.close_connection = True
            terminal.serve_socket(session, self.rfile, self.wfile)

        def export(self, query):
            # A download is a plain navigation, which cannot carry the token header, so it rides in the address like the terminal socket's.
            local = self.headers.get('Host', '') in (f'127.0.0.1:{self.server.server_port}', f'localhost:{self.server.server_port}')
            if not local or not hmac.compare_digest(parse_qs(query).get('token', [''])[0], token):
                return self.reply(403, {'error': 'Local authenticated workshop requests only.'})
            with tempfile.TemporaryFile() as stream:
                w.export_workshop(app.root, stream)
                self.send_response(200)
                self.send_header('Content-Type', 'application/zip')
                self.send_header('Content-Disposition', f'attachment; filename="partfolio-export-{w.now()[:10]}.zip"')
                self.send_header('Content-Length', str(stream.tell()))
                self.send_header('Cache-Control', 'no-store')
                self.end_headers()
                stream.seek(0)
                shutil.copyfileobj(stream, self.wfile)

        def do_GET(self):
            if urlsplit(self.path).path == '/api/export': return self.export(urlsplit(self.path).query)
            match = re.fullmatch(r'/api/terminals/([0-9a-f]{32})/socket', urlsplit(self.path).path)
            if match: return self.socket(match[1], urlsplit(self.path).query)
            if not self.allowed(): return self.reply(403, {'error': 'Local authenticated workshop requests only.'})
            route = urlsplit(self.path)
            try:
                if route.path == '/api/groups': return self.reply(200, app.groups())
                if route.path == '/api/projects': return self.reply(200, app.overview())
                if route.path == '/api/terminals': return self.reply(200, app.terminals.list())
                if route.path == '/api/printer': return self.reply(200, {'profile': w.printer(app.root)})
                if route.path == '/api/update': return self.reply(200, {'update': w.update_notice(), 'enabled': w.settings().get('update_check') is not False})
                if route.path == '/api/health': return self.reply(200, {'problems': app.health()})
                if route.path == '/api/version': return self.reply(200, {'version': app.version()})
                if route.path.startswith('/api/log/'):
                    identifier = route.path.rsplit('/', 1)[1]
                    if not all(c in '0123456789abcdef' for c in identifier) or len(identifier) != 32: raise ValueError('Invalid job ID.')
                    path = app.jobs / f'{identifier}.log'
                    return self.reply(200, {'text': path.read_text()[-20000:] if path.exists() else 'No build log yet.'})
                if route.path == '/':
                    # Read the version first: a page newer than its stated version only costs one extra refresh.
                    version = app.version()
                    page = (app.root / 'index.html').read_text()
                    page = page.replace('="projects/', '="/files/projects/').replace('=".gallery/', '="/files/.gallery/').replace('<head>', f'<head><meta name="workshop-token" content="{token}"><meta name="workshop-version" content="{version}"><link rel="stylesheet" href="/vendor/xterm/xterm.css"><link rel="stylesheet" href="/terminal.css"><script defer src="/vendor/xterm/xterm.js"></script><script defer src="/vendor/xterm/addon-fit.js"></script><script defer src="/terminal.js"></script>')
                    data = page.encode()
                    mime = 'text/html; charset=utf-8'
                    path = None
                elif route.path in ('/web/library.css', '/web/library.js', '/web/icon.svg'):
                    path = w.APP / route.path[1:]
                    data = path.read_bytes()
                    mime = mimetypes.guess_type(path.name)[0]
                elif route.path in ('/terminal.js', '/terminal.css', '/vendor/xterm/xterm.js', '/vendor/xterm/xterm.css', '/vendor/xterm/addon-fit.js'):
                    path = w.APP / 'web' / route.path[1:]
                    data = path.read_bytes(); mime = mimetypes.guess_type(path.name)[0]
                elif re.fullmatch(r'/files/\.gallery/(meshes/[0-9a-f]{64}\.js|tiles/[0-9a-f]{64}\.png)', route.path):
                    path = app.root / route.path[len('/files/'):]
                    data = path.read_bytes(); mime = 'text/javascript' if path.suffix == '.js' else 'image/png'
                elif route.path.startswith('/files/'):
                    path = app.safe_file(unquote(route.path[len('/files/'):]))
                    data = path.read_bytes(); mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
                else: return self.reply(404, {'error': 'Not found'})
                self.send_response(200)
                self.send_header('Content-Type', mime)
                self.send_header('Content-Length', str(len(data)))
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Content-Security-Policy', "default-src 'self'; img-src 'self'; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'")
                if path and path.suffix in ('.stl', '.step'):
                    self.send_header('Content-Disposition', f'attachment; filename="{path.name}"')
                self.end_headers(); self.wfile.write(data)
            except Exception as error:
                self.reply(400, {'error': str(error)})

        def do_DELETE(self):
            if not self.allowed(mutate=True): return self.reply(403, {'error': 'Local authenticated workshop requests only.'})
            try:
                _, api, kind, name = urlsplit(self.path).path.split('/')
                if api == 'api' and kind == 'terminals':
                    return self.reply(200, app.terminals.close(name))
                if api != 'api' or kind not in ('projects', 'groups'):
                    raise ValueError('Unknown deletion target.')
                return self.reply(200, app.delete(kind, unquote(name)))
            except Exception as error:
                self.reply(400, {'error': str(error)})

        def do_POST(self):
            if not self.allowed(mutate=True): return self.reply(403, {'error': 'Local authenticated workshop requests only.'})
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if urlsplit(self.path).path == '/api/import':
                    with tempfile.TemporaryFile() as stream:
                        while length > 0:
                            chunk = self.rfile.read(min(length, 1 << 20))
                            if not chunk: raise ValueError('The upload was interrupted.')
                            stream.write(chunk); length -= len(chunk)
                        stream.seek(0)
                        return self.reply(200, app.import_data(stream))
                if urlsplit(self.path).path == '/api/uploads':
                    if length <= 0 or length > 50 << 20: raise ValueError('Dropped files must be 50 MB or smaller.')
                    name = parse_qs(urlsplit(self.path).query).get('name', ['file'])[0]
                    return self.reply(201, app.save_upload(name, self.rfile.read(length)))
                if length <= 0 or length > 32000: raise ValueError('Request must be 1–32000 bytes.')
                payload = json.loads(self.rfile.read(length))
                route = urlsplit(self.path).path
                segments = route.split('/')
                if len(segments) == 5 and segments[1:3] == ['api', 'groups'] and segments[4] == 'download':
                    filename, data = app.download_group(unquote(segments[3]))
                    self.send_response(200)
                    self.send_header('Content-Type', 'application/zip')
                    self.send_header('Content-Disposition', f'attachment; filename="{filename}"')
                    self.send_header('Content-Length', str(len(data)))
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.end_headers()
                    self.wfile.write(data)
                    return
                if route == '/api/move':
                    return self.reply(200, app.move(payload['projects'], payload.get('to')))
                if route == '/api/projects':
                    return self.reply(201, app.create(payload['slug'], payload['title'], payload.get('prompt', '')))
                if route == '/api/groups':
                    return self.reply(201, app.create_group(payload['slug'], payload['title']))
                if route == '/api/update':
                    return self.reply(200, w.save_settings(payload))
                if route == '/api/printer':
                    return self.reply(200, {'profile': w.save_printer(app.root, payload)})
                if route == '/api/terminals':
                    return self.reply(201, app.open_terminal(payload.get('kind'), payload.get('project')))
                _, api, name, action = route.split('/')
                if api != 'project' or action != 'build':
                    raise ValueError('Unknown project action.')
                return self.reply(202, app.job(name, action, payload))
            except FileExistsError:
                self.reply(400, {'error': 'A project or group with that name already exists.'})
            except Exception as error:
                self.reply(400, {'error': str(error)})

        def log_message(self, *_):
            pass
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=8766)
    parser.add_argument('--open', action='store_true')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535: parser.error('Port must be 1024–65535.')
    try:
        root = w.home()
    except ValueError as error:
        parser.exit(1, f'Error: {error}\n')
    w.sync_skill(root)
    w.gallery(root)
    app = WorkshopApp(root)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), handler_for(app, secrets.token_urlsafe(32)))
    url = f'http://127.0.0.1:{args.port}'
    print(f'Partfolio: {url} (local only; Ctrl-C to stop)', flush=True)
    if args.open: webbrowser.open(url)
    try: server.serve_forever()
    except KeyboardInterrupt: pass
    finally:
        app.terminals.close_all()
        server.server_close()


if __name__ == '__main__':
    main()
