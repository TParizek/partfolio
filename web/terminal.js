'use strict';
// Tabs of server-side terminal sessions for one project (or the whole workshop when project is null).
function mountTerminals(container, project) {
  const make = (tag, className, text) => { const e = document.createElement(tag); if (className) e.className = className; if (text !== undefined) e.textContent = text; return e; };
  const tabs = make('div', 'term-tabs'), launch = make('div', 'term-new'), bar = make('div', 'term-bar'), screen = make('div', 'term-screen'), problem = make('p', 'term-error');
  const api = async (path, body, method) => {
    const response = await fetch(path, {method: method || (body === undefined ? 'GET' : 'POST'), headers: {'X-Workshop-Token': token, 'Content-Type': 'application/json'}, body: body === undefined ? undefined : JSON.stringify(body)});
    const result = await response.json();
    if (!response.ok) throw new Error(result.error || 'Request failed');
    return result;
  };
  const notice = error => { problem.textContent = error ? error.message : ''; problem.hidden = !error; };
  const encoder = new TextEncoder();
  let sessions = [], active = null, view = null, disposed = false;
  bar.append(tabs, launch);
  container.replaceChildren(bar, problem, screen);
  notice(null);
  for (const [kind, label] of [['claude', 'Claude'], ['codex', 'Codex'], ['shell', 'Shell']]) {
    const button = make('button', 'btn', '＋ ' + label);
    button.onclick = () => guard(async () => { const session = await api('/api/terminals', {kind, project}); active = session.id; await load(); });
    launch.append(button);
  }
  async function guard(work) { try { notice(null); await work(); } catch (error) { notice(error); } }
  function closeView() {
    if (!view) return;
    view.observer.disconnect(); view.socket.onclose = null; view.socket.close(); view.term.dispose(); view = null;
  }
  function show(id) {
    closeView();
    screen.replaceChildren();
    if (!id) { screen.append(make('p', 'term-empty', 'No terminal open here. Start Claude, Codex or a shell.')); return; }
    const term = new Terminal({cursorBlink: true, fontSize: 13, fontFamily: 'ui-monospace, SFMono-Regular, Menlo, monospace', scrollback: 5000, theme: {background: '#161b18', foreground: '#e6ebe4'}});
    const fit = new FitAddon.FitAddon();
    term.loadAddon(fit);
    term.open(screen);
    const socket = new WebSocket(`ws://${location.host}/api/terminals/${id}/socket?token=${encodeURIComponent(token)}`);
    socket.binaryType = 'arraybuffer';
    const send = data => { if (socket.readyState === WebSocket.OPEN) socket.send(data); };
    const resize = () => { fit.fit(); send(JSON.stringify({resize: [term.cols, term.rows]})); };
    socket.onopen = resize;
    socket.onmessage = event => {
      if (typeof event.data !== 'string') return term.write(new Uint8Array(event.data));
      const code = JSON.parse(event.data).exit;
      term.write(`\r\n\x1b[2m[session ended${code ? ', exit ' + code : ''}]\x1b[0m\r\n`);
      const session = sessions.find(s => s.id === id);
      if (session) { session.alive = false; renderTabs(); }
    };
    socket.onclose = () => term.write('\r\n\x1b[2m[disconnected from the workshop server]\x1b[0m\r\n');
    term.onData(data => send(encoder.encode(data)));
    term.onBinary(data => send(Uint8Array.from(data, c => c.charCodeAt(0))));
    // A browser never reveals a dropped file's path, so the server keeps a copy and its path is typed instead.
    const attach = files => guard(async () => {
      const paths = [];
      for (const file of files) {
        const response = await fetch('/api/uploads?name=' + encodeURIComponent(file.name), {method: 'POST', headers: {'X-Workshop-Token': token, 'Content-Type': 'application/octet-stream'}, body: file});
        const result = await response.json();
        if (!response.ok) throw new Error(result.error || 'Upload failed');
        paths.push(result.path.replace(/[^A-Za-z0-9_./-]/g, '\\$&'));
      }
      term.paste(paths.join(' ') + ' ');
      term.focus();
    });
    screen.ondragover = event => event.preventDefault();
    screen.ondrop = event => { event.preventDefault(); if (event.dataTransfer.files.length) attach([...event.dataTransfer.files]); };
    screen.addEventListener('paste', event => {
      if (!event.clipboardData.files.length) return;
      event.preventDefault(); event.stopPropagation();
      attach([...event.clipboardData.files]);
    }, true);
    const observer = new ResizeObserver(resize);
    observer.observe(screen);
    view = {term, socket, observer};
    term.focus();
  }
  function renderTabs() {
    tabs.replaceChildren(...sessions.map(session => {
      const tab = make('span', 'term-tab' + (session.id === active ? ' selected' : '') + (session.alive ? '' : ' ended'));
      const open = make('button', '', session.title), close = make('button', 'term-close', '×');
      open.onclick = () => { active = session.id; renderTabs(); show(active); };
      close.title = 'Close terminal';
      close.onclick = () => {
        if (session.alive && !confirm(`Close this ${session.title} terminal? Anything running in it is stopped.`)) return;
        guard(async () => { await api('/api/terminals/' + session.id, undefined, 'DELETE'); await load(); });
      };
      tab.append(open, close);
      return tab;
    }));
  }
  async function load() {
    const all = await api('/api/terminals');
    if (disposed) return;
    sessions = all.filter(session => session.project === project);
    const previous = view && active;
    if (!sessions.some(session => session.id === active)) active = sessions.length ? sessions.at(-1).id : null;
    renderTabs();
    if (!view || previous !== active) show(active);
  }
  guard(load);
  return {dispose() { disposed = true; closeView(); }};
}
