'use strict';

const $ = id => document.getElementById(id);
const menu = {home: 'Übersicht', jobs: 'Aufträge', filters: 'Filter', origins: 'Quellen', clean: 'Cleanup', settings: 'Einstellungen'};
const pages = {...menu, detail: 'Auftragsdetails', test: 'Release prüfen'};
const services = {sonarr: 'Sonarr', radarr: 'Radarr'};
const sourceGroups = {torrent: 'Torrent', usenet: 'Usenet', blackhole: 'Blackhole', unknown: 'Unbekannt'};
const sourceKinds = {client: 'Client-Name', type: 'Client-Typ', group: 'Quellgruppe'};
const unassigned = 'Ohne Zuordnung';
const statuses = {
  error: ['Fehler', 'danger'], blocked: ['Blockiert', 'warn'], waiting: ['Wartend', 'warn'],
  pending: ['Offen', 'warn'], ready: ['Bereit', 'ok'], tested: ['Geprüft', 'ok'],
  queued: ['Übergeben', 'on'], transit: ['Im Transit', 'on'], ignored: ['Ignoriert', ''],
  absent: ['Kein Transit', ''], unverified: ['Nicht prüfbar', 'warn'], superseded: ['Abgelöst', ''],
  cleaned: ['Bereinigt', 'ok'], duplicate: ['Duplikat', ''], skipped: ['Übersprungen', '']
};
const modes = {off: 'Aus', manual: 'Manuell', auto: 'Automatisch'};
const shortTime = new Intl.DateTimeFormat('de-DE', {timeStyle: 'short'});
const longTime = new Intl.DateTimeFormat('de-DE', {dateStyle: 'medium', timeStyle: 'short'});
const decimal = new Intl.NumberFormat('de-DE', {maximumFractionDigits: 1});
const systemDark = window.matchMedia('(prefers-color-scheme: dark)');
const tableFilter = {query: '', source: '', service: '', status: '', offset: 0};
const pageSize = 25;
let page = 'home';
let previous = 'home';
let data;
let jobs = [];
let selected;
let activeSource = '';
let app = 'sonarr';
let filterTab = 'tags';
let testName = '';
let busy = false;
let lastRead;
let expanded = false;
let refreshTimer;
let refreshRequest;
const pollInterval = 3000;
const fullInterval = 60000;

try {
  const theme = localStorage.getItem('arrporter-theme');
  if (['light', 'dark'].includes(theme)) document.documentElement.dataset.theme = theme;
} catch { /* Local storage may be disabled. */ }

// Treat all values received from ArrPorter as text, including release and filter names.
function node(tag, className, ...children) {
  const item = document.createElement(tag);
  if (className) item.className = className;
  for (const child of children) if (child != null) item.append(child);
  return item;
}

const div = (cls, ...children) => node('div', cls, ...children);
const span = (cls, ...children) => node('span', cls, ...children);
const note = text => node('p', 'ap-small', text);
const heading = (title, extra) => div('sectionbar', node('h2', '', title), extra);

function icon(key, service = false) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', service ? 'service-icon' : 'ico');
  svg.setAttribute('viewBox', '0 0 24 24');
  const use = document.createElementNS(svg.namespaceURI, 'use');
  use.setAttribute('href', '#i-' + key);
  svg.append(use);
  return svg;
}

function button(label, fn, cls = 'action', symbol) {
  const item = node('button', cls, symbol ? icon(symbol) : null, label);
  item.type = 'button';
  item.onclick = fn;
  return item;
}

function iconButton(label, symbol, fn) {
  const item = button('', fn, 'icon-btn', symbol);
  item.title = label;
  item.setAttribute('aria-label', label);
  return item;
}

function notice(text, type = '') {
  return div('notice ' + type, icon(type === 'block' ? 'fail' : type ? 'pending' : 'ok'), span('ap-grow', text));
}

function feedback(message, error = false) {
  $('feedback').replaceChildren();
  if (!message) return;
  const item = notice(message, error ? 'block' : busy ? 'info' : '');
  if (!busy) item.append(iconButton('Meldung schließen', 'x', () => item.remove()));
  $('feedback').append(item);
}

function choose(options, current, onPick, cls = 'seg', disabled = false) {
  const control = div(cls);
  for (const [key, name] of Object.entries(options)) {
    const item = button(name, () => onPick(key), '');
    item.setAttribute('aria-pressed', String(current === key));
    item.disabled = disabled || key === current;
    control.append(item);
  }
  return control;
}

function setting(title, description, item) {
  return div('pref', div('ap-grow', node('h3', '', title), description ? note(description) : null), item);
}

function timestamp(iso, compact = false) {
  if (!Number.isFinite(Date.parse(iso))) return '—';
  const date = new Date(iso);
  if (!compact) return longTime.format(date);
  return date.toDateString() === new Date().toDateString() ? shortTime.format(date)
    : date.toLocaleDateString('de-DE', {day: '2-digit', month: '2-digit'});
}

function bytes(value) {
  if (!Number.isFinite(value)) return ['—', ''];
  const unit = Math.min(4, Math.max(0, Math.floor(Math.log(Math.max(1, value)) / Math.log(1024))));
  return [decimal.format(value / 1024 ** unit), ['B', 'KiB', 'MiB', 'GiB', 'TiB'][unit]];
}

const count = (n, singular, plural) => n + ' ' + (n === 1 ? singular : plural);
const duration = seconds => seconds % 60 === 0 ? seconds / 60 + ' Min.' : seconds + ' Sek.';
const brand = () => {
  const logo = node('img');
  logo.src = '/arrporter-logo.png';
  logo.alt = 'ArrPorter';
  return button(logo, () => go('home'), 'brand');
};

function go(next, options = {}) {
  if (busy) return;
  const returning = page !== 'home' && next === 'home';
  if (next !== 'home') stopRefresh();
  if (next === 'detail' || next === 'test') previous = page;
  if (next === 'jobs' && !options.back) {
    Object.assign(tableFilter, {query: '', status: '', source: '', service: '', offset: 0}, options);
  }
  if (next === 'home' && !options.back) activeSource = '';
  if (next === 'test') testName = options.name || '';
  page = next;
  expanded = false;
  feedback('');
  render();
  window.scrollTo(0, 0);
  if (returning) refreshHome(true);
}

function navigation() {
  const current = page === 'detail' ? 'jobs' : page === 'test' ? 'filters' : page;
  function link(key) {
    const item = button(menu[key], () => go(key), '', key);
    if (key === current) item.setAttribute('aria-current', 'page');
    return item;
  }
  function themeToggle() {
    const dark = (document.documentElement.dataset.theme || (systemDark.matches ? 'dark' : 'light')) === 'dark';
    return iconButton(dark ? 'Helles Design' : 'Dunkles Design', dark ? 'sun' : 'moon', () => {
      const value = dark ? 'light' : 'dark';
      document.documentElement.dataset.theme = value;
      try { localStorage.setItem('arrporter-theme', value); } catch { /* Optional. */ }
      navigation();
    });
  }
  function reload() {
    const item = iconButton('Anzeige aktualisieren', 'rotate', () => update());
    item.classList.add('reload');
    return item;
  }
  const mainLinks = node('nav', 'railnav', ...Object.keys(menu).slice(0, -1).map(link));
  mainLinks.setAttribute('aria-label', 'Hauptmenü');
  const serviceList = div('services', span('ap-tiny', 'Dienste'));
  for (const [id, label] of Object.entries(services)) {
    const service = data?.activity?.services?.[id];
    const item = button(label, () => go('jobs', {service: id}), 'srv');
    item.prepend(icon(label, true));
    const status = service?.available ? 'Auftragsdaten verfügbar' : 'Keine Auftragsdaten verfügbar';
    item.title = label + ' · ' + status;
    const dot = span('orb' + (service?.available ? ' available' : ''));
    dot.setAttribute('role', 'img');
    dot.setAttribute('aria-label', status);
    item.append(dot);
    serviceList.append(item);
  }
  const version = data?.version ? 'v' + data.version : '';
  function repository() {
    const link = node('a', 'version repo', icon('github'), span('', version || 'GitHub'));
    link.href = 'https://github.com/Xelator23/ArrPorter';
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.title = 'ArrPorter auf GitHub öffnen';
    link.setAttribute('aria-label', 'ArrPorter ' + version + ' auf GitHub öffnen (neuer Tab)');
    return link;
  }
  $('sidebar').replaceChildren(brand(), mainLinks, serviceList, div('side-end', div('railnav', link('settings')),
    repository()));
  const hamburger = iconButton('Menü', expanded ? 'x' : 'menu', () => {
    expanded = !expanded;
    navigation();
  });
  hamburger.setAttribute('aria-controls', 'menu');
  hamburger.setAttribute('aria-expanded', String(expanded));
  $('menu').hidden = !expanded;
  $('menu').replaceChildren(...Object.keys(menu).map(link), repository());
  $('compact').replaceChildren(div('ap-flex', brand(), span('version', version)), div('ap-flex', reload(), themeToggle(), hamburger));

  const title = div('ap-flex', !Object.hasOwn(menu, page)
    ? iconButton('Zurück', 'back', () => go(previous, {back: true})) : null, node('h1', '', pages[page]));
  const tools = div('ap-flex', lastRead ? span('last-read', 'Stand ' + shortTime.format(lastRead)) : null, reload(), themeToggle());
  if (data && ['home', 'filters'].includes(page)) {
    tools.append(button('Release prüfen', () => go('test'), 'action', 'test'));
  }
  if (data && page === 'jobs') {
    const scan = button('Aufträge suchen', () => update({action: 'refresh'}), 'action', 'test');
    scan.disabled = inactive();
    scan.title = 'Offene Sonarr-Staffeln neu prüfen';
    tools.append(scan);
  }
  $('header').replaceChildren(title, tools);
  document.title = pages[page] + ' · ArrPorter';
}

function mergedJobs() {
  const all = new Map();
  for (const item of data.activity?.jobs || []) {
    if (Object.hasOwn(services, item.service)) all.set(item.service + '/' + item.job, item);
  }
  for (const report of data.jobs || []) {
    const key = 'sonarr/' + report.job;
    const existing = all.get(key);
    // A previous log error may still have an actionable recovery report.
    const resolved = ['cleaned', 'duplicate', 'transit', 'absent', 'unverified', 'superseded'].includes(existing?.status)
      || (existing?.status === 'error' && report.status === 'queued');
    const row = {...existing, ...report, service: 'sonarr', recovery: !resolved};
    if (resolved) Object.assign(row, existing, {message: existing.message});
    all.set(key, row);
  }
  return Array.from(all.values()).sort((a, b) => (Date.parse(b.updatedAt) || 0) - (Date.parse(a.updatedAt) || 0));
}

function badge(job) {
  const [label, tone] = Object.hasOwn(statuses, job.status) ? statuses[job.status] : ['Unbekannt', ''];
  const item = span('status', icon({danger: 'fail', warn: 'fail', ok: 'ok'}[tone] || 'pending'), label);
  item.dataset.tone = tone;
  return item;
}

function origin(job) {
  return sourceRule(job)?.name || unassigned;
}

function sourceRule(job) {
  const items = data.sources?.items || [];
  if (Number.isInteger(job.sourceIndex)) return items[job.sourceIndex];
  // Recovery reports without an activity record have no download metadata.
  return items.find(item => item.kind === 'group' && item.match === 'unknown');
}

function sourceIcon(rule) {
  if (!rule) return 'source3';
  return rule.kind === 'group' ? 'source' + Object.keys(sourceGroups).indexOf(rule.match)
    : rule.kind === 'type' ? 'settings' : 'origins';
}

function visibleSources() {
  const counts = new Map((data.sources?.items || []).map(rule => [rule.name, {rule, name: rule.name, total: 0}]));
  for (const job of jobs) {
    const name = origin(job);
    if (!counts.has(name)) counts.set(name, {name, total: 0});
    counts.get(name).total++;
  }
  return Array.from(counts.values());
}

function title(job) {
  const name = job.title || job.release;
  if (job.service !== 'radarr') return name || 'Auftrag';
  if (!name || (name === 'Film' && !job.release && !job.year)) {
    return 'Titel unbekannt · ' + job.job.slice(0, 12);
  }
  const year = Number.isInteger(job.year) ? ' (' + job.year + ')' : '';
  return name.endsWith(year) ? name : name + year;
}

function season(job) {
  return Number.isInteger(job.season) ? 'Staffel ' + job.season : '';
}

function jobRow(job) {
  const service = services[job.service];
  const clientHint = job.source === 'Blackhole' && job.client && sourceRule(job)?.kind !== 'client'
    && origin(job).toLowerCase() !== job.client.toLowerCase() ? job.client : '';
  const art = span('poster h' + ((parseInt(job.job.slice(0, 4), 16) || 0) % 6), icon(job.service === 'radarr' ? 'movie' : 'tv'));
  const details = [job.issue, season(job), job.videos ? count(job.videos, 'Video', 'Videos') : '',
    Number.isFinite(job.sizeBytes) ? bytes(job.sizeBytes).join(' ') : '', job.recovery ? 'Staffelprüfung' : ''].filter(Boolean);
  if (!details.length) details.push(job.service === 'radarr' ? 'Film' : 'Serie');
  const name = span('ap-grow', span('jt', title(job)), span('js', details.join(' · '),
    span('compact-origin', ' · ' + service + ' · ' + (clientHint || origin(job)))));
  const row = button(span('ap-flex', art, name), () => {
    selected = {service: job.service, job: job.job};
    go('detail');
  }, 'jobline');
  row.dataset.job = job.service + '/' + job.job;
  row.title = [job.release || title(job), job.issue].filter(Boolean).join(' · ');
  const updated = span('r-time', timestamp(job.updatedAt, true));
  updated.title = timestamp(job.updatedAt);
  const source = span('oh-label', icon(sourceIcon(sourceRule(job))),
    span('source-label', origin(job), clientHint ? node('small', '', clientHint) : null));
  source.title = clientHint ? origin(job) + ' · ' + clientHint : origin(job);
  row.append(source,
    span('ap-flex src', icon(service, true), service), badge(job), updated, span('r-chevron', icon('next')));
  return row;
}

function table(items, empty = 'Keine passenden Aufträge gefunden.') {
  if (!items.length) return node('p', 'surface empty', empty);
  const header = div('jobline hdr', span('', 'Release'), span('oh-h', 'Quelle'), span('src', 'Dienst'),
    span('', 'Status'), span('r-time', 'Zeit'), span(''));
  return div('surface worklist', header, ...items.map(jobRow));
}

function sourceDialog(title, body) {
  const dialog = $('source-dialog');
  const caption = node('h2', '', title);
  caption.id = 'source-title';
  dialog.replaceChildren(div('spread', caption, iconButton('Schließen', 'x', () => dialog.close())), body);
  dialog.showModal();
  return dialog;
}

function drawInputs(graph) {
  const sources = visibleSources();
  const slots = Math.min(4, sources.length);
  const strip = div('input-strip');
  graph.append(strip);
  if (!slots) {
    graph.querySelectorAll('.inbound').forEach(part => part.remove());
    strip.append(button('Quellen', () => go('origins'), 'input-node', 'plus'));
    return;
  }
  // Desktop wire viewbox is 600 × 182; mobile lays the same inputs out horizontally.
  const branches = [];
  const mobile = [];
  function filter(name) {
    activeSource = activeSource === name ? '' : name;
    render();
  }
  function picker() {
    const items = div('origin-picker');
    const dialog = sourceDialog('Quelle auswählen', items);
    for (const {rule, name, total} of visibleSources()) {
      const option = button(span('ap-grow ellipsis', name), () => {
        dialog.close();
        filter(name);
      }, 'origin-option', sourceIcon(rule));
      option.append(span('ap-small', total));
      option.setAttribute('aria-pressed', String(activeSource === name));
      items.append(option);
    }
    items.append(button('Quellen verwalten', () => {
      dialog.close();
      go('origins');
    }, 'link', 'settings'));
  }
  for (let i = 0; i < slots; i++) {
    const y = 88 + (2 * i + 1 - slots) * 21;
    branches.push('M100 ' + y + (y === 88 ? 'H130' :
      'H118Q130 ' + y + ' 130 ' + (y + Math.sign(88 - y) * 12) + 'V88'));
    const x = (i + 0.5) * 360 / slots;
    mobile.push('M' + x + ' 46V56Q' + x + ' 65 ' + (x - 9) + ' 65H48');
    const {name, rule} = sources[i];
    const more = i === 3 && sources.length > 4;
    const label = more ? 'Weitere' : name;
    const control = button(span('', label), more ? picker : () => filter(name),
      'input-node', more ? 'more' : sourceIcon(rule));
    const active = more ? sources.slice(3).some(entry => entry.name === activeSource) : activeSource === name;
    control.setAttribute('aria-pressed', String(active));
    if (more) control.setAttribute('aria-haspopup', 'dialog');
    control.title = more ? 'Alle ' + sources.length + ' Quellen anzeigen' : name;
    strip.append(control);
  }
  graph.querySelector('.desktop .branches').setAttribute('d', branches.join(''));
  graph.querySelector('.mobile .branches').setAttribute('d', mobile.join(''));
}

function diagram() {
  const graph = $('energy').content.firstElementChild.cloneNode(true);
  graph.querySelector('.to-transit').onclick = () => go('jobs');
  drawInputs(graph);
  for (const [key, label] of Object.entries({...services, uppollo: 'upPollo'})) {
    const item = button(label, () => go('jobs', key === 'uppollo' ? {status: 'transit'} : {service: key}), 'arr to-' + key);
    item.prepend(icon(label, true));
    item.title = key === 'uppollo' ? 'Aufträge im Transit' : 'Aufträge von ' + label;
    graph.append(item);
  }
  return div('illustration', graph);
}

function transit() {
  const active = jobs.filter(job => job.status === 'transit');
  const available = Object.values(data.activity?.services || {}).some(service => service.available);
  const sum = key => (!active.length && !available) || active.some(job => !Number.isFinite(job[key]))
    ? null : active.reduce((total, job) => total + job[key], 0);
  const [amount, unit] = bytes(sum('sizeBytes'));
  const files = sum('files');
  const config = data.settings?.general?.values;
  const cleanup = !config?.CLEANUP_INTERVAL ? 'Cleanup ansehen'
    : config.RADARR_AUTO_CLEANUP || config.SONARR_AUTO_CLEANUP
      ? 'Cleanup alle ' + duration(config.CLEANUP_INTERVAL) : 'Cleanup aus';
  const volume = div('volume', span('ov ap-flex', icon('box'), 'Im Transit'),
    node('strong', '', amount, node('small', '', unit)),
    span('count', [!available && !active.length ? 'Keine Daten' : count(active.length, 'Auftrag', 'Aufträge'),
      files == null ? '' : count(files, 'Datei', 'Dateien')].filter(Boolean).join(' · ')),
    button(cleanup, () => go('clean'), '', 'rotate'));
  return div('banner', diagram(), volume);
}

function home() {
  const items = jobs.filter(job => !activeSource || origin(job) === activeSource);
  const extra = activeSource ? button('Filter lösen', () => go('home'), 'link', 'x') :
    button('Alle anzeigen', () => go('jobs'), 'link', 'arrow');
  return div('', transit(), heading('Letzte Aufträge' + (activeSource ? ' · ' + activeSource : ''), extra),
    table(items.slice(0, 7), activeSource ? 'Keine Aufträge für diese Quelle.' : 'Noch keine Aufträge vorhanden.'));
}


function confirmAction(title, text, label, payload) {
  const dialog = $('confirm');
  $('confirm-title').textContent = title;
  $('confirm-text').textContent = text;
  $('confirm-action').textContent = label;
  dialog.returnValue = '';
  dialog.onclose = () => {
    if (dialog.returnValue === 'yes') update(payload);
  };
  dialog.showModal();
}

function inactive() {
  return !data || !['manual', 'auto'].includes(data.mode) || data.extrasOnly;
}

function recovery() {
  const explanation = {
    off: 'Die Wiederherstellung ist ausgeschaltet.',
    manual: 'Du gibst jedes geprüfte Staffelpaket einzeln für upPollo frei.',
    auto: 'Neue Liveimporte werden nach erfolgreicher Prüfung automatisch an upPollo übergeben.'
  };
  function setMode(mode) {
    const payload = {action: 'mode', mode};
    if (mode === 'auto') {
      confirmAction('Automatische Übergabe aktivieren?', explanation.auto, 'Automatik aktivieren', payload);
    } else update(payload);
  }
  const status = data.extrasOnly ? 'Sonarr übernimmt nur Extras. Die Wiederherstellung ist pausiert.'
    : data.dryRun && !inactive() ? 'Der Sonarr-Testmodus sperrt die Übergabe an upPollo.'
      : explanation[data.mode] || 'Die Wiederherstellung ist nicht eingerichtet.';
  return div('surface recovery',
    div('ap-grow', node('h3', 'ap-flex', icon('Sonarr', true), 'Staffeln wiederherstellen'),
      note(status + (data.canSetMode ? '' : ' Der Modus ist schreibgeschützt.'))),
    choose(modes, data.mode, setMode, 'seg', !data.canSetMode));
}

function list() {
  const results = div('');
  const query = node('input');
  query.type = 'search';
  query.value = tableFilter.query;
  query.placeholder = 'Titel, Quelle, Client oder ID';
  query.setAttribute('aria-label', query.placeholder);
  const controls = div('job-tools', div('search', icon('test'), query));
  function refresh(key, value) {
    tableFilter[key] = value;
    tableFilter.offset = 0;
    showResults();
  }
  query.oninput = () => refresh('query', query.value);
  function selector(key, label, options) {
    const select = node('select');
    select.setAttribute('aria-label', label);
    for (const [value, text] of Object.entries({'': label, ...options})) {
      select.add(new Option(text, value));
    }
    select.value = tableFilter[key];
    select.onchange = () => refresh(key, select.value);
    controls.append(select);
  }
  selector('service', 'Alle Dienste', services);
  selector('source', 'Alle Quellen', Object.fromEntries(visibleSources().map(({name}) => [name, name])));
  selector('status', 'Alle Status', {recovery: 'Staffelprüfung',
    ...Object.fromEntries(Object.entries(statuses).map(([v, item]) => [v, item[0]]))});

  function showResults() {
    const {source, service, status} = tableFilter;
    const search = tableFilter.query.trim().toLowerCase();
    const matches = jobs.filter(job => (!source || origin(job) === source) && (!service || service === job.service)
      && (!status || status === job.status || (status === 'recovery' && job.recovery))
      && [title(job), job.release, job.issue, season(job), job.job, origin(job), job.client, job.clientType]
        .some(value => value?.toLowerCase().includes(search)));
    if (tableFilter.offset >= matches.length) tableFilter.offset = 0;
    const offset = tableFilter.offset;
    const clear = matches.length === jobs.length ? null : button('Filter lösen', () => go('jobs'), 'link', 'x');
    results.replaceChildren(heading(count(matches.length, 'Auftrag', 'Aufträge'), clear),
      table(matches.slice(offset, offset + pageSize), jobs.length ? undefined :
        'Noch keine Aufträge vorhanden. „Aufträge suchen“ prüft gespeicherte Sonarr-Importe ohne Upload.'));
    if (matches.length <= pageSize) return;
    function turn(by) {
      tableFilter.offset += by;
      showResults();
      controls.scrollIntoView({block: 'start'});
      results.querySelector('button.jobline')?.focus({preventScroll: true});
    }
    const back = iconButton('Vorherige Seite', 'back', () => turn(-pageSize));
    const forward = iconButton('Nächste Seite', 'arrow', () => turn(pageSize));
    back.disabled = offset === 0;
    forward.disabled = offset + pageSize >= matches.length;
    results.append(div('pagination', back, note('Seite ' + (1 + offset / pageSize) + ' von ' +
      Math.ceil(matches.length / pageSize)), forward));
  }
  showResults();
  return div('', recovery(), controls, results);
}

function jobId(id) {
  const code = node('code', '', id);
  const status = span('ap-small');
  status.setAttribute('role', 'status');
  const copy = iconButton('Auftrags-ID kopieren', 'copy', async () => {
    try {
      await navigator.clipboard.writeText(id);
      status.textContent = 'Kopiert';
    } catch {
      // The Clipboard API may be unavailable over HTTP on the local network.
      if (!code.isConnected) return;
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      status.textContent = 'ID markiert. Jetzt kopieren.';
    }
  });
  return div('job-id ap-grow', div('ap-flex', 'Auftrags-ID', copy, status), code);
}

function openLog(job) {
  const dialog = node('dialog', 'job-log');
  const caption = node('h2', 'ap-flex', icon('log'), 'Auftragsprotokoll');
  caption.id = 'log-title';
  dialog.setAttribute('aria-labelledby', caption.id);
  const close = iconButton('Protokoll schließen', 'x', () => dialog.close());
  const refresh = button('Aktualisieren', read, 'link', 'rotate');
  const status = span('ap-small');
  status.setAttribute('role', 'status');
  const content = div('log-content');
  const service = services[job.service];
  dialog.append(div('spread', caption, close),
    node('p', 'ellipsis', service + ' · ' + (job.release || title(job))),
    div('log-bar', status, refresh), content, jobId(job.job));
  document.body.append(dialog);
  const controller = new AbortController();
  dialog.onclose = () => {
    controller.abort();
    dialog.remove();
  };
  dialog.showModal();
  read();

  async function read() {
    refresh.disabled = true;
    status.textContent = 'Protokoll wird geladen …';
    content.setAttribute('aria-busy', 'true');
    try {
      if (!Object.hasOwn(services, job.service) || !/^[a-f0-9]{64}$/.test(job.job)) {
        throw new Error('Die Auftrags-ID ist ungültig.');
      }
      const result = await request('/api/log/' + job.service + '/' + job.job, {signal: controller.signal});
      if (!Array.isArray(result.lines) || !result.lines.every(line => typeof line === 'string')) {
        throw new Error('Die Protokolldaten sind unvollständig.');
      }
      const hints = [count(result.lines.length, 'Zeile', 'Zeilen')];
      if (result.truncated) hints.push('Gekürzte Ansicht');
      if (result.redacted) hints.push('Vertrauliche Angaben ausgeblendet');
      status.textContent = hints.join(' · ');
      if (!result.lines.length) {
        content.replaceChildren(notice('Das Protokoll ist noch leer.', 'info'));
        return;
      }
      const log = node('pre', 'log-lines', result.lines.join('\n'));
      log.tabIndex = 0;
      log.setAttribute('role', 'region');
      log.setAttribute('aria-label', 'Protokollzeilen');
      content.replaceChildren(log);
      log.scrollTop = log.scrollHeight;
    } catch (reason) {
      if (controller.signal.aborted) return;
      status.textContent = 'Protokoll nicht verfügbar';
      content.replaceChildren(notice(reason instanceof TypeError
        ? 'Verbindung zu ArrPorter unterbrochen. Versuche es erneut.' : reason.message, 'block'));
    } finally {
      content.setAttribute('aria-busy', 'false');
      refresh.disabled = false;
    }
  }
}

function detail() {
  const job = jobs.find(row => row.service === selected?.service && row.job === selected.job);
  if (!job) return notice('Dieser Auftrag ist in der aktuellen Ansicht nicht mehr enthalten.', 'info');
  const facts = node('dl', 'facts');
  function add(label, value) {
    if (value != null) facts.append(div('fact', node('dt', '', label), node('dd', '', value)));
  }
  add('Dienst', services[job.service]);
  if (job.titleFromHistory) add('Filmtitel aus', 'Radarr-Verlauf');
  add('Quelle', origin(job));
  if (job.sourceViaType) add('Zuordnung', 'Über den Client-Typ, da kein Name gespeichert ist');
  if (job.client) add('Client-Name', job.client);
  if (job.clientType) add('Client-Typ', job.clientType);
  add('Aktualisiert', timestamp(job.updatedAt));
  if (job.submittedAt) add('Übergeben', timestamp(job.submittedAt));
  add('Folgen laut Sonarr', job.expected);
  add('Folgen laut Scene-Nummerierung', job.scene);
  add('Videodateien', job.videos);
  add('Mehrfachmeldungen', job.duplicates);
  add('Extras', job.extras);
  add('Dateien', job.files);
  if (Number.isFinite(job.sizeBytes)) add('Größe', bytes(job.sizeBytes).join(' '));
  if (job.recovery && data.mode === 'auto' && typeof job.autoEligible === 'boolean' && !job.locked && job.status !== 'queued') {
    add('Übergabe', job.autoEligible ? 'Automatisch' : 'Manuell');
  }
  const actions = div('choice recovery-actions');
  if (job.recovery) {
    const ready = ['ready', 'tested'].includes(job.status);
    function control(action, text, primary = false) {
      const payload = {action, job: job.job};
      const item = button(text, () => {
        if (action !== 'apply') return update(payload);
        const info = [title(job), season(job), Number.isFinite(job.videos) ? count(job.videos, 'Video', 'Videos') : '']
          .filter(Boolean).join(' · ');
        confirmAction('An upPollo übergeben?', info + '\n' + (job.release || '') +
          '\n\nNach erfolgreicher Prüfung sendet ArrPorter dieses Paket an upPollo.', 'Jetzt übergeben', payload);
      }, primary ? 'action' : 'action outline');
      item.disabled = inactive() || (action === 'apply' && data.dryRun);
      actions.append(item);
    }
    if (job.status === 'ignored') control('restore', 'Wieder aufnehmen');
    if (!job.locked && (ready || ['waiting', 'blocked'].includes(job.status))) {
      control('ignore', 'Ignorieren');
      control('dry-run', 'Testlauf');
      if (ready) control('apply', 'An upPollo übergeben', true);
    }
  }
  const showLog = button('Protokoll anzeigen', () => openLog(job), 'action outline', 'log');
  showLog.setAttribute('aria-haspopup', 'dialog');
  const message = {
    absent: 'Keine der erwarteten Dateien liegt mehr im Transit. Der Upload-Abschluss ist nicht bestätigt.',
    unverified: 'Der Transitbestand lässt sich nicht sicher prüfen. Dieser Auftrag zählt nicht zur Summe.',
    superseded: 'Ein neuerer Auftrag hat diesen Auftrag abgelöst. Die Dateien werden nur einmal gezählt.',
    transit: job.partial ? 'Nur ein Teil der erwarteten Dateien liegt noch im Transit. Die Angaben zeigen den aktuellen Bestand.' : ''
  }[job.status] || job.message;
  const description = message && job.issue
    ? span('job-reason', node('strong', '', job.status === 'error' ? 'Fehlerbeschreibung' : 'Grund'), message)
    : message;
  return div('', div('surface ap-pad ap-gap',
    div('spread detail-heading', node('h2', '', [title(job), season(job)].filter(Boolean).join(' · ')), badge(job)),
    job.release ? node('code', 'release', job.release) : null,
    description ? notice(description, ['blocked', 'error', 'unverified'].includes(job.status) ? 'block' : 'info') : null, facts,
    div('identity-bar', jobId(job.job), showLog),
    actions.childElementCount ? actions : null), job.recovery ? div('spaced', recovery()) : null);
}

function sourcePayload(items) {
  return {action: 'sources', version: data.sources.version, items};
}

function editSource(index, suggested = '', suggestionKind = 'client') {
  const {items} = data.sources;
  const initial = items[index];
  const form = node('form', 'ap-gap');
  const dialog = sourceDialog(initial ? 'Quelle bearbeiten' : 'Quelle hinzufügen', form);
  const name = node('input');
  name.required = true;
  name.maxLength = 48;
  name.value = initial?.name || suggested.slice(0, 48);
  name.placeholder = 'z. B. JDownloader oder FTP';
  const kind = node('select');
  for (const [key, title] of Object.entries(sourceKinds)) kind.add(new Option(title, key));
  kind.value = initial?.kind || suggestionKind;
  const match = div('');
  const hint = note('');
  const label = (title, input) => node('label', 'origin-field', title, input);
  let value;
  function pickKind() {
    const group = kind.value === 'group';
    const client = kind.value === 'client';
    value = node(group ? 'select' : 'input');
    const choices = node('datalist');
    choices.id = 'origin-clients';
    if (group) {
      for (const [key, title] of Object.entries(sourceGroups)) value.add(new Option(title, key));
      const free = Object.keys(sourceGroups).find(key => !items.some(r => r.kind === 'group' && r.match === key));
      if (free) value.value = free;
      hint.textContent = 'Die Gruppe erfasst alle übrigen Aufträge dieser Herkunft.';
    } else {
      const options = new Set(jobs.map(job => client ? job.client : job.clientType).filter(Boolean));
      for (const text of options) choices.append(new Option(text, text));
      value.setAttribute('list', choices.id);
      value.maxLength = 80;
      value.required = !client;
      value.placeholder = client ? 'Leer lassen für Anzeigenamen' : 'z. B. Usenet Blackhole';
      hint.textContent = client
        ? 'Ohne Eingabe wird der Anzeigename als Client-Name gespeichert. Du kannst beide später getrennt ändern.'
        : 'Verwende den vollständigen Client-Typ aus den Auftragsdetails.';
    }
    if (initial?.kind === kind.value) value.value = initial.match;
    else if (kind.value === suggestionKind && suggested) value.value = suggested;
    match.replaceChildren(label(sourceKinds[kind.value], value), choices);
  }
  kind.onchange = pickKind;
  pickKind();
  const submit = button('Speichern', null, 'action', 'save');
  submit.type = 'submit';
  form.append(label('Anzeigename', name), label('Zuordnung über', kind), match, hint,
    div('choice', button('Abbrechen', () => dialog.close(), 'action outline'), submit));
  form.oninput = () => {
    name.setCustomValidity('');
    value.setCustomValidity('');
  };
  form.onsubmit = event => {
    event.preventDefault();
    const text = name.value.trim();
    const matchText = value.value.trim() || (kind.value === 'client' ? text : '');
    const other = items.filter((_, n) => n !== index);
    if (!text || text.toLowerCase() === unassigned.toLowerCase() ||
        other.some(r => r.name.toLowerCase() === text.toLowerCase())) {
      name.setCustomValidity('Bitte wähle einen freien Anzeigenamen.');
      return name.reportValidity();
    }
    if (!matchText || other.some(r => r.kind === kind.value && r.match.toLowerCase() === matchText.toLowerCase())) {
      value.setCustomValidity('Bitte wähle eine freie Zuordnung.');
      return value.reportValidity();
    }
    const result = items.slice();
    result[index] = {name: text, kind: kind.value, match: matchText};
    dialog.close();
    update(sourcePayload(result));
  };
  name.focus();
}

function origins() {
  const config = data.sources;
  const items = config?.items || [];
  const add = button('Quelle hinzufügen', () => editSource(items.length), 'action', 'plus');
  add.disabled = !config?.editable || items.length >= 32;
  const reset = button('Standard wiederherstellen', () => confirmAction('Quellen zurücksetzen?',
    'Die vier Standardquellen ersetzen alle eigenen Namen und Zuordnungen.', 'Zurücksetzen',
    sourcePayload(config.defaults)), 'link', 'rotate');
  reset.disabled = !config?.editable || !config.defaults?.length;
  const rows = div('surface');
  const unmatched = jobs.filter(job => !sourceRule(job));
  const byService = Object.entries(services).map(([id, label]) => {
    const total = unmatched.filter(job => job.service === id).length;
    return total ? label + ' · ' + total : '';
  }).filter(Boolean).join('  /  ');
  for (const [index, {rule, name, total}] of visibleSources().entries()) {
    const description = rule ? sourceKinds[rule.kind] + ' · ' +
      (rule.kind === 'group' ? sourceGroups[rule.match] : rule.match) : byService;
    const controls = div('ap-flex',
      button(count(total, 'Auftrag', 'Aufträge'), () => go('jobs', {source: name}), 'link', 'arrow'));
    if (rule && config.editable) {
      controls.append(iconButton(name + ' bearbeiten', 'edit', () => editSource(index)),
        iconButton(name + ' entfernen', 'trash', () => confirmAction('Quelle entfernen?',
          '„' + name + '“ entfällt in der Anzeige. Die Aufträge bleiben erhalten und werden neu zugeordnet.',
          'Entfernen', sourcePayload(items.filter((_, i) => i !== index)))));
    }
    rows.append(setting(span('ap-flex', icon(sourceIcon(rule)), span('ellipsis', name)), description, controls));
  }
  if (!rows.childElementCount) rows.append(node('p', 'empty', 'Noch keine Quellen eingerichtet.'));
  const suggestions = div('ap-flex ap-wrap');
  const typeSuggestions = div('ap-flex ap-wrap');
  if (!add.disabled) {
    const seen = new Set(items.filter(r => r.kind === 'client').map(r => r.match.toLowerCase()));
    for (const {client} of jobs) {
      if (!client || seen.has(client.toLowerCase()) || client.length > 80) continue;
      seen.add(client.toLowerCase());
      suggestions.append(button(span('ellipsis', client), () => editSource(items.length, client), 'capsule', 'plus'));
    }
    const types = new Map();
    for (const {clientType, client} of unmatched) {
      if (!client && clientType) {
        const key = clientType.toLowerCase();
        const entry = types.get(key) || {name: clientType, total: 0};
        entry.total++;
        types.set(key, entry);
      }
    }
    for (const {name, total} of types.values()) {
      typeSuggestions.append(button(span('ellipsis', name + ' · ' + total),
        () => editSource(items.length, name, 'type'), 'capsule', 'plus'));
    }
  }
  return div('ap-gap origin-list',
    div('spread', node('h2', '', 'Downloadquellen · ' + items.length + ' / 32'), add),
    config?.message || !config?.editable ? notice(config?.message || 'Quellen sind schreibgeschützt.', 'info') : null,
    rows, div('spread', note('Die Namen gelten für alle Nutzer der Weboberfläche.'), reset),
    suggestions.childElementCount ? div('surface ap-pad ap-gap', node('h3', '', 'Erkannte Clients hinzufügen'), suggestions) : null,
    typeSuggestions.childElementCount ? div('surface ap-pad ap-gap', node('h3', '', 'Aufträge ohne Client-Namen'),
      note('Für diese Aufträge ist nur der Typ bekannt. Klicke auf einen Typ, um eine gemeinsame Quelle anzulegen. Einzelne Client-Namen haben weiter Vorrang.'), typeSuggestions) : null,
    div('surface ap-pad ap-gap', node('h3', '', 'Wie werden Aufträge zugeordnet?'),
      note('Der exakte Client-Name hat Vorrang vor dem Client-Typ. Danach greift die Quellgruppe. Groß- und Kleinschreibung spielen keine Rolle.'),
      note('Fehlt der Name und greift keine Regel, ordnet ArrPorter die Typen qBittorrent, SABnzbd und NZBGet einer gleichnamigen Client-Regel zu.'),
      note('Für mehrere Blackholes trägst du die verschiedenen Client-Namen aus Radarr oder Sonarr ein, etwa JDownloader und FTP. Behalte die Gruppe Blackhole für ältere Aufträge ohne Client-Namen.'),
      note('Hier änderst du die Anzeige vorhandener Aufträge. Download-Clients richtest du in Radarr oder Sonarr ein.')));
}

function save(section, key, value, confirmation) {
  const config = data.settings?.[section];
  if (!config?.editable) return;
  const payload = {action: 'settings', section, version: config.version, values: {[key]: value}};
  if (confirmation) confirmAction(...confirmation, payload);
  else update(payload);
}

function toggle(label, checked, onClick, editable, display) {
  const item = button(span('stext', display || (checked ? 'Ein' : 'Aus')), onClick, 'switch');
  item.setAttribute('role', 'switch');
  item.setAttribute('aria-checked', String(checked));
  item.setAttribute('aria-label', label);
  item.disabled = !editable;
  item.append(span('slider'));
  return item;
}

function toggleSetting(key, label, info, confirmation) {
  const config = data.settings.general;
  const value = config.values[key];
  if (typeof value !== 'boolean') return null;
  const prompt = key.endsWith('AUTO_CLEANUP') ? !value : value;
  return setting(label, info, toggle(label, value,
    () => save('general', key, !value, prompt ? confirmation : null), config.editable));
}

function secondsSetting(key, name, info, min) {
  const config = data.settings.general;
  if (!Number.isInteger(config.values[key])) return null;
  const input = node('input');
  input.type = 'number';
  input.min = min;
  input.max = 86400;
  input.required = true;
  input.disabled = !config.editable;
  input.value = config.values[key];
  input.setAttribute('aria-label', name + ' in Sekunden');
  const saveButton = iconButton(name + ' speichern', 'save', null);
  saveButton.type = 'submit';
  saveButton.disabled = !config.editable;
  const form = node('form', 'ap-flex', input, span('unit', 'Sek.'), saveButton);
  form.onsubmit = event => {
    event.preventDefault();
    save('general', key, input.valueAsNumber);
  };
  return setting(name, info + ' In Sekunden, von ' + min + ' bis 86400.', form);
}

function configNotice(section) {
  const config = data.settings?.[section];
  const msg = config?.message || (!config?.editable ? 'Diese Konfiguration ist schreibgeschützt oder nicht verfügbar.' : '');
  return msg ? notice(msg, 'info') : null;
}

function section(name, ...items) {
  if (!items.some(Boolean)) return null;
  return div('setting-section', node('h2', '', name), div('surface', ...items));
}

function cleanup() {
  const conf = data.settings?.general;
  const rows = Object.entries(services).map(([id, name]) => {
    const status = data.activity?.services?.[id];
    const label = {ok: 'Erfolgreich', error: 'Fehler', unknown: 'Unklar'}[status?.cleanupStatus];
    const result = status?.cleanupAt ? (label || 'Unklar') + ' · ' + timestamp(status.cleanupAt)
      : 'Kein Cleanup-Protokoll verfügbar';
    const key = id.toUpperCase() + '_AUTO_CLEANUP';
    if (typeof conf?.values?.[key] !== 'boolean') return setting(name, result);
    return toggleSetting(key, name, result, ['Cleanup für ' + name + ' aktivieren?',
      'ArrPorter darf geprüfte Transitdateien automatisch entfernen. Die Bibliothek bleibt erhalten.', 'Aktivieren']);
  });
  return div('ap-gap', configNotice('general'), section('Automatischer Cleanup', ...rows,
    conf?.values ? secondsSetting('CLEANUP_INTERVAL', 'Prüfintervall', 'Für beide Dienste.', 10) : null),
    note('Die Schalter zeigen die Konfiguration. Der letzte protokollierte Lauf gibt Auskunft über das Ergebnis.'),
    button('Bereinigte Aufträge anzeigen', () => go('jobs', {status: 'cleaned'}), 'link', 'arrow'));
}

function settings() {
  const panel = div('ap-gap', configNotice('general'));
  if (!data.settings?.general?.values) return panel;
  for (const [id, name] of Object.entries(services)) {
    const group = section(name, toggleSetting(id.toUpperCase() + '_DRY_RUN', name + ' im Testmodus',
      'Plant den Import ohne Übergabe an upPollo.', ['Testmodus für ' + name + ' ausschalten?',
        'Künftige Importe können Dateien verknüpfen und Aufträge an upPollo senden.', 'Testmodus ausschalten']),
    id === 'sonarr' ? toggleSetting('SONARR_EXTRAS_ONLY', 'Nur Extras',
      'Verknüpft Extras in der Mediathek und pausiert die Übergabe an upPollo.',
      ['Normale Importe aktivieren?', 'Sonarr darf außerhalb des Testmodus wieder Aufträge an upPollo senden.', 'Aktivieren']) : null);
    if (group) panel.append(group);
  }
  return div('ap-gap', panel,
    section('Release-Prüfung', toggleSetting('XREL_CHECK', 'xREL abfragen',
      'Prüft die Schreibweise von MKV-Namen für Radarr und Sonarr.')),
    section('Wiederherstellung', secondsSetting('SONARR_PACK_RECOVERY_DELAY', 'Wartezeit',
      'Zeit vor der Prüfung eines Sonarr-Staffelpakets.', 60)),
    recovery(), note('Änderungen an Schaltern werden direkt gespeichert. Speichere Zeitangaben mit dem Symbol daneben.'));
}

// Lists and maps are submitted as a whole with the version read from disk.
function filterList(key, label, info, placeholder) {
  const config = data.settings?.[app];
  const values = config?.values?.[key];
  if (!values) return null;
  const array = Array.isArray(values);
  const names = array ? values : Object.keys(values);
  const input = node('input');
  input.required = true;
  input.placeholder = placeholder;
  input.autocomplete = 'off';
  input.setAttribute('aria-label', label + ' ergänzen');
  const add = button('Hinzufügen', null, 'action', 'plus');
  add.type = 'submit';
  const form = node('form', 'add-entry', input, add);
  if (!array) {
    const allow = node('select', '', new Option('Erlauben', 'yes'), new Option('Sperren', 'no'));
    allow.setAttribute('aria-label', 'Neue Regel');
    form.insertBefore(allow, add);
  }
  input.oninput = () => input.setCustomValidity('');
  form.onsubmit = event => {
    event.preventDefault();
    const text = input.value.trim();
    if (!text || names.some(name => name.toLowerCase() === text.toLowerCase())) {
      input.setCustomValidity(!text ? 'Bitte gib einen Eintrag ein.' : 'Dieser Eintrag ist bereits vorhanden.');
      return input.reportValidity();
    }
    const result = array ? [...names, text] : {...values, [text]: form.querySelector('select').value === 'yes'};
    save(app, key, result);
  };

  function remove(name) {
    const result = array ? values.filter(v => v !== name) : {...values};
    if (!array) delete result[name];
    save(app, key, result, ['Filtereintrag entfernen?', services[app] + ' · ' + label + ' · ' + name, 'Entfernen']);
  }
  const entries = div(array ? 'ap-flex' : 'rule-grid');
  for (const name of names) {
    const del = config.editable ? iconButton(name + ' entfernen', 'x', () => remove(name)) : null;
    if (array) entries.append(span('capsule', span('ellipsis', name), del));
    else {
      const control = toggle(name, values[name], () => save(app, key, {...values, [name]: !values[name]}),
        config.editable, name);
      control.title = values[name] ? 'Erlaubt' : 'Gesperrt';
      entries.append(div('rule', control, del));
    }
  }
  return div('filter-body ap-pad', node('h3', '', label + ' · ' + names.length), note(info),
    config.editable ? form : null, names.length ? entries : note('Keine Einträge.'));
}

function appPicker() {
  return choose(services, app, next => {
    app = next;
    render();
  });
}

function filters() {
  const tabs = {tags: 'Tags', res: 'Auflösungen', groups: 'Gruppen', indexers: 'Quellen'};
  const views = {
    tags: () => div('surface', filterList('ALLOWED_TAGS', 'Release-Tags',
      'Aktive Tags sind erlaubt. Ausgeschaltete Tags sperren ein Release. Änderungen werden sofort gespeichert.', 'z. B. HDR10+')),
    res: () => div('surface', filterList('ALLOWED_RESOLUTIONS', 'Auflösungen',
      'Aktiviere alle erlaubten Auflösungen. Mindestens eine muss aktiv bleiben.', 'z. B. 1080p')),
    groups: () => div('surface',
      filterList('EXCLUDED_GROUPS', 'Gesperrte Gruppen', 'Gruppennamen ohne führenden Bindestrich eingeben.', 'Gruppenname'),
      filterList('NFO_REQUIRED_GROUPS', 'Gruppen mit NFO-Pflicht',
        'Releases dieser Gruppen benötigen eine NFO-Datei.', 'Gruppenname')),
    indexers: () => div('surface', filterList('EXCLUDED_INDEXERS', 'Gesperrte Indexer und Tracker',
      'Ein Teil des Namens oder Hostnamens genügt. Keinen kompletten Link oder Zugangsdaten eintragen.',
      'z. B. tracker.example'))
  };
  return div('', appPicker(), choose(tabs, filterTab, next => {
    filterTab = next;
    render();
  }, 'tabs'), configNotice(app), views[filterTab]());
}

// This is intentionally a local preview. The full import also checks metadata, paths and files.
function preview(value) {
  const config = data.settings?.[app]?.values;
  if (!config?.ALLOWED_RESOLUTIONS || !config?.ALLOWED_TAGS) {
    return notice('Für ' + services[app] + ' sind keine Filter verfügbar.', 'block');
  }
  const text = value.toLowerCase().replace(/\.mkv$/, '');
  const separators = app === 'sonarr' ? '-. _/' : '-. _';
  function matches(name) {
    const token = name.toLowerCase();
    if (!token) return false;
    for (let i = text.indexOf(token); i !== -1; i = text.indexOf(token, i + 1)) {
      if ((i === 0 || separators.includes(text[i - 1])) &&
          (i + token.length === text.length || separators.includes(text[i + token.length]))) return true;
    }
    return false;
  }
  const group = name => text.endsWith('-' + name.toLowerCase());
  const issues = [];
  if (app === 'radarr') {
    for (const name of config.EXCLUDED_INDEXERS || []) {
      if (text.includes(name.toLowerCase())) issues.push('Gesperrter Name „' + name + '“');
    }
  }
  for (const name of (config.EXCLUDED_GROUPS || []).filter(group)) issues.push('Gesperrte Gruppe „' + name + '“');
  for (const [name, allowed] of Object.entries(config.ALLOWED_TAGS)) {
    if (!allowed && matches(name)) issues.push('Gesperrter Tag „' + name + '“');
  }
  let resolution;
  for (const [name, allowed] of Object.entries(config.ALLOWED_RESOLUTIONS)) {
    if (!matches(name)) continue;
    if (allowed) resolution = name;
    else issues.push('Gesperrte Auflösung „' + name + '“');
  }
  if (!resolution && !issues.length) issues.push('Keine erlaubte Auflösung im Namen gefunden.');
  const result = div('');
  if (issues.length) result.append(...issues.map(issue => notice(issue, 'block')));
  else result.append(notice('Keine Sperre im Namen erkannt. „' + resolution + '“ ist erlaubt.'));
  if ((config.NFO_REQUIRED_GROUPS || []).some(group)) result.append(notice('Diese Gruppe benötigt eine NFO-Datei.', 'info'));
  return result;
}

function test() {
  const input = node('input');
  input.id = 'release-name';
  input.required = true;
  input.placeholder = 'Titel.Jahr.1080p.BluRay-Gruppe';
  input.value = testName;
  input.autocomplete = 'off';
  const label = node('label', '', 'Release-Name');
  label.htmlFor = input.id;
  const output = div('');
  output.id = 'test-result';
  output.setAttribute('aria-live', 'polite');
  input.oninput = () => {
    testName = input.value;
    output.replaceChildren();
  };
  const submit = button('Namen prüfen', null, 'action', 'test');
  submit.type = 'submit';
  const form = node('form', 'ap-gap surface ap-pad', div('spread', label, appPicker()), input,
    note('Lokale Vorschau der Namensfilter. Dateien, Quellen und Metadaten werden erst beim Import geprüft. Es erfolgt kein Upload.'),
    div('choice', submit), output);
  form.onsubmit = event => {
    event.preventDefault();
    if (input.value.trim()) output.replaceChildren(preview(input.value.trim()));
  };
  return form;
}

function renderWarnings() {
  const warnings = (data?.warnings || []).map(text => notice(text, 'block'));
  if (data?.activity?.truncated && ['home', 'jobs', 'origins'].includes(page)) {
    warnings.push(note('Pro Dienst werden bis zu 64 aktuelle Aufträge geladen. Die Summen beziehen sich auf die geladenen Einträge.'));
  }
  if (['home', 'jobs'].includes(page) && jobs.some(job => job.status === 'unverified')) {
    warnings.push(note('Aufträge mit dem Status „Nicht prüfbar“ sind in der Transitsumme nicht enthalten.'));
  }
  $('warnings').replaceChildren(...warnings);
}

function render() {
  navigation();
  renderWarnings();
  const views = {home, jobs: list, detail, settings, clean: cleanup, filters, origins, test};
  $('content').replaceChildren(data ? views[page]() :
    div('empty surface', node('h2', '', 'Daten nicht verfügbar'), button('Erneut versuchen', () => update(), 'link', 'rotate')));
}

async function request(path, options) {
  const response = await fetch(path, {cache: 'no-store', credentials: 'same-origin', ...options});
  const result = await response.json().catch(() => null);
  if (!response.ok || !result || result.error) {
    throw new Error(result?.error || 'ArrPorter konnte die Anfrage nicht bearbeiten (HTTP ' + response.status + ').');
  }
  return result;
}

function acceptSnapshot(snapshot) {
  if (!Array.isArray(snapshot.jobs) || !snapshot.csrf) throw new Error('Auftragsdaten sind unvollständig.');
  data = snapshot;
  jobs = mergedJobs();
  const names = new Set(visibleSources().map(entry => entry.name));
  if (!names.has(activeSource)) activeSource = '';
  if (!names.has(tableFilter.source)) tableFilter.source = '';
  lastRead = new Date();
}

function redrawHome(previousData) {
  if (!previousData) {
    feedback('');
    render();
    return;
  }
  const availability = snapshot => Object.keys(services).map(id => snapshot.activity?.services?.[id]?.available).join();
  if (previousData.version !== data.version || availability(previousData) !== availability(data)) navigation();
  else document.querySelector('.last-read').textContent = 'Stand ' + shortTime.format(lastRead);
  renderWarnings();

  // Keep the energy animation, focus and scroll position when only a job changes.
  const focused = document.activeElement?.dataset.job;
  const current = $('content').firstElementChild;
  const next = home();
  const replaceChanged = (before, after) => {
    if (!before.isEqualNode(after)) before.replaceWith(after);
  };
  for (const selector of ['.illustration', '.volume', '.sectionbar']) {
    replaceChanged(current.querySelector(selector), next.querySelector(selector));
  }
  replaceChanged(current.lastElementChild, next.lastElementChild);
  if (focused && document.activeElement?.dataset.job !== focused) {
    const row = Array.from(current.querySelectorAll('button.jobline')).find(item => item.dataset.job === focused);
    row?.focus({preventScroll: true});
  }
}

function stopRefresh() {
  clearTimeout(refreshTimer);
  refreshRequest?.abort();
  refreshRequest = null;
}

function scheduleRefresh() {
  clearTimeout(refreshTimer);
  if (page === 'home' && !document.hidden && !busy && !refreshRequest) {
    refreshTimer = setTimeout(refreshHome, pollInterval);
  }
}

// Read-only polling. Never run the Sonarr recovery action or block user input.
async function refreshHome(force = false) {
  if (page !== 'home' || document.hidden || busy || refreshRequest) return;
  clearTimeout(refreshTimer);
  const controller = new AbortController();
  refreshRequest = controller;
  const signal = controller.signal;
  const timeout = setTimeout(() => controller.abort(), 45000);
  try {
    if (!force && data?.revision && Date.now() - lastRead < fullInterval) {
      const {revision} = await request('/api/changes', {signal});
      if (signal.aborted) return;
      if (revision === data.revision) {
        $('refresh-warning')?.remove();
        return;
      }
    }
    const snapshot = await request('/api/jobs', {signal});
    if (signal.aborted) return;
    const previousData = data;
    acceptSnapshot(snapshot);
    redrawHome(previousData);
  } catch {
    if (refreshRequest === controller && data && !$('refresh-warning')) {
      const warning = note('Aktualisierung fehlgeschlagen. Letzter Stand bleibt sichtbar. ArrPorter versucht es erneut.');
      warning.id = 'refresh-warning';
      $('warnings').append(warning);
    }
  } finally {
    clearTimeout(timeout);
    if (refreshRequest === controller) {
      refreshRequest = null;
      scheduleRefresh();
    }
  }
}

async function update(payload) {
  if (busy) return;
  stopRefresh();
  busy = true;
  document.body.setAttribute('aria-busy', 'true');
  $('content').inert = true;
  feedback(payload ? 'Änderung wird verarbeitet …' : '');
  let success;
  let error;
  if (payload) {
    try {
      const result = await request('/api/action', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-CSRF-Token': data.csrf},
        body: JSON.stringify(payload)
      });
      success = result.message || 'Aktion abgeschlossen.';
    } catch (reason) {
      error = reason;
    }
  }
  try {
    acceptSnapshot(await request('/api/jobs'));
  } catch (reason) {
    data = null;
    lastRead = null;
    error ||= reason;
  } finally {
    busy = false;
    document.body.setAttribute('aria-busy', 'false');
    $('content').inert = false;
  }
  render();
  if (error) {
    feedback(error instanceof TypeError ? 'Verbindung zu ArrPorter unterbrochen. Bitte aktualisiere die Anzeige.' : error.message, true);
  } else feedback(success);
  scheduleRefresh();
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) stopRefresh();
  else refreshHome(true);
});
systemDark.addEventListener('change', navigation);
update();
