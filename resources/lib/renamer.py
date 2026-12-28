# -*- coding: utf-8 -*-
"""Name the folder and the files of a movie after the title and the year it has in Kodi: "Title, The (1928)" for the folder,
"The Title (1928).mkv" for the files. Kodi knows a movie by its path, so it is taken out of the library and scanned again from
the new one, and what the user has of it (watched, resume point, date added, rating...) is given back.
"""
import re
from urllib.parse import unquote

import xbmc
import xbmcgui
import xbmcvfs

import identify
import library
import rematch
from common import L, NAME, RpcError, as_folder, basename, join, load_json, log, notify, parent, read_bytes, rpc, save_json

PENDING = 'renamed_movies.json'  # {new path: what to give back to the movie once Kodi has it}
KEPT = ['playcount', 'lastplayed', 'dateadded', 'resume', 'userrating', 'set', 'tag', 'art']
ARTICLE = re.compile(r'^(The|A|An|La|Le|Les)\s+(.+)$')
PART = re.compile(r'[ ._-]*\b(?:cd|dvd|part|pt|dis[ck])[ ._-]*\d+$', re.IGNORECASE)
YEAR = re.compile(r'[\[(]?\b(?:19\d\d|20\d\d)\b[\])]?')


# ------------------------------------------------------------------ the names
def clean(title):
    """A title that can be a file name on any system: "2001: A Space Odyssey" -> "2001 - A Space Odyssey"."""
    title = re.sub(r'(?<=\d):(?=\d)', '-', title)
    title = re.sub(r'\s*:\s*', ' - ', title)
    title = re.sub(r'[/\\|]', ' ', title)
    title = re.sub(r'[?*"<>\x00-\x1f]', '', title)
    return re.sub(r'\s+', ' ', title).strip(' .-')


def _told(name, title, year):
    """Whether a folder or file name (no extension) already tells that title and year."""
    has, when = identify.guess({'path': name, 'folder': '', 'disc': True})
    base = '{0} ({1})'.format(clean(title), year)
    return name.lower().startswith(base.lower()) or (when == str(year) and (
        rematch._letters(has) == rematch._letters(title) or sorted(rematch._words(has)) == sorted(rematch._words(title))))


def _tail(name):
    """What follows the year: " [1080p]", " CD1"."""
    years = [y for y in YEAR.finditer(name) if y.start() > 0]
    year = ([y for y in years if y.group(0)[0] in '[('] or years or [None])[-1]
    if year:
        return name[year.end():].rstrip()
    part = PART.search(name)
    return part.group(0) if part else ''


def _year(movie, exact):
    """The year for the names. Kodi often has the one of the local premiere, a year later: then the one that the folder or
    the file has stays, unless the exact one is asked for."""
    if not exact:
        for _title, year in rematch.names_of(movie['file']):
            if year and abs(int(year) - movie['year']) <= 1:
                return int(year)
    return movie['year']


def plan(movie, title, exact=False):
    """(folder, new folder, [(file, new name)]) - new folder is '' when it stays; None when nothing changes."""
    year = _year(movie, exact)
    videos = library._split_stack(movie['file'])
    folder, _dirs, names, _videos, shared = rematch.folder_of(movie['file'])
    disc = basename(videos[0]).lower() in rematch.DISC_FILES
    new_folder = ''
    if not (shared or _others_inside(movie, folder)) and not _told(basename(folder), title, year):
        article = ARTICLE.match(clean(title))
        name = '{0}, {1}'.format(article.group(2), article.group(1)) if article else clean(title)
        new_folder = join(parent(folder), '{0} ({1}){2}'.format(name, year, _tail(basename(folder))))
    files = []
    stems = [] if disc else [rematch._split(basename(video))[0] for video in videos]
    for stem in stems:
        if _told(stem, title, year):
            continue
        new = '{0} ({1}){2}'.format(clean(title), year, _tail(stem))
        for name in names:
            if name.lower().startswith(stem.lower()) and name[len(stem):len(stem) + 1] in ('.', '-'):
                files.append((name, new + name[len(stem):]))
    targets = [new.lower() for _old, new in files]
    if len(set(targets)) < len(targets):  # parts of a movie that would get one name
        files = []
    return (folder, new_folder, files) if new_folder or files else None


def _others_inside(movie, folder):
    """Whether the library has other movies below the folder: their paths would be lost."""
    inside = library.norm(folder) + '/'
    found = rpc('VideoLibrary.GetMovies', {'properties': ['file'], 'filter': {
        'field': 'path', 'operator': 'contains', 'value': basename(folder)}}) or {}
    return any(other['file'] != movie['file'] and library.norm(rematch._first_file(other['file'])).startswith(inside)
               for other in found.get('movies', []))


# ------------------------------------------------------------------ the disk
def _move(folder, new_folder, files):
    """Rename the files and then the folder; all or nothing."""
    done = []
    work = [(join(folder, old), join(folder, new)) for old, new in files]
    if new_folder:
        work.append((folder.rstrip('/\\'), new_folder))
    for old, new in work:
        same = old.lower() == new.lower()  # only the case changes
        if (not same and (xbmcvfs.exists(new) or xbmcvfs.exists(as_folder(new)))) or not xbmcvfs.rename(old, new):
            for before, after in reversed(done):
                if not xbmcvfs.rename(after, before):
                    log('rename: {0} could not go back to {1}'.format(after, before))
            return new
        done.append((old, new))
    return ''


def _new_path(path, folder, new_folder, files):
    """The path Kodi will have for the movie."""
    names = dict(files)
    parts = []
    for part in library._split_stack(path):
        part = join(parent(part), names.get(basename(part), basename(part)))
        if new_folder:
            part = new_folder + part[len(folder.rstrip('/\\')):]
        parts.append(part)
    return parts[0] if len(parts) == 1 else 'stack://' + ' , '.join(part.replace(',', ',,') for part in parts)


def _write_link(path, source, ident, ids):
    """The scan must find the same movie: an .nfo that does not tell its id is put aside, and the link
    is there until Kodi has the movie."""
    video = rematch._first_file(path)
    folder, disc = rematch._home(video), basename(video).lower() in rematch.DISC_FILES
    nfo, _folder = identify._nfo_target({'path': folder if disc else video, 'folder': folder, 'disc': disc}, 'movie')
    if xbmcvfs.exists(nfo):
        text = read_bytes(nfo).decode('utf-8', 'replace')
        if any(re.search(r'(?<![\w]){0}(?![\w])'.format(re.escape(str(value))), text) if name == 'imdb' else
               re.search(r'(movie/|"tmdb"[^>]*>\s*){0}\b'.format(re.escape(str(value))), text)
               for name, value in ids.items() if name in ('imdb', 'tmdb') and value):
            return
        rematch._aside(nfo)
    rematch.write_link(path, nfo, source, ident)


# ------------------------------------------------------------------ the library
def _give_back(movie, kept):
    """What the movie had before; pictures only the ones from the internet, the others are in the folder."""
    values = {name: kept[name] for name in ('lastplayed', 'dateadded', 'set', 'tag', 'userrating') if kept.get(name)}
    values['playcount'] = kept.get('playcount') or 0
    if (kept.get('resume') or {}).get('position'):
        values['resume'] = {name: int(kept['resume'].get(name) or 0) for name in ('position', 'total')}
    art = {}
    for kind, picture in (kept.get('art') or {}).items():
        address = unquote(picture[len('image://'):].rstrip('/')) if picture.startswith('image://') else picture
        if address.startswith(('http://', 'https://')) and '.' not in kind:
            art[kind] = address
    if art:
        values['art'] = art
    rpc('VideoLibrary.SetMovieDetails', dict(values, movieid=movie['movieid']))


def give_back_pending():
    """Movies that Kodi only got after we stopped waiting."""
    pending = load_json(PENDING, {})
    for path, kept in list(pending.items()):
        try:
            movie = rematch._now(path)
            if movie:
                _give_back(movie, kept)
                del pending[path]
                save_json(PENDING, pending)
        except RpcError as exc:
            log('rename: {0} not restored: {1}'.format(path, exc))


def _apply(movie, source, ident, work):
    folder, new_folder, files = work
    kept = (rpc('VideoLibrary.GetMovieDetails', {'movieid': movie['movieid'], 'properties': KEPT}) or {})['moviedetails']
    kept = {name: kept.get(name) for name in KEPT}
    failed = _move(folder, new_folder, files)
    if failed:
        xbmcgui.Dialog().ok(NAME, L(30214).format(failed))
        return None
    path = _new_path(movie['file'], folder, new_folder, files)
    log('rename: {0} -> {1}'.format(movie['file'], path))
    pending = load_json(PENDING, {})
    pending[path] = kept
    save_json(PENDING, pending)
    right = load_json(rematch.RIGHT, {})
    right.pop(movie['file'], None)
    save_json(rematch.RIGHT, right)
    rematch.mark_right(dict(movie, file=path))
    _write_link(path, source, ident, movie['uniqueid'])
    rematch._forget_pictures(folder)
    # the old one first: with both, Kodi could take the new one for another version of it
    rpc('VideoLibrary.RemoveMovie', {'movieid': movie['movieid']})
    rpc('VideoLibrary.Scan', {'directory': as_folder(new_folder or folder), 'showdialogs': False})
    done = rematch._wait(path, source, ident)
    if not done:
        xbmcgui.Dialog().ok(NAME, L(30215))
        return None
    give_back_pending()
    rematch.drop_links()
    notify(L(30216).format(basename(new_folder or folder)))
    return done


def offer(movie, say=False):
    """Ask to rename when the names do not tell the title and year; the title can be changed. say: the user
    asked for it, so the year is the exact one and there is an answer when nothing changes."""
    dialog = xbmcgui.Dialog()
    ids = movie.get('uniqueid') or {}
    source = 'imdb' if ids.get('imdb') else 'tmdb'
    title = movie.get('title') or ''
    if not ids.get(source) or not movie.get('year') or not clean(title):
        if say:
            dialog.ok(NAME, L(30217))
        return None
    while True:
        work = plan(movie, title, say)
        if not work:
            if say:
                dialog.ok(NAME, L(30218))
            return None
        folder, new_folder, files = work
        lines = ['{0}[CR]  -> [B]{1}[/B]'.format(basename(folder), basename(new_folder))] if new_folder else []
        videos = [basename(video) for video in library._split_stack(movie['file'])]
        lines += ['{0}[CR]  -> [B]{1}[/B]'.format(old, new) for old, new in files if old in videos]
        if len(files) > len(videos):
            lines.append(L(30219).format(len(files) - len(videos)))
        answer = dialog.yesnocustom(NAME, L(30212).format('[CR]'.join(lines)), L(30213))
        if answer == 2:
            text = dialog.input(L(30213), title)
            title = text.strip() if clean(text) else title
            continue
        if answer != 1:
            return None
        player = xbmc.Player()
        if xbmc.getCondVisibility('Library.IsScanningVideo') or (player.isPlayingVideo() and player.getPlayingFile() == movie['file']):
            dialog.ok(NAME, L(30220))
            return None
        return _apply(movie, source, str(ids[source]), work)
