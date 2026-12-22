# -*- coding: utf-8 -*-
"""Disk clean-up: cached thumbnails (through Kodi's Textures API) and downloaded add-on packages."""
import os
import time

import xbmcgui

from common import L, NAME, RpcError, human_size, log, rpc, setting_int, translate

HEX = set('0123456789abcdef')


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _parse_time(text):
    try:
        return time.mktime(time.strptime((text or '')[:19], '%Y-%m-%d %H:%M:%S'))
    except ValueError:
        return None


def thumbnails():
    """Find thumbnail files no database entry uses, entries whose file is gone and thumbnails not shown for a long
    time; the user chooses which of them to delete."""
    days = max(1, setting_int('thumb_days', 90))
    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30042))
    try:
        # "lastused" is not a texture field: it comes in each of its "sizes"
        textures = (rpc('Textures.GetTextures', {'properties': ['cachedurl', 'sizes']}) or {}).get('textures', [])
        root = translate('special://thumbnails/')
        known = {t['cachedurl'].replace('\\', '/').lower() for t in textures if t.get('cachedurl')}
        orphans, orphan_bytes = [], 0
        # Only Kodi's cache folders (0-9, a-f): Thumbnails/Video/Bookmarks and others are not in the database
        for sub in sorted(os.listdir(root)) if os.path.isdir(root) else []:
            folder = os.path.join(root, sub)
            if len(sub) != 1 or sub.lower() not in HEX or not os.path.isdir(folder):
                continue
            progress.update(int(100 * int(sub, 16) / 16))
            if progress.iscanceled():
                return
            for name in os.listdir(folder):
                if (sub + '/' + name).lower() not in known:
                    path = os.path.join(folder, name)
                    orphans.append(path)
                    orphan_bytes += _size(path)
        missing, old, old_bytes = [], [], 0
        limit = time.time() - days * 86400
        for texture in textures:
            cached = texture.get('cachedurl')
            if not cached:
                continue
            path = os.path.join(root, cached.replace('/', os.sep))
            if not os.path.exists(path):
                missing.append(texture['textureid'])
            elif days:
                times = [_parse_time(s.get('lastused')) for s in texture.get('sizes') or []]
                used = max((t for t in times if t), default=None)
                if used and used < limit:
                    old.append(texture['textureid'])
                    old_bytes += _size(path)
    finally:
        progress.close()

    options = []
    if orphans:
        options.append(('orphans', L(30043).format(len(orphans), human_size(orphan_bytes))))
    if missing:
        options.append(('missing', L(30044).format(len(missing))))
    if old:
        options.append(('old', L(30045).format(days, len(old), human_size(old_bytes))))
    if not options:
        xbmcgui.Dialog().ok(NAME, L(30049))
        return
    chosen = xbmcgui.Dialog().multiselect(L(30046), [label for _k, label in options],
                                          preselect=[i for i, (k, _l) in enumerate(options) if k != 'old'])
    if not chosen:
        return
    chosen = {options[i][0] for i in chosen}
    work = [('file', p) for p in orphans] if 'orphans' in chosen else []
    work += [('texture', t) for t in missing] if 'missing' in chosen else []
    work += [('texture', t) for t in old] if 'old' in chosen else []
    freed = (orphan_bytes if 'orphans' in chosen else 0) + (old_bytes if 'old' in chosen else 0)
    progress.create(NAME, L(30047))
    done = 0
    try:
        for number, (kind, target) in enumerate(work):
            if number % 50 == 0:
                progress.update(int(100 * number / len(work)))
                if progress.iscanceled():
                    break
            try:
                if kind == 'file':
                    os.remove(target)
                else:  # removes the database entry and its file
                    rpc('Textures.RemoveTexture', {'textureid': target})
                done += 1
            except (OSError, RpcError) as exc:
                log('thumbnail not removed: {0!r}'.format(exc))
    finally:
        progress.close()
    xbmcgui.Dialog().ok(NAME, L(30048).format(done, human_size(freed)))


def packages():
    """Delete the zips Kodi keeps of every add-on version it downloaded."""
    folder = translate('special://home/addons/packages/')
    files = [os.path.join(folder, n) for n in os.listdir(folder)] if os.path.isdir(folder) else []
    files = [f for f in files if os.path.isfile(f)]
    total = sum(_size(f) for f in files)
    if not files:
        xbmcgui.Dialog().ok(NAME, L(30049))
        return
    if not xbmcgui.Dialog().yesno(NAME, L(30050).format(len(files), human_size(total))):
        return
    done = 0
    for path in files:
        try:
            os.remove(path)
            done += 1
        except OSError as exc:
            log('package not removed: {0!r}'.format(exc))
    xbmcgui.Dialog().ok(NAME, L(30048).format(done, human_size(total)))
