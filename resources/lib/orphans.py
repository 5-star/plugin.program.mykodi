# -*- coding: utf-8 -*-
"""Videos in the library that are not in the sources: the file is gone, or it is in a folder that is no longer a source.
They can be taken out of the library; nothing is ever deleted from the disk. A source that does not answer (disk or
server off) is not checked, as all of its videos would seem to be gone."""
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import xbmc
import xbmcgui
import xbmcvfs

import library
from common import L, NAME, RpcError, as_folder, busy, log, notify, play, rpc
from listwindow import choose

READERS = 8
# (method, key of the list, id, method to remove)
KINDS = (('VideoLibrary.GetMovies', 'movies', 'movieid', 'VideoLibrary.RemoveMovie'),
         ('VideoLibrary.GetEpisodes', 'episodes', 'episodeid', 'VideoLibrary.RemoveEpisode'),
         ('VideoLibrary.GetMusicVideos', 'musicvideos', 'musicvideoid', 'VideoLibrary.RemoveMusicVideo'),
         ('VideoLibrary.GetTVShows', 'tvshows', 'tvshowid', 'VideoLibrary.RemoveTVShow'))
FIELDS = {'movies': ['title', 'year', 'file'], 'episodes': ['title', 'showtitle', 'season', 'episode', 'tvshowid', 'file'],
          'musicvideos': ['title', 'file'], 'tvshows': ['title', 'year', 'file']}
FILE_SCHEMES = ('smb', 'nfs', 'ftp', 'ftps', 'sftp', 'dav', 'davs', 'file')  # the others are add-ons, archives, streams


def _is_file(path):
    return '://' not in path or path.split('://', 1)[0].lower() in FILE_SCHEMES


def _answers(folder):
    """Whether the source is there: an empty one is taken as a disk that is not mounted."""
    try:
        return any(xbmcvfs.listdir(folder))
    except Exception:  # noqa: BLE001 - unreadable
        return False


def _title(kind, item):
    title = item.get('title') or item.get('label') or '?'
    if kind == 'episodes':
        return '{0} - S{1:02d}E{2:02d} - {3}'.format(item.get('showtitle') or '?', item.get('season') or 0, item.get('episode') or 0, title)
    return '{0} ({1})'.format(title, item['year']) if item.get('year') else title


class Check(object):
    """items: [{'title', 'path', 'gone', 'remove', 'ident'}]; off: {source: videos not checked}; checked: how many videos."""

    def __init__(self):
        self.items, self.off, self.checked = [], {}, 0
        self.sources = [(library.norm(path) + '/', path) for _label, path in library.video_sources()]
        self._on = {}

    def source_of(self, path):
        name = library.norm(path) + '/'
        return max((source for source in self.sources if name.startswith(source[0])), key=lambda source: len(source[0]), default=None)

    def state(self, file):
        """'ok', 'gone' (the file, or a part of it), 'outside' of the sources, or 'off'."""
        for path in library._split_stack(file):
            source = self.source_of(path)
            if not source:
                return 'outside'
            if not self._on.get(source[0]):
                return 'off'
            if not xbmcvfs.exists(path):
                return 'gone'
        return 'ok'

    def look_at_sources(self):
        with ThreadPoolExecutor(READERS) as pool:
            self._on = dict(zip([name for name, _path in self.sources], pool.map(lambda source: _answers(source[1]), self.sources)))

    def run(self, stop=None):
        """False when cancelled. stop: asked instead of showing the progress, when nobody is waiting (vanished.py)."""
        bar = None if stop else xbmcgui.DialogProgress()
        if bar:
            bar.create(NAME, L(30027))
        pool = ThreadPoolExecutor(READERS)
        try:
            self.look_at_sources()
            work = []
            for method, kind, ident, remove in KINDS:
                for item in (rpc(method, {'properties': FIELDS[kind]}) or {}).get(kind, []):
                    path = item.get('file') or ''
                    if path and _is_file(library._split_stack(path)[0]):
                        work.append((kind, item, path, ident, remove))
            jobs = {pool.submit(self.state, as_folder(entry[2]) if entry[0] == 'tvshows' else entry[2]): entry for entry in work}
            states = {}
            for number, job in enumerate(as_completed(jobs), 1):
                states[id(jobs[job])] = job.result()
                if number % 50 == 0:
                    if stop() if stop else bar.iscanceled():
                        for other in jobs:
                            other.cancel()
                        return False
                    if bar:
                        bar.update(number * 100 // len(jobs), L(30028).format(L(30222), number))
        finally:
            pool.shutdown()
            if bar:
                bar.close()
        self._keep(work, states)
        return True

    def _keep(self, work, states):
        alive = set(entry[1].get('tvshowid') for entry in work if entry[0] == 'episodes' and states[id(entry)] in ('ok', 'off'))
        whole = set(entry[1]['tvshowid'] for entry in work
                    if entry[0] == 'tvshows' and states[id(entry)] in ('gone', 'outside') and entry[1]['tvshowid'] not in alive)
        for entry in work:
            kind, item, path, ident, remove = entry
            state = states[id(entry)]
            self.checked += kind != 'tvshows' and state != 'off'
            if state == 'off' and kind != 'tvshows':
                name = next(self.source_of(part)[1] for part in library._split_stack(path) if self.source_of(part))
                self.off[name] = self.off.get(name, 0) + 1
            if state in ('ok', 'off'):
                continue
            # a TV show that is all gone is one line, without its episodes; one that has some left only shows the others
            if (kind == 'episodes' and item.get('tvshowid') in whole) or (kind == 'tvshows' and item['tvshowid'] not in whole):
                continue
            self.items.append({'title': _title(kind, item), 'path': path, 'gone': state == 'gone', 'show': kind == 'tvshows',
                               'ident': {ident: item[ident]}, 'remove': remove})
        self.items.sort(key=lambda item: item['title'].casefold())


def _remove(check, items):
    """Take them out of the library, after looking again: the disk may have come back. The ones that were removed."""
    removed = []
    busy(True)
    try:
        check.look_at_sources()
        for item in items:
            if check.state(as_folder(item['path']) if item['show'] else item['path']) not in ('gone', 'outside'):
                log('orphans: {0} is there now, or its source is off'.format(item['path']))
                continue
            try:
                rpc(item['remove'], item['ident'])
                removed.append(item)
            except RpcError as exc:
                log('orphans: {0} not removed: {1}'.format(item['path'], exc))
    finally:
        busy(False)
    log('orphans: {0} of {1} removed from the library'.format(len(removed), len(items)))
    if len(removed) < len(items):
        xbmcgui.Dialog().ok(NAME, L(30231).format(len(removed), len(items)))
    else:
        notify(L(30230).format(len(removed)))
    return removed


def _check():
    try:
        check = Check()
        if not check.sources:  # everything would be outside of them
            xbmcgui.Dialog().ok(NAME, L(30035))
            return None
        return check if check.run() else None
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return None


def not_in_sources():
    """The list; the window comes back after each action."""
    check, position = _check(), 0
    when = time.strftime('%Y-%m-%d %H:%M')
    while check:
        items = check.items
        rows = [('check', '[B]{0}[/B]'.format(L(30024)), L(30036).format(when, check.checked))]
        rows += [('off', '[COLOR orange]{0}[/COLOR]'.format(L(30224).format(count)), source) for source, count in sorted(check.off.items())]
        if items:
            rows.append(('all', '[B]{0}[/B]'.format(L(30225).format(len(items))), L(30226)))
        else:
            rows.append(('none', '[COLOR grey]{0}[/COLOR]'.format(L(30223)), ''))
        rows += [(item, '{0}  [COLOR {1}]{2}[/COLOR]'.format(item['title'], 'orange' if item['gone'] else 'yellow',
                                                              L(30227 if item['gone'] else 30228)), item['path']) for item in items]
        choice = choose('{0} ({1})'.format(L(30222), len(items)), [row[1:] for row in rows], min(position, len(rows) - 1))
        if choice < 0:
            return
        position, what = choice, rows[choice][0]
        if what == 'check':
            check, when = _check() or check, time.strftime('%Y-%m-%d %H:%M')
        elif what == 'all':
            labels = ['{0}  [COLOR grey]{1}[/COLOR]'.format(item['title'], item['path']) for item in items]
            picked = xbmcgui.Dialog().multiselect(L(30229), labels, preselect=list(range(len(items))))
            if picked and xbmcgui.Dialog().yesno(NAME, L(30232).format(len(picked))):
                gone = _remove(check, [items[i] for i in picked])
                check.items = [item for item in items if item not in gone]
        elif isinstance(what, dict):
            actions = [('remove', L(30229))] + ([] if what['gone'] or what['show'] else [('play', L(30171))])
            pick = xbmcgui.Dialog().contextmenu([label for _action, label in actions])
            if pick < 0:
                continue
            if actions[pick][0] == 'play':
                if not play(what['path']):
                    return
                continue
            if xbmcgui.Dialog().yesno(NAME, '{0}[CR]{1}'.format(what['title'], L(30232).format(1))) and _remove(check, [what]):
                check.items = [item for item in items if item is not what]
