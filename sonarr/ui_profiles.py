"""Edit existing literal service settings without exposing or executing credentials."""
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

import ui_settings as settings
from instance_setup import EXTRA, HOOK, ROOT, create, private_directory, service_of
from ui_settings import _check, _file, _Invalid, _version, _STALE, _READONLY

MAX_INSTANCES = 32
SHARED = dict(UPPOLLO_URL='', API_KEY='', QBIT_URL='', QBIT_USER='', QBIT_PASS='',
              CLIENT_UPLOAD_BASE='/data/torrents/upload', CLIENT_SPECIAL_BASE='/data/torrents/special',
              SPECIAL_GROUP='', UPPOLLO_LOG_DIR='/uppollo-logs', XREL_CHECK=True,
              SRRDB_CHECK=True, CLEANUP_INTERVAL=600, TITLE_LANGUAGE='library')
SECRETS = {'RADARR_API_KEY', 'SONARR_API_KEY', 'QBIT_PASS', 'API_KEY'}
PROBES = {'radarr': ('RADARR_URL', 'RADARR_API_KEY'),
          'sonarr': ('SONARR_URL', 'SONARR_API_KEY'),
          'qbit': ('QBIT_URL', 'QBIT_PASS', 'QBIT_USER'), 'uppollo': ('UPPOLLO_URL', 'API_KEY')}


def configured_probes(profiles):
    """Share one definition of a configured service between the sidebar and the monitor."""
    if not profiles.version:
        return
    for identifier in (*profiles.items, 'uppollo', 'qbit'):
        instance = identifier in profiles.items
        service = service_of(identifier) if instance else identifier
        values = profiles.items[identifier] if instance else profiles.shared
        fields = {key: values[key] for key in PROBES[service]}
        if all(fields.values()):
            enabled = not instance or values[service.upper() + '_ENABLED']
            yield identifier, service, fields, enabled


def defaults(identifier):
    service = service_of(identifier)
    prefix = service.upper()
    result = {prefix + '_NAME': service.capitalize() if identifier == service else identifier,
              prefix + '_ENABLED': True, prefix + '_URL': '', prefix + '_API_KEY': '',
              prefix + '_TRANSIT_BASE': '/data/arrporter-transit/' + identifier,
              prefix + '_DRY_RUN': True, prefix + '_AUTO_CLEANUP': False}
    if service == 'sonarr':
        result.update(BLACKHOLE_BASE='', SONARR_EXTRAS_ONLY=False, SONARR_PACK_RECOVERY='manual',
                      SONARR_PACK_RECOVERY_DELAY=600)
    else:
        result.update(RADARR_BLACKHOLE_BASE='')
    return result


FIELDS = {**SHARED, **defaults('radarr'), **defaults('sonarr')}


def _decode(raw):
    if raw.startswith("'"):
        return raw[1:-1]
    if raw.startswith('"'):
        return re.sub(r'\\(["\\$\x60])', r'\1', raw[1:-1])
    return re.sub(r'\\(.)', r'\1', raw)


def _literal(value):
    if type(value) is not str:
        return str(value).lower()
    if "'" not in value:
        return "'" + value + "'"
    return '"' + re.sub(r'([\\$\x60"])', r'\\\1', value) + '"'


def _parse(blob):
    fields, spans = {}, {}
    text = blob.decode()
    for line in re.finditer(r'[^\n]+', text):
        if re.fullmatch(settings._END, line[0]):
            continue
        match = settings._SCALAR.fullmatch(line[0])
        _check(match)
        key, raw = match.groups()
        if key not in FIELDS:
            continue
        _check(key not in fields)
        value = _decode(raw)
        if type(FIELDS[key]) is bool:
            _check(value in ('true', 'false'))
            value = value == 'true'
        elif type(FIELDS[key]) is int:
            _check(re.fullmatch('[0-9]{1,5}', value))
            value = int(value)
        elif key.endswith('_URL') and value:
            _endpoint(value)
        fields[key] = value
        spans[key] = (line.start() + match.start(2), line.start() + match.end(2))
    return fields, spans


def _render(blob, changes):
    before, spans = _parse(blob)
    text = blob.decode()
    edits = []
    for key, value in changes.items():
        if before.get(key) == value:
            continue
        word = _literal(value)
        if key in spans:
            edits.append((*spans[key], word))
        else:
            if text and not text.endswith('\n'):
                text += '\n'
            text += key + '=' + word + '\n'
    for start, end, word in sorted(edits, reverse=True):
        text = text[:start] + word + text[end:]
    data = text.encode()
    _check(len(data) <= settings._LIMIT and _parse(data)[0] == {**before, **changes})
    return data


def _endpoint(value):
    try:
        parts = urlsplit(value)
        valid = (parts.scheme in ('http', 'https') and parts.hostname and parts.username is None
                 and not parts.query and not parts.fragment and parts.port != 0
                 and re.fullmatch(r'https?://[a-zA-Z0-9._:\[\]-]+(?:/[a-zA-Z0-9_./~%+-]*)?', value))
    except ValueError:
        valid = False
    _check(valid, 'HTTP- oder HTTPS-Adresse ohne Zugangsdaten, Abfrage oder Fragment angeben.')


def _validate(key, value):
    _check(type(value) is type(FIELDS[key]), 'Falscher Typ für die Einstellung.')
    if key in settings._GENERAL:
        settings._validate(key, value)
    if type(value) is not str:
        return
    _check(value.isprintable() and len(value) <= 1024, 'Ungültige Länge oder Steuerzeichen.')
    if key.endswith('_URL'):
        _endpoint(value)
    elif key.endswith('_NAME'):
        _check(0 < len(value) <= 64 and value == value.strip(), 'Anzeigename mit 1 bis 64 Zeichen angeben.')
    elif key.endswith('_BASE') or key == 'UPPOLLO_LOG_DIR':
        if not value and key in ('BLACKHOLE_BASE', 'RADARR_BLACKHOLE_BASE', 'CLIENT_SPECIAL_BASE'):
            return
        path = Path(value)
        _check(value.startswith('/') and not value.startswith('//') and value != '/' and
               '..' not in path.parts and not re.search(r'[\\$*?\[\]\x60]', value)
               and value == value.strip() and path.resolve() == path,
               'Absoluten Unterordner ohne Umleitung oder Platzhalter angeben.')
    elif key == 'SONARR_PACK_RECOVERY':
        _check(value in ('off', 'manual', 'auto'), 'Ungültiger Wiederherstellungsmodus.')
    elif key == 'TITLE_LANGUAGE':
        _check(value in ('library', 'de', 'en', 'original'), 'Ungültige Titelsprache.')
    elif key == 'SPECIAL_GROUP':
        _check(re.fullmatch(r'[\w.+-]{0,128}', value), 'Ungültige Release-Gruppe.')
    elif key in SECRETS and key != 'QBIT_PASS':
        _check(value.isascii() and value.strip() == value, 'Ungültiger API-Key.')


def _config_file(identifier):
    return identifier if EXTRA.fullmatch(identifier) else 'general'


def _read(section):
    with _file(section, profile=True) as (_, _, blob, editable):
        fields, _ = _parse(blob)
        return fields, blob, editable


def _ids():
    folder = settings.ROOT / 'instances'
    if not os.path.lexists(folder):
        return []
    private_directory(folder)
    names = sorted(entry.name for entry in folder.iterdir() if EXTRA.fullmatch(entry.name))
    _check(len(names) <= MAX_INSTANCES - len(HOOK), 'Zu viele Instanzen. Höchstens 32 sind möglich.')
    return names


def _reserved_transit():
    folder = settings.ROOT / 'instances'
    if not folder.exists():
        return
    for archived in folder.glob('.archived-*'):
        identifier = archived.name.removeprefix('.archived-')
        if EXTRA.fullmatch(identifier):
            with _file(identifier, profile=True, archived=True) as (_, _, data, _):
                raw = _parse(data)[0].get(service_of(identifier).upper() + '_TRANSIT_BASE')
                _check(raw and Path(raw).is_absolute(), 'Transitpfad im Instanzarchiv prüfen.')
                yield Path(raw).resolve()


def _public(values):
    return {k: v for k, v in values.items() if k not in SECRETS and not k.endswith(('_ENABLED', '_NAME'))}


def _script(identifier):
    service = service_of(identifier)
    folder = settings.ROOT
    scripts = ROOT
    if ROOT == Path('/app') and folder == ROOT / 'config':
        scripts = Path(os.getenv('ARRPORTER_SCRIPT_BASE') or '/scripts/arrporter')
        folder = scripts / 'config'
    if identifier != service:
        return str(folder / 'instances' / identifier / HOOK[service])
    if (settings.ROOT / 'live').is_symlink():
        scripts = folder / 'live'
    return str(scripts / service / HOOK[service])


class Profiles:
    """One configuration snapshot per HTTP operation. Return only public() to clients."""
    def __init__(self, watch=None):
        self.items = {}
        self.shared = dict(SHARED)
        self.blobs = {}
        self.editable = False
        self.message = ''
        self.version = ''
        if watch:
            watch(settings.ROOT / 'instances')
        try:
            general, self.blobs['general'], self.editable = _read('general')
            self.shared.update({k: general[k] for k in SHARED if k in general})
            for identifier in (*HOOK, *_ids()):
                fields = defaults(identifier)
                if identifier in HOOK:
                    overrides = general
                else:
                    if watch:
                        watch(settings.ROOT / 'instances' / identifier / 'settings.conf')
                    overrides, self.blobs[identifier], editable = _read(identifier)
                    self.editable &= editable
                    _check(overrides.keys() <= fields.keys() and service_of(identifier).upper() + '_TRANSIT_BASE' in overrides)
                fields.update({k: overrides[k] for k in fields if k in overrides})
                self.items[identifier] = fields
            self.version = _version(b'\0'.join(key.encode() + b'\0' + value for key, value in self.blobs.items()))
            if not self.editable:
                self.message = _READONLY
        except (ValueError, RuntimeError, OSError) as exc:
            self.editable = False
            self.message = str(exc) if isinstance(exc, _Invalid) else 'Instanzen nicht vollständig lesbar. Einstellungen und Rechte prüfen.'

    def public(self):
        items = []
        for identifier, fields in self.items.items():
            service = service_of(identifier)
            prefix = service.upper()
            items.append(dict(id=identifier, service=service, name=fields[prefix + '_NAME'],
                              enabled=fields[prefix + '_ENABLED'], script=_script(identifier),
                              hasKey=bool(fields[prefix + '_API_KEY']), values=_public(fields),
                              dryRun=fields[prefix + '_DRY_RUN'], extrasOnly=fields.get('SONARR_EXTRAS_ONLY', False),
                              mode=fields.get('SONARR_PACK_RECOVERY', 'off'), canSetMode=False))
        return dict(version=self.version, editable=self.editable, message=self.message, items=items,
                    configuredServices=[identifier for identifier, *_ in configured_probes(self)],
                    shared=dict(values=_public(self.shared), hasKey=bool(self.shared['API_KEY']),
                                hasPassword=bool(self.shared['QBIT_PASS'])))

    def connections(self):
        return {key: dict(fields, TITLE_LANGUAGE=self.shared['TITLE_LANGUAGE']) for key, fields in self.items.items()
                if fields[service_of(key).upper() + '_ENABLED']}

    def extra_bases(self):
        return {key: fields[service_of(key).upper() + '_TRANSIT_BASE']
                for key, fields in self.items.items() if key not in HOOK}

    def validate_paths(self, identifier, updated):
        active = {**self.items, identifier: updated} if identifier != 'shared' else self.items
        shared = updated if identifier == 'shared' else self.shared
        seen = list(_reserved_transit())
        for key, item in active.items():
            path = Path(item[service_of(key).upper() + '_TRANSIT_BASE']).resolve()
            for other in seen:
                _check(not (path.is_relative_to(other) or other.is_relative_to(path)),
                       'Transitpfad schon belegt. Auch archivierte Instanzen behalten ihren Ordner.')
            for dest in ('CLIENT_UPLOAD_BASE', 'CLIENT_SPECIAL_BASE'):
                if shared[dest]:
                    client = Path(shared[dest]).resolve()
                    _check(not (path.is_relative_to(client) or client.is_relative_to(path)),
                           'Transit- und Uploadordner müssen getrennt sein.')
            seen.append(path)

    def save(self, payload):
        _check(self.editable and self.version, _READONLY)
        _check(self.version == payload['version'], _STALE)
        identifier = payload['id']
        op = payload['op']
        if op == 'remove':
            _check(identifier in self.items and identifier not in HOOK, 'Standardinstanzen lassen sich nur deaktivieren.')
            folder = settings.ROOT / 'instances' / identifier
            target = folder.with_name('.archived-' + identifier)
            private_directory(folder)
            _check(not os.path.lexists(target), 'Archivziel belegt.')
            folder.rename(target)
            return 'Instanz archiviert. Medien und Transit bleiben erhalten.'
        adding = op == 'add'
        if identifier == 'shared':
            _check(not adding)
            before = self.shared
            fields = dict(payload['values'])
        else:
            service = service_of(identifier)
            prefix = service.upper()
            if adding:
                _check(identifier not in self.items and identifier not in HOOK, 'ID schon vergeben.')
                _check(len(self.items) < MAX_INSTANCES, 'Höchstens 32 Instanzen möglich.')
                before = defaults(identifier)
                source = payload.get('copyFrom')
                if source:
                    _check(isinstance(source, str) and source in self.items and service_of(source) == service,
                           'Die Vorlage muss zum Dienst passen.')
                    for key in before:
                        if key.endswith(('_DRY_RUN', '_AUTO_CLEANUP', '_EXTRAS_ONLY', '_RECOVERY', '_DELAY')):
                            before[key] = self.items[source][key]
            else:
                _check(identifier in self.items, 'Instanz fehlt.')
                before = self.items[identifier]
            fields = dict(payload['values'])
            if 'name' in payload:
                fields[prefix + '_NAME'] = payload['name']
            if 'enabled' in payload:
                fields[prefix + '_ENABLED'] = payload['enabled']
        _check(fields.keys() <= before.keys(), 'Unbekannte Einstellung für diesen Dienst.')
        updated = _merge(before, fields)
        self.validate_paths(identifier, updated)
        if identifier != 'shared' and (adding or (updated[prefix + '_ENABLED'] and
                                                 (before.get('SONARR_EXTRAS_ONLY') or not before[prefix + '_ENABLED']))):
            _check(updated.get('SONARR_EXTRAS_ONLY') or (updated[prefix + '_URL'] and updated[prefix + '_API_KEY']),
                   'Adresse und API-Key angeben.')
        if adding:
            if source:
                with _file(source) as (_, _, filters, _):
                    settings._parse(filters.decode(), False)
            else:
                filters = (ROOT / service / 'filters.conf.example').read_bytes()
            create(settings.ROOT, identifier, _render(b'', updated), filters)
            return 'Instanz angelegt. Den Skriptpfad im jeweiligen Dienst eintragen.'
        section = _config_file(identifier)
        with _file(section, write=True, profile=True) as (path, meta, blob, _):
            _check(blob == self.blobs[section], _STALE)
            changes = {key: value for key, value in updated.items() if before[key] != value}
            settings.replace_config(path, meta, blob, _render(blob, changes))
        return 'Einstellungen gespeichert. Neue Importe verwenden die Änderung.'

    def test(self, identifier, values, observe=None):
        from ui_media import AccessDenied, test_connection
        if identifier in ('uppollo', 'qbit'):
            service, previous = identifier, self.shared
        else:
            service = service_of(identifier)
            previous = self.items.get(identifier, defaults(identifier))
        keys = PROBES[service]
        changed = {key: values[key] for key in keys if key in values}
        saved = {key: previous[key] for key in keys}
        fields = _merge(saved, changed)
        _check(all(fields.values()), 'Verbindungsdaten fehlen.')
        # A successful test of unsaved form values says nothing about the live connection.
        notify = observe if fields == saved else None
        try:
            message = test_connection(service, fields)
        except ValueError as exc:
            if notify:
                notify(self.version, identifier, 'auth' if isinstance(exc, AccessDenied) else 'failed')
            # The probe only raises fixed, user-facing messages.
            raise _Invalid(str(exc)) from None
        if notify:
            notify(self.version, identifier, 'online')
        return message


def _merge(before, fields):
    changes = {k: v for k, v in fields.items() if k not in SECRETS or v != ''}
    for key, value in changes.items():
        _validate(key, value)
    for endpoint, secret, *user in PROBES.values():
        if before.get(secret) and any(k in changes and before[k] != changes[k] for k in (endpoint, *user)):
            _check(changes.get(secret), 'Bei neuer Adresse oder neuem Benutzernamen Zugangsdaten erneut eingeben.')
    return {**before, **changes}


def action(payload, *, observe=None):
    _check(payload.keys() <= {'action', 'op', 'id', 'version', 'values', 'name', 'enabled', 'copyFrom'}
           and isinstance(payload.get('id'), str) and isinstance(payload.get('version'), str)
           and payload.get('op') in ('save', 'remove', 'test', 'add')
           and isinstance(payload.get('values', {}), dict), 'Ungültige Instanzänderung.')
    payload.setdefault('values', {})
    try:
        if payload['op'] == 'test':
            profiles = Profiles()
            _check(payload['version'] == profiles.version, _STALE)
            return profiles.test(payload['id'], payload['values'], observe)
        _check(os.name == 'posix', _READONLY)
        import fcntl
        fd = os.open(settings.ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return Profiles().save(payload)
        finally:
            os.close(fd)
    except _Invalid:
        raise
    except (OSError, RuntimeError, ValueError, TypeError):
        raise ValueError('Instanz konnte nicht geändert werden. Konfiguration und Rechte prüfen.') from None
