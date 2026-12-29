# -*- coding: utf-8 -*-
"""Add-ons and settings kept in a central folder (a share), chosen in the settings.

One Kodi is the reference: when the user asks, what changed there since the last time (an add-on installed, updated or
removed, a setting of Kodi or of an add-on, a configuration file, a keymap) goes to the folder. Kodi does not tell add-ons
about these changes, and looking for them all the time is not worth it. The others get from there, also when asked, only
what is different from theirs, and choose what to apply (sync does it, as with a code).

In the folder: manifest.json (what there is, written at the end), kodi_settings.json, userdata/, addons/<id>.zip and
addon_data/<id>/. Of the data of an add-on only its settings go: the rest is caches and what belongs to each Kodi. What the
user puts by hand in <id>/ (the changed files of a skin, for instance) goes over the files of that add-on in the others."""
import hashlib
import json
import os
import re
import time
import uuid
import zipfile

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

import sync
from common import (ADDON, ADDON_ID, L, NAME, RpcError, as_folder, join, load_json, log, parent, profile, read_bytes, rpc,
                    save_json, translate, write_bytes)

MANIFEST = 'manifest.json'
STATE = 'central.json'
# Beyond settings.xml, what is a choice of the user (the menus of the skin)
MORE_DATA = {'script.skinshortcuts': ('.data.xml', '.properties')}
OWN_FOLDERS = {'userdata', 'addons', 'addon_data'}  # any other one there may be of an add-on, see _by_hand
BINARIES = ('.dll', '.so', '.dylib', '.pyd')  # an add-on with these only works in devices of the same kind


class CentralError(Exception):
    """The folder does not answer, or cannot be read or written; the message is for the log."""


class NotOurs(CentralError):
    """The folder has a manifest.json of something else: nothing is written over it."""


def _setting(key):
    return xbmcaddon.Addon(ADDON_ID).getSetting(key)  # a new instance sees the change of a setting


def _base():
    """The folder chosen, ending in a separator; '' when there is none."""
    chosen = _setting('central_folder').strip()
    return as_folder(chosen) if chosen else ''


def _shown(text):
    """Without the user and password that the address of a share may have (smb://user:password@server/share/)."""
    return re.sub(r'://[^/]*@', '://', text)


def show_folder():
    """Keep the line of the settings with the folder in use; it is written only when it changed."""
    shown = _shown(_setting('central_folder').strip())
    if _setting('central_shown') != shown:
        xbmcaddon.Addon(ADDON_ID).setSetting('central_shown', shown)


def choose_folder():
    """The line of the folder in the settings, which closed to come here: choose it and go back to them."""
    current = _setting('central_folder')
    chosen = xbmcgui.Dialog().browse(3, L(30267), '', '', False, False, current)
    if chosen and chosen != current:
        xbmcaddon.Addon(ADDON_ID).setSetting('central_folder', chosen)
    show_folder()
    xbmc.executebuiltin('Addon.OpenSettings({0})'.format(ADDON_ID))
    xbmc.sleep(500)
    xbmc.executebuiltin('SetFocus(-99)')  # the second category


def is_reference():
    return _setting('central_reference') == 'true'


def _own_id():
    state = load_json(STATE, {})
    if not state.get('id'):
        state['id'] = uuid.uuid4().hex
        save_json(STATE, state)
    return state['id']


def _sig(data):
    return hashlib.sha1(data).hexdigest()


def _path(base, rel):
    """rel (with /) inside the folder, creating nothing."""
    path = base.rstrip('/\\')
    for part in rel.split('/'):
        path = join(path, part)
    return path


# ------------------------------------------------------------------ the folder
def _reachable():
    return xbmcvfs.exists(as_folder(_setting('central_folder').strip()))


def _read_manifest(base):
    """What the folder says it has; {} when nothing was copied yet."""
    if not _reachable():
        raise CentralError('the folder does not answer')
    path = _path(base, MANIFEST)
    if not xbmcvfs.exists(path):
        return {}
    try:
        manifest = json.loads(read_bytes(path).decode('utf-8'))
    except ValueError:
        raise CentralError('manifest not readable')
    if not isinstance(manifest, dict) or manifest.get('app') != 'myKodi':
        raise NotOurs('the manifest.json of the folder is not of myKodi')
    return manifest


def _swap(tmp, target):
    """The new file takes the place of the old one only when it is complete."""
    if xbmcvfs.exists(target) and not xbmcvfs.delete(target):
        raise CentralError('cannot replace {0}'.format(target))
    if not xbmcvfs.rename(tmp, target):
        raise CentralError('cannot write {0}'.format(target))


def _make_folder(base, rel):
    folder = parent(_path(base, rel))
    if not xbmcvfs.exists(folder) and not xbmcvfs.mkdirs(folder) and not xbmcvfs.exists(folder):
        raise CentralError('cannot create {0}'.format(folder))


def _put(base, rel, data):
    _make_folder(base, rel)
    target = _path(base, rel)
    if not write_bytes(target + '.tmp', data):
        raise CentralError('cannot write {0}'.format(target))
    _swap(target + '.tmp', target)


def _put_file(base, rel, local):
    _make_folder(base, rel)
    target = _path(base, rel)
    if not xbmcvfs.copy(local, target + '.tmp'):
        raise CentralError('cannot write {0}'.format(target))
    _swap(target + '.tmp', target)


# ------------------------------------------------------------------ this Kodi
def _installed():
    """The add-ons of this Kodi: {id: {name, version, home}}. home: its files are in the user's folder; the others came with
    Kodi, and of those only the settings matter."""
    result = rpc('Addons.GetAddons', {'installed': True, 'properties': ['name', 'version']}) or {}
    home = translate('special://home/addons/')
    return dict((a['addonid'], {'name': a.get('name') or a['addonid'], 'version': a.get('version') or '',
                                'home': os.path.isfile(os.path.join(home, a['addonid'], 'addon.xml'))})
                for a in result.get('addons', []) if a['addonid'] not in sync.NOT_SYNCED_ADDONS)


def _bytes(path):
    with open(path, 'rb') as handle:
        return handle.read()


def _data_files(addon_id):
    folder = sync._addon_data(addon_id)
    if not os.path.isdir(folder):
        return []
    more = MORE_DATA.get(addon_id, ())
    return sorted(n for n in os.listdir(folder) if n == 'settings.xml' or (more and n.lower().endswith(more)))


def _kodi_settings_bytes():
    settings = sync._kodi_settings()
    if not settings:
        raise RpcError('no settings')
    return json.dumps(settings, ensure_ascii=False, indent=1, sort_keys=True).encode('utf-8')


# ------------------------------------------------------------------ reference: to the folder
def update(force=False, stop=lambda: False, report=lambda done, total, name: None):
    """Copy what changed since the last time; everything with force. Returns how many things went (or were taken out)."""
    base = _base()
    try:
        manifest = _read_manifest(base)
    except NotOurs:
        raise
    except CentralError:
        if not force or not _reachable():
            raise
        manifest = {}
    own = _own_id()
    old = _doubted(manifest) if force else manifest
    addons = dict((a, i) for a, i in _installed().items() if i['home'] or _data_files(a))
    if not addons:
        raise RpcError('no add-ons')
    new = {'app': 'myKodi', 'format': 1, 'id': own, 'device': sync._device_name(), 'kodi': xbmc.getInfoLabel('System.BuildVersion'),
           'kodi_settings': old.get('kodi_settings'), 'files': dict(old.get('files') or {}), 'keymaps': dict(old.get('keymaps') or {}),
           'addons': dict(old.get('addons') or {})}
    done = [0]
    try:
        _update_files(base, new, done)
        for index, addon_id in enumerate(sorted(addons)):
            if stop():
                break
            report(index, len(addons), addons[addon_id]['name'])
            _update_addon(base, new, addon_id, addons[addon_id], done)
        else:
            for addon_id in set(new['addons']) | set(manifest.get('addons') or {}):
                if addon_id not in addons:  # removed from this Kodi; the others keep theirs
                    _forget(base, addon_id, (manifest.get('addons') or {}).get(addon_id) or {})
                    new['addons'].pop(addon_id, None)
                    done[0] += 1
    finally:  # what already went is there, also when the rest fails
        if done[0]:
            new['sent_at'] = int(time.time())
            _put(base, MANIFEST, json.dumps(new, ensure_ascii=False, indent=1).encode('utf-8'))
    return done[0]


def _doubted(manifest):
    """The same things without their signatures: each one goes again, and what did not go yet is still listed."""
    return {'files': dict.fromkeys(manifest.get('files') or {}), 'keymaps': dict.fromkeys(manifest.get('keymaps') or {}),
            'addons': dict((a, dict(i, sig=None, data=dict.fromkeys(i.get('data') or {})))
                           for a, i in (manifest.get('addons') or {}).items())}


def _update_files(base, new, done):
    data = _kodi_settings_bytes()
    if new['kodi_settings'] != _sig(data):
        _put(base, 'kodi_settings.json', data)
        new['kodi_settings'] = _sig(data)
        done[0] += 1
    folder = translate('special://profile/')
    names = [n for n in sync._config_files() if n.lower() not in sync.NOT_PRESELECTED]
    for kind, prefix, found in (('files', '', names), ('keymaps', 'keymaps/', sync._keymaps())):
        for name in found:
            data = _bytes(os.path.join(folder, *(prefix + name).split('/')))
            if new[kind].get(name) != _sig(data):
                _put(base, 'userdata/' + prefix + name, data)
                new[kind][name] = _sig(data)
                done[0] += 1
        for name in set(new[kind]) - set(found):
            xbmcvfs.delete(_path(base, 'userdata/' + prefix + name))
            del new[kind][name]
            done[0] += 1


def _update_addon(base, new, addon_id, installed, done):
    known = new['addons'].get(addon_id) or {}
    info = {'name': installed['name'], 'version': installed['version'], 'sig': known.get('sig'), 'code': known.get('code', False),
            'platform': known.get('platform', False), 'data': dict(known.get('data') or {})}
    folder = os.path.join(translate('special://home/addons/'), addon_id)
    touched = False
    try:
        sig = installed['version'] + ' ' + _sig(_bytes(os.path.join(folder, 'addon.xml'))) if installed['home'] else None
        if sig is None:  # came with Kodi: every Kodi has it
            if info['code']:
                xbmcvfs.delete(_path(base, 'addons/{0}.zip'.format(addon_id)))
                touched = True
            info.update(sig=None, code=False, platform=False)
        elif info['sig'] != sig:
            files = list(sync._walk(folder))
            info['platform'] = any(f.lower().endswith(BINARIES) or '.so.' in os.path.basename(f).lower() for f in files)
            info['code'] = not info['platform']
            if info['code']:
                _put_code(base, addon_id, folder, files)
            info['sig'] = sig
            touched = True
        here = _data_files(addon_id)
        for name in here:
            data = _bytes(os.path.join(sync._addon_data(addon_id), name))
            if info['data'].get(name) != _sig(data):
                _put(base, 'addon_data/{0}/{1}'.format(addon_id, name), data)
                info['data'][name] = _sig(data)
                touched = True
        for name in set(info['data']) - set(here):
            xbmcvfs.delete(_path(base, 'addon_data/{0}/{1}'.format(addon_id, name)))
            del info['data'][name]
            touched = True
    except OSError as exc:  # being updated, or a file in use: the next time
        log('central: {0} left for later: {1!r}'.format(addon_id, exc), xbmc.LOGWARNING)
        return
    if touched:
        new['addons'][addon_id] = info
        done[0] += 1


def _put_code(base, addon_id, folder, files):
    package = profile('central_out.zip')
    try:
        with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as archive:
            for path in files:
                archive.write(path, os.path.relpath(path, folder).replace(os.sep, '/'))
        _put_file(base, 'addons/{0}.zip'.format(addon_id), package)
    finally:
        sync._remove(package)


def _forget(base, addon_id, info):
    xbmcvfs.delete(_path(base, 'addons/{0}.zip'.format(addon_id)))
    for name in info.get('data') or {}:
        xbmcvfs.delete(_path(base, 'addon_data/{0}/{1}'.format(addon_id, name)))
    xbmcvfs.rmdir(as_folder(_path(base, 'addon_data/' + addon_id)))


def copy():
    """Menu of the reference: what changed since the last time; everything, when the folder was of another Kodi."""
    dialog = xbmcgui.Dialog()
    if not _chosen(dialog):
        return
    everything = False
    try:
        manifest = _read_manifest(_base())
        if manifest.get('id') not in (None, _own_id()):
            if not dialog.yesno(NAME, L(30276).format(manifest.get('device') or '?')):
                return
            everything = True
    except CentralError as exc:
        if isinstance(exc, NotOurs) or not _reachable():
            _tell(dialog, exc)
            return
        everything = True  # the list cannot be read
    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30273))
    try:
        count = update(everything, progress.iscanceled,
                       lambda i, n, name: progress.update(int(i * 100 / n), '{0}[CR]{1}'.format(L(30273), name)))
        cancelled = progress.iscanceled()
    except (CentralError, RpcError, OSError) as exc:
        progress.close()
        _tell(dialog, exc)
        return
    progress.close()
    if not cancelled:
        dialog.ok(NAME, L(30274).format(count) if count else L(30275))


def _chosen(dialog):
    if _base():
        return True
    dialog.ok(NAME, L(30271))
    ADDON.openSettings()
    return False


def _tell(dialog, exc):
    log('central: {0}'.format(_shown(str(exc))), xbmc.LOGWARNING)
    dialog.ok(NAME, L(30272).format(_shown(_setting('central_folder'))))


# ------------------------------------------------------------------ the others: from the folder
class Folder(object):
    """The central folder, read as sync reads the zip that comes with a code."""

    def __init__(self, base, manifest):
        self.base, self.manifest = base, manifest
        self.package, self.zip, self.addon_id = profile('central_in.zip'), None, None

    def names(self, prefix):
        kind, addon_id = prefix.strip('/').split('/')
        if kind == sync.BY_HAND:
            return [prefix + rel for rel in self.manifest['addons'][addon_id]['by_hand']]
        if kind == 'addon_data':
            return [prefix + name for name in self.manifest['addons'][addon_id]['data']]
        self.close()
        if not xbmcvfs.copy(_path(self.base, 'addons/{0}.zip'.format(addon_id)), self.package):
            raise OSError('not copied')
        try:
            self.zip = zipfile.ZipFile(self.package)
            if self.zip.testzip() is not None:
                raise OSError('damaged')
        except zipfile.BadZipFile as exc:
            raise OSError(str(exc))
        self.addon_id = addon_id
        return [prefix + name for name in self.zip.namelist()]

    def read(self, name):
        if name.startswith('addons/'):
            return self.zip.read(name.split('/', 2)[2])
        path = _path(self.base, name.split('/', 1)[1] if name.startswith(sync.BY_HAND + '/') else name)
        data = read_bytes(path)
        if not data:
            raise OSError('{0} not readable'.format(name))
        return data

    def close(self):
        if self.zip is not None:
            self.zip.close()
            self.zip = None
        sync._remove(self.package)

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.close()


def _version(text):
    """A version of Kodi as something to compare: 1.10.0 > 1.9, 2.0.0 > 2.0.0~beta1; what follows + does not count."""
    main, _tilde, before = text.split('+', 1)[0].partition('~')
    numbers = [int(n) for n in re.findall(r'\d+', main)]
    while numbers and numbers[-1] == 0:
        numbers.pop()
    return numbers, not before, [int(n) for n in re.findall(r'\d+', before)]


def _different(name, local, received):
    """Whether what comes would change the file of this Kodi."""
    if local is None:
        return True
    if name != 'settings.xml':
        return local != received
    mine, theirs = sync._values(local), sync._values(received)
    return local != received if mine is None or theirs is None else any(mine.get(k) != v for k, v in theirs.items())


def _tree(folder, prefix=''):
    """The files under a folder of the central one, with / between the parts."""
    folders, files = xbmcvfs.listdir(as_folder(folder))
    found = [prefix + name for name in files if name.lower() not in ('thumbs.db', 'desktop.ini')]
    for name in folders:
        if name not in sync.SKIP_PARTS:
            found += _tree(join(folder, name), prefix + name + '/')
    return found


def _by_hand(folder, coming):
    """{add-on: files} of what the user put in <id>/ and is different here. coming: the add-ons whose files are going to be
    replaced, and need all of them again. Only of add-ons that this Kodi has or is about to have."""
    found, home = {}, translate('special://home/addons/')
    for addon_id in xbmcvfs.listdir(folder.base)[0]:
        here = os.path.join(home, addon_id)
        if addon_id in OWN_FOLDERS or addon_id in sync.NOT_SYNCED_ADDONS or sync._is_link(here) or not (
                addon_id in coming or os.path.isfile(os.path.join(here, 'addon.xml'))):
            continue
        rels = []
        for rel in _tree(_path(folder.base, addon_id)):
            local = os.path.join(here, *rel.split('/'))
            if addon_id in coming or not os.path.isfile(local) or _bytes(local) != folder.read('/'.join((sync.BY_HAND, addon_id, rel))):
                rels.append(rel)
        if rels:
            found[addon_id] = sorted(rels)
    return found


def _differences(folder):
    """Of what the folder has, only what this Kodi does not have the same: the manifest that sync shows."""
    manifest = folder.manifest
    result = dict(manifest, kodi_settings=False, files=[], keymaps=[], addons={})
    if manifest.get('kodi_settings'):
        mine, wanted = sync._kodi_settings(), json.loads(folder.read('kodi_settings.json').decode('utf-8'))
        result['kodi_settings'] = any(k in mine and mine[k] != v and not k.startswith(sync.DEVICE_SETTINGS) for k, v in wanted.items())
    for kind, prefix in (('files', ''), ('keymaps', 'keymaps/')):
        for name, sig in sorted((manifest.get(kind) or {}).items()):
            local = os.path.join(translate('special://profile/'), *(prefix + name).split('/'))
            if not os.path.isfile(local) or _sig(_bytes(local)) != sig:
                result[kind].append(name)
    here = _installed()
    for addon_id, info in (manifest.get('addons') or {}).items():
        if addon_id in sync.NOT_SYNCED_ADDONS:
            continue
        code = bool(info.get('code')) and (addon_id not in here or _version(here[addon_id]['version']) < _version(info.get('version') or ''))
        data = False
        for name, sig in (info.get('data') or {}).items():
            local = os.path.join(sync._addon_data(addon_id), name)
            local = _bytes(local) if os.path.isfile(local) else None
            if local is not None and _sig(local) == sig:
                continue
            received = folder.read('addon_data/{0}/{1}'.format(addon_id, name))
            if name == 'settings.xml':
                received = sync._keep_device_settings(local, received)
            data = data or _different(name, local, received)
        if code or data:
            result['addons'][addon_id] = {'name': info.get('name') or addon_id, 'code': code, 'data': data}
    for addon_id, rels in _by_hand(folder, [a for a, i in result['addons'].items() if i['code']]).items():
        name = ((manifest.get('addons') or {}).get(addon_id) or here.get(addon_id) or {}).get('name') or addon_id
        result['addons'].setdefault(addon_id, {'name': name, 'code': False, 'data': False})['by_hand'] = rels
    return result, sorted(i.get('name') or a for a, i in manifest.get('addons', {}).items() if i.get('platform') and a not in here), \
        [a for a, i in manifest.get('addons', {}).items() if i.get('platform') and a not in here]


def get():
    """Menu: what the reference has and this Kodi does not, to choose and apply."""
    dialog = xbmcgui.Dialog()
    if not _chosen(dialog):
        return
    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30277))
    try:
        base = _base()
        manifest = _read_manifest(base)
        folder = Folder(base, manifest)
        if manifest:
            found, names, missing = _differences(folder)
    except (CentralError, RpcError, OSError, ValueError) as exc:
        progress.close()
        _tell(dialog, exc)
        return
    progress.close()
    if not manifest:
        dialog.ok(NAME, L(30278))
        return
    # made for each kind of device: only Kodi can choose the right one
    if missing and dialog.yesno(NAME, L(30279).format(', '.join(names))):
        for addon_id in missing:
            xbmc.executebuiltin('InstallAddon({0})'.format(addon_id), True)
    if not (found['kodi_settings'] or found['files'] or found['keymaps'] or found['addons']):
        dialog.ok(NAME, L(30280).format(manifest.get('device') or '?'))
        return
    folder.manifest = dict(manifest, addons=dict(manifest.get('addons') or {}))
    for addon_id, info in found['addons'].items():
        folder.manifest['addons'][addon_id] = dict(manifest['addons'].get(addon_id) or {}, by_hand=info.get('by_hand') or [])
    with folder:
        sync.choose_and_apply(folder, found)
