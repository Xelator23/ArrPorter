'use strict';

const $ = id => document.getElementById(id);
const menu = {home: 'Übersicht', jobs: 'Aufträge', filters: 'Filter', origins: 'Quellen', clean: 'Cleanup', settings: 'Einstellungen'};
const pages = {...menu, detail: 'Auftragsdetails', test: 'Release prüfen'};
const services = {sonarr: 'Sonarr', radarr: 'Radarr'};
const sharedServices = {uppollo: 'upPollo', qbit: 'qBittorrent'};
const serviceIcons = {
  Radarr: '/service-radarr.png', Sonarr: '/service-sonarr.png',
  upPollo: '/service-uppollo.svg', qBittorrent: '/service-qbit.png'
};
const serviceStates = {
  online: 'Verbunden', failed: 'Verbindung fehlgeschlagen', auth: 'Zugriff verweigert',
  checking: 'Prüfung läuft', disabled: 'Deaktiviert',
  stale: 'Prüfung veraltet', unknown: 'Status unbekannt'
};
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
let recoveryId = 'sonarr';
let settingTab = 'instances';
let filterTab = 'tags';
let testName = '';
let busy = false;
let lastRead;
let expanded = false;
let refreshTimer;
let refreshRequest;
let serviceReport;
let serviceTimer;
let serviceRequest;
const pollInterval = 3000;
const fullInterval = 60000;

function profiles(snapshot = data) {
  return snapshot?.profiles?.items ?? Object.entries(services).map(([id, name]) =>
    ({id, name, service: id, enabled: true, mode: snapshot?.mode, dryRun: snapshot?.dryRun,
      canSetMode: snapshot?.canSetMode, extrasOnly: snapshot?.extrasOnly}));
}

const profile = id => profiles().find(item => item.id === id);
const instanceOf = job => job.instance || job.service;
const instanceName = id => profile(id)?.name || services[id] || id;
const instanceOptions = items => Object.fromEntries(items.map(item => [item.id, item.name]));
const jobKey = job => instanceOf(job) + '/' + job.job;
const nfoFailed = message => message === 'Ignoriert. NFOs: Verknüpfung fehlgeschlagen. Auftragsprotokoll prüfen.';
const recoveryProfiles = () => profiles().filter(item => item.service === 'sonarr' && item.enabled);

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
  if (service && Object.hasOwn(serviceIcons, key)) {
    const image = node('img', 'service-icon');
    image.alt = '';
    image.src = serviceIcons[key];
    return image;
  }
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('aria-hidden', 'true');
  svg.setAttribute('class', 'ico');
  svg.setAttribute('viewBox', '0 0 24 24');
  const use = document.createElementNS(svg.namespaceURI, 'use');
  use.setAttribute('href', '#i-' + (service ? 'origins' : key));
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
    if (recoveryProfiles().some(i => i.id === options.service)) recoveryId = options.service;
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

function serviceList() {
  const configured = new Set(data?.profiles?.configuredServices || []);
  if (!configured.size) return document.createDocumentFragment();
  const interval = span('srv-interval', 'Alle 5 Min.');
  const list = div('services', div('srv-caption', span('ap-tiny', 'Dienste'), interval));
  function add(id, label, symbol) {
    if (!configured.has(id)) return;
    const dot = span('orb');
    dot.setAttribute('aria-hidden', 'true');
    const item = button(span('srv-name', label), () => {
      if (busy) return;
      const current = profile(id);
      settingTab = current ? 'instances' : id;
      go('settings');
      if (current?.values) profileEditor(current.service, current);
    }, 'srv');
    item.dataset.service = id;
    item.prepend(icon(symbol, true));
    item.append(span('srv-state'), dot);
    list.append(item);
  }
  for (const {id, name, service} of profiles()) add(id, name, services[service]);
  for (const [id, name] of Object.entries(sharedServices)) add(id, name, name);
  return list;
}

function paintServices() {
  const report = serviceReport?.version === data?.profiles?.version ? serviceReport?.services : null;
  for (const item of document.querySelectorAll('.services .srv')) {
    const id = item.dataset.service;
    const result = report?.[id];
    let status = Object.hasOwn(serviceStates, result?.status) ? result.status : 'unknown';
    const checked = timestamp(result?.checkedAt);
    if (status === 'online' && checked === '—') status = 'unknown';
    if (profile(id)?.enabled === false) status = 'disabled';
    const label = item.querySelector('.srv-name').textContent;
    const paused = id === 'qbit' && status === 'auth';
    const detail = paused
      ? 'Anmeldung abgelehnt. Automatische Anmeldeversuche pausieren. Zugangsdaten prüfen und Verbindung manuell testen.'
      : serviceStates[status];
    const description = [label, detail];
    if (checked !== '—') description.push('Zuletzt geprüft ' + checked);
    if (!['disabled', 'unknown'].includes(status) && !paused) {
      description.push('Prüfung alle 5 Min.');
    }
    const title = description.join(' · ');
    if (item.title === title) continue;
    item.title = title;
    item.setAttribute('aria-label', title + ' · Einstellungen öffnen');
    item.querySelector('.orb').dataset.status = status;
    item.querySelector('.srv-state').textContent = serviceStates[status];
  }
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
  $('sidebar').replaceChildren(brand(), mainLinks, serviceList(), div('side-end', div('railnav', link('settings')),
    repository()));
  const hamburger = iconButton('Menü', expanded ? 'x' : 'menu', () => {
    expanded = !expanded;
    navigation();
  });
  hamburger.setAttribute('aria-controls', 'menu');
  hamburger.setAttribute('aria-expanded', String(expanded));
  $('menu').hidden = !expanded;
  $('menu').replaceChildren(...Object.keys(menu).map(link), serviceList(), repository());
  paintServices();
  $('compact').replaceChildren(div('ap-flex', brand(), span('version', version)), div('ap-flex', reload(), themeToggle(), hamburger));

  const title = div('ap-flex', !Object.hasOwn(menu, page)
    ? iconButton('Zurück', 'back', () => go(previous, {back: true})) : null, node('h1', '', pages[page]));
  const tools = div('ap-flex', lastRead ? span('last-read', 'Stand ' + shortTime.format(lastRead)) : null, reload(), themeToggle());
  if (data && ['home', 'filters'].includes(page)) {
    tools.append(button('Release prüfen', () => go('test'), 'action', 'test'));
  }
  if (data && page === 'jobs') {
    const scan = button('Aufträge suchen', () => update({action: 'refresh', instance: recoveryId}), 'action', 'test');
    scan.disabled = inactive();
    scan.title = 'Offene Staffeln von ' + instanceName(recoveryId) + ' neu prüfen';
    tools.append(scan);
  }
  $('header').replaceChildren(title, tools);
  document.title = pages[page] + ' · ArrPorter';
}

function mergedJobs() {
  const all = new Map();
  for (const item of data.activity?.jobs || []) {
    if (Object.hasOwn(services, item.service)) all.set(jobKey(item), item);
  }
  for (const report of data.jobs || []) {
    const key = (report.instance || 'sonarr') + '/' + report.job;
    const existing = all.get(key);
    // A previous log error may still have an actionable recovery report.
    const resolved = ['cleaned', 'duplicate', 'transit', 'absent', 'unverified', 'superseded'].includes(existing?.status)
      || (existing?.status === 'error' && report.status === 'queued');
    const row = {...existing, ...report, service: 'sonarr', recovery: !resolved};
    if (existing?.title) row.title = existing.title;
    if (resolved) Object.assign(row, existing, {message: existing.message});
    if (row.status === 'ignored') row.issue = nfoFailed(row.message) ? 'NFO-Verknüpfung fehlgeschlagen' : '';
    row.season ??= existing?.season ?? report.season;
    // Only verified recovery reports have an expected episode count.
    if (Number.isInteger(report.expected) && report.expected > 0) row.releaseType = 'SeasonPack';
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
  if (job.service !== 'sonarr') return '';
  const label = Number.isInteger(job.season) ? 'Staffel ' + job.season : '';
  // The last individual import is not representative of a pending pack.
  if (job.recovery && job.episodeRecovery === true && job.status === 'blocked') {
    return label ? label + ' · Pack prüfen' : 'Staffelpack prüfen';
  }
  const prefix = label ? label + ' ' : '';
  if (job.releaseType === 'SeasonPack') return label ? prefix + 'Pack' : 'Staffelpack';
  const numbers = job.episodeNumbers;
  if (!numbers?.length) {
    if (job.releaseType === 'SingleEpisode') return prefix + 'Einzelfolge';
    if (job.releaseType === 'MultiEpisode') return prefix + 'Mehrere Folgen';
    return label;
  }
  if (numbers.length === 1) return prefix + 'Folge ' + numbers[0];
  const last = numbers[numbers.length - 1];
  const range = last - numbers[0] === numbers.length - 1;
  return prefix + 'Folgen ' + (range ? numbers[0] + '–' + last : numbers.join(', '));
}

function poster(job) {
  const art = span('poster h' + ((parseInt(job.job.slice(0, 4), 16) || 0) % 6), icon(job.service === 'radarr' ? 'movie' : 'tv'));
  if (job.cover && /^[0-9a-f]{64}$/.test(job.job)) {
    const img = node('img');
    img.alt = '';
    img.loading = 'lazy';
    img.decoding = 'async';
    img.onerror = () => img.remove();
    img.src = '/api/cover/' + encodeURIComponent(instanceOf(job)) + '/' + job.job;
    art.append(img);
  }
  return art;
}

function jobRow(job) {
  const service = instanceName(instanceOf(job));
  const clientHint = job.source === 'Blackhole' && job.client && sourceRule(job)?.kind !== 'client'
    && origin(job).toLowerCase() !== job.client.toLowerCase() ? job.client : '';
  const art = poster(job);
  const details = [season(job), job.issue, job.videos ? count(job.videos, 'Video', 'Videos') : '',
    Number.isFinite(job.sizeBytes) ? bytes(job.sizeBytes).join(' ') : '', job.recovery ? 'Staffelprüfung' : ''].filter(Boolean);
  if (!details.length) details.push(job.service === 'radarr' ? 'Film' : 'Serie');
  const name = span('ap-grow', span('jt', title(job)), span('js', details.join(' · '),
    span('compact-origin', ' · ' + service + ' · ' + (clientHint || origin(job)))));
  const row = button(span('ap-flex', art, name), () => {
    selected = jobKey(job);
    go('detail');
  }, 'jobline');
  row.dataset.job = jobKey(job);
  row.title = [job.release || title(job), job.issue].filter(Boolean).join(' · ');
  const updated = span('r-time', timestamp(job.updatedAt, true));
  updated.title = timestamp(job.updatedAt);
  const source = span('oh-label', icon(sourceIcon(sourceRule(job))),
    span('source-label', origin(job), clientHint ? node('small', '', clientHint) : null));
  source.title = clientHint ? origin(job) + ' · ' + clientHint : origin(job);
  const serviceCell = span('ap-flex src', icon(services[job.service], true), span('srv-name', service));
  serviceCell.title = service;
  row.append(source, serviceCell, badge(job), updated, span('r-chevron', icon('next')));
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
    const group = profiles().some(p => p.service === key && p.id !== key);
    const item = button(label, () => go('jobs', key === 'uppollo' ? {status: 'transit'} :
      {service: group ? '*' + key : key}), 'arr to-' + key);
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
    : profiles().some(p => p.enabled && (p.values || config)[p.service.toUpperCase() + '_AUTO_CLEANUP'])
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

function inactive(id = recoveryId) {
  const instance = profile(id);
  return !instance?.enabled || !['manual', 'auto'].includes(instance.mode) || instance.extrasOnly;
}

function recovery(id = recoveryId, picker = false) {
  const instance = profile(id);
  if (!instance?.enabled) return null;
  const explanation = {
    off: 'Die Wiederherstellung ist ausgeschaltet.',
    manual: 'Du gibst jedes geprüfte Staffelpaket einzeln für upPollo frei.',
    auto: 'Neue Liveimporte werden nach erfolgreicher Prüfung automatisch an upPollo übergeben.'
  };
  function setMode(mode) {
    const payload = {action: 'mode', instance: id, mode};
    if (mode === 'auto') {
      confirmAction('Automatische Übergabe aktivieren?', instance.name + ' · ' + explanation.auto, 'Automatik aktivieren', payload);
    } else update(payload);
  }
  const status = instance.extrasOnly ? 'Nur Extras ist aktiv. Die Wiederherstellung ist pausiert.'
    : instance.dryRun && !inactive(id) ? 'Der Testmodus sperrt die Übergabe an upPollo.'
      : explanation[instance.mode] || 'Die Wiederherstellung ist nicht eingerichtet.';
  const apps = recoveryProfiles();
  const target = picker && apps.length > 1 ? instanceSelect(apps, id, key => {
    recoveryId = key;
    render();
  }, 'Instanz für die Staffelsuche') : instance.name;
  return div('surface recovery',
    div('ap-grow', node('h3', 'ap-flex ap-wrap', icon('Sonarr', true), 'Staffeln wiederherstellen · ', target),
      note(status + (instance.canSetMode ? '' : ' Der Modus ist schreibgeschützt.'))),
    choose(modes, instance.mode, setMode, 'seg', !instance.canSetMode));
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
    if (key === 'service' && recoveryProfiles().some(p => p.id === value)) {
      recoveryId = value;
      navigation();
      const current = document.querySelector('#content .recovery');
      if (current) current.replaceWith(recovery(recoveryId, true));
    }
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
  const groups = {};
  for (const [service, name] of Object.entries(services)) {
    if (profiles().filter(i => i.service === service).length > 1) groups['*' + service] = name + ' · alle Instanzen';
  }
  selector('service', 'Alle Instanzen', {...groups, ...instanceOptions(profiles())});
  selector('source', 'Alle Quellen', Object.fromEntries(visibleSources().map(({name}) => [name, name])));
  selector('status', 'Alle Status', {recovery: 'Staffelprüfung',
    ...Object.fromEntries(Object.entries(statuses).map(([v, item]) => [v, item[0]]))});

  function showResults() {
    const {source, service, status} = tableFilter;
    const search = tableFilter.query.trim().toLowerCase();
    const matches = jobs.filter(job => (!source || origin(job) === source)
      && (!service || service === instanceOf(job) || service === '*' + job.service)
      && (!status || status === job.status || (status === 'recovery' && job.recovery))
      && [title(job), job.release, job.issue, season(job), job.job, instanceName(instanceOf(job)), origin(job), job.client, job.clientType]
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
  return div('', recovery(recoveryId, true), controls, results);
}

function jobId(id, label = 'Auftrags-ID') {
  const code = node('code', '', id);
  const status = span('ap-small');
  status.setAttribute('role', 'status');
  const copy = iconButton(label + ' kopieren', 'copy', async () => {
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
      status.textContent = 'Markiert. Jetzt kopieren.';
    }
  });
  return div('job-id ap-grow', div('ap-flex ap-wrap', label, copy, status), code);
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
  const service = instanceName(instanceOf(job));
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
      const result = await request('/api/log/' + encodeURIComponent(instanceOf(job)) + '/' + job.job, {signal: controller.signal});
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
  const job = jobs.find(row => jobKey(row) === selected);
  if (!job) return notice('Dieser Auftrag ist in der aktuellen Ansicht nicht mehr enthalten.', 'info');
  const id = instanceOf(job);
  const facts = node('dl', 'facts');
  function add(label, value) {
    if (value != null) facts.append(div('fact', node('dt', '', label), node('dd', '', value)));
  }
  add('Instanz', instanceName(id));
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
  if (job.recovery && job.episodeRecovery === true && job.status === 'tested') {
    add('Extras geprüft', 'Nur in den gesicherten Folgenordnern');
  }
  add('Dateien', job.files);
  if (Number.isFinite(job.sizeBytes)) add('Größe', bytes(job.sizeBytes).join(' '));
  if (job.recovery && profile(id)?.mode === 'auto' && typeof job.autoEligible === 'boolean' && !job.locked && !['queued', 'ignored'].includes(job.status)) {
    add('Übergabe', job.autoEligible ? 'Automatisch' : 'Manuell');
  }
  const actions = div('choice recovery-actions');
  if (job.recovery && !job.locked) {
    const ready = ['ready', 'tested'].includes(job.status);
    const preview = profile(id)?.dryRun !== false;
    const episodes = job.episodeRecovery === true;
    function control(action, text, primary = false) {
      const payload = {action, instance: id, job: job.job};
      const upload = action === 'apply' || action === 'apply-episodes';
      const item = button(text, () => {
        if (!upload && action !== 'test-episodes') return update(payload);
        const info = [instanceName(id), title(job), season(job),
          Number.isFinite(job.videos) && count(job.videos, 'Video', 'Videos'),
          Number.isFinite(job.extras) && count(job.extras, 'Extra', 'Extras')]
          .filter(Boolean).join(' · ') + (job.release ? '\n' + job.release : '');
        const scope = 'ArrPorter konnte den Staffel-Hauptordner nicht prüfen. ' +
          'Du bestätigst, dass außerhalb der Folgenordner keine weiteren NFOs oder Untertitel lagen.';
        if (action === 'test-episodes') {
          return confirmAction('Folgenordner prüfen?', info + '\n\n' + scope +
            '\n\nDer Testlauf prüft die gesicherten Folgenordner und die Zuordnung in Sonarr. Kein Upload.',
            'Bestätigen und testen', payload);
        }
        confirmAction('An upPollo übergeben?', info + (episodes ? '\n\n' + scope : '') +
          '\n\nNach erfolgreicher Prüfung sendet ArrPorter dieses Paket an upPollo.', 'Jetzt übergeben', payload);
      }, primary ? 'action' : 'action outline');
      item.disabled = inactive(id) || (upload && preview);
      if (upload || action === 'test-episodes') item.setAttribute('aria-haspopup', 'dialog');
      actions.append(item);
    }
    if (job.status === 'ignored') {
      actions.append(note(preview
        ? '„NFOs prüfen“ zeigt nur die geplanten Hardlinks. Der Auftrag bleibt ignoriert.'
        : '„NFOs verlinken“ legt gesicherte NFOs als Hardlinks neben die MKVs. Der Auftrag bleibt ignoriert. Kein Upload.'));
      control('nfos', preview ? 'NFOs prüfen' : 'NFOs verlinken');
      control('restore', 'Wieder aufnehmen');
    } else if (ready || ['waiting', 'blocked'].includes(job.status)) {
      actions.append(note(preview
        ? '„Ignorieren“ setzt den Auftrag auf ignoriert. Im Testmodus werden NFO-Hardlinks nur geplant. Kein Upload.'
        : 'Nach „Ignorieren“ legt ArrPorter gesicherte NFOs als Hardlinks direkt neben den MKVs im Medienordner ab. Kein Upload.'));
      control('ignore', 'Ignorieren');
      if (episodes && job.status === 'tested') {
        control('test-episodes', 'Folgenordner erneut prüfen');
        control('apply-episodes', 'An upPollo übergeben', true);
      } else {
        control('dry-run', 'Testlauf');
        if (episodes && job.status === 'blocked') control('test-episodes', 'Folgenordner prüfen', true);
        if (ready && !episodes) control('apply', 'An upPollo übergeben', true);
      }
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
    div('ap-flex detail-art', poster(job), div('ap-gap ap-grow',
      div('spread detail-heading', node('h2', '', [title(job), season(job)].filter(Boolean).join(' · ')), badge(job)),
      job.release ? node('code', 'release', job.release) : null)),
    description ? notice(description, ['blocked', 'error', 'unverified'].includes(job.status) || nfoFailed(message) ? 'block' : 'info') : null, facts,
    div('identity-bar', jobId(job.job), showLog),
    actions.childElementCount ? actions : null), job.recovery ? div('spaced', recovery(id)) : null);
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
  const rows = profiles().map(({id, service, name, values, enabled}) => {
    const status = data.activity?.services?.[id];
    const label = {ok: 'Erfolgreich', error: 'Fehler', unknown: 'Unklar'}[status?.cleanupStatus];
    const result = !enabled ? 'Instanz deaktiviert' : status?.cleanupAt
      ? (label || 'Unklar') + ' · ' + timestamp(status.cleanupAt) : 'Kein Cleanup-Protokoll verfügbar';
    const key = service.toUpperCase() + '_AUTO_CLEANUP';
    const active = (values || conf?.values)?.[key];
    if (typeof active !== 'boolean') return setting(name, result);
    const payload = profileAction('save', id, {[key]: !active});
    return setting(name, result, toggle('Cleanup für ' + name, active,
      () => active ? update(payload) : confirmAction('Cleanup für ' + name + ' aktivieren?',
        'ArrPorter darf geprüfte Transitdateien automatisch entfernen. Die Bibliothek bleibt erhalten.',
        'Aktivieren', payload), enabled && data.profiles?.editable));
  });
  return div('ap-gap', configNotice('general'), section('Automatischer Cleanup', ...rows,
    conf?.values ? secondsSetting('CLEANUP_INTERVAL', 'Prüfintervall', 'Für alle Instanzen.', 10) : null),
    note('Die Schalter zeigen die Konfiguration. Der letzte protokollierte Lauf gibt Auskunft über das Ergebnis.'),
    button('Bereinigte Aufträge anzeigen', () => go('jobs', {status: 'cleaned'}), 'link', 'arrow'));
}

// Instance forms only submit changed fields. Never render, persist or echo stored secrets.
const profileAction = (op, id, values = {}) =>
  ({action: 'profile', op, id, values, version: data.profiles?.version});
const connections = new Map();
const profileTabs = {instances: 'Instanzen', general: 'Allgemein', ...sharedServices,
  checks: 'Release-Prüfung', start: 'Einrichtung'};

function showTab(next) {
  if (busy) return;
  settingTab = next;
  feedback('');
  render();
}

function inputField(label, placeholder = '', type = 'text', value = '') {
  const input = node('input');
  input.type = type;
  input.placeholder = placeholder;
  input.value = value ?? '';
  input.autocomplete = type === 'password' ? 'new-password' : 'off';
  input.spellcheck = false;
  input.setAttribute('aria-label', label);
  return input;
}

const field = (label, input, hint) => node('label', 'origin-field', label, input, hint ? note(hint) : null);

function connectionBadge(status) {
  if (!status) return document.createDocumentFragment();
  const badge = span('status', icon(status.ok ? 'ok' : 'fail'), status.ok ? 'Test OK' : 'Test fehlgeschlagen');
  badge.title = 'Letzter manueller Verbindungstest';
  badge.dataset.tone = status.ok ? 'ok' : 'danger';
  return badge;
}

function postProfile(payload) {
  return request('/api/action', {
    method: 'POST',
    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': data.csrf},
    body: JSON.stringify(payload)
  });
}

// Keep the editor open for validation failures and connection tests.
function profileEditor(service, item, shared = false) {
  const create = !item && !shared;
  const values = item?.values || {};
  const prefix = service.toUpperCase();
  const qbit = service === 'qbit';
  const label = shared ? profileTabs[service] : services[service];
  const urlKey = prefix + '_URL';
  const secretKey = qbit ? 'QBIT_PASS' : shared ? 'API_KEY' : prefix + '_API_KEY';
  const secretSaved = qbit ? item?.hasPassword : item?.hasKey;
  const dialog = node('dialog', 'profile-editor');
  const caption = node('h2', 'ap-flex', icon(label, true), create ? label + ' hinzufügen' : (item.name || label) + ' bearbeiten');
  caption.id = 'profile-title';
  dialog.setAttribute('aria-labelledby', caption.id);
  const close = iconButton('Schließen', 'x', () => dialog.close());
  const form = node('form', 'ap-gap');
  // Required fields depend on the operation, especially Sonarr without uploads.
  form.noValidate = true;
  const fields = new Map();
  const grid = (...children) => div('profile-grid', ...children);
  const active = {};
  const defaults = {};
  const flags = div('surface');
  const status = div('');
  status.setAttribute('role', 'status');
  const check = div('ap-flex ap-wrap');
  const test = button('Verbindung testen', () => submit(true), 'action outline', 'test');
  const saveButton = button(create ? 'Hinzufügen' : 'Speichern', null, 'action', create ? 'plus' : 'save');
  saveButton.type = 'submit';
  saveButton.disabled = !data.profiles.editable;
  const footer = div('choice', button('Abbrechen', () => dialog.close(), 'action outline'), saveButton);
  let name, suffix, template;
  const currentId = () => create ? service + '-' + suffix.value : shared ? service : item.id;
  let tested = create ? null : connections.get(currentId());
  function showTest() {
    check.replaceChildren(test, connectionBadge(tested));
  }
  function invalidate() {
    tested = null;
    showTest();
    status.replaceChildren();
  }
  function addInput(key, title, placeholder = '', type = 'text') {
    const input = inputField(title, placeholder, type, values[key]);
    fields.set(key, input);
    return input;
  }
  function addFlag(key, text, hint, value) {
    defaults[key] = value;
    active[key] = value;
    const control = toggle(text, value, () => {
      active[key] = !active[key];
      syncFlag(key);
    }, true);
    control.dataset.field = key;
    flags.append(setting(text, hint, control));
  }
  function syncFlag(key) {
    const control = flags.querySelector('[data-field="' + key + '"]');
    control.setAttribute('aria-checked', String(active[key]));
    control.querySelector('.stext').textContent = active[key] ? 'Ein' : 'Aus';
  }
  if (!shared) {
    name = inputField('Anzeigename', service === 'radarr' ? 'Radarr 4K' : 'Sonarr Anime', 'text', item?.name);
    name.required = true;
    name.maxLength = 64;
    if (create) {
      suffix = inputField('Kennung', service === 'radarr' ? '4k' : 'anime');
      suffix.required = true;
      suffix.maxLength = 40;
      suffix.pattern = '[a-z0-9][a-z0-9\\x2d]{0,39}';
      suffix.oninput = () => {
        suffix.setCustomValidity('');
        const path = fields.get(prefix + '_TRANSIT_BASE');
        if (!path.dataset.custom) path.value = suffix.value ? '/data/arrporter-transit/' + currentId() : '';
      };
      form.append(grid(field('Anzeigename', name), field('Kennung', suffix, 'Kleinbuchstaben, Zahlen und Bindestriche. Die Kennung bleibt fest.')));
      const choices = profiles().filter(p => p.service === service);
      template = instanceSelect([{id: '', name: 'Standardwerte'}, ...choices], '', copyOptions, 'Vorlage');
      form.append(field('Einstellungen übernehmen', template, 'Kopiert Filter und Importoptionen. Trage Adresse, Zugangsdaten und Pfade für die neue Instanz ein.'));
    } else {
      form.append(field('Anzeigename', name, 'Kennung · ' + item.id));
    }
    addFlag('enabled', 'Instanz aktiv', 'Verarbeitet neue Ereignisse dieses Dienstes.', item?.enabled ?? true);
  }
  const url = addInput(urlKey, 'Server-Adresse', {radarr: 'http://radarr:7878', sonarr: 'http://sonarr:8989',
    qbit: 'http://qbittorrent:8080', uppollo: 'http://uppollo:8080/api/upload'}[service], 'url');
  const password = addInput(secretKey, qbit ? 'Passwort' : 'API-Key', secretSaved ? 'Gespeichert · leer lassen zum Behalten' : '', 'password');
  const username = qbit ? addInput('QBIT_USER', 'Benutzername') : null;
  for (const input of [url, username, password].filter(Boolean)) input.oninput = invalidate;
  const secret = field(qbit ? 'Passwort' : 'API-Key', password, secretSaved ?
    'Bei einer neuen Adresse' + (qbit ? ' oder einem neuen Benutzernamen' : '') + ' erneut eingeben.' :
    shared ? '' : 'In ' + label + ' unter Einstellungen → Allgemein → Sicherheit.');
  const host = field('Server-Adresse', url, service === 'uppollo' ? 'Upload-Adresse mit dem vollständigen API-Pfad.' : '');
  form.append(username ? div('ap-gap', host, grid(field('Benutzername', username), secret)) : grid(host, secret),
    check, status);
  if (shared) {
    if (qbit) {
      form.append(field('Upload-Verzeichnis', addInput('CLIENT_UPLOAD_BASE', 'Upload-Verzeichnis', '/data/torrents/upload')),
        grid(field('Sondergruppe', addInput('SPECIAL_GROUP', 'Sondergruppe'), 'Optionaler Gruppenname.'),
          field('Verzeichnis der Sondergruppe', addInput('CLIENT_SPECIAL_BASE', 'Verzeichnis der Sondergruppe'))));
    } else {
      form.append(field('Logverzeichnis', addInput('UPPOLLO_LOG_DIR', 'Logverzeichnis', '/uppollo-logs'),
        'Muss für den automatischen Cleanup in Radarr und Sonarr lesbar sein.'));
    }
  } else {
    const transit = addInput(prefix + '_TRANSIT_BASE', 'Transitverzeichnis');
    transit.required = true;
    transit.oninput = () => { transit.dataset.custom = 'yes'; };
    const blackhole = addInput(service === 'sonarr' ? 'BLACKHOLE_BASE' : 'RADARR_BLACKHOLE_BASE', 'Blackhole-Verzeichnis');
    form.append(grid(field('Transitverzeichnis', transit, 'Eigener absoluter Pfad. Bei einer Änderung bleiben alte Aufträge am bisherigen Ort.'),
      field('Blackhole-Verzeichnis', blackhole, 'Optionaler Downloadordner aus Sicht von ' + label + '.')));
    addFlag(prefix + '_DRY_RUN', 'Testmodus', 'Prüft den Import ohne Übergabe an upPollo.', values[prefix + '_DRY_RUN'] ?? true);
    if (service === 'sonarr') addFlag('SONARR_EXTRAS_ONLY', 'Nur Extras', 'Verlinkt nur Extras in der Mediathek. Pausiert die Übergabe und die Wiederherstellung.', values.SONARR_EXTRAS_ONLY ?? false);
    addFlag(prefix + '_AUTO_CLEANUP', 'Automatischer Cleanup', 'Entfernt nur geprüfte Transitdateien.', values[prefix + '_AUTO_CLEANUP'] ?? false);
    form.append(flags);
    if (service === 'sonarr') {
      const mode = node('select');
      mode.setAttribute('aria-label', 'Staffeln wiederherstellen');
      for (const [value, text] of Object.entries(modes)) mode.add(new Option(text, value));
      mode.value = values.SONARR_PACK_RECOVERY || 'manual';
      fields.set('SONARR_PACK_RECOVERY', mode);
      const delay = addInput('SONARR_PACK_RECOVERY_DELAY', 'Wartezeit in Sekunden', '', 'number');
      delay.value = values.SONARR_PACK_RECOVERY_DELAY ?? 600;
      delay.required = true;
      delay.min = 60;
      delay.max = 86400;
      form.append(grid(field('Staffeln wiederherstellen', mode, 'Bei fehlender Abschlussmeldung von Sonarr.'),
        field('Wartezeit in Sekunden', delay, '60 bis 86.400 Sekunden.')));
    }
    if (item?.script) form.append(jobId(item.script, 'Skriptpfad'));
  }
  function copyOptions(id) {
    const original = profile(id)?.values || {};
    for (const key of Object.keys(active)) {
      if (key === 'enabled') continue;
      active[key] = original[key] ?? defaults[key];
      syncFlag(key);
    }
    if (service === 'sonarr') {
      fields.get('SONARR_PACK_RECOVERY').value = original.SONARR_PACK_RECOVERY || 'manual';
      fields.get('SONARR_PACK_RECOVERY_DELAY').value = original.SONARR_PACK_RECOVERY_DELAY ?? 600;
    }
  }
  function changes(testOnly) {
    const payload = profileAction(testOnly ? 'test' : create ? 'add' : 'save', !testOnly && shared ? 'shared' : currentId());
    for (const [key, input] of fields) {
      if (testOnly && ![url, username, password].includes(input)) continue;
      const value = input === password ? input.value : input.type === 'number' ? input.valueAsNumber : input.value.trim();
      if (input === password && !value) continue;
      if (value !== (values[key] ?? '')) payload.values[key] = value;
    }
    if (!testOnly && !shared) {
      if (name.value.trim() !== item?.name) payload.name = name.value.trim();
      if (active.enabled !== item?.enabled) payload.enabled = active.enabled;
      if (create && template.value) payload.copyFrom = template.value;
      for (const [key, value] of Object.entries(active)) {
        if (key !== 'enabled' && value !== values[key]) payload.values[key] = value;
      }
    }
    return payload;
  }
  async function submit(testOnly) {
    if (busy) return;
    if (create) suffix.setCustomValidity(profile(currentId()) ? 'Diese Kennung ist bereits vergeben.' : '');
    const changedAddress = url.value.trim() !== (values[urlKey] || '') ||
      (qbit && username.value.trim() !== (values.QBIT_USER || ''));
    // A settings-only edit must also work for local Sonarr extras without credentials.
    const regularImport = !active.SONARR_EXTRAS_ONLY && (create || (active.enabled &&
      (values.SONARR_EXTRAS_ONLY || item?.enabled === false)));
    const needConnection = testOnly || regularImport || changedAddress || password.value !== '';
    url.required = needConnection;
    if (username) username.required = needConnection;
    password.required = needConnection && (!secretSaved || changedAddress);
    if (testOnly ? [suffix, url, username, password].some(input => input && !input.reportValidity()) : !form.reportValidity()) return;
    const payload = changes(testOnly);
    if (!testOnly && !shared) {
      const warnings = [];
      if (active.enabled && !active[prefix + '_DRY_RUN'] && !active.SONARR_EXTRAS_ONLY &&
          (payload.values[prefix + '_DRY_RUN'] === false || payload.values.SONARR_EXTRAS_ONLY === false || payload.enabled === true)) {
        warnings.push('Neue Importe können an upPollo übergeben werden.');
      }
      if (payload.values[prefix + '_AUTO_CLEANUP']) warnings.push('Der Cleanup darf geprüfte Transitdateien entfernen.');
      if (payload.values.SONARR_PACK_RECOVERY === 'auto') warnings.push('Sonarr darf geprüfte Staffeln automatisch übergeben.');
      if (warnings.length && !window.confirm(warnings.join('\n') + '\n\nÄnderungen speichern?')) return;
    }
    busy = true;
    form.inert = true;
    close.disabled = true;
    status.replaceChildren(note(testOnly ? 'Verbindung wird geprüft …' : 'Einstellungen werden gespeichert …'));
    let response;
    try {
      response = await postProfile(payload);
    } catch (reason) {
      if (testOnly) {
        tested = {ok: false};
        showTest();
      }
      status.replaceChildren(notice(reason instanceof TypeError ? 'ArrPorter nicht erreichbar.' : reason.message, 'block'));
      status.scrollIntoView({block: 'nearest'});
      return;
    } finally {
      busy = false;
      form.inert = false;
      close.disabled = false;
      if (testOnly && !create) refreshServices();
    }
    if (testOnly) {
      tested = {ok: true};
      showTest();
      status.replaceChildren(notice(response.message));
      return;
    }
    const id = currentId();
    dialog.close();
    await update();
    if (data) {
      if (tested) connections.set(id, tested);
      else connections.delete(id);
      render();
      feedback(response.message);
    }
  }
  const body = div('profile-body ap-gap', ...form.children);
  form.append(body, footer);
  form.noValidate = true;
  form.onsubmit = event => {
    event.preventDefault();
    if (!saveButton.disabled) submit(false);
  };
  dialog.append(div('spread', caption, close), form);
  dialog.oncancel = event => { if (busy) event.preventDefault(); };
  dialog.onclose = () => { password.value = ''; dialog.remove(); };
  document.body.append(dialog);
  showTest();
  dialog.showModal();
}

function testButton(id) {
  const result = div('ap-flex', connectionBadge(connections.get(id)));
  const test = button('Verbindung testen', async () => {
    test.disabled = true;
    result.replaceChildren(note('Prüfe …'));
    let response, error;
    try {
      response = await postProfile(profileAction('test', id));
    } catch (reason) {
      error = reason;
    }
    refreshServices();
    if (!result.isConnected) return;
    test.disabled = false;
    const state = {ok: !error};
    connections.set(id, state);
    result.replaceChildren(connectionBadge(state));
    feedback(error instanceof TypeError ? 'ArrPorter nicht erreichbar.' : error?.message || response?.message, !!error);
  }, 'link', 'test');
  return div('ap-flex ap-wrap probe', result, test);
}

function chooseNewService() {
  const choices = div('ap-gap');
  const dialog = sourceDialog('Instanz hinzufügen', choices);
  for (const [service, name] of Object.entries(services)) {
    const pick = button(span('ap-grow', name, note(service === 'radarr' ? 'Filme' : 'Serien')), () => {
      dialog.close();
      profileEditor(service);
    }, 'surface ap-pad new-instance');
    pick.prepend(icon(name, true));
    pick.append(icon('next'));
    choices.append(pick);
  }
}

function instanceList() {
  const records = profiles();
  const add = button('Instanz hinzufügen', chooseNewService, 'action', 'plus');
  add.disabled = !data.profiles.editable || records.length >= 32;
  const list = div('profile-list surface');
  for (const item of records) {
    const {id, name, service, values, script} = item;
    const address = values[service.toUpperCase() + '_URL'];
    const caption = div('ap-flex profile-name', icon(services[service], true),
      div('ap-grow', node('h3', '', name), note(address || 'Adresse fehlt')));
    const more = div('ap-flex profile-actions',
      button('Filter', () => { app = id; go('filters'); }, 'link', 'filters'),
      iconButton(name + ' bearbeiten', 'edit', () => profileEditor(service, item)));
    if (service !== id && data.profiles.editable) {
      more.append(iconButton(name + ' entfernen', 'trash', () => confirmAction('Instanz entfernen?',
        'Trenne zuerst das Skript in ' + name + '. Die Einstellungen werden archiviert. Medien und Transit bleiben erhalten. Die Kennung ' +
        id + ' bleibt reserviert.', 'Archivieren', profileAction('remove', id))));
    }
    const status = !item.enabled ? 'Deaktiviert' : item.dryRun ? 'Testmodus' : item.extrasOnly ? 'Nur Extras' : 'Live';
    const tag = span('status', status);
    tag.dataset.tone = !item.enabled ? '' : item.dryRun ? 'on' : item.extrasOnly ? 'warn' : 'ok';
    list.append(div('profile-row', div('instance-head', caption, tag,
      item.hasKey && address ? testButton(id) : button('Einrichten', () => profileEditor(service, item), 'link', 'settings'),
      more), script ? jobId(script, 'Skriptpfad') : null));
  }
  return div('ap-gap', div('spread', node('h2', '', 'Radarr und Sonarr'), add), list,
    note('Trage den Skriptpfad in der zugehörigen Instanz ein. Die Pfade gelten aus Sicht des jeweiligen Dienstes.'),
    button('Einrichtung Schritt für Schritt', () => showTab('start'), 'link', 'arrow'));
}

function sharedService(id) {
  const shared = data.profiles.shared;
  const fields = shared.values;
  const qbit = id === 'qbit';
  const title = profileTabs[id];
  const hasSecret = qbit ? shared.hasPassword : shared.hasKey;
  const address = qbit ? fields.QBIT_URL : fields.UPPOLLO_URL;
  const info = qbit
    ? 'Für Quellprüfungen und den Abgleich beim Cleanup. Die Verbindung gilt für alle Instanzen.'
    : 'Alle Instanzen verwenden diesen Endpunkt für die Übergabe. Ein Verbindungstest legt keinen Upload an.';
  const edit = button(hasSecret ? 'Bearbeiten' : 'Einrichten', () => profileEditor(id, shared, true), 'action', 'edit');
  return div('ap-gap', div('spread', node('h2', 'ap-flex', icon(title, true), title), edit),
    div('surface', setting('Server-Adresse', address || 'Noch nicht eingerichtet', hasSecret && address ? testButton(id) : null),
      setting(qbit ? 'Passwort' : 'API-Key', hasSecret ? 'Gespeichert' : 'Noch nicht hinterlegt'),
      qbit ? setting('Benutzername', fields.QBIT_USER || '—') : null,
      qbit ? setting('Upload-Verzeichnis', fields.CLIENT_UPLOAD_BASE) : setting('Logverzeichnis', fields.UPPOLLO_LOG_DIR),
      qbit ? setting('Sondergruppe', fields.SPECIAL_GROUP ? fields.SPECIAL_GROUP + ' · ' + fields.CLIENT_SPECIAL_BASE : 'Aus') : null),
    note(info));
}

function generalSettings() {
  const language = node('select', 'profile-picker');
  language.setAttribute('aria-label', 'Titelsprache');
  const choices = {library: 'Wie in Radarr und Sonarr', de: 'Deutsch', en: 'Englisch', original: 'Originaltitel'};
  for (const [id, label] of Object.entries(choices)) language.add(new Option(label, id));
  language.value = data.profiles.shared.values.TITLE_LANGUAGE || 'library';
  language.disabled = !data.profiles.editable;
  language.onchange = () => update(profileAction('save', 'shared', {TITLE_LANGUAGE: language.value}));
  return section('Anzeige und Verarbeitung',
    setting('Titelsprache', 'Fehlt eine eindeutige Übersetzung, bleibt der Bibliothekstitel sichtbar. Die Wahl wird sofort gespeichert.', language),
    setting('Importoptionen', 'Testmodus, Extras und Wiederherstellung lassen sich für jede Instanz einzeln anpassen.',
      button('Instanzen', () => showTab('instances'), 'link', 'arrow')),
    setting('Automatischer Cleanup', 'Aktiviere die Bereinigung pro Instanz und wähle das gemeinsame Intervall.',
      button('Cleanup', () => go('clean'), 'link', 'arrow')));
}

function releaseChecks() {
  function check(key, label, info) {
    const value = data.profiles.shared.values[key];
    return setting(label, info, toggle(label, value, () => {
      const payload = profileAction('save', 'shared', {[key]: !value});
      if (value) confirmAction(label + ' ausschalten?', 'Die Prüfung entfällt für alle Radarr- und Sonarr-Instanzen.',
        'Ausschalten', payload);
      else update(payload);
    }, data.profiles.editable));
  }
  return div('ap-gap', section('Gemeinsame Prüfungen',
    check('XREL_CHECK', 'xREL', 'Gleicht bei bekannten Releases die Schreibweise von MKV-Dateinamen ab.'),
    check('SRRDB_CHECK', 'srrDB', 'Prüft Originalnamen und CRC32-Prüfsummen und lädt bei Bedarf die Original-NFO.')),
    button('Filter pro Instanz bearbeiten', () => go('filters'), 'link', 'filters'));
}

function setupGuide() {
  const steps = profiles().map(item => {
    const triggers = item.service === 'radarr' ? 'On Import und On Upgrade' :
      'On Grab, On File Import, On File Upgrade und On Import Complete';
    return div('setup-hook', node('h3', 'ap-flex', icon(services[item.service], true), item.name),
      jobId(item.script, 'Skriptpfad'), note('Aktiviere ' + triggers + '.'));
  });
  return div('ap-gap', section('1. Verbindungen einrichten',
    setting('Radarr und Sonarr', 'Hinterlege die Server-Adresse und den API-Key jeder Instanz. Verwende getrennte Transitverzeichnisse auf demselben Dateisystem wie die Medien.',
      button('Instanzen', () => showTab('instances'), 'link', 'arrow')),
    setting('upPollo', 'Trage Upload-Adresse, API-Key und Logverzeichnis ein und teste die Verbindung.',
      button('upPollo', () => showTab('uppollo'), 'link', 'arrow')),
    setting('qBittorrent', 'Hinterlege für Torrent-Quellen und Cleanup die Zugangsdaten und den Upload-Pfad.',
      button('qBittorrent', () => showTab('qbit'), 'link', 'arrow'))),
    section('2. Skripte verbinden', div('ap-pad ap-gap',
      note('Öffne in der jeweiligen Instanz Einstellungen → Verbindungen → Custom Script. Bearbeite vorhandene Einträge, damit jeder Import nur einmal läuft. Prüfe den Pfad aus Sicht des Dienstes und speichere nach einem erfolgreichen Test.'),
      ...steps)),
    section('3. Probelauf prüfen', setting('Einen Import im Testmodus durchführen',
      'Prüfe die Auftragsdetails und das Protokoll. Schalte den Testmodus erst nach einem erfolgreichen Probelauf in der jeweiligen Instanz aus.',
      button('Aufträge', () => go('jobs'), 'link', 'arrow'))));
}

function settings() {
  const config = data.profiles;
  if (!config) return notice('Instanzen sind nicht verfügbar. Aktualisiere die Ansicht.', 'block');
  const setup = !profiles().some(p => p.hasKey) && settingTab === 'instances';
  const tabs = choose(profileTabs, settingTab, showTab, 'tabs');
  const panel = {instances: instanceList, general: generalSettings, uppollo: () => sharedService('uppollo'),
    qbit: () => sharedService('qbit'), checks: releaseChecks, start: setupGuide}[settingTab];
  return div('preferences', config.message ? notice(config.message, 'block') : null,
    setup ? div('spread surface ap-pad', div('ap-grow', node('h3', '', 'ArrPorter einrichten'),
      note('Verbinde deine Dienste und starte mit einem Probelauf.')), button('Loslegen', () => showTab('start'), 'action', 'arrow')) : null,
    tabs, panel(), note('Die Oberfläche speichert Änderungen in derselben Konfiguration wie die Skripte. HTTP ohne Anmeldung nur im vertrauenswürdigen Heimnetz verwenden.'));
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
    save(app, key, result, ['Filtereintrag entfernen?', instanceName(app) + ' · ' + label + ' · ' + name, 'Entfernen']);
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

function instanceSelect(items, id, select, label) {
  const picker = node('select', 'profile-picker');
  picker.setAttribute('aria-label', label);
  for (const record of items) picker.add(new Option(record.name, record.id));
  picker.value = id;
  picker.onchange = () => select(picker.value);
  return picker;
}

function appPicker() {
  const select = next => {
    app = next;
    render();
  };
  return profiles().length > 3 ? instanceSelect(profiles(), app, select, 'Instanz für Filter')
    : choose(instanceOptions(profiles()), app, select);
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
    return notice('Für ' + instanceName(app) + ' sind keine Filter verfügbar.', 'block');
  }
  const text = value.toLowerCase().replace(/\.mkv$/, '');
  const separators = profile(app)?.service === 'sonarr' ? '-. _/' : '-. _';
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
  if (profile(app)?.service === 'radarr') {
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
    warnings.push(note('Pro Instanz werden bis zu 64 aktuelle Aufträge geladen. Die Summen beziehen sich auf die geladenen Einträge.'));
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
  if (data?.profiles?.version !== snapshot.profiles?.version) connections.clear();
  data = snapshot;
  if (!profile(app)) app = profiles()[0]?.id || 'sonarr';
  if (!recoveryProfiles().some(p => p.id === recoveryId)) recoveryId = recoveryProfiles()[0]?.id || 'sonarr';
  if (tableFilter.service && !profile(tableFilter.service) && !tableFilter.service.startsWith('*')) tableFilter.service = '';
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
    refreshServices();
    return;
  }
  if (previousData.version !== data.version || previousData.profiles?.version !== data.profiles?.version) {
    navigation();
    refreshServices();
  } else document.querySelector('.last-read').textContent = 'Stand ' + shortTime.format(lastRead);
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

function stopServices() {
  clearTimeout(serviceTimer);
  serviceRequest?.abort();
  serviceRequest = null;
}

// Read the server's shared cache on every page. Only the server runs the five-minute API checks.
async function refreshServices() {
  stopServices();
  if (document.hidden || !data?.profiles?.version || !data.profiles.configuredServices?.length) return;
  const controller = new AbortController();
  serviceRequest = controller;
  const timeout = setTimeout(() => controller.abort(), 10000);
  let report;
  try {
    report = await request('/api/services', {signal: controller.signal});
  } catch {
    // A cached green dot is misleading when ArrPorter cannot be reached.
  } finally {
    clearTimeout(timeout);
  }
  if (serviceRequest !== controller) return;
  serviceRequest = null;
  serviceReport = report?.version === data?.profiles?.version ? report : null;
  paintServices();
  const checking = Object.values(serviceReport?.services || {}).some(item => item?.status === 'checking');
  serviceTimer = setTimeout(refreshServices, checking ? 2000 : 30000);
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
  refreshServices();
  if (error) {
    feedback(error instanceof TypeError ? 'Verbindung zu ArrPorter unterbrochen. Bitte aktualisiere die Anzeige.' : error.message, true);
  } else feedback(success, nfoFailed(success));
  scheduleRefresh();
}

document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    stopRefresh();
    stopServices();
    serviceReport = null;
    paintServices();
  } else {
    refreshHome(true);
    refreshServices();
  }
});
systemDark.addEventListener('change', navigation);
update();
