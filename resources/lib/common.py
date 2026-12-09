# -*- coding: utf-8 -*-
"""Shared helpers: strings, settings, JSON-RPC and files (through xbmcvfs, so network shares work too)."""
import json
import os

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

ADDON = xbmcaddon.Addon()
ADDON_ID = ADDON.getAddonInfo('id')
NAME = 'myKodi'


def L(string_id):
    return ADDON.getLocalizedString(string_id)


def setting(key):
    return ADDON.getSetting(key)


def setting_bool(key):
    return ADDON.getSetting(key) == 'true'


def setting_int(key, default=0):
    try:
        return int(float(ADDON.getSetting(key)))
    except ValueError:
        return default


def log(message, level=xbmc.LOGINFO):
    xbmc.log('[{0}] {1}'.format(ADDON_ID, message), level)


def notify(message, icon=xbmcgui.NOTIFICATION_INFO, ms=4000):
    xbmcgui.Dialog().notification(NAME, message, icon, ms)


class RpcError(Exception):
    pass


def rpc(method, params=None):
    """One JSON-RPC call to this Kodi; returns its result, raises RpcError on an error."""
    request = {'jsonrpc': '2.0', 'id': 1, 'method': method}
    if params is not None:
        request['params'] = params
    response = json.loads(xbmc.executeJSONRPC(json.dumps(request)))
    if 'error' in response:
        error = response['error']
        raise RpcError('{0}: {1}'.format(method, error.get('message', error) if isinstance(error, dict) else error))
    return response.get('result')


def translate(path):
    return xbmcvfs.translatePath(path)


def profile(*parts):
    """A path in the add-on's data folder (created when missing)."""
    base = translate(ADDON.getAddonInfo('profile'))
    if not os.path.isdir(base):
        os.makedirs(base)
    return os.path.join(base, *parts)


def load_json(name, default):
    try:
        with open(profile(name), encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def save_json(name, data):
    with open(profile(name), 'w', encoding='utf-8') as handle:
        json.dump(data, handle, ensure_ascii=False, indent=1)


def human_size(size):
    size = float(size)
    for unit in ('B', 'KB', 'MB', 'GB'):
        if size < 1024 or unit == 'GB':
            return '{0:.0f} {1}'.format(size, unit) if unit in ('B', 'KB') else '{0:.1f} {1}'.format(size, unit)
        size /= 1024.0


def _sep(folder):
    return '\\' if '://' not in folder and '\\' in folder else '/'


def join(folder, name):
    """A child of a Kodi path (a local folder or a share URL such as smb://server/share/)."""
    return folder.rstrip('/\\') + _sep(folder) + name


def as_folder(path):
    return path if path.endswith(('/', '\\')) else path + _sep(path)


def parent(path):
    """The folder of a file path, with its trailing separator."""
    sep = _sep(path)
    return path.rstrip('/\\').rsplit(sep, 1)[0] + sep


def basename(path):
    return path.rstrip('/\\').replace('\\', '/').rsplit('/', 1)[-1]


def read_bytes(path):
    handle = xbmcvfs.File(path)
    try:
        return bytes(handle.readBytes())
    finally:
        handle.close()


def write_bytes(path, data):
    handle = xbmcvfs.File(path, 'w')
    try:
        return handle.write(bytearray(data))
    finally:
        handle.close()


def busy(on):
    xbmc.executebuiltin('ActivateWindow(busydialognocancel)' if on else 'Dialog.Close(busydialognocancel)')
