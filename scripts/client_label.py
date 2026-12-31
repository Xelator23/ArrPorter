"""Shared validation for download client labels in the Radarr log and dashboard."""
import os
import re


def client_text(raw):
    """Public client label only. Reject the entire field instead of exposing fragments."""
    if not isinstance(raw, str) or not 1 <= len(raw) <= 80:
        return ''
    name = raw.strip(' ')
    if (re.fullmatch(r'[A-Za-z0-9ÄÖÜäöüßẞ ._+()&#\[\]-]+', name)
            and re.search(r'[A-Za-z0-9ÄÖÜäöüßẞ]', name)
            and not re.search(r'\.\.|\d+\.\d+\.\d+\.\d+|[a-z0-9]\.[a-z]{2,}|[a-z0-9]{24,}|'
                              r'(?:api|access|private)[._ -]*key|passw|token|secret|bearer|auth|'
                              r'session|credential|\b(?:pass|pwd)\b', name, re.I)):
        return name
    return ''


if __name__ == '__main__':
    print(client_text(os.environ.get('radarr_download_client', '')))
