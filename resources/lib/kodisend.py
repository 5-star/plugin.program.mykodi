# -*- coding: utf-8 -*-
"""Kodi-to-Kodi transfer through www.starmovies.org/api/kodisend: one Kodi uploads a zip and gets a code, the other
exchanges the code for the zip, once. The upload goes in parts (the site takes a few MB per request)."""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

BASE_URL = 'https://www.starmovies.org/api/kodisend'
TIMEOUT = 60
# Cloudflare rejects Python's default "Python-urllib/3.x" User-Agent.
USER_AGENT = 'myKodi (Kodi)'
RETRIES = 3


class TransferError(Exception):
    """The site refused or could not be reached; reason is 'too_large', 'busy', 'code', 'server' or 'network'."""

    def __init__(self, reason, detail=''):
        Exception.__init__(self, '{0} {1}'.format(reason, detail).strip())
        self.reason = reason


def _request(path, body=None, data=None, headers=None):
    head = {'Accept': 'application/json', 'User-Agent': USER_AGENT}
    head.update(headers or {})
    if body is not None:
        data = json.dumps(body).encode('utf-8')
        head['Content-Type'] = 'application/json'
    elif data is not None:
        head['Content-Type'] = 'application/octet-stream'
    # The server answers 411 to a POST without a body, so there is always one.
    return Request(BASE_URL + path, data=data if data is not None else b'{}', method='POST', headers=head)


def _json(path, body=None, data=None, headers=None):
    try:
        with urlopen(_request(path, body, data, headers), timeout=TIMEOUT) as response:
            return json.loads(response.read().decode('utf-8') or '{}')
    except HTTPError as error:
        raise _http_error(error)
    except (URLError, OSError, ValueError) as error:
        raise TransferError('network', repr(error))


def _http_error(error):
    try:  # the site's reason, for the log
        detail = 'HTTP {0} {1}'.format(error.code, error.read(300).decode('utf-8', 'replace').strip())
    except Exception:
        detail = 'HTTP {0}'.format(error.code)
    if error.code == 413:
        return TransferError('too_large', detail)
    if error.code == 429:
        return TransferError('busy', detail)
    if error.code == 404:
        return TransferError('code', detail)
    return TransferError('network', detail)


def send(path, progress=None):
    """Upload the file; returns {code, expires_in}. progress(done, total) returns False to cancel (then None).
    There is no code yet while sending: a 404 means the site lost the upload or does not have the service."""
    try:
        return _send(path, progress)
    except TransferError as error:
        if error.reason == 'code':
            raise TransferError('server', str(error)[len('code'):].strip())
        raise


def _send(path, progress):
    total = os.path.getsize(path)
    start = _json('/begin')
    token, part = start['token'], int(start.get('part_size') or 4 * 1024 * 1024)
    if total > int(start.get('max_bytes') or total):
        raise TransferError('too_large')
    offset = 0
    with open(path, 'rb') as handle:
        while offset < total:
            if progress and progress(offset, total) is False:
                return None
            handle.seek(offset)
            chunk = handle.read(part)
            for attempt in range(RETRIES):
                try:
                    answer = _json('/part', data=chunk, headers={'X-Token': token, 'X-Offset': str(offset)})
                    break
                except TransferError as error:
                    if error.reason != 'network' or attempt == RETRIES - 1:
                        raise
            offset = int(answer.get('bytes', offset + len(chunk)))
    if progress:
        progress(total, total)
    return _json('/finish', body={'token': token})


def receive(code, path, progress=None):
    """Download the file behind the code to path; False when cancelled. Raises TransferError('code') for a wrong,
    used or expired code."""
    try:
        response = urlopen(_request('/receive', body={'code': code}), timeout=TIMEOUT)
    except HTTPError as error:
        raise _http_error(error)
    except (URLError, OSError) as error:
        raise TransferError('network', repr(error))
    try:
        total = int(response.headers.get('Content-Length') or 0)
        done = 0
        with open(path, 'wb') as handle:
            while True:
                if progress and progress(done, total) is False:
                    return False
                block = response.read(256 * 1024)
                if not block:
                    break
                handle.write(block)
                done += len(block)
        if total and done != total:
            raise TransferError('network', 'incomplete {0}/{1}'.format(done, total))
        return True
    except (URLError, OSError) as error:
        raise TransferError('network', repr(error))
    finally:
        response.close()
