'use strict';
const $ = (s, el = document) => el.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
const ICON = { gear: 'M12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6ZM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1', x: 'M6 6l12 12M18 6 6 18', back: 'M15 5l-7 7 7 7' };
const icon = n => `<svg class="i" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON[n]}"/></svg>`;
const COLOR = ['#50d7ff', '#b79bff', '#7dffc0', '#ffb36b', '#ff9ccf', '#9fd0ff', '#e3f08a'];
const BADGE = { propose: ['Proposes', 'live still'], agree: ['Agrees', 'ok'], object: ['Objects', 'bad'], act: ['Runs it', 'live still'] };
const STATE = { blocked: ['Blocked', 'bad'], waiting: ['Talking', ''], ready: ['Needs your go-ahead', 'live'], running: ['Running', 'live'], agreed: ['Agreed', 'ok'], done: ['Done', 'ok'], failed: ["Didn't work", 'bad'] };
const VOICE = { agree: ['agrees', 'ok'], object: ['objects', 'bad'], waiting: ["hasn't answered", 'off'], settled: ['overruled by you', 'warn'] };

let R = null, T = null, open = null, fresh = false, S = null, found = null, drafts = null, last = '';

// ---- talking to the server ----
async function ask(path, body) {
  const r = await fetch('api/' + path, body ? { method: 'POST', headers: { 'X-Spark': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(body) } : {});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error);
  return j;
}
let hush;
function toast(t) { const el = $('#toast'); el.textContent = t[0].toUpperCase() + t.slice(1); el.classList.add('on'); clearTimeout(hush); hush = setTimeout(() => el.classList.remove('on'), 5000); }
const tried = fn => async (...a) => { try { return await fn(...a); } catch (e) { toast(e instanceof TypeError ? "Can't reach Spark Room on your computer" : e.message); } };
function listen() {
  const es = new EventSource('api/events');
  es.onmessage = e => { const first = !R; R = JSON.parse(e.data); $('#lost').hidden = true; if (first) return arrive(); if (open === null && !fresh && !phone()) pick(); draw(); load(); };
  es.onerror = () => { $('#lost').hidden = false; if (es.readyState === 2) setTimeout(listen, 3000); };
}
const phone = () => matchMedia('(max-width: 760px)').matches;
function pick() { const t = R.threads.find(t => t.open) || R.threads[0]; if (t) open = t.id; }
let loading = false, again = false;
async function load() {                                      // the open thread; if news arrives while loading, once more after that
  if (open === null || S) return;
  if (loading) { again = true; return; }
  loading = true;
  try { do { again = false; const id = open; const t = await ask('thread?id=' + id); if (id === open) T = t; else again = open !== null; draw(); } while (again); } catch { }
  loading = false;
}
function show(id, how) { open = id; fresh = id === null; T = null; last = ''; mark(how); draw(); load(); if (fresh) $('#text').focus(); }
// every thread has its own address, so Back, a refresh and a shared link work. Only its number is in there, never its words
function mark(how = 'pushState') { const a = S ? '#setup' : open !== null ? '#' + open : fresh ? '#new' : ''; if (a !== location.hash) history[how](null, '', a || location.pathname); }
const arrive = tried(async () => {
  const h = location.hash.slice(1), t = R.threads.find(t => String(t.id) === h);
  if (S && h === 'setup') return;
  S = T = null; open = t ? t.id : null; fresh = h === 'new'; last = '';
  if (open === null && !fresh && !phone()) pick();
  draw(); load();
  if (h === 'setup') await setup();
});
addEventListener('popstate', () => { if (R) arrive(); });

// ---- drawing ----
const color = n => n === 'You' ? '#f3f8fb' : n === 'Keeper' ? '#ffc86e' : n === 'Room' ? '#8fa7b5' : COLOR[Math.max(0, R.agents.findIndex(a => a.name === n)) % COLOR.length];
function when(at) {
  const s = Date.now() / 1000 - at, d = new Date(at * 1000);
  return s < 60 ? 'now' : s < 3600 ? Math.floor(s / 60) + ' min ago' : d.toDateString() === new Date().toDateString() ? d.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : d.toLocaleDateString([], { month: 'short', day: 'numeric' });
}
const pill = ([word, kind]) => `<span class="pill ${kind.replace('still', '')}">${esc(word)}</span>`;
function put(el, html) { if (el.html !== html) { el.html = html; el.innerHTML = html; return true; } }
function draw() {
  if (!R) return;
  const k = R.keeper, down = k.services.filter(s => s.state === 'down').length, cloud = R.agents.filter(a => a.cloud), stuck = R.agents.filter(a => a.trouble);
  $('#sum').textContent = stuck.length ? `${stuck[0].name}: ${stuck[0].trouble}` : R.agents.length ? R.agents.map(a => a.name).join(', ') : 'No agents yet';
  const w = $('#where'); w.hidden = false; w.className = 'pill' + (cloud.length ? ' warn' : ''); w.textContent = R.demo ? 'Demo' : cloud.length ? 'Uses the cloud: ' + cloud.map(a => a.name).join(', ') : 'Stays at home';
  const one = (word, kind, tip) => `<span class="pill ${kind}" title="${esc(tip)}">${esc(word)}</span>`;
  put($('#health'), k.services.map(s => one(s.name + (s.state === 'down' ? ' is down' : s.state === 'off' ? ' is off' : ''), { up: 'ok', down: 'bad' }[s.state] || 'off', s.where)).join('')
    + (k.disk.free_gb !== undefined ? one(`${k.disk.free_gb} GB free`, k.disk.state === 'low' ? 'bad' : 'ok', `Disk, ${k.disk.total_gb} GB in all`) : '')
    + (k.memory.free !== undefined ? one(`Memory ${k.memory.free}% free`, k.memory.state === 'low' ? 'bad' : 'ok', 'Memory') : ''));
  document.title = down ? `(${down} down) Spark Room` : 'Spark Room';
  $('#main').className = open !== null || fresh ? 'one' : '';
  $('#list').hidden = $('#talk').hidden = !!S; $('#set').hidden = !S;
  if (S) return;
  put($('#list'), `<button data-new>New thread</button>` + R.threads.map(t => `<button class="th${t.open ? '' : ' closed'}" data-open="${t.id}" aria-current="${t.id === open}"><b>${esc(t.title)}</b><span class="row">${t.busy ? pill([t.busy + ' is thinking', '']) : t.state && (t.open || t.state !== 'blocked') ? pill(STATE[t.state]) : ''}<span class="grow"></span>${when(t.moved)}</span></button>`).join(''));
  const t = T && T.id === open ? T : null, s = t && t.stand;
  put($('#head'), (open !== null || fresh ? `<button class="round back" data-back aria-label="All threads">${icon('back')}</button>` : '') + (t ? `<div class="grow"><h2>${esc(t.title)}</h2><p>Started by ${esc(t.by)}</p></div><button data-close="${t.open ? 0 : 1}">${t.open ? 'Close' : 'Open again'}</button>` : '<div class="grow"><h2>New thread</h2></div>'));
  const box = $('#msgs'), low = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  const html = t ? t.messages.map(message).join('') + (t.busy ? `<p class="think">${esc(t.busy)} is thinking</p>` : '') : open === null ? welcome() : '';
  const follow = put(box, html) && last !== open || low;
  const st = $('#stand'), live = s && t.open && !['done', 'failed'].includes(s.state);
  st.className = live ? s.state : '';
  put(st, live ? stand(s) : '');
  if (follow) { box.scrollTop = box.scrollHeight; if (t) last = open; }          // last, because the panel below takes room from the messages
}
function welcome() {
  if (!R.agents.length) return `<div class="empty"><h2>No agents yet</h2><p>Connect a model that runs on your own computer. The Keeper already watches your disk and memory.</p><button class="primary" data-setup>Set up</button></div>`;
  return `<div class="empty"><h2>What's going on?</h2><p>Write a message. ${esc(R.agents.map(a => a.name).join(', '))} will look at it together. Nothing runs while one of them objects.</p></div>`;
}
function message(m) {
  const p = m.role === 'propose' && m.action, badge = m.role === 'result' ? (m.ok ? ['Worked', 'ok'] : ["Didn't work", 'bad']) : m.settles ? ['Overrules', 'warn'] : BADGE[m.role];
  return `<article class="m" style="--c:${color(m.by)}" data-role="${m.role}"><span class="face" aria-hidden="true">${esc(m.by[0].toUpperCase())}</span><div><div class="who"><b>${esc(m.by)}</b>${badge ? pill(badge) : ''}<span>${when(m.at)}</span></div><div class="txt">${esc(m.text)}</div>${p ? `<span class="what">${esc(m.action.replace(/-/g, ' '))}${m.risky ? '<span class="risky">risky</span>' : ''}</span>` : ''}</div></article>`;
}
function stand(s) {
  return `<div class="row"><div class="grow"><h3>${esc(s.runs || s.text)}${s.risky ? ' <span class="risky">· risky</span>' : ''}</h3><p>${esc(s.why)}</p>${s.command ? `<code>${esc(s.command)}</code>` : ''}</div>${s.runs ? `<button class="primary" data-go="${s.id}" ${s.state === 'ready' ? '' : 'disabled'}>Go ahead</button>` : ''}</div>
<div class="voices">${s.voices.map(v => `<span class="pill ${VOICE[v.is][1]}" data-voice="${v.is}">${esc(v.by)} ${VOICE[v.is][0]}</span>`).join('')}</div>
${s.objections.map(o => `<div class="against"><span class="grow"><b>${esc(o.by)}:</b> ${esc(o.text)}</span><button class="danger" data-settle="${o.id}">Overrule</button></div>`).join('')}`;
}

// ---- setup ----
async function setup() { S = await ask('setup'); drafts = { agents: S.agents.map(a => ({ ...a, was: a.name })), also: S.also.map(a => ({ ...a })), on: new Set(S.modules.filter(m => m.on || S.first && m.up).map(m => m.port)), disk: S.disk_free_gb }; mark(); drawSetup(); find(''); }
const find = tried(async url => { if (!url) found = null; const got = (await ask('setup/find', { url })).found; found = [...(found || []).filter(f => !got.some(g => g.url === f.url)), ...got]; if (S) drawSetup(); });
function drawSetup() {
  draw();
  const list = (found || []).flatMap(f => f.models.map(m => ({ v: f.url + ' ' + m, t: `${m} (${f.name})` })));
  const models = a => { const v = a.url + ' ' + a.model, all = !a.url || list.some(o => o.v === v) ? list : [{ v, t: a.model }, ...list]; return `<select data-f="model"><option value="">Pick a model</option>${all.map(o => `<option value="${esc(o.v)}" ${o.v === v ? 'selected' : ''}>${esc(o.t)}</option>`).join('')}</select>`; };
  const at = document.activeElement, row = at && at.closest('.agent'), spot = !at || !$('#set').contains(at) ? '' : at.id ? '#' + at.id : row && at.dataset.f ? `.agent[data-i="${row.dataset.i}"] [data-f=${at.dataset.f}]` : '';
  const typed = ['#url', '#wname', '#wwhere'].map(s => [s, $(s) ? $(s).value : '']), caret = spot && at.selectionStart;
  if (put($('#set'), `<div class="cards">
<div class="glass"><div class="row"><h2 class="grow">Agents</h2><span class="pill ${list.length ? 'ok' : 'off'}">${found === null ? 'Looking for models' : list.length ? `${list.length} model${list.length === 1 ? '' : 's'} found` : 'No model found'}</span></div>
<p>Each agent is a model on your own computer with a job. Two agents with different jobs catch more than one. They can share a model.</p>
${drafts.agents.map((a, i) => a.cloud ? `<div class="agent" data-i="${i}"><div class="row"><b class="grow">${esc(a.name)}</b><span class="pill warn">Cloud</span><button class="round" data-less="${i}" aria-label="Remove ${esc(a.name)}">${icon('x')}</button></div><small>Sends what is on the board to ${esc(a.url)}. Set in room.yaml.</small></div>` : `<div class="agent" data-i="${i}"><div class="two"><label>Name<input data-f="name" value="${esc(a.name)}"></label><label>Model${models(a)}</label></div><label>Its job<input data-f="brief" value="${esc(a.brief)}"></label><div class="row"><span class="grow"></span><button data-less="${i}">Remove</button></div></div>`).join('')}
<div class="row"><button data-more>Add an agent</button></div>
<label>Models on another computer at home<span class="row"><input id="url" placeholder="http://192.168.1.50:11434"><button data-find>Look</button></span></label>
${found && !list.length ? '<p>Nothing answers on this computer. <a href="https://ollama.com" target="_blank" rel="noreferrer">Ollama</a> is the easiest way to run a model: install it, get a model, then press Look again.</p><button data-find-here>Look again</button>' : ''}</div>
<div class="glass"><h2>Keeper</h2><p>Keeps looking and writes to the board when something stops answering. It never restarts or changes anything.</p>
${S.modules.map(m => `<div class="watch"><span class="dot ${m.up ? 'up' : ''}"></span><span class="grow">${esc(m.name)} <small>port ${m.port}${m.up ? ', answers now' : ''}</small></span><button class="toggle" role="switch" aria-label="Watch ${esc(m.name)}" aria-checked="${drafts.on.has(m.port)}" data-watch="${m.port}"></button></div>`).join('')}
${drafts.also.map((w, i) => `<div class="watch"><span class="grow">${esc(w.name)} <small>${esc(w.where || 'port ' + w.port)}</small></span><button data-drop="${i}">Remove</button></div>`).join('')}
<div class="two"><label>Something else<input id="wname" placeholder="Frigate"></label><label>Its address<span class="row"><input id="wwhere" placeholder="192.168.1.50:5000"><button data-add>Add</button></span></label></div>
<label>Speak up when less than this is free on the disk (GB)<input id="disk" type="number" min="0" value="${esc(drafts.disk)}"></label></div>
<div class="glass"><h2>What the Room may run</h2><p>Only commands you put in <b>${esc(S.file)}</b> yourself. Neither this page nor an agent can add or change one.</p>
${S.actions.length ? S.actions.map(a => `<div class="watch"><span class="grow">${esc(a.name)}${a.command ? `<br><small>${esc(a.command)}</small>` : ''}</span><span class="pill ${a.risky ? 'warn' : 'off'}">${a.risky ? 'Asks you' : 'Runs when all agree'}</span></div>`).join('') : '<p>None yet, so agents can only talk. An example:</p>'}
${S.actions.length ? '' : '<pre>actions:\n  - name: "Restart the printer app"\n    run: ["systemctl", "--user", "restart", "spark-printer"]\n    risky: true</pre>'}</div>
</div><div class="savebar"><button data-done>Back</button>${R.demo ? '<button class="primary" disabled>The demo saves nothing</button>' : '<button class="primary" data-save>Save</button>'}</div>`)) {
    for (const [s, v] of typed) $(s).value = v;              // news from the search must not wipe what you are typing
    if (spot && $(spot)) { $(spot).focus(); if (typeof caret === 'number') $(spot).setSelectionRange(caret, caret); }
  }
}
const save = tried(async () => {
  const watch = [...S.modules.filter(m => drafts.on.has(m.port)).map(m => ({ name: m.name, port: m.port })), ...drafts.also];
  await ask('setup/save', { agents: drafts.agents, watch, disk_free_gb: drafts.disk === '' ? null : Number(drafts.disk) });
  S = null; mark(); toast('Saved'); draw(); load();
});

// ---- what you press ----
function reason(id) {
  const o = T.stand.objections.find(o => o.id === id), box = $('#box');
  box.innerHTML = `<form method="dialog"><h2>Overrule ${esc(o.by)}?</h2><p class="dim">${esc(o.text)}</p><input id="why" aria-label="Your reason" placeholder="Your reason. It stays on the board"><div class="row"><button value="">Cancel</button><button class="danger" value="yes">Overrule</button></div></form>`;
  box.onclose = tried(async () => { if (box.returnValue === 'yes') await ask('settle', { objection: id, text: $('#why').value }); });
  box.returnValue = ''; box.showModal(); $('#why').focus();
}
addEventListener('click', tried(async e => {
  const b = e.target.closest('button'), d = b && b.dataset;
  if (!b) return;
  if (b.id === 'setup' || 'setup' in d) return S ? (S = null, mark(), draw(), load()) : setup();
  if ('open' in d) return show(+d.open);
  if ('new' in d) return show(null);
  if ('back' in d) { open = null; fresh = false; T = null; mark(); return draw(); }
  if ('close' in d) return ask('open', { thread: open, open: d.close === '1' });
  if ('go' in d) { b.disabled = true; return ask('go', { proposal: +d.go }).catch(err => { $('#stand').html = ''; draw(); throw err; }); }
  if ('settle' in d) return reason(+d.settle);
  if (!S) return;
  if ('done' in d) { S = null; mark(); draw(); return load(); }
  if ('save' in d) return save();
  if ('watch' in d) { const p = +d.watch; drafts.on.has(p) ? drafts.on.delete(p) : drafts.on.add(p); }
  if ('drop' in d) drafts.also.splice(+d.drop, 1);
  if ('less' in d) drafts.agents.splice(+d.less, 1);
  if ('more' in d) { const n = drafts.agents.length, f = (found || [])[0]; drafts.agents.push({ name: ['Scout', 'Guard', 'Helper'].find(x => !drafts.agents.some(a => a.name === x)) || 'Agent ' + (n + 1), url: f ? f.url : '', model: f ? f.models[0] : '', brief: S.jobs[n % S.jobs.length] }); }
  if ('add' in d) { const name = $('#wname').value.trim(), where = $('#wwhere').value.trim().replace(/^https?:\/\//, '').replace(/\/$/, ''); if (!name || !where) return toast('It needs a name and an address'); drafts.also.push({ name, where }); $('#wname').value = $('#wwhere').value = ''; }
  if ('find' in d) return find($('#url').value.trim());
  if ('findHere' in d) return find('');
  drawSetup();
}));
addEventListener('input', e => {
  if (!S) return;
  if (e.target.id === 'disk') drafts.disk = e.target.value;
  const row = e.target.closest('.agent'), f = e.target.dataset.f;
  if (!row || !f) return;
  const a = drafts.agents[+row.dataset.i];
  if (f === 'model') { const i = e.target.value.indexOf(' '); a.url = e.target.value.slice(0, Math.max(0, i)); a.model = e.target.value.slice(i + 1); } else a[f] = e.target.value;
});
$('#write').addEventListener('submit', tried(async e => {
  e.preventDefault();
  const text = $('#text').value; if (!text.trim()) return;
  $('#text').value = '';
  try { const { thread } = await ask('say', { thread: open, text }); if (open === null) show(thread, 'replaceState'); } catch (err) { $('#text').value = text; throw err; }
}));
$('#setup').innerHTML = icon('gear');
setInterval(draw, 30000);                                    // "3 min ago" moves on by itself
listen();
