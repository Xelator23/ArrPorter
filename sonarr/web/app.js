'use strict';

const el = id => document.getElementById(id);
const labels = Object.freeze({
  waiting: 'Wartend', blocked: 'Blockiert', ready: 'Bereit',
  tested: 'Geprüft', queued: 'Übergeben', ignored: 'Ignoriert'
});
const modes = {
  off: 'Die Wiederherstellung ist deaktiviert. Reguläre Importe laufen weiter.',
  manual: 'Du gibst jedes geprüfte Staffelpaket einzeln für upPollo frei.',
  auto: 'Neue Liveimporte werden nach erfolgreicher Prüfung automatisch übergeben.'
};
const mobile = window.matchMedia('(max-width: 820px)');
const shortTime = new Intl.DateTimeFormat('de-DE', { timeStyle: 'short' });
const dateTime = new Intl.DateTimeFormat('de-DE', { dateStyle: 'medium', timeStyle: 'short' });
let data = null;
let selected = null;
let busy = false;

function notice(id, text) {
  el(id).textContent = text || '';
  el(id).hidden = !text;
}

function status(badge, job) {
  badge.dataset.state = job.status;
  badge.textContent = Object.hasOwn(labels, job.status) ? labels[job.status] : 'Unbekannt';
}

function title(job) {
  return job.title || job.release || 'Staffelpaket';
}

function season(job) {
  return /^\d+$/.test(job.season) ? 'Staffel ' + job.season : '';
}

function videoCount(count) {
  return Number.isInteger(count) ? count + (count === 1 ? ' Video' : ' Videos') : '';
}

function inactive() {
  return !data || data.mode === 'off' || data.extrasOnly;
}

function controls() {
  document.body.setAttribute('aria-busy', String(busy));
  el('reload').disabled = busy;
  el('scan').disabled = busy || inactive();
  for (const button of el('modes').children) {
    const active = data?.mode === button.dataset.mode;
    button.setAttribute('aria-pressed', String(active));
    button.disabled = busy || !data?.canSetMode || active;
  }
  for (const button of el('actions').children) {
    button.disabled = busy || inactive() || (button.id === 'apply' && data.dryRun);
  }
}

function showJobs() {
  if (!data) return;
  const filter = el('filter').value;
  const query = el('query').value.trim().toLowerCase();
  const matches = data.jobs.filter(job => (!filter || filter === job.status)
    && [job.title, job.release, season(job), job.job].some(value => value?.toLowerCase().includes(query)));
  if (!matches.some(job => job.job === selected)) {
    selected = matches[0]?.job;
    el('workspace').classList.remove('selected');
  }
  el('count').textContent = matches.length === data.jobs.length ? String(matches.length)
    : matches.length + ' / ' + data.jobs.length;
  el('no-results').hidden = matches.length > 0;

  const items = matches.map(job => {
    const button = document.createElement('button');
    button.type = 'button';
    button.dataset.id = job.job;
    const icon = document.createElement('span');
    icon.className = 'film';
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS(svg.namespaceURI, 'use');
    use.setAttribute('href', '#layers');
    svg.append(use);
    icon.append(svg);
    const summary = document.createElement('span');
    summary.className = 'summary';
    const name = document.createElement('span');
    name.textContent = title(job);
    const sub = document.createElement('span');
    sub.textContent = [season(job), videoCount(job.videos)].filter(Boolean).join(' · ');
    summary.append(name, sub);
    const badge = document.createElement('span');
    badge.className = 'badge';
    status(badge, job);
    button.append(icon, summary, badge);
    button.addEventListener('click', () => {
      selected = job.job;
      showDetails();
      el('workspace').classList.add('selected');
      if (mobile.matches) {
        el('selected-title').focus({ preventScroll: true });
        el('workspace').scrollIntoView();
      }
    });
    return button;
  });
  el('jobs').replaceChildren(...items);
  showDetails();
}

function showDetails() {
  const job = data.jobs.find(row => row.job === selected);
  el('details').hidden = !job;
  for (const button of el('jobs').children) {
    button.setAttribute('aria-current', String(button.dataset.id === selected));
  }
  if (!job) return;
  el('selected-title').textContent = [title(job), season(job)].filter(Boolean).join(' · ');
  status(el('status'), job);
  notice('release', job.title ? job.release : '');
  notice('message', job.message);
  el('message').dataset.state = job.status;
  el('job-id').textContent = job.job;
  el('job-id').parentElement.open = false;

  const facts = el('facts');
  facts.replaceChildren();
  function add(label, value) {
    if (value == null) return;
    const row = document.createElement('div');
    row.className = 'fact';
    const key = document.createElement('dt');
    key.textContent = label;
    const field = document.createElement('dd');
    field.textContent = value;
    row.append(key, field);
    facts.append(row);
  }
  add('Folgen laut Sonarr', job.expected);
  add('Folgen laut Scene-Nummerierung', job.scene);
  add('Videodateien', job.videos);
  add('Mehrfachmeldungen', job.duplicates);
  add('Extras', job.extras);
  if (data.mode === 'auto' && typeof job.autoEligible === 'boolean' && !job.locked && job.status !== 'queued') {
    add('Übergabe', job.autoEligible ? 'Automatisch' : 'Manuell');
  }
  if (Number.isFinite(Date.parse(job.updatedAt))) add('Aktualisiert', dateTime.format(new Date(job.updatedAt)));

  const ready = ['ready', 'tested'].includes(job.status);
  const review = !job.locked && (ready || ['waiting', 'blocked'].includes(job.status));
  el('ignore').hidden = !review;
  el('restore').hidden = job.status !== 'ignored';
  el('trial').hidden = !review;
  el('apply').hidden = !ready;
  controls();
}

function render() {
  const stamp = shortTime.format(new Date());
  el('last-read').textContent = 'Abgerufen um ' + stamp;
  el('mode-info').textContent = modes[data.mode];
  el('config-only').hidden = data.canSetMode;
  notice('restriction', data.extrasOnly
    ? 'Sonarr übernimmt nur Extras. Die Wiederherstellung ist pausiert.'
    : data.dryRun ? 'Der Testmodus ist aktiv. Die Übergabe an upPollo ist gesperrt.' : '');
  el('workspace').hidden = !data.jobs.length;
  el('empty').hidden = data.jobs.length > 0;
  el('empty-title').textContent = 'Keine Aufträge vorhanden';
  el('empty-message').textContent = inactive()
    ? 'Die Wiederherstellung ist derzeit inaktiv.'
    : '„Aufträge suchen“ prüft gespeicherte Importe, ohne einen Upload zu starten.';
  showJobs();
}

async function request(path, options) {
  const response = await fetch(path, { cache: 'no-store', credentials: 'same-origin', ...options });
  if (response.status === 401) throw new Error('Bitte lade die Seite neu und melde dich erneut an.');
  const result = await response.json().catch(() => null);
  if (!response.ok || !result) {
    throw new Error(result?.error || 'ArrPorter konnte die Anfrage nicht bearbeiten (HTTP ' + response.status + ').');
  }
  return result;
}

async function update(payload) {
  if (busy) return;
  busy = true;
  controls();
  notice('problem', '');
  notice('feedback', payload ? 'Auftrag wird verarbeitet …' : '');
  let error;
  if (payload) {
    try {
      const result = await request('/api/action', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': data.csrf },
        body: JSON.stringify(payload)
      });
      notice('feedback', result.message || 'Aktion abgeschlossen.');
    } catch (reason) {
      notice('feedback', '');
      error = reason;
    }
  }
  try {
    const snapshot = await request('/api/jobs');
    if (!Array.isArray(snapshot.jobs) || !snapshot.csrf || !Object.hasOwn(modes, snapshot.mode)) {
      throw new Error('Auftragsdaten sind unvollständig.');
    }
    data = snapshot;
    render();
  } catch (reason) {
    data = null;
    el('workspace').hidden = true;
    el('empty').hidden = false;
    el('empty-title').textContent = 'Aufträge nicht verfügbar';
    el('empty-message').textContent = 'Bitte aktualisiere die Anzeige.';
    el('last-read').textContent = '';
    el('mode-info').textContent = '';
    notice('restriction', '');
    error ||= reason;
  } finally {
    busy = false;
    controls();
  }
  if (error) {
    notice('problem', error instanceof TypeError ? 'Verbindung zu ArrPorter unterbrochen. Bitte aktualisiere die Anzeige.' : error.message);
  }
}

function confirmAction(heading, text, label, payload) {
  const dialog = el('confirm');
  el('confirm-title').textContent = heading;
  el('confirm-text').textContent = text;
  el('confirm-action').textContent = label;
  dialog.returnValue = '';
  dialog.onclose = () => {
    if (dialog.returnValue === 'yes') update(payload);
  };
  dialog.showModal();
}

el('reload').onclick = () => update();
el('scan').onclick = () => update({ action: 'refresh' });
el('filter').onchange = showJobs;
el('query').oninput = showJobs;
el('return').onclick = () => {
  el('workspace').classList.remove('selected');
  el('jobs').querySelector('[aria-current=true]')?.focus();
};
for (const button of el('modes').children) {
  button.onclick = () => {
    const payload = { action: 'mode', mode: button.dataset.mode };
    if (payload.mode === 'auto') {
      confirmAction('Automatische Übergabe aktivieren?',
        'ArrPorter darf neue Liveimporte nach erfolgreicher Prüfung ohne weitere Freigabe an upPollo übergeben.',
        'Automatik aktivieren', payload);
    } else update(payload);
  };
}
el('trial').onclick = () => update({ action: 'dry-run', job: selected });
el('ignore').onclick = () => update({ action: 'ignore', job: selected });
el('restore').onclick = () => update({ action: 'restore', job: selected });
el('apply').onclick = () => {
  const job = data.jobs.find(row => row.job === selected);
  let description = [title(job), season(job), videoCount(job.videos)].filter(Boolean).join(' · ');
  if (job.title && job.release) description += '\n' + job.release;
  confirmAction('An upPollo übergeben?', description + '\n\nNach erfolgreicher Prüfung sendet ArrPorter dieses Paket an upPollo.',
    'Jetzt übergeben', { action: 'apply', job: selected });
};
update();
