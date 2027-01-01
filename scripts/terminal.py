"""Interactive terminal sessions for the web UI: one PTY each, with replayable output."""
import base64
import fcntl
import hashlib
import json
import os
import pty
import queue
import signal
import struct
import subprocess
import sys
import termios
import threading
import uuid

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KINDS = {'claude': 'Claude', 'codex': 'Codex', 'shell': 'Shell'}
SCROLLBACK = 1 << 20
# A session leader only gets job control once the PTY is its controlling terminal.
ADOPT_TTY = 'import fcntl,os,sys,termios;fcntl.ioctl(0,termios.TIOCSCTTY,0);os.execvp(sys.argv[1],sys.argv[1:])'


class Session:
    def __init__(self, kind, project, cwd, workshop):
        self.id = uuid.uuid4().hex
        self.kind, self.project = kind, project
        self.exit = None
        self.lock = threading.Lock()
        self.io = threading.Lock()
        self.process = None
        self.output = bytearray()
        self.listeners = set()
        shell = os.environ.get('SHELL', '/bin/zsh')
        command = [shell, '-l'] if kind == 'shell' else [shell, '-l', '-i', '-c', kind]
        environment = {**os.environ, 'TERM': 'xterm-256color', 'COLORTERM': 'truecolor',
                       'PARTFOLIO_HOME': str(workshop), 'PATH': f"{APP}{os.pathsep}{os.environ.get('PATH', '')}"}
        self.master, slave = pty.openpty()
        self.resize(80, 24)
        try:
            self.process = subprocess.Popen([sys.executable, '-c', ADOPT_TTY, *command], cwd=cwd, env=environment,
                                            stdin=slave, stdout=slave, stderr=slave, start_new_session=True)
        except Exception:
            os.close(self.master)
            raise
        finally:
            os.close(slave)
        threading.Thread(target=self.pump, daemon=True).start()

    def describe(self):
        return {'id': self.id, 'kind': self.kind, 'title': KINDS[self.kind], 'project': self.project,
                'alive': self.exit is None, 'exit': self.exit}

    def pump(self):
        while True:
            try:
                data = os.read(self.master, 65536)
            except OSError:
                data = b''
            if not data:
                break
            with self.lock:
                self.output += data
                del self.output[:-SCROLLBACK]
                for listener in self.listeners:
                    listener.put(data)
        code = self.process.wait()
        with self.io:
            os.close(self.master)
            self.master = None
        with self.lock:
            self.exit = code
            for listener in self.listeners:
                listener.put(None)

    def attach(self):
        listener = queue.Queue()
        with self.lock:
            if self.output:
                listener.put(bytes(self.output))
            if self.exit is None:
                self.listeners.add(listener)
            else:
                listener.put(None)
        return listener

    def detach(self, listener):
        with self.lock:
            self.listeners.discard(listener)

    def write(self, data):
        with self.io:
            while data and self.master is not None:
                data = data[os.write(self.master, data):]

    def resize(self, columns, rows):
        if not (1 <= columns <= 1000 and 1 <= rows <= 1000):
            return
        with self.io:
            if self.master is None:
                return
            fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack('HHHH', rows, columns, 0, 0))
        if self.process:
            # Same size sends no SIGWINCH; a client that just replayed scrollback needs the repaint.
            self.signal(signal.SIGWINCH)

    def signal(self, number):
        try:
            os.killpg(self.process.pid, number)
        except ProcessLookupError:
            pass

    def close(self):
        self.signal(signal.SIGHUP)
        try:
            self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.signal(signal.SIGKILL)


class Terminals:
    def __init__(self):
        self.sessions = {}
        self.lock = threading.Lock()

    def list(self):
        with self.lock:
            return [session.describe() for session in self.sessions.values()]

    def create(self, kind, project, cwd, workshop):
        if kind not in KINDS:
            raise ValueError('Choose Claude, Codex or Shell.')
        session = Session(kind, project, cwd, workshop)
        with self.lock:
            self.sessions[session.id] = session
        return session.describe()

    def get(self, identifier):
        with self.lock:
            session = self.sessions.get(identifier)
        if not session:
            raise ValueError('Terminal session not found.')
        return session

    def close(self, identifier):
        session = self.get(identifier)
        session.close()
        with self.lock:
            del self.sessions[identifier]
        return {'closed': identifier}

    def running_in(self, project):
        return any(s['alive'] and s['project'] == project for s in self.list())

    def close_all(self):
        for session in self.list():
            self.close(session['id'])


def accept_key(key):
    return base64.b64encode(hashlib.sha1((key + '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()


def frame(opcode, payload):
    size = len(payload)
    if size < 126:
        header = bytes([0x80 | opcode, size])
    elif size < 65536:
        header = bytes([0x80 | opcode, 126]) + struct.pack('>H', size)
    else:
        header = bytes([0x80 | opcode, 127]) + struct.pack('>Q', size)
    return header + payload


def read_frame(stream):
    head = stream.read(2)
    if len(head) < 2:
        return None, b''
    opcode, size = head[0] & 0x0F, head[1] & 0x7F
    if not head[1] & 0x80:
        return None, b''
    if size == 126:
        size = struct.unpack('>H', stream.read(2))[0]
    elif size == 127:
        size = struct.unpack('>Q', stream.read(8))[0]
    if size > 1 << 20:
        return None, b''
    mask = stream.read(4)
    data = stream.read(size)
    if len(data) < size:
        return None, b''
    return opcode, bytes(byte ^ mask[index % 4] for index, byte in enumerate(data))


def serve_socket(session, rfile, wfile):
    """Bridge one WebSocket to a session. Binary frames are keystrokes, text frames are JSON controls."""
    listener = session.attach()
    sending = threading.Lock()

    def send(opcode, payload):
        with sending:
            wfile.write(frame(opcode, payload))
            wfile.flush()

    def forward():
        try:
            while (data := listener.get()) is not None:
                send(0x2, data)
            send(0x1, json.dumps({'exit': session.exit}).encode())
        except OSError:
            pass

    threading.Thread(target=forward, daemon=True).start()
    try:
        while True:
            opcode, data = read_frame(rfile)
            if opcode in (None, 0x8):
                break
            if opcode == 0x9:
                send(0xA, data)
            elif opcode == 0x2:
                session.write(data)
            elif opcode == 0x1:
                columns, rows = json.loads(data)['resize']
                session.resize(int(columns), int(rows))
    except (OSError, ValueError, KeyError, TypeError):
        pass
    finally:
        session.detach(listener)
        listener.put(None)
