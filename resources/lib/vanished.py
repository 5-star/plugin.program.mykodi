# -*- coding: utf-8 -*-
"""Takes out of the library, on its own, the movies and episodes whose file is gone. Kodi only adds when it scans, so what
was deleted, moved or renamed (in this Kodi, in another one or in the disk) stays there for ever; its own "clean on update"
leaves out the folders that are gone.

After Kodi starts and after each scan. Nothing is deleted from the disk, and only what is surely gone leaves the library: the
source answers, and the folder that should have the file (or the one above it) can be read and does not have it. A large
part of the library is never taken out without the user. What the user had of the video (watched, resume point, rating) goes
to the same movie or episode in its new place."""
import time
from concurrent.futures import ThreadPoolExecutor

import xbmc
import xbmcaddon
import xbmcvfs

import library
import orphans
from common import ADDON_ID, L, RpcError, as_folder, basename, load_json, log, notify, parent, rpc, save_json

LEFT = 'vanished_left.json'  # what the user had of videos that are gone and not in another place yet
QUIET = 60  # seconds without a scan before looking: a rename has finished by then
MOST, SHARE = 20, 0.1  # more than both is not taken out without the user
KEPT = ['playcount', 'lastplayed', 'userrating', 'resume']
OWN = {'movieid': ['uniqueid'], 'episodeid': ['showtitle', 'season', 'episode', 'tvshowid']}  # what tells the same video
# id: (method that reads one, key of the answer, method that writes, method that reads all, key of the answer)
DETAILS = {'movieid': ('VideoLibrary.GetMovieDetails', 'moviedetails', 'VideoLibrary.SetMovieDetails', 'VideoLibrary.GetMovies', 'movies'),
           'episodeid': ('VideoLibrary.GetEpisodeDetails', 'episodedetails', 'VideoLibrary.SetEpisodeDetails',
                         'VideoLibrary.GetEpisodes', 'episodes')}


def _names(folder):
    """What a folder has, in lower case; an empty set also when it cannot be read."""
    try:
        folders, files = xbmcvfs.listdir(folder)
    except Exception:  # noqa: BLE001 - unreadable
        return set()
    return set(name.rstrip('/\\').lower() for name in folders + files)


def surely_gone(path, sources):
    """Whether the closest folder above the path that can be read says it is not there. sources: normalised, ending in /."""
    path = path.rstrip('/\\')
    while True:
        above = as_folder(parent(path))
        if not any((library.norm(above) + '/').startswith(source) for source in sources):
            return False  # nothing inside the source could be read
        names = _names(above)
        if names:
            return basename(path).lower() not in names
        if xbmcvfs.exists(above):  # it is there and has nothing
            return True
        path = above.rstrip('/\\')


def _identity(item):
    """What makes two entries of the library the same video."""
    if 'season' in item:
        return [('episode', (item.get('showtitle') or '').lower(), item['season'], item.get('episode'))]
    return [(source, str(value)) for source, value in (item.get('uniqueid') or {}).items() if value and source in ('imdb', 'tmdb')]


def _pass_on(ident, items):
    """Give what the user had of a video that is gone to the same one in another place, when that one has none,
    or keep it until there is one.
    items: the videos of that kind that stay."""
    key, dbid = list(ident.items())[0]
    read, answer, _write, _all, _list = DETAILS[key]
    old = rpc(read, {key: dbid, 'properties': KEPT + OWN[key]})[answer]
    values = dict((name, old[name]) for name in ('playcount', 'lastplayed', 'userrating') if old.get(name))
    if (old.get('resume') or {}).get('position'):
        values['resume'] = dict((name, int(old['resume'].get(name) or 0)) for name in ('position', 'total'))
    same = set(_identity(old))
    if not values or not same:
        return
    if not _give(key, same, values, [item for item in items if item[key] != dbid]):  # Kodi may only get it later
        save_json(LEFT, [left for left in load_json(LEFT, []) if not same & set(map(tuple, left['same']))]
                  + [{'key': key, 'same': sorted(same), 'values': values}])


def _give(key, same, values, items):
    """Write it in the same videos that have none; False when there is no such video."""
    found = [item for item in items if same & set(_identity(item))]
    for item in found:
        has = dict((name, item.get(name)) for name in values)
        if 'resume' in has:
            has['resume'] = (item.get('resume') or {}).get('position') or item.get('playcount')
        missing = dict((name, value) for name, value in values.items() if not has[name])
        if missing:
            rpc(DETAILS[key][2], dict(missing, **{key: item[key]}))
    return bool(found)


def _give_left(staying):
    """What was kept of videos that came back to the library since."""
    kept = load_json(LEFT, [])
    waiting = [left for left in kept if not _give(left['key'], set(map(tuple, left['same'])), left['values'], staying.of(left['key']))]
    if len(waiting) < len(kept):
        save_json(LEFT, waiting)


class Staying(object):
    """The videos of each kind that stay in the library, read when they are needed."""

    def __init__(self, gone):
        self.gone = [item['ident'] for item in gone]
        self._items = {}

    def of(self, key):
        if key not in self._items:
            _read, _answer, _write, method, listing = DETAILS[key]
            items = (rpc(method, {'properties': KEPT + OWN[key]}) or {}).get(listing, [])
            self._items[key] = [item for item in items if {key: item[key]} not in self.gone
                                and {'tvshowid': item.get('tvshowid')} not in self.gone]
        return self._items[key]


def _pass_all_on(ident, staying):
    if 'tvshowid' in ident:  # the show is all gone: its episodes
        episodes = (rpc('VideoLibrary.GetEpisodes', {'tvshowid': ident['tvshowid']}) or {}).get('episodes', [])
        idents = [{'episodeid': episode['episodeid']} for episode in episodes]
    else:
        idents = [ident]
    for one in idents:
        key = list(one)[0]
        if key in DETAILS:
            _pass_on(one, staying.of(key))


def clean(stop):
    """One look at the whole library. stop() -> True to give up. The titles taken out."""
    check = orphans.Check()
    if not check.sources or not check.run(stop):
        return []
    sources = [name for name, _path in check.sources]
    gone = [item for item in check.items if item['gone'] and any(
        surely_gone(path, sources) for path in library._split_stack(item['path']))]
    if stop():
        return []
    if load_json(LEFT, []):
        _give_left(Staying(gone))
    if not gone:
        return []
    if len(gone) > MOST and len(gone) > SHARE * check.checked:
        log('vanished: {0} of {1} videos seem to be gone, too many to take them out alone'.format(len(gone), check.checked))
        notify(L(30256).format(len(gone)), ms=8000)
        return []
    staying, removed = Staying(gone), []
    for item in gone:
        if stop():
            break
        try:
            _pass_all_on(item['ident'], staying)
            rpc(item['remove'], item['ident'])
            removed.append(item)
            log('vanished: {0} left the library: {1}'.format(item['title'], item['path']))
        except (RpcError, KeyError, TypeError) as exc:
            log('vanished: {0} not taken out: {1}'.format(item['path'], exc))
    if removed:
        notify(L(30230).format(len(removed)))
    return removed


class Monitor(xbmc.Monitor):
    def __init__(self):
        super().__init__()
        self.due = time.time() + QUIET  # after Kodi starts

    def onNotification(self, sender, method, data):
        if method in ('VideoLibrary.OnScanStarted', 'VideoLibrary.OnScanFinished'):
            self.due = time.time() + QUIET

    def busy(self):
        """Not while Kodi scans, nor while it plays: the disk and the network are for the video."""
        return xbmc.getCondVisibility('Library.IsScanningVideo') or xbmc.getCondVisibility('Player.HasVideo')


def run():
    monitor = Monitor()
    while not monitor.waitForAbort(5):
        if not monitor.due or time.time() < monitor.due:
            continue
        if monitor.busy():
            monitor.due = time.time() + QUIET
            continue
        monitor.due = 0
        if xbmcaddon.Addon(ADDON_ID).getSetting('remove_gone') == 'false':  # a new instance sees the change of a setting
            continue
        try:
            began = time.time()
            removed = clean(lambda: monitor.abortRequested() or monitor.busy())
            log('vanished: library checked in {0:.0f} s, {1} taken out'.format(time.time() - began, len(removed)))
            if monitor.busy() and not monitor.due:  # it gave up half way
                monitor.due = time.time() + QUIET
        except Exception as exc:  # noqa: BLE001 - the service goes on
            log('vanished: {0!r}'.format(exc), xbmc.LOGWARNING)
