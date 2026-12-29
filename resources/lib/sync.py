# -*- coding: utf-8 -*-
"""Settings, add-ons and add-on data between Kodis, through a code (see kodisend).

On one Kodi, Send: choose the configuration files, whether to send add-ons and their data, and which add-ons; it is
all zipped and uploaded, and a code is shown. On the other Kodi, Receive: type the code and choose what to apply.
What depends on the device (screen, audio output, hardware decoding, network, device name, ids) is never applied."""
import json
import os
import shutil
import time
import xml.etree.ElementTree as ET
import zipfile

import xbmc
import xbmcgui

import kodisend
from common import ADDON_ID, L, NAME, RpcError, human_size, load_json, log, profile, rpc, save_json, translate

# Kodi settings that belong to the device
DEVICE_SETTINGS = ('videoscreen.', 'audiooutput.', 'videoplayer.use', 'videoplayer.rendermethod',
                   'videoplayer.adjustrefreshrate', 'videoplayer.hqscalers', 'services.', 'network.', 'smb.',
                   'input.', 'powermanagement.', 'window.', 'debug.', 'cache.', 'filecache.', 'masterlock.',
                   'eventlog.', 'general.addonnotifications')
# Add-on settings that identify the device: the receiving Kodi keeps its own values
DEVICE_ADDON_SETTINGS = {'device_id', 'deviceid', 'device_uuid', 'uuid', 'client_id'}
# and one that has none yet does not get the ones of the other: the add-on makes its own
OWN_IDS = DEVICE_ADDON_SETTINGS - {'client_id'}
NOT_SYNCED_ADDONS = {ADDON_ID}
# Configuration files with a description; any other .xml in userdata is offered by its name
DESCRIPTIONS = {'favourites.xml': 30084, 'sources.xml': 30085, 'advancedsettings.xml': 30087,
                'passwords.xml': 30089, 'mediasources.xml': 30085}
# Not preselected: they carry secrets or the profiles of this Kodi
NOT_PRESELECTED = {'passwords.xml', 'profiles.xml'}
# Kodi writes these itself (guisettings goes through the settings API, line "kodi"); the RSS feeds are not wanted
NOT_OFFERED = {'guisettings.xml', 'recentlyplayed.xml', 'rssfeeds.xml'}
SKIP_PARTS = {'.git', '.github', '.claude', '__pycache__', '.idea', '.vscode'}
CHOICES = 'sync_choices.json'
SKIN = 'lookandfeel.skin'
BY_HAND = 'by_hand'  # files that go over the ones of an add-on, only in the central folder
FORMAT = 1


def _device_name():
    return xbmc.getInfoLabel('System.FriendlyName') or 'Kodi'


def _kodi_settings():
    result = rpc('Settings.GetSettings', {'level': 'expert'}) or {}
    return {s['id']: s['value'] for s in result.get('settings', [])
            if 'value' in s and s.get('type') != 'action' and not s['id'].startswith(DEVICE_SETTINGS)}


def _config_files():
    folder = translate('special://profile/')
    return sorted(n for n in os.listdir(folder)
                  if n.lower().endswith('.xml') and n.lower() not in NOT_OFFERED and os.path.isfile(os.path.join(folder, n)))


def _keymaps():
    folder = translate('special://profile/keymaps/')
    return sorted(n for n in os.listdir(folder) if n.lower().endswith('.xml')) if os.path.isdir(folder) else []


def _home_addons():
    return translate('special://home/addons/')


def _addon_data(addon_id):
    return translate('special://profile/addon_data/{0}/'.format(addon_id))


def _all_addons():
    """Every installed add-on whose files or data can be sent: (id, name, has code in home, has data)."""
    result = rpc('Addons.GetAddons', {'installed': True, 'properties': ['name']}) or {}
    home = _home_addons()
    found = []
    for addon in result.get('addons', []):
        addon_id = addon['addonid']
        if addon_id in NOT_SYNCED_ADDONS:
            continue
        code = os.path.isfile(os.path.join(home, addon_id, 'addon.xml'))
        data = os.path.isdir(_addon_data(addon_id))
        if code or data:
            found.append((addon_id, addon.get('name') or addon_id, code, data))
    return sorted(found, key=lambda a: a[1].lower())


def _is_link(path):
    """A symbolic link or a junction (the add-on is developed elsewhere): never replaced."""
    return os.path.islink(path) or os.path.normcase(os.path.realpath(path)) != os.path.normcase(os.path.abspath(path))


def _walk(folder):
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP_PARTS]
        for name in files:
            if not name.endswith(('.pyc', '.pyo')):
                yield os.path.join(root, name)


def _error_message(error):
    reasons = {'too_large': L(30144).format(human_size(1024 ** 3)), 'busy': L(30145), 'code': L(30098),
               'server': L(30153)}
    return reasons.get(error.reason) or L(30142)


def _labelled(name, string_id):
    return '{0}  [COLOR grey]{1}[/COLOR]'.format(name, L(string_id)) if string_id else name


def _file_options(kodi, files, keymaps):
    """One line per file: guisettings.xml (Kodi settings), each userdata .xml and each keymap."""
    options = [('kodi', _labelled('guisettings.xml', 30083))] if kodi else []
    options += [('file:' + name, _labelled(name, DESCRIPTIONS.get(name.lower()))) for name in files]
    options += [('keymap:' + name, _labelled('keymaps/' + name, 30086)) for name in keymaps]
    return options


# ------------------------------------------------------------------ send
def send():
    dialog = xbmcgui.Dialog()
    previous = load_json(CHOICES, {})
    files, keymaps = _config_files(), _keymaps()
    options = _file_options(True, files, keymaps)
    options.append(('addons', L(30140)))
    options.append(('addon_data', L(30141)))
    default = [k for k, _l in options if k[5:].lower() not in NOT_PRESELECTED and k not in ('addons', 'addon_data')]
    wanted = set(previous.get('send', default))
    if 'keymaps' in wanted:  # choices saved when the keymaps were one line
        wanted.update('keymap:' + name for name in keymaps)
    chosen = dialog.multiselect(L(30090), [label for _k, label in options],
                                preselect=[i for i, (k, _l) in enumerate(options) if k in wanted])
    if not chosen:
        return
    chosen = [options[i][0] for i in chosen]

    addons = []
    if 'addons' in chosen or 'addon_data' in chosen:
        available = [a for a in _all_addons()
                     if ('addons' in chosen and a[2]) or ('addon_data' in chosen and a[3])]
        before = set(previous.get('addons', [a[0] for a in available]))
        labels = ['{0}  [COLOR grey]{1}[/COLOR]'.format(name, addon_id) for addon_id, name, _c, _d in available]
        picked = dialog.multiselect(L(30091), labels, preselect=[i for i, a in enumerate(available) if a[0] in before])
        if picked is None:
            return
        addons = [available[i] for i in picked]
    save_json(CHOICES, dict(previous, send=chosen, addons=[a[0] for a in addons] or previous.get('addons', [])))

    package = profile('outgoing.zip')
    try:
        manifest = _build(package, chosen, files, keymaps, addons)
    except OSError as exc:
        log('send: zip failed: {0!r}'.format(exc), xbmc.LOGERROR)
        dialog.ok(NAME, L(30132).format(exc))
        return
    if manifest is None:
        _remove(package)
        return
    if os.path.getsize(package) > 1024 ** 3:
        _remove(package)
        dialog.ok(NAME, L(30144).format(human_size(1024 ** 3)))
        return

    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30082).format('0 B', human_size(os.path.getsize(package))))

    def report(done, total):
        progress.update(int(done * 100 / max(total, 1)), L(30082).format(human_size(done), human_size(total)))
        return not progress.iscanceled()

    try:
        result = kodisend.send(package, report)
    except kodisend.TransferError as exc:
        log('send failed: {0}'.format(exc), xbmc.LOGWARNING)
        progress.close()
        dialog.ok(NAME, _error_message(exc))
        return
    finally:
        _remove(package)
    progress.close()
    if result:
        minutes = max(1, int(result.get('expires_in') or 1800) // 60)
        dialog.ok(NAME, L(30092).format(result['code'], minutes))


def _build(package, chosen, files, keymaps, addons):
    """Zip what was chosen; the manifest says what is inside. None when cancelled."""
    profile_folder = translate('special://profile/')
    entries = []  # (path on disk, name in the zip)
    if 'kodi' not in chosen:
        settings = None
    else:
        settings = _kodi_settings()
    for name in files:
        if 'file:' + name in chosen:
            entries.append((os.path.join(profile_folder, name), 'userdata/' + name))
    keymaps = [name for name in keymaps if 'keymap:' + name in chosen]
    for name in keymaps:
        entries.append((os.path.join(profile_folder, 'keymaps', name), 'userdata/keymaps/' + name))
    sent = {}
    home = _home_addons()
    for addon_id, name, code, data in addons:
        info = {'name': name, 'code': False, 'data': False}
        if 'addons' in chosen and code:
            folder = os.path.join(home, addon_id)
            entries += [(p, 'addons/{0}/{1}'.format(addon_id, os.path.relpath(p, folder).replace(os.sep, '/')))
                        for p in _walk(folder)]
            info['code'] = True
        if 'addon_data' in chosen and data:
            folder = _addon_data(addon_id)
            entries += [(p, 'addon_data/{0}/{1}'.format(addon_id, os.path.relpath(p, folder).replace(os.sep, '/')))
                        for p in _walk(folder)]
            info['data'] = True
        if info['code'] or info['data']:
            sent[addon_id] = info
    manifest = {'app': 'myKodi', 'format': FORMAT, 'device': _device_name(), 'sent_at': int(time.time()),
                'kodi': xbmc.getInfoLabel('System.BuildVersion'), 'kodi_settings': settings is not None,
                'files': [n for n in files if 'file:' + n in chosen],
                'keymaps': keymaps, 'addons': sent}

    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30143))
    try:
        with zipfile.ZipFile(package, 'w', zipfile.ZIP_DEFLATED) as archive:
            if settings is not None:
                archive.writestr('kodi_settings.json', json.dumps(settings, ensure_ascii=False, indent=1))
            for index, (path, name) in enumerate(entries):
                if index % 20 == 0:
                    progress.update(int(index * 100 / max(len(entries), 1)), '{0}[CR]{1}'.format(L(30143), name))
                    if progress.iscanceled():
                        return None
                try:
                    archive.write(path, name)
                except OSError as exc:  # a file in use or gone meanwhile: the rest still goes
                    log('send: {0} left out: {1!r}'.format(path, exc), xbmc.LOGWARNING)
            archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False, indent=1))
    finally:
        progress.close()
    return manifest


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


# ------------------------------------------------------------------ receive
def receive():
    dialog = xbmcgui.Dialog()
    code = (dialog.input(L(30097)) or '').strip().upper()
    if not code:
        return
    package = profile('incoming.zip')
    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30093).format('0 B', '?'))

    def report(done, total):
        progress.update(int(done * 100 / total) if total else 0,
                        L(30093).format(human_size(done), human_size(total) if total else '?'))
        return not progress.iscanceled()

    try:
        complete = kodisend.receive(code, package, report)
    except kodisend.TransferError as exc:
        log('receive failed: {0}'.format(exc), xbmc.LOGWARNING)
        progress.close()
        _remove(package)
        dialog.ok(NAME, _error_message(exc))
        return
    progress.close()
    if not complete:
        _remove(package)
        return
    try:
        _apply_package(package)
    finally:
        _remove(package)


def _apply_package(package):
    dialog = xbmcgui.Dialog()
    try:
        archive = zipfile.ZipFile(package)
        manifest = json.loads(archive.read('manifest.json').decode('utf-8'))
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        dialog.ok(NAME, L(30152))
        return
    with archive:
        if manifest.get('app') != 'myKodi':
            dialog.ok(NAME, L(30152))
            return
        choose_and_apply(archive, manifest)


def choose_and_apply(archive, manifest):
    """Let the user choose among what the manifest has, apply it and say what was done. archive: the zip that came with a
    code, or the central folder (see central)."""
    dialog = xbmcgui.Dialog()
    options = _file_options(manifest.get('kodi_settings'), manifest.get('files', []), manifest.get('keymaps', []))
    sent = {a: i for a, i in (manifest.get('addons') or {}).items() if a not in NOT_SYNCED_ADDONS}
    if any(i.get('code') for i in sent.values()):
        options.append(('addons', L(30140)))
    if any(i.get('data') for i in sent.values()):
        options.append(('addon_data', L(30141)))
    if any(i.get(BY_HAND) for i in sent.values()):
        options.append((BY_HAND, L(30283)))
    if not options:
        dialog.ok(NAME, L(30152))
        return
    when = time.strftime('%Y-%m-%d %H:%M', time.localtime(manifest.get('sent_at', 0)))
    heading = L(30146).format(manifest.get('device', '?'), when)
    chosen = dialog.multiselect(heading, [label for _k, label in options],
                                preselect=[i for i, (k, _l) in enumerate(options) if k[5:].lower() not in NOT_PRESELECTED])
    if not chosen:
        return
    chosen = [options[i][0] for i in chosen]

    addons = []
    if 'addons' in chosen or 'addon_data' in chosen or BY_HAND in chosen:
        offered = sorted(((a, i) for a, i in sent.items()
                          if ('addons' in chosen and i.get('code')) or ('addon_data' in chosen and i.get('data')) or
                          (BY_HAND in chosen and i.get(BY_HAND))),
                         key=lambda x: (x[1].get('name') or x[0]).lower())
        labels = []
        for addon_id, info in offered:
            flags = [L(30150)] if 'addons' in chosen and info.get('code') else []
            flags += [L(30151)] if 'addon_data' in chosen and info.get('data') else []
            flags += [L(30284).format(len(info[BY_HAND]))] if BY_HAND in chosen and info.get(BY_HAND) else []
            labels.append('{0}  [COLOR grey]{1} - {2}[/COLOR]'.format(info.get('name') or addon_id, addon_id, ', '.join(flags)))
        picked = dialog.multiselect(L(30091), labels, preselect=list(range(len(offered))))
        if picked is None:
            return
        addons = [offered[i][0] for i in picked]

    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30148))
    try:
        outcome = _apply(archive, chosen, addons, sent, progress)
    finally:
        progress.close()

    changed, failed, files, code_done, data_done, linked, skin = outcome
    if skin:  # now that it is installed and has its settings
        if _use_skin(skin):
            changed += 1
        else:
            failed.append(SKIN)
    message = L(30095).format(changed, files, code_done, data_done)
    if linked:
        message += '[CR]' + L(30147).format(', '.join(linked))
    if failed:
        message += '[CR]' + L(30099).format(', '.join(failed[:10]) + (' …' if len(failed) > 10 else ''))
    dialog.ok(NAME, message)
    if (files or code_done or data_done) and dialog.yesno(NAME, L(30096)):
        xbmc.executebuiltin('RestartApp')
    elif BY_HAND in chosen and any(a == xbmc.getSkinDir() and sent[a].get(BY_HAND) for a in addons):
        xbmc.executebuiltin('ReloadSkin()')


def _members(archive, prefix):
    """The files of the zip under prefix, as (zip name, relative path); unsafe names are left out."""
    found = []
    for name in archive.names(prefix) if hasattr(archive, 'names') else archive.namelist():
        if not name.startswith(prefix) or name.endswith('/'):
            continue
        rel = name[len(prefix):]
        parts = rel.split('/')
        if not rel or rel.startswith('/') or '..' in parts or ':' in rel or '\\' in rel:
            continue
        found.append((name, rel))
    return found


def _apply(archive, chosen, addons, sent, progress):
    backup = profile('backups', time.strftime('%Y%m%d-%H%M%S'))
    profile_folder = translate('special://profile/')
    changed, failed, files, code_done, data_done, linked, skin = 0, [], 0, 0, 0, [], None

    if 'kodi' in chosen:
        try:
            wanted = json.loads(archive.read('kodi_settings.json').decode('utf-8'))
            changed, failed = _apply_kodi(wanted, backup)
            skin = wanted.get(SKIN)
            skin = skin if skin != xbmc.getSkinDir() else None
        except (KeyError, ValueError) as exc:
            log('receive: Kodi settings not applied: {0!r}'.format(exc), xbmc.LOGWARNING)

    names = [k[5:] for k in chosen if k.startswith('file:')]
    keymaps = ['keymaps/' + k[7:] for k in chosen if k.startswith('keymap:')]
    for rel in names + keymaps:
        if '/' in rel.replace('keymaps/', '', 1) or '..' in rel:
            continue
        target = os.path.join(profile_folder, *rel.split('/'))
        _keep(target, os.path.join(backup, 'userdata', *rel.split('/')))
        try:
            _write(target, archive.read('userdata/' + rel))
            files += 1
        except (KeyError, OSError) as exc:
            log('receive: {0} not written: {1!r}'.format(rel, exc), xbmc.LOGWARNING)
            failed.append(rel)
    if keymaps:
        xbmc.executebuiltin('Action(reloadkeymaps)')

    home = _home_addons()
    installed = []
    for index, addon_id in enumerate(addons):
        progress.update(int(index * 100 / max(len(addons), 1)), '{0}[CR]{1}'.format(L(30148), sent[addon_id].get('name') or addon_id))
        if 'addons' in chosen and sent[addon_id].get('code'):
            folder = os.path.join(home, addon_id)
            if os.path.exists(folder) and _is_link(folder):
                linked.append(addon_id)
            else:
                try:
                    members = _members(archive, 'addons/{0}/'.format(addon_id))
                    if members and os.path.isdir(folder):
                        shutil.rmtree(folder)
                    for name, rel in members:
                        _write(os.path.join(folder, *rel.split('/')), archive.read(name))
                    if members:
                        code_done += 1
                        installed.append(addon_id)
                except OSError as exc:
                    log('receive: add-on {0} not written: {1!r}'.format(addon_id, exc), xbmc.LOGWARNING)
                    failed.append(addon_id)
        if BY_HAND in chosen and sent[addon_id].get(BY_HAND) and addon_id not in linked:
            folder = os.path.join(home, addon_id)
            try:
                if not os.path.isfile(os.path.join(folder, 'addon.xml')):
                    raise OSError('not installed')
                for name, rel in _members(archive, '{0}/{1}/'.format(BY_HAND, addon_id)):
                    data = archive.read(name)
                    _keep(os.path.join(folder, *rel.split('/')), os.path.join(backup, 'addons', addon_id, *rel.split('/')))
                    _write(os.path.join(folder, *rel.split('/')), data)
                    files += 1
            except OSError as exc:
                log('receive: files over {0} not written: {1!r}'.format(addon_id, exc), xbmc.LOGWARNING)
                failed.append(addon_id)
        if 'addon_data' in chosen and sent[addon_id].get('data'):
            folder = _addon_data(addon_id)
            try:
                for name, rel in _members(archive, 'addon_data/{0}/'.format(addon_id)):
                    target = os.path.join(folder, *rel.split('/'))
                    old = _keep(target, os.path.join(backup, 'addon_data', addon_id, *rel.split('/')))
                    data = archive.read(name)
                    if rel == 'settings.xml':
                        data = _keep_device_settings(old, data)
                        if addon_id == xbmc.getSkinDir():
                            _set_skin(old, data)
                    _write(target, data)
                data_done += 1
            except OSError as exc:
                log('receive: data of {0} not written: {1!r}'.format(addon_id, exc), xbmc.LOGWARNING)
                failed.append(addon_id)

    if installed:
        _enable(installed)
    return changed, failed, files, code_done, data_done, linked, skin


def _keep(target, copy):
    """Copy this Kodi's file to the backup before replacing it; returns its bytes (None when there was none)."""
    if not os.path.isfile(target):
        return None
    os.makedirs(os.path.dirname(copy), exist_ok=True)
    shutil.copyfile(target, copy)
    with open(target, 'rb') as handle:
        return handle.read()


def _write(target, data):
    os.makedirs(os.path.dirname(target), exist_ok=True)
    with open(target, 'wb') as handle:
        handle.write(data)


def _setting_value(element):
    value = element.get('value')  # old format: value="..."; new format: the text
    return value if value is not None else (element.text or '')


def _values(data):
    """The settings of a settings.xml: {id: value}; None when it cannot be read."""
    try:
        return dict((e.get('id', ''), _setting_value(e)) for e in ET.fromstring(data).iter('setting'))
    except ET.ParseError:
        return None


def _keep_device_settings(old, new):
    """The received settings.xml with this Kodi's values for the settings that identify the device. old: None when there
    was no settings.xml here."""
    mine = dict((key.lower(), value) for key, value in ((_values(old) if old else {}) or {}).items())
    try:
        root = ET.fromstring(new)
    except ET.ParseError:
        return new
    touched = False
    for parent in list(root.iter()):
        for element in [e for e in parent if e.tag == 'setting']:
            key = (element.get('id') or '').lower()
            if key in DEVICE_ADDON_SETTINGS and mine.get(key):
                if element.get('value') is not None:
                    element.set('value', mine[key])
                else:
                    element.text = mine[key]
                touched = True
            elif key in OWN_IDS:
                parent.remove(element)
                touched = True
    return ET.tostring(root, encoding='utf-8') if touched else new


def _set_skin(old, new):
    """The skin in use: Kodi has its settings in memory and writes them when it closes, over the file."""
    mine = (_values(old) if old else {}) or {}
    try:
        root = ET.fromstring(new)
    except ET.ParseError:
        return
    for element in root.iter('setting'):
        key, value = element.get('id', ''), _setting_value(element)
        if not key or mine.get(key) == value:
            continue
        if element.get('type') == 'bool':
            xbmc.executebuiltin('{0}({1})'.format('Skin.SetBool' if value == 'true' else 'Skin.Reset', key))
        else:
            quoted = value.replace('\\', '\\\\').replace('"', '\\"')
            xbmc.executebuiltin('Skin.SetString({0},"{1}")'.format(key, quoted) if value else 'Skin.Reset({0})'.format(key))


def _enable(addon_ids):
    """Make Kodi see the add-ons just written and enable them (new local add-ons start disabled)."""
    xbmc.executebuiltin('UpdateLocalAddons')
    pending = list(addon_ids)
    for _attempt in range(20):
        xbmc.sleep(500)
        for addon_id in list(pending):
            try:
                rpc('Addons.SetAddonEnabled', {'addonid': addon_id, 'enabled': True})
                pending.remove(addon_id)
            except RpcError:
                pass
        if not pending:
            return
    log('receive: not enabled (yet): {0}'.format(', '.join(pending)), xbmc.LOGWARNING)


def _use_skin(skin):
    """Change to the skin of the other Kodi. Kodi reloads the interface and asks whether to keep it: wait for the answer."""
    try:
        rpc('Settings.SetSettingValue', {'setting': SKIN, 'value': skin})
    except RpcError as exc:
        log('skin {0} not applied: {1}'.format(skin, exc), xbmc.LOGWARNING)
        return False
    xbmc.sleep(3000)
    for _attempt in range(60):
        if not xbmc.getCondVisibility('Window.IsActive(yesnodialog)'):
            break
        xbmc.sleep(500)
    return xbmc.getSkinDir() == skin


def _apply_kodi(wanted, backup):
    """All but the skin, which has to be installed first (see _use_skin)."""
    current = _kodi_settings()
    os.makedirs(backup, exist_ok=True)
    with open(os.path.join(backup, 'kodi_settings.json'), 'w', encoding='utf-8') as handle:
        json.dump(current, handle, ensure_ascii=False, indent=1)
    changed, failed = 0, []
    for key in sorted(wanted):
        if key == SKIN or key.startswith(DEVICE_SETTINGS) or key not in current or current[key] == wanted[key]:
            continue
        try:
            rpc('Settings.SetSettingValue', {'setting': key, 'value': wanted[key]})
            changed += 1
        except RpcError as exc:
            log('setting {0} not applied: {1}'.format(key, exc))
            failed.append(key)
    return changed, failed
