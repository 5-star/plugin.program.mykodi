# -*- coding: utf-8 -*-
"""Video library: videos in the sources that the library does not have, duplicate movies, scan and clean."""
import json
import re
import time
from urllib.parse import unquote

import xbmcgui
import xbmcvfs

from common import (L, NAME, RpcError, as_folder, basename, join, load_json, log, parent, rpc, save_json,
                    setting_int)

VIDEO_EXT = {'.mkv', '.mp4', '.m4v', '.avi', '.mov', '.wmv', '.mpg', '.mpeg', '.ts', '.m2ts', '.mts', '.iso',
             '.vob', '.divx', '.xvid', '.flv', '.webm', '.ogm', '.ogv', '.3gp', '.rmvb', '.rm', '.asf', '.strm',
             '.img', '.dvr-ms', '.wtv'}
# Bonus material is never a library video: samples, trailers, extras, specials, theme videos... (folders and file
# names, including the "-trailer" / "-behindthescenes" suffixes and folders such as "Extras (Disc 2)")
EXTRA_WORDS = r'(sample|samples|extra|extras|featurette|featurettes|trailer|trailers|teaser|behind ?the ?scenes|' \
              r'deleted ?scenes?|interviews?|bonus|making ?of|bloopers?|outtakes?|specials?|themes?|backdrops?)'
# the word alone, or followed by "(...)", "[...]" or a disc/part number: "Trailer Park Boys" is not an extras folder;
# "Season 0" / "Season 00" hold the specials too
EXTRA_FOLDER = re.compile(r'^(' + EXTRA_WORDS + r'(\s*[(\[].*|[\s._-]*((disc|disk|cd|part)[\s._-]*)?\d*)|'
                          r'season[\s._-]*0+)$', re.IGNORECASE)
SYSTEM_FOLDERS = {'@eadir', '#recycle', '$recycle.bin', '.trash', '.trashes', 'system volume information',
                  'lost+found', '.actors', 'certificate', 'aacs', 'bdmv', 'video_ts', 'audio_ts'}
# theme.mp4 / backdrop.mkv (theme videos of Emby, Jellyfin and Kodi skins) are not library videos either
EXTRA_NAME = re.compile(r'(^|[\W_])(sample|trailer|featurette|teaser)([\W_]|$)|^(theme|backdrop)\d*$|-'
                        + EXTRA_WORDS.replace(' ?', '') + r'$', re.IGNORECASE)
# Kodi never scans a folder holding a ".nomedia" file (nor the folders inside it): e.g. a "Split" folder with the parts
# of a film that is in the library whole
NOMEDIA = '.nomedia'
# a part of a film in several files: "cd1", "part 2", "pt3", "disc 1"... or a leading number ("01 Sync", "2. The
# Alphabet")
PART_NUMBER = re.compile(r'(?:^|[\s._-])(?:cd|dvd|part|pt|dis[ck])[\s._-]*(\d+)|^(\d{1,3})(?:[\s._)-]|$)', re.IGNORECASE)
CACHE = 'unrecognised.json'
IGNORED = 'ignored.json'
CHOSEN = 'unrecognised_sources.json'


# where a path stops going up: "smb://server" (any share URL), "//server" (a Windows network path), or nothing (local)
_TOP = re.compile(r'^([a-z][a-z0-9+.-]*://[^/]*|//[^/]+)', re.IGNORECASE)


def norm(path):
    """A path to compare: local (C:\\Movies) or on a share (smb://, nfs://...), where the user:password@ of the URL and
    %-escapes are left out, as one side may have them and the other not."""
    path = path.replace('\\', '/')
    scheme, sep, rest = path.partition('://')
    if sep:
        host, slash, tail = rest.partition('/')
        path = scheme + sep + host.rsplit('@', 1)[-1] + slash + unquote(tail)
    return path.rstrip('/').lower()


def _split_stack(path):
    if not path.startswith('stack://'):
        return [path]
    return [part.replace(',,', ',') for part in path[len('stack://'):].split(' , ')]


def _expand(path):
    """The folders of a source (a multipath:// source has several)."""
    if not path.startswith('multipath://'):
        return [path]
    return [unquote(part) for part in path[len('multipath://'):].strip('/').split('/') if part]


def video_sources():
    """[(label, folder)] of the video sources that are folders (not add-ons or other virtual places)."""
    result = rpc('Files.GetSources', {'media': 'video'}) or {}
    sources = []
    for source in result.get('sources', []):
        for path in _expand(source.get('file', '')):
            if path and not path.startswith(('plugin://', 'addons://', 'videodb://', 'library://', 'upnp://',
                                             'rss://', 'sources://')):
                sources.append((source.get('label') or path, as_folder(path)))
    return sources


def library_files():
    """Normalised paths of every movie, episode and music video file in the library."""
    files = set()
    for method, key in (('VideoLibrary.GetMovies', 'movies'), ('VideoLibrary.GetEpisodes', 'episodes'),
                        ('VideoLibrary.GetMusicVideos', 'musicvideos')):
        result = rpc(method, {'properties': ['file']}) or {}
        for item in result.get(key, []):
            for path in _split_stack(item.get('file') or ''):
                if path:
                    files.add(norm(path))
    return files


def _choose_sources():
    sources = video_sources()
    if not sources:
        xbmcgui.Dialog().ok(NAME, L(30035))
        return None
    previous = set(load_json(CHOSEN, []))
    labels = ['{0}  [COLOR grey]{1}[/COLOR]'.format(label, path) for label, path in sources]
    preselect = [i for i, (_l, path) in enumerate(sources) if path in previous] if previous else list(range(len(sources)))
    chosen = xbmcgui.Dialog().multiselect(L(30025), labels, preselect=preselect)
    if not chosen:
        return None
    save_json(CHOSEN, [sources[i][1] for i in chosen])
    return [sources[i] for i in chosen]


def find_unrecognised():
    """Ask which sources to check, walk them and keep the videos the library does not have; False if cancelled."""
    chosen = _choose_sources()
    if not chosen:
        return False
    min_size = setting_int('min_size_mb') * 1024 * 1024
    ignored = {norm(p) for p in load_json(IGNORED, [])}
    progress = xbmcgui.DialogProgress()
    progress.create(NAME, L(30027))
    try:
        known = library_files()
        known_dirs = set()  # every folder that holds a library file (discs: the library has .../BDMV/index.bdmv)
        for path in known:
            while '/' in path:
                path = path.rsplit('/', 1)[0]
                if path in known_dirs:
                    break
                known_dirs.add(path)
        found, checked = [], 0
        for number, (label, root) in enumerate(chosen):
            folders = [root]
            while folders:
                if progress.iscanceled():
                    return False
                folder = folders.pop()
                progress.update(int(100 * number / len(chosen)), L(30028).format(label, checked))
                try:
                    dirs, files = xbmcvfs.listdir(folder)
                except Exception as exc:  # unreadable folder: carry on with the rest
                    log('cannot list {0}: {1!r}'.format(folder, exc))
                    continue
                if any(f.lower() == NOMEDIA for f in files):  # Kodi leaves it (and what is inside) out
                    continue
                lower = {d.lower() for d in dirs}
                if 'bdmv' in lower or 'video_ts' in lower:  # a BluRay / DVD folder counts as one video
                    checked += 1
                    if norm(folder) not in known_dirs and norm(folder) not in ignored:
                        found.append({'path': as_folder(folder), 'name': basename(folder), 'folder': folder,
                                      'source': label, 'disc': True})
                for name in sorted(dirs, reverse=True):
                    low = name.lower()
                    if low.startswith('.') or low in SYSTEM_FOLDERS or EXTRA_FOLDER.match(name):
                        continue
                    folders.append(as_folder(join(folder, name)))
                for name in sorted(files):
                    dot = name.rfind('.')
                    if dot < 0 or name[dot:].lower() not in VIDEO_EXT:
                        continue
                    if EXTRA_NAME.search(name[:dot]):
                        continue
                    path = join(folder, name)
                    checked += 1
                    key = norm(path)
                    if key in known or key in ignored:
                        continue
                    if min_size and xbmcvfs.Stat(path).st_size() < min_size:
                        continue
                    found.append({'path': path, 'name': name, 'folder': folder, 'source': label})
        save_json(CACHE, {'checked_at': int(time.time()), 'checked': checked, 'items': found})
        return True
    finally:
        progress.close()


def is_extra(path):
    """Bonus material: in an extras folder (at any depth) or named as such."""
    parts = path.replace('\\', '/').rstrip('/').split('/')
    name = parts[-1]
    dot = name.rfind('.')
    return any(EXTRA_FOLDER.match(part) for part in parts[:-1]) or bool(EXTRA_NAME.search(name[:dot] if dot > 0 else name))


def _no_media(folder, seen):
    """True when the folder, or one above it, holds a .nomedia file (Kodi does not scan it); seen: {folder: answer}."""
    path = folder.replace('\\', '/').rstrip('/')
    top = _TOP.match(path)
    top = len(top.group(1)) if top else 0  # never above the server of a share (no "smb://.nomedia")
    while path and '/' in path and len(path) > top:
        if path not in seen:
            seen[path] = xbmcvfs.exists(path + '/' + NOMEDIA)
        if seen[path]:
            return True
        path = path.rsplit('/', 1)[0]
    return False


def unrecognised():
    """The last check: {'checked_at', 'checked', 'items'} or None (extras and .nomedia folders left out, also from older
    checks)."""
    cache = load_json(CACHE, None)
    if cache:
        seen = {}
        cache['items'] = [item for item in cache['items']
                          if (item.get('disc') or not is_extra(item['path'])) and not _no_media(item['folder'], seen)]
    return cache


def _part(movie):
    """(folder, part number) of a library movie, the number None when its file name has none."""
    path = (movie.get('file') or '').replace('\\', '/')
    folder, _sep, name = path.rpartition('/')
    found = PART_NUMBER.search(name.rsplit('.', 1)[0])
    return folder.lower(), (found.group(1) or found.group(2)).lstrip('0') if found else None


def _is_parts(group):
    """The parts of one film (same folder, each with its own part number), not copies of it."""
    parts = [_part(movie) for movie in group]
    folders = {folder for folder, _n in parts}
    numbers = [number for _f, number in parts]
    return len(folders) == 1 and None not in numbers and len(set(numbers)) == len(numbers)


def ignore(path):
    ignored = load_json(IGNORED, [])
    if path not in ignored:
        ignored.append(path)
        save_json(IGNORED, ignored)
    cache = load_json(CACHE, None)
    if cache:
        cache['items'] = [item for item in cache['items'] if item['path'] != path]
        save_json(CACHE, cache)


def forget(path):
    """Take a video off the last check (it was identified and is being added), without ignoring it."""
    cache = load_json(CACHE, None)
    if cache:
        cache['items'] = [item for item in cache['items'] if item['path'] != path]
        save_json(CACHE, cache)


def clear_ignored():
    save_json(IGNORED, [])


def ignored_count():
    return len(load_json(IGNORED, []))


def duplicate_movies():
    """[[movie, ...]] of movies that are in the library more than once (same id, or same title and year)."""
    result = rpc('VideoLibrary.GetMovies', {'properties': ['title', 'year', 'imdbnumber', 'file']}) or {}
    groups = {}
    for movie in result.get('movies', []):
        if is_extra(movie.get('file') or ''):  # bonus material taken for the film (an "Extras" folder) is no copy
            continue
        uid = (movie.get('imdbnumber') or '').strip()
        key = ('id', uid) if uid else ('title', (movie.get('title') or movie.get('label') or '').lower(), movie.get('year'))
        groups.setdefault(key, []).append(movie)
    duplicates = [group for group in groups.values() if len(group) > 1 and not _is_parts(group)]
    duplicates.sort(key=lambda group: (group[0].get('title') or '').lower())
    return duplicates


def scan(directory=None):
    params = {'showdialogs': True}
    if directory:
        params['directory'] = directory
    try:
        rpc('VideoLibrary.Scan', params)
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))


def clean():
    try:
        rpc('VideoLibrary.Clean', {'showdialogs': True})
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))


# ------------------------------------------------------------------ TV shows and their episode guide
# Kodi looks new episodes up in the show's episode guide (in the library). A show added from an XML tvshow.nfo without
# <episodeguide> has none, so its new episodes are never found, and the scanner marks the folder as seen, so it does
# not try again until the folder changes. Both TV scrapers (TMDb, TheTVDB) take a guide made of the show's ids.
GUIDE_IDS = ('tmdb', 'tvdb', 'imdb')


def tv_shows():
    result = rpc('VideoLibrary.GetTVShows', {'properties': ['title', 'year', 'file', 'uniqueid', 'episodeguide']}) or {}
    return result.get('tvshows', [])


def guide_of(ids):
    """An episode guide from ids ({'tmdb': '2316', 'imdb': 'tt0386676', ...}); '' when there is none of them."""
    found = {key: str(ids[key]) for key in GUIDE_IDS if ids.get(key)}
    return json.dumps(found) if found else ''


def shows_without_guide():
    """[(show, guide)] of the TV shows with no episode guide; guide is '' when the show has no usable id."""
    return [(show, guide_of(show.get('uniqueid') or {})) for show in tv_shows() if not (show.get('episodeguide') or '').strip()]


def show_in_folder(folder):
    key = norm(folder)
    for show in tv_shows():
        if norm(show.get('file') or '') == key:
            return show
    return None


def mark_changed(folder):
    """Make the scanner look at the folder again: a file created and deleted changes the folder's date, and so the
    hash Kodi keeps of it."""
    marker = join(folder, '.mykodi-rescan')
    handle = xbmcvfs.File(marker, 'w')
    try:
        handle.write(bytearray(b'x'))
    finally:
        handle.close()
    xbmcvfs.delete(marker)


def set_guide(show_id, guide):
    rpc('VideoLibrary.SetTVShowDetails', {'tvshowid': show_id, 'episodeguide': guide})


def fix_guides(pairs):
    """Give each show its guide and scan its folder for the missing episodes; the number of shows done."""
    done = 0
    for show, guide in pairs:
        folder = as_folder(show.get('file') or '')
        try:
            set_guide(show['tvshowid'], guide)
            mark_changed(folder)
            rpc('VideoLibrary.Scan', {'directory': folder, 'showdialogs': True})
            done += 1
        except (RpcError, OSError) as exc:
            log('episode guide of {0} not set: {1}'.format(show.get('title'), exc))
    return done


def folder_of(path):
    return parent(path)
