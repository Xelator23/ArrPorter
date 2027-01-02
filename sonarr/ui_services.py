"""Server-wide service checks for the optional web UI. Browsers only read the cache."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import json
import threading
import time

import ui_media
import ui_profiles
from ui_settings import _version


INTERVAL = 300


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


@dataclass
class _Check:
    fingerprint: str
    status: str
    due: float
    checked_at: str | None = None


class Monitor:
    def __init__(self):
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._run, name='service-monitor', daemon=True)
        self._pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix='service-check')
        self._version = None
        self._checks = {}

    def start(self):
        self._thread.start()

    def close(self):
        self._stopping.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def config_changed(self, version=None):
        with self._lock:
            if version is None or self._version != version:
                self._wake.set()

    def _run(self):
        while not self._stopping.is_set():
            self._wake.clear()
            try:
                delay = self.refresh(ui_profiles.Profiles())
            except (OSError, ValueError, RuntimeError, KeyError, TypeError):
                # Never report green on an unreadable configuration or log its contents.
                with self._lock:
                    self._version, self._checks = None, {}
                delay = 30
            if not self._stopping.is_set():
                self._wake.wait(delay)

    def refresh(self, profiles):
        """Only changed credentials, newly enabled services and expired results need a probe."""
        now = time.monotonic()
        next_check = now + INTERVAL
        with self._lock:
            active = {}
            for identifier, service, fields, enabled in ui_profiles.configured_probes(profiles):
                fingerprint = _version(json.dumps(fields, sort_keys=True).encode())
                old = self._checks.get(identifier)
                if not enabled:
                    active[identifier] = _Check(fingerprint, 'disabled', 0)
                    continue
                if old and old.fingerprint == fingerprint:
                    # Do not keep logging into qBittorrent with a rejected password.
                    if old.status == 'checking' or (identifier == 'qbit' and old.status == 'auth'):
                        active[identifier] = old
                        continue
                    if old.due > now:
                        active[identifier] = old
                        next_check = min(next_check, old.due)
                        continue
                check = active[identifier] = _Check(fingerprint, 'checking', now + INTERVAL)
                self._pool.submit(self._probe, identifier, check, service, fields)
            self._checks, self._version = active, profiles.version
        return max(0, next_check - time.monotonic())

    def _probe(self, identifier, check, service, fields):
        with self._lock:
            if self._stopping.is_set() or self._checks.get(identifier) is not check:
                return
        status = 'failed'
        try:
            ui_media.probe_connection(service, fields)
            status = 'online'
        except ui_media.AccessDenied:
            status = 'auth'
        except ui_media.ERRORS:
            pass
        finally:
            with self._lock:
                # A save or manual test may have superseded a slow response.
                if self._checks.get(identifier) is check:
                    check.status, check.checked_at = status, _now()

    def manual_result(self, version, identifier, status):
        with self._lock:
            old = self._checks.get(identifier)
            if version != self._version or not old or old.status == 'disabled':
                return
            if identifier == 'qbit' and old.status == 'auth' and status == 'failed':
                return  # A transport error does not clear a rejected login.
            self._checks[identifier] = replace(old, status=status, due=time.monotonic() + INTERVAL,
                                               checked_at=_now())

    def snapshot(self):
        with self._lock:
            now = time.monotonic()
            services = {}
            for identifier, check in self._checks.items():
                state = check.status
                if state in ('online', 'checking') and now >= check.due:
                    state = 'stale'
                services[identifier] = dict(status=state, checkedAt=check.checked_at)
            return dict(version=self._version, services=services)
