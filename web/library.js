'use strict';
const byId = id => document.getElementById(id);
const overview = byId('overview'), search = byId('search'), count = byId('count'), more = byId('more');
const total = count.textContent, articles = document.querySelectorAll('article');
const chips = [...overview.querySelectorAll('.chip')];
let overviewY = 0;
function navigate() {
  const [,group,project] = location.hash.split('/');
  const section = byId('group-' + group), tiles = section ? [...section.querySelectorAll('.tile')] : [];
  const index = tiles.findIndex(tile => tile.hash === location.hash), detail = index >= 0 && byId('detail-' + project);
  const nav = byId('breadcrumbs'), wasDetail = overview.hidden;
  if (detail && !wasDetail) overviewY = scrollY;
  overview.hidden = search.parentNode.hidden = !!detail;
  nav.hidden = !detail;
  more.hidden = !detail || tiles.length < 2;
  for (const article of articles) article.hidden = article !== detail;
  if (detail) {
    const title = section.querySelector('h2').textContent, crumbs = el('span', 'crumbs'), pager = el('span', 'pager');
    const link = (text, href, className) => { const a = el('a', className, text); a.href = href; return a; };
    crumbs.append(link('All projects', '#'), '/', link(title, '#/' + group), '/', el('span', '', detail.querySelector('h1').textContent));
    pager.append(el('small', '', `${index + 1} of ${tiles.length} in ${title}`), link('Previous', tiles.at(index - 1).hash, 'btn'), link('Next', tiles[(index + 1) % tiles.length].hash, 'btn'));
    pager.hidden = tiles.length < 2;
    nav.replaceChildren(crumbs, pager);
    more.querySelector('h3').textContent = 'More in ' + title;
    more.querySelector('.grid').replaceChildren(...tiles.map((tile, i) => {
      const copy = tile.cloneNode(true);
      copy.hidden = false;
      copy.classList.remove('selected');
      if (i === index) copy.setAttribute('aria-current', 'page');
      return copy;
    }));
    const parts = detail.querySelector('.parts');
    if (parts) openParts(parts);
    scrollTo(0, 0);
    detail.querySelector('h1').focus({preventScroll: true});
    return;
  }
  if (section) {
    for (const chip of chips) chip.setAttribute('aria-pressed', chip.dataset.group === group);
    filter();
    history.replaceState(null, '', location.href.split('#')[0]);
    scrollTo(0, 0);
  } else if (wasDetail) scrollTo(0, overviewY);
}
const pressed = chip => chip.getAttribute('aria-pressed') === 'true';
const filter = search.oninput = () => {
  const query = search.value.trim().toLowerCase(), picked = chips.filter(pressed).map(chip => chip.dataset.group), found = new Set();
  for (const section of overview.querySelectorAll('.group')) {
    const inGroup = section.querySelector('h2').textContent.toLowerCase().includes(query);
    for (const tile of section.querySelectorAll('.tile')) {
      tile.hidden = picked.length && !picked.includes(section.id.slice(6)) || !inGroup && !tile.dataset.search.includes(query);
      if (!tile.hidden) found.add(tile.hash.split('/')[2]);
    }
    section.hidden = !picked.includes(section.id.slice(6)) && (picked.length || query) && !section.querySelector('.tile:not([hidden])');
  }
  overview.querySelector('.empty').hidden = found.size > 0 || !articles.length;
  count.textContent = query || picked.length ? `${found.size} of ${articles.length} projects` : total;
};

const CLAY = '#d9c3aa';
const fileUrl = path => location.protocol === 'file:' ? path : '/files/' + path;
const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text) node.textContent = text;
  return node;
};
const mm = size => size.map(v => +v.toFixed(1)).join(' × ') + ' mm';
const cm3 = volume => (volume / 1000).toFixed(1) + ' cm³';
const rgb = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
const transpose = m => m.map((_, i) => m[(i % 4) * 4 + (i >> 2)]);
const mul = (a, b) => {
  const o = new Float32Array(16);
  for (let c = 0; c < 4; c++) for (let r = 0; r < 4; r++) o[c * 4 + r] = a[r] * b[c * 4] + a[4 + r] * b[c * 4 + 1] + a[8 + r] * b[c * 4 + 2] + a[12 + r] * b[c * 4 + 3];
  return o;
};

const decoded = {}, loading = {};
window.partfolioMesh = (key, mesh) => {
  const text = atob(mesh.p), bytes = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i++) bytes[i] = text.charCodeAt(i);
  decoded[key] = {q: new Uint16Array(bytes.buffer), lo: mesh.lo, span: mesh.span};
};
const loadMesh = part => !part.mesh ? Promise.resolve() : loading[part.meshKey] ||= new Promise(resolve => {
  const script = el('script');
  script.src = fileUrl(part.mesh);
  script.onload = script.onerror = () => { script.remove(); resolve(decoded[part.meshKey]); };
  document.head.append(script);
});
function sceneItem(part, mesh, matrix) {
  const local = [mesh.span, 0, 0, 0, 0, mesh.span, 0, 0, 0, 0, mesh.span, 0, ...mesh.lo, 1];
  const model = matrix ? mul(transpose(matrix), local) : local, q = mesh.q;
  const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity];
  for (let i = 0; i < q.length; i += 3) for (let a = 0; a < 3; a++) {
    const v = (model[a] * q[i] + model[4 + a] * q[i + 1] + model[8 + a] * q[i + 2]) / 65535 + model[12 + a];
    if (v < lo[a]) lo[a] = v;
    if (v > hi[a]) hi[a] = v;
  }
  return {mesh, model, lo, hi, off: [0, 0, 0], color: rgb(part.color || CLAY)};
}

const VERTEX = `#version 300 es
layout(location=0) in vec3 p;uniform mat4 mvp,mv;out vec3 vp;
void main(){vp=(mv*vec4(p,1.)).xyz;gl_Position=mvp*vec4(p,1.);}`;
const FRAGMENT = `#version 300 es
precision highp float;in vec3 vp;uniform vec3 col;out vec4 o;
void main(){vec3 n=normalize(cross(dFdx(vp),dFdy(vp)));
float d=max(dot(n,normalize(vec3(.45,.6,.66))),0.),b=max(dot(n,normalize(vec3(-.7,-.2,.5))),0.);
o=vec4(col*(.34+.62*d+.16*b)*(.8+.2*n.z)+pow(d,24.)*.08,1.);}`;
const canvas = el('canvas'), uploaded = [];
let gl, uniforms = {}, items = [], centre, radius, origin, spread, yaw, pitch, zoom, frame = 0, drag = null, armed = false;
let spin = !matchMedia('(prefers-reduced-motion: reduce)').matches, keepView = false;
const redraw = () => { if (gl && !frame) frame = requestAnimationFrame(draw); };
const resetView = () => { yaw = -1; pitch = .32; zoom = 1; };
function initViewer() {
  if (gl !== undefined) return;
  gl = canvas.getContext('webgl2', {antialias: true, alpha: true});
  if (!gl) return;
  const program = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, FRAGMENT]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source); gl.compileShader(shader); gl.attachShader(program, shader);
  }
  gl.linkProgram(program); gl.useProgram(program);
  for (const name of ['mvp', 'mv', 'col']) uniforms[name] = gl.getUniformLocation(program, name);
  gl.enable(gl.DEPTH_TEST); gl.clearColor(0, 0, 0, 0);
  canvas.onpointerdown = e => { canvas.setPointerCapture(e.pointerId); drag = [e.clientX, e.clientY]; spin = false; armed = true; };
  canvas.onpointermove = e => {
    if (!drag) return;
    yaw -= (e.clientX - drag[0]) * .009;
    pitch = Math.max(-1.5, Math.min(1.5, pitch + (e.clientY - drag[1]) * .009));
    drag = [e.clientX, e.clientY];
    redraw();
  };
  canvas.onpointerup = canvas.onpointercancel = () => drag = null;
  canvas.onpointerleave = () => armed = false;
  canvas.addEventListener('wheel', e => {
    if (!armed) return;
    e.preventDefault();
    zoom = Math.max(.25, Math.min(3, zoom * Math.exp(e.deltaY * .0015)));
    redraw();
  }, {passive: false});
  canvas.ondblclick = () => { resetView(); redraw(); };
  new ResizeObserver(redraw).observe(canvas);
}
function freeBuffers() {
  for (const mesh of uploaded.splice(0)) { gl.deleteVertexArray(mesh.vao); gl.deleteBuffer(mesh.buffer); mesh.vao = null; }
}
function fit() {
  const lo = [0, 1, 2].map(a => Math.min(...items.map(it => it.lo[a] + it.off[a]))), hi = [0, 1, 2].map(a => Math.max(...items.map(it => it.hi[a] + it.off[a])));
  centre = lo.map((v, a) => (v + hi[a]) / 2);
  radius = Math.hypot(...hi.map((v, a) => v - lo[a])) / 2;
  return hi.map((v, a) => v - lo[a]);
}
function setScene(next) {
  items = next;
  if (keepView) keepView = false; else resetView();
  const size = fit();
  origin = centre; spread = radius;
  redraw();
  return size;
}
function pullApart(amount) {
  for (const it of items) {
    const away = it.lo.map((v, a) => (v + it.hi[a]) / 2 - origin[a]), length = Math.hypot(...away);
    it.off = away.map(v => length > 1e-6 ? v / length * amount * spread / 2 : 0);
  }
  fit();
  redraw();
}
function draw() {
  frame = 0;
  if (!canvas.offsetParent) return;
  const dpr = Math.min(devicePixelRatio || 1, 2), w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  gl.viewport(0, 0, w, h); gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
  const aspect = w / h, half = .24, d = radius / Math.sin(half * Math.min(1, aspect)) * 1.02 * zoom, f = 1 / Math.tan(half), near = d / 40, far = d + radius * 4;
  const projection = [f / aspect, 0, 0, 0, 0, f, 0, 0, 0, 0, (far + near) / (near - far), -1, 0, 0, 2 * far * near / (near - far), 0];
  const cp = Math.cos(pitch), z = [cp * Math.cos(yaw), cp * Math.sin(yaw), Math.sin(pitch)], eye = centre.map((v, a) => v + z[a] * d);
  const xl = Math.hypot(z[0], z[1]), x = [-z[1] / xl, z[0] / xl, 0], y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const view = [x[0], y[0], z[0], 0, x[1], y[1], z[1], 0, x[2], y[2], z[2], 0, -dot(x, eye), -dot(y, eye), -dot(z, eye), 1];
  for (const it of items) {
    const mesh = it.mesh, model = Array.from(it.model);
    for (let a = 0; a < 3; a++) model[12 + a] += it.off[a];
    if (!mesh.vao) {
      mesh.vao = gl.createVertexArray(); mesh.buffer = gl.createBuffer();
      gl.bindVertexArray(mesh.vao); gl.bindBuffer(gl.ARRAY_BUFFER, mesh.buffer);
      gl.bufferData(gl.ARRAY_BUFFER, mesh.q, gl.STATIC_DRAW);
      gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 3, gl.UNSIGNED_SHORT, true, 0, 0);
      uploaded.push(mesh);
    }
    const mv = mul(view, model);
    gl.uniformMatrix4fv(uniforms.mv, false, mv); gl.uniformMatrix4fv(uniforms.mvp, false, mul(projection, mv)); gl.uniform3fv(uniforms.col, it.color);
    gl.bindVertexArray(mesh.vao); gl.drawArrays(gl.TRIANGLES, 0, mesh.q.length / 3);
  }
  if (spin) { yaw += .004; redraw(); }
}

const built = new Map();
let current;
function openParts(root) {
  initViewer();
  if (current !== root) freeBuffers();
  current = root;
  if (!built.has(root)) built.set(root, buildParts(root));
  built.get(root)();
}
function buildParts(root) {
  const data = JSON.parse(root.dataset.parts), assembled = data.parts.filter(part => part.matrix);
  const tabs = [...(assembled.length > 1 ? [null] : []), ...data.parts];
  const tablist = el('div', 'tabs'), stage = el('div', 'stage'), article = root.closest('article'), info = article.querySelector('.part-info');
  const hint = el('span', 'hint', 'Drag to rotate · click, then scroll to zoom · double-click to reset');
  let selected = 0;
  const named = (tag, part) => {
    const node = el(tag);
    if (part && part.color) node.appendChild(el('i', 'sw')).style.background = part.color;
    const name = part ? part.id.replace(/-/g, ' ') : 'Assembled';
    node.append(name[0].toUpperCase() + name.slice(1));
    return node;
  };
  const show = async (index = selected) => {
    selected = index;
    buttons.forEach((button, i) => { button.setAttribute('aria-selected', i === index); button.tabIndex = i === index ? 0 : -1; });
    const part = tabs[index], shown = part ? [part] : assembled, facts = el('dl');
    const fact = (term, value) => { facts.append(el('dt', '', term), el('dd', '', value)); return facts.lastChild; };
    info.replaceChildren(named('h3', part), facts);
    const size = fact('Size', part ? mm(part.size) : '—'), pull = el('label', 'pull', 'Pull apart'), range = el('input');
    fact('Volume', cm3(shown.reduce((sum, p) => sum + p.volume, 0)));
    if (part) {
      const files = el('div', 'files');
      for (const [text, href, className] of [['STL', part.stl, 'btn'], ['STEP', part.step, 'btn'], ['Inspection views', part.views]]) if (href) files.appendChild(el('a', className, text)).href = fileUrl(href);
      info.append(files);
    } else {
      const list = el('ul');
      for (const p of data.parts) list.appendChild(named('li', p)).append(el('small', '', ' · ' + mm(p.size) + (p.matrix ? '' : ' · not in assembly')));
      range.type = 'range'; range.value = 0;
      range.oninput = () => pullApart(range.value / 100);
      pull.append(range); pull.hidden = true;
      info.append(pull, el('h3', '', 'Parts'), list);
    }
    stage.replaceChildren(el('p', 'note', 'Loading 3D…'));
    const meshes = gl ? await Promise.all(shown.map(loadMesh)) : [];
    if (selected !== index || current !== root) return;
    const scene = shown.flatMap((p, i) => meshes[i] ? [sceneItem(p, meshes[i], part ? null : p.matrix)] : []);
    if (scene.length < shown.length) {
      const image = el(data.image ? 'img' : 'p', 'note', data.image ? '' : 'No 3D preview');
      if (data.image) { image.src = fileUrl(data.image); image.alt = article.querySelector('h1').textContent + ' preview'; }
      stage.replaceChildren(image);
      return;
    }
    stage.replaceChildren(canvas, hint);
    const box = setScene(scene);
    if (!part) { size.textContent = mm(box); pull.hidden = false; }
  };
  const buttons = tabs.map((part, i) => {
    const button = named('button', part);
    button.type = 'button'; button.setAttribute('role', 'tab');
    button.onclick = () => show(i);
    return button;
  });
  tablist.setAttribute('role', 'tablist');
  tablist.onkeydown = e => {
    const step = {ArrowRight: 1, ArrowLeft: -1}[e.key];
    if (!step) return;
    show((selected + step + tabs.length) % tabs.length);
    buttons[selected].focus();
  };
  tablist.append(...buttons);
  tablist.hidden = tabs.length < 2;
  stage.setAttribute('role', 'tabpanel');
  info.hidden = false;
  root.append(tablist, stage);
  return show;
}
const token = document.querySelector('meta[name="workshop-token"]')?.content;
if (token) {
  const menu = el('div', 'menu'), dialog = el('dialog', 'move'), form = dialog.appendChild(el('form')), selected = new Set();
  const heading = form.appendChild(el('h2')), choice = form.appendChild(el('select')), actions = form.appendChild(el('div', 'actions'));
  const run = async calls => {
    for (const [method, path, body] of calls) {
      const response = await fetch(path, {method, headers: {'X-Workshop-Token': token, 'Content-Type': 'application/json'}, body: body && JSON.stringify(body)});
      if (!response.ok) { alert((await response.json()).error); break; }
    }
    location.reload();
  };
  const item = (text, action, className) => { menu.appendChild(el('button', className, text)).onclick = action; };
  const slug = key => key === '_ungrouped' ? null : key;
  const name = tile => tile.querySelector('strong').textContent;
  const select = (tile, on) => { tile.classList.toggle('selected', on); selected[on ? 'add' : 'delete'](tile); };
  const clear = () => { for (const tile of [...selected]) select(tile, false); };
  let anchor, moving;
  menu.setAttribute('role', 'menu');
  menu.tabIndex = -1;
  menu.hidden = true;
  choice.required = true;
  choice.setAttribute('aria-label', 'Target group');
  actions.appendChild(el('button', 'btn', 'Cancel')).onclick = () => dialog.close();
  actions.lastChild.type = 'button';
  actions.append(el('button', 'btn go', 'Move'));
  form.onsubmit = e => {
    e.preventDefault();
    dialog.close();
    run([['POST', '/api/move', {to: slug(choice.value), projects: moving}]]);
  };
  document.body.append(menu, dialog);
  const terminalPanel = title => { const panel = el('section', 'term-panel'); panel.append(el('h3', '', title), el('div')); return panel; };
  const creator = el('dialog', 'move'), fields = creator.appendChild(el('form')), failure = el('p', 'term-error');
  const field = (label, control) => { fields.appendChild(el('label', '', label)).append(control); return control; };
  fields.append(el('h2'), failure);
  const title = field('Name', el('input')), home = field('Group', el('select'));
  title.required = true;
  title.maxLength = 120;
  // The folder is named after the title, with a number added when that name is taken.
  const folderFor = kind => {
    const taken = kind === 'projects' ? [...articles].map(article => article.id.slice(7)) : chips.map(chip => chip.dataset.group);
    const base = title.value.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || kind.slice(0, -1);
    let name = base;
    for (let n = 2; taken.includes(name); n++) name = `${base}-${n}`;
    return name;
  };
  fields.appendChild(el('div', 'actions')).append(el('button', 'btn', 'Cancel'), el('button', 'btn go', 'Create'));
  fields.querySelector('.actions .btn').type = 'button';
  fields.querySelector('.actions .btn').onclick = () => creator.close();
  const create = kind => {
    fields.reset();
    fields.dataset.kind = kind;
    failure.textContent = '';
    fields.querySelector('h2').textContent = kind === 'projects' ? 'New project' : 'New group';
    home.parentNode.hidden = kind !== 'projects';
    home.replaceChildren(new Option('No group', ''), ...chips.filter(chip => slug(chip.dataset.group)).map(chip => new Option(chip.firstChild.data.trim(), chip.dataset.group)));
    creator.showModal();
  };
  const post = async (path, body) => {
    const response = await fetch(path, {method: 'POST', headers: {'X-Workshop-Token': token, 'Content-Type': 'application/json'}, body: JSON.stringify(body)});
    if (!response.ok) throw new Error((await response.json()).error);
    return response;
  };
  fields.onsubmit = async e => {
    e.preventDefault();
    const kind = fields.dataset.kind, name = folderFor(kind);
    try {
      await post('/api/' + kind, {slug: name, title: title.value});
      if (kind === 'projects' && home.value) await post('/api/move', {to: home.value, projects: [[name, null]]});
    } catch (error) { failure.textContent = error.message; return; }
    if (kind === 'projects') location.hash = `#/${home.value || '_ungrouped'}/${name}`;
    location.reload();
  };
  const tools = el('div', 'tools'), workshop = terminalPanel('Workshop terminal');
  tools.appendChild(el('button', 'btn', '＋ Project')).onclick = () => create('projects');
  for (const start of overview.querySelectorAll('.blank button')) start.onclick = () => create('projects');
  tools.appendChild(el('button', 'btn', '＋ Group')).onclick = () => create('groups');
  tools.appendChild(el('button', 'btn', 'Terminal')).onclick = () => {
    location.hash = '';
    workshop.hidden = !workshop.hidden;
    if (!workshop.hidden && !workshop.dataset.mounted) { workshop.dataset.mounted = true; mountTerminals(workshop.lastChild, null); }
  };
  // First launch (no printer.json yet) walks through three steps: logo, what the app does, the printer. Later the last step alone is Settings.
  const setup = el('dialog', 'move setup'), sheet = setup.appendChild(el('form')), intro = sheet.appendChild(el('div', 'intro')), about = sheet.appendChild(el('div', 'intro')), printerFields = sheet.appendChild(el('div'));
  const labelled = (parent, text, control) => { parent.appendChild(el('label', '', text)).append(control); return control; };
  const heading2 = sheet.appendChild(el('h2')), printerName = labelled(sheet, 'Printer', el('input')), pair = sheet.appendChild(el('div', 'pair'));
  const bed = labelled(pair, 'Max print volume', el('input')), nozzle = labelled(pair, 'Nozzle', el('input'));
  const notes = labelled(sheet, 'Other info', el('textarea'));
  const done = sheet.appendChild(el('div', 'actions')), later = done.appendChild(el('button', 'btn')), save = done.appendChild(el('button', 'btn go', 'Save'));
  printerName.placeholder = 'e.g. Prusa MK4S'; nozzle.placeholder = '0.4 mm'; bed.placeholder = '250 × 210 × 220 mm';
  notes.placeholder = 'Materials you print, tolerances that work for you, enclosure, multi-material unit…';
  later.type = 'button';
  sheet.append(el('p', 'aside', 'All of it is optional. Agents working on your projects read these details, and you can change them any time under Settings.'));
  sheet.lastChild.after(done);
  const back = el('button', 'btn', 'Back'), stepNote = el('small', 'steps', 'Step 3 of 3');
  back.type = 'button';
  done.prepend(stepNote, back);
  printerFields.append(heading2, printerName.parentNode, pair, notes.parentNode, done.previousSibling, done);
  const data = sheet.appendChild(el('div', 'data')), picker = el('input'), many = (list, word) => `${list.length} ${word}${list.length === 1 ? '' : 's'}`;
  data.append(el('h2', '', 'Your data'), el('p', 'aside', 'Export saves every project, group and setting as one ZIP. Import adds what is missing here and never overwrites: a project or group that already exists is skipped.'), el('div', 'actions'));
  data.lastChild.append(el('a', 'btn', 'Export everything (ZIP)'), el('button', 'btn', 'Import…'));
  data.querySelector('a').href = '/api/export?token=' + encodeURIComponent(token);
  data.querySelector('a').download = '';
  data.querySelector('button').type = 'button';
  data.querySelector('button').onclick = () => picker.click();
  picker.type = 'file'; picker.accept = '.zip'; picker.hidden = true;
  picker.onchange = async () => {
    const button = data.querySelector('button');
    button.disabled = true; button.textContent = 'Importing…';
    const response = await fetch('/api/import', {method: 'POST', headers: {'X-Workshop-Token': token, 'Content-Type': 'application/zip'}, body: picker.files[0]}), result = await response.json();
    button.disabled = false; button.textContent = 'Import…'; picker.value = '';
    if (!response.ok) return alert(result.error);
    const skipped = [...result.skipped_projects, ...result.skipped_groups];
    alert(`Imported ${many(result.projects, 'project')}, ${many(result.groups, 'group')} and ${result.files} other file${result.files === 1 ? '' : 's'}.` + (skipped.length || result.skipped_files ? ` Kept what was already here: ${[...skipped, ...(result.skipped_files ? [result.skipped_files + ' other file' + (result.skipped_files === 1 ? '' : 's')] : [])].join(', ')}.` : ''));
    location.reload();
  };
  data.append(picker);
  const step = (text, ...buttons) => { const row = el('div', 'actions'); row.append(el('small', 'steps', text), ...buttons); return row; };
  const button = (text, className, action) => { const b = el('button', className, text); b.type = 'button'; b.onclick = action; return b; };
  const show = shown => { for (const part of [intro, about, printerFields]) part.hidden = part !== shown; (shown === printerFields ? printerName : shown.querySelector('.go')).focus(); };
  const openSetup = (profile, first) => {
    back.hidden = stepNote.hidden = !first;
    data.hidden = versions.hidden = first;
    if (first) {
      const logo = el('div', 'logo'), svg = document.querySelector('.brand svg').cloneNode(true), list = el('ul');
      svg.setAttribute('viewBox', '0 0 100 100');
      svg.querySelector('.word').remove();
      svg.querySelector('.layers').removeAttribute('transform');
      for (const bar of svg.querySelectorAll('rect')) bar.style.animationDelay = (75 - bar.y.baseVal.value) * 11 + 'ms';
      logo.append(svg);
      intro.replaceChildren(logo, el('h2', '', 'Welcome to Partfolio'), el('p', '', 'A workshop for designing 3D-printable parts with a coding agent.'), step('Step 1 of 3', button('Get started', 'btn go', () => show(about))));
      for (const [icon, lead, rest] of [
        ['<path d="M4 5h16v11H9l-5 4z"/><path d="M8 9h8M8 12h5"/>', 'Describe a part.', ' Claude or Codex writes it as parametric CAD, in a terminal on the project page.'],
        ['<path d="M12 3l8 4.5v9L12 21l-8-4.5v-9z"/><path d="M8.5 12l2.5 2.5 4.5-5"/>', 'Every build is checked.', ' Partfolio validates the geometry, renders it and keeps each revision.'],
        ['<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>', 'It all stays with you.', ' Projects live in a plain folder on your machine.']]) {
        const item = list.appendChild(el('li')), picture = item.appendChild(el('span', 'icon'));
        picture.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${icon}</svg>`;
        item.appendChild(el('span')).append(el('b', '', lead), rest);
      }
      about.replaceChildren(el('h2', '', 'How it works'), list, step('Step 2 of 3', button('Back', 'btn', () => show(intro)), button('Continue', 'btn go', () => show(printerFields))));
      back.onclick = () => show(about);
    }
    heading2.textContent = first ? 'Your printer' : 'Printer';
    later.textContent = first ? 'Skip for now' : 'Cancel';
    save.textContent = first ? 'Save and start' : 'Save';
    printerName.value = profile.printer || ''; nozzle.value = profile.nozzle || ''; bed.value = profile.bed || ''; notes.value = profile.notes || '';
    later.onclick = () => { if (first) post('/api/printer', {}); setup.close(); };
    setup.showModal();
    show(first ? intro : printerFields);
  };
  sheet.onsubmit = async e => {
    e.preventDefault();
    try { await post('/api/printer', {printer: printerName.value, nozzle: nozzle.value, bed: bed.value, notes: notes.value}); } catch (error) { return alert(error.message); }
    setup.close();
  };
  const printerProfile = async () => (await (await fetch('/api/printer', {headers: {'X-Workshop-Token': token}})).json()).profile;
  tools.appendChild(el('button', 'btn', 'Settings')).onclick = async () => openSetup(await printerProfile() || {}, false);
  printerProfile().then(profile => profile || openSetup({}, true));
  document.body.append(setup);
  // Tell the person what is missing on this machine, with the command that fixes it.
  const notice = el('section', 'notice');
  const checkHealth = async () => {
    const problems = sessionStorage.hideNotice ? [] : (await (await fetch('/api/health', {headers: {'X-Workshop-Token': token}})).json()).problems;
    notice.replaceChildren(...problems.map(problem => {
      const row = el('p');
      row.append(el('b', '', problem.title), ' ' + problem.text + ' ');
      if (problem.command) row.append(el('code', '', problem.command));
      return row;
    }));
    notice.hidden = !problems.length;
    if (problems.length) {
      const actions = notice.appendChild(el('div', 'actions'));
      actions.appendChild(el('button', 'btn', 'Check again')).onclick = checkHealth;
      actions.appendChild(el('button', 'btn', 'Hide')).onclick = () => { sessionStorage.hideNotice = 1; notice.hidden = true; };
    }
  };
  notice.hidden = true;
  notice.setAttribute('role', 'status');
  document.querySelector('main').prepend(notice);
  checkHealth();
  // A newer release, with what changed, found by the server's daily look at GitHub.
  const news = el('section', 'notice news'), versions = el('label', 'check'), checking = versions.appendChild(el('input'));
  const updates = async () => (await fetch('/api/update', {headers: {'X-Workshop-Token': token}})).json();
  news.hidden = true;
  news.setAttribute('role', 'status');
  notice.after(news);
  checking.type = 'checkbox';
  versions.append(' Check for new versions once a day. This asks GitHub for the latest release and sends nothing about you.');
  checking.onchange = () => post('/api/update', {update_check: checking.checked});
  data.before(versions);
  updates().then(({update, enabled}) => {
    checking.checked = enabled;
    if (!update) return;
    const command = el('p'), actions = el('div', 'actions'), page = el('a', 'btn', 'Release page');
    news.appendChild(el('p')).append(el('b', '', `Partfolio ${update.latest} is available.`), ` You have ${update.current}.`);
    for (const section of update.notes) {
      const list = el('ul');
      if (update.notes.length > 1) news.append(el('h3', '', section.version));
      for (const line of section.lines) list.append(el('li', '', line));
      news.append(list);
    }
    command.append('Update with ', el('code', '', 'brew upgrade partfolio'), ' in a terminal, then quit and reopen Partfolio.');
    page.href = update.url; page.target = '_blank'; page.rel = 'noopener';
    actions.appendChild(el('button', 'btn', 'Later')).onclick = () => { post('/api/update', {dismissed: update.latest}); news.hidden = true; };
    actions.append(page);
    news.append(command, actions);
    news.hidden = false;
  });
  workshop.hidden = true;
  overview.prepend(workshop);
  document.querySelector('header').append(tools);
  document.body.append(creator);
  let projectTerminal;
  const openProject = () => setTimeout(() => {
    const article = [...articles].find(article => !article.hidden);
    projectTerminal?.dispose();
    projectTerminal = null;
    if (!article) return;
    const panel = article.querySelector('.term-panel') || article.appendChild(terminalPanel('Terminal'));
    projectTerminal = mountTerminals(panel.lastChild, article.id.slice(7));
  });
  addEventListener('hashchange', openProject);
  openProject();
  // Builds and reviews rewrite the generated page. Swap the changed projects in place so terminals and the 3D view survive.
  const shown = new Map([...articles].map(article => [article.id, article.innerHTML]));
  const shape = page => [...page.querySelectorAll('#overview .group')].map(section => section.id + section.querySelector('h2').textContent + [...section.querySelectorAll('.tile')].map(tile => tile.getAttribute('href'))).join();
  const layout = shape(document);
  let version = document.querySelector('meta[name="workshop-version"]').content;
  const refresh = async () => {
    const page = new DOMParser().parseFromString(await (await fetch('/')).text(), 'text/html');
    if (shape(page) !== layout) return location.reload();
    for (const next of page.querySelectorAll('#overview .tile')) for (const tile of document.querySelectorAll(`.tile[href="${next.getAttribute('href')}"]`)) {
      if (tile.innerHTML !== next.innerHTML) tile.innerHTML = next.innerHTML;
      tile.dataset.search = next.dataset.search;
    }
    for (const next of page.querySelectorAll('article')) {
      const article = byId(next.id), html = next.innerHTML;
      if (shown.get(next.id) === html) continue;
      shown.set(next.id, html);
      const tab = article.querySelector('[role=tab][aria-selected=true]')?.textContent;
      built.delete(article.querySelector('.parts'));
      for (const child of [...article.children]) if (!child.classList.contains('term-panel')) child.remove();
      article.prepend(...next.children);
      const parts = article.querySelector('.parts');
      if (article.hidden || !parts) continue;
      keepView = !!tab;
      openParts(parts);
      [...parts.querySelectorAll('[role=tab]')].find(button => button.textContent === tab && button.getAttribute('aria-selected') !== 'true')?.click();
    }
  };
  setInterval(async () => {
    if (document.hidden) return;
    const latest = (await (await fetch('/api/version', {headers: {'X-Workshop-Token': token}})).json()).version;
    if (latest === version) return;
    version = latest;
    refresh();
  }, 2000);
  addEventListener('click', () => menu.hidden = true);
  addEventListener('scroll', () => menu.hidden = true);
  addEventListener('keydown', e => {
    if (e.key !== 'Escape') return;
    if (menu.hidden) clear();
    menu.hidden = true;
  });
  overview.addEventListener('click', e => {
    const tile = e.target.closest('.tile');
    if (!tile || !(e.metaKey || e.ctrlKey || e.shiftKey)) return;
    e.preventDefault();
    const tiles = [...overview.querySelectorAll('.tile:not([hidden])')], from = tiles.indexOf(anchor), to = tiles.indexOf(tile);
    if (e.shiftKey && from >= 0) for (const between of tiles.slice(Math.min(from, to), Math.max(from, to) + 1)) select(between, true);
    else { select(tile, !selected.has(tile)); anchor = tile; }
  });
  addEventListener('contextmenu', e => {
    const tile = e.target.closest('.tile'), head = e.target.closest('.group-head');
    const group = head ? head.parentNode.id.slice(6) : e.target.closest('.chip')?.dataset.group;
    menu.replaceChildren();
    if (tile) {
      if (!selected.has(tile)) clear();
      const tiles = selected.size ? [...selected].filter(chosen => !chosen.hidden) : [tile];
      const pairs = tiles.map(chosen => chosen.hash.split('/').slice(1)), projects = [...new Set(pairs.map(pair => pair[1]))];
      const many = projects.length > 1, label = many ? projects.length + ' projects' : name(tile);
      if (many) menu.append(el('small', '', label + ' selected'));
      item('Move to group…', () => {
        moving = pairs.map(([from, project]) => [project, slug(from)]);
        heading.textContent = 'Move ' + label;
        choice.replaceChildren(new Option('Choose a group…', '', true, true), ...chips.filter(chip => pairs.some(pair => pair[0] !== chip.dataset.group)).map(chip => new Option(slug(chip.dataset.group) ? chip.firstChild.data.trim() : 'No group', chip.dataset.group)));
        if (!choice.querySelector('[value=_ungrouped]') && pairs.some(pair => slug(pair[0]))) choice.add(new Option('No group', '_ungrouped'));
        choice.options[0].disabled = true;
        dialog.showModal();
      });
      menu.append(el('hr'));
      item(many ? `Delete ${label}…` : 'Delete project…', () => confirm(`Permanently delete ${many ? label + ' (' + tiles.map(name).join(', ') + ')' : 'this project'}, including source, revisions, previews and local conversation history? ${many ? 'They' : 'It'} will be unlinked from every group. Existing group export bundles are kept.`) && run(projects.map(project => ['DELETE', '/api/projects/' + project])), 'danger');
    } else if (slug(group)) {
      item('Download group STLs (ZIP)', async () => {
        try {
          const link = el('a');
          link.href = URL.createObjectURL(await (await post(`/api/groups/${group}/download`, {})).blob());
          link.download = group + '-stls.zip';
          link.click();
          setTimeout(() => URL.revokeObjectURL(link.href), 60000);
        } catch (error) { alert(error.message); }
      });
      menu.append(el('hr'));
      item('Delete group…', () => confirm('Permanently delete this group, its notes, build records and exported bundles? Its member projects will be kept.') && run([['DELETE', '/api/groups/' + group]]), 'danger');
    } else return;
    e.preventDefault();
    menu.hidden = false;
    menu.style.left = Math.max(8, Math.min(e.clientX, innerWidth - menu.offsetWidth - 8)) + 'px';
    menu.style.top = Math.max(8, Math.min(e.clientY, innerHeight - menu.offsetHeight - 8)) + 'px';
    menu.focus();
  });
}
window.addEventListener('hashchange', navigate);
for (const chip of chips) chip.onclick = () => { chip.setAttribute('aria-pressed', !pressed(chip)); filter(); };
filter();
navigate();
