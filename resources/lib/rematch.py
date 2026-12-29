# -*- coding: utf-8 -*-
"""Movies that Kodi took for another one: the title or the year in the library do not match the name of the folder and
of the file. The user chooses the right one; its link goes to an .nfo only while Kodi refreshes the movie from it.

What the folder has of the wrong movie (.nfo, pictures, actors, trailers) is put aside, and deleted once Kodi has the right
one; the video and its subtitles are never touched. The new pictures are saved next to the video.
"""
import difflib
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import unquote
from urllib.request import Request, urlopen

import xbmc
import xbmcgui
import xbmcvfs

import identify
import library
from common import (L, NAME, RpcError, as_folder, basename, busy, join, load_json, log, notify, parent, play, rpc, save_json,
                    read_bytes, setting, write_bytes)
from listwindow import choose

RIGHT = 'right_movies.json'  # {file: id the movie had when the user said it is right}
FOUND = 'right_movies_found.json'  # {search text: what the movie database has for it}
LINKS = 'link_files.json'  # {path of a movie: [its .nfo with only the link, source, id]} until Kodi has read it
ORIG = '.mykodi-orig'
PROPERTIES = ['title', 'originaltitle', 'year', 'uniqueid', 'imdbnumber', 'file']
STARMOVIES = 'plugin.video.starmovies.org'
CLEAN_REMOVE = 'context.clean_remove'
STATE = 'mykodi.other_addon'  # property of the Home window: asked, open, empty when closed
ARTICLES = ('the', 'a', 'an')
PICTURE_FOLDERS = ('.actors', 'extrafanart', 'extrathumbs')
KEPT_EXT = ('.srt', '.ass', '.ssa', '.sub', '.idx', '.vtt', '.smi', '.sup',                      # subtitles
            '.ac3', '.eac3', '.dts', '.dtshd', '.thd', '.mka', '.aac', '.flac', '.mp3', '.ogg')  # sound tracks
TRAILER = re.compile(r'(^|[-._ ])trailer\d*$', re.IGNORECASE)
DISC_FILES = ('index.bdmv', 'video_ts.ifo')
WAIT = 90         # seconds for Kodi to get the movie
SPELLING = 0.88   # likeness of two spellings of one title


# ------------------------------------------------------------------ comparing names
def _words(title):
    """The words of a title in order, without accents, punctuation or articles: 'Conformist, The' -> ('conformist',)."""
    text = unicodedata.normalize('NFKD', title.casefold().replace('&', ' and '))
    text = ''.join(c for c in text if not unicodedata.combining(c))
    words = re.findall(r'\w+', re.sub(r"['\u2019`\u00b4]", '', text))
    return tuple(w for w in words if w not in ARTICLES) or tuple(words)


def _letters(title):
    return re.sub(r'[\W_]+', '', title.casefold())  # "M*A*S*H" is "MASH"


def _has_article(title):
    return bool(re.search(r'^the\s|,\s*the$', title.strip(), re.IGNORECASE))


def _same_title(name, title):
    """The same title, another spelling of it, or one with a subtitle that the other leaves out."""
    if ''.join(name) == ''.join(title) or sorted(name) == sorted(title):
        return True
    if difflib.SequenceMatcher(None, ' '.join(name), ' '.join(title)).ratio() >= SPELLING \
            and [w for w in name if w.isdigit()] == [w for w in title if w.isdigit()]:
        return True
    short, long_ = sorted((name, title), key=len)
    if len(short) >= 2 and long_[:len(short)] == short:  # "Sad Vacation: The Last Days...", but not "Ju-on: The Curse 2"
        return not re.match(r'(\d+|i{1,3}|iv|vi{0,3})$', long_[len(short)])
    return len(short) >= 3 and any(long_[i:i + len(short)] == short for i in range(len(long_) - len(short) + 1))


def _first_file(path):
    return path[8:].split(' , ')[0].replace(',,', ',') if path.startswith('stack://') else path


def names_of(path):
    """[(title, year)] told by the folder and by the file."""
    path = _first_file(path)
    folder = basename(parent(path))
    return [identify.guess({'path': folder, 'folder': '', 'disc': True}), identify.guess({'path': path, 'folder': parent(path)})]


def doubt(movie):
    """How much the movie seems to be another one: 0 = nothing wrong; 3 = neither the title nor the year match."""
    names = [(title, _words(title), int(year or 0)) for title, year in names_of(movie['file'])]
    titles = [t for t in (movie.get('title'), movie.get('originaltitle')) if t]
    year = movie.get('year') or 0
    years = [y for _t, _w, y in names if y]
    near = not year or not years or min(abs(y - year) for y in years) <= 1
    same = any(_letters(name) == _letters(title) or _same_title(words, _words(title)) for name, words, _y in names for title in titles if words and _words(title))
    if not same:
        return 2 if near else 3
    if not near:
        return 2
    # "The Gift" and "Gift" are two movies of the same year; a file name often drops the article, never adds one
    exact = [t for t, words, _y in names if any(words == _words(title) for title in titles)]
    if exact and any(_has_article(t) for t in exact) and not any(_has_article(t) for t in titles) \
            and all(_words(t) == _words(titles[0]) for t in titles):
        return 1
    return 0


def _id(movie):
    ids = movie.get('uniqueid') or {}
    return ids.get('imdb') or ids.get('tmdb') or movie.get('imdbnumber') or ''


def suspects():
    """([movie] the most doubtful first, [movie] the ones the user said are right)."""
    right, found, marked = load_json(RIGHT, {}), [], []
    for movie in (rpc('VideoLibrary.GetMovies', {'properties': PROPERTIES}) or {}).get('movies', []):
        path = movie.get('file') or ''
        if not path or path.startswith('plugin://') or library.is_extra(path):
            continue
        if right.get(path) == _id(movie):
            marked.append(movie)
            continue
        level = doubt(movie)
        if level:
            found.append((-level, basename(parent(_first_file(path))).lower(), movie))
    found.sort(key=lambda entry: entry[:2])
    return [entry[2] for entry in found], marked


# ------------------------------------------------------------------ the movie database (TMDb with a key, else IMDb)
def _propose(path, key):
    """The movie the database has for the name of the folder: {'title', 'ids', 'sure': the same name}; {} when none has that title and year."""
    text = _search_text(path)
    found = re.match(r'(.+) (\d{4})$', text)
    title, year = found.groups() if found else (text, '')
    chosen, sure = None, False
    for _kind, ident, label, when, source in identify.search_movies(title, year, key, cast=False):
        name = identify._two_lines(label)[0]
        if year and (not when or abs(int(when) - int(year)) > 1):
            continue
        sure = _same_title(_words(title), _words(re.sub(r' \([^()]{1,4}\)$', '', name)))
        # the search also knows the titles in other languages: without the same name, the first one of the year
        if sure or (not chosen and when == year):
            chosen = (source, ident, name)
        if sure:
            break
    if not chosen:
        return {}
    source, ident, name = chosen
    ids = {source: ident}
    if source == 'tmdb':
        ids['imdb'] = identify.imdb_of_tmdb(ident, key)
    return {'title': name, 'ids': {k: v for k, v in ids.items() if v}, 'sure': sure}


def proposals(movies):
    """{file: proposal} of the movies; what was found is kept, so only the new ones are asked for."""
    key = setting('tmdb_key').strip()
    known, found, waiting = load_json(FOUND, {}), {}, []
    prefix = 'tmdb ' if key else 'imdb '
    for movie in movies:
        text = prefix + _search_text(movie['file'])
        if text in known:
            found[movie['file']] = known[text]
        else:
            waiting.append((movie['file'], text))
    if not waiting:
        return found
    bar = xbmcgui.DialogProgress()
    bar.create(NAME, L(30203))
    pool = ThreadPoolExecutor(max_workers=6)
    try:
        jobs = {pool.submit(_propose, path, key): (path, text) for path, text in waiting}
        for number, job in enumerate(as_completed(jobs), 1):
            path, text = jobs[job]
            try:
                found[path] = known[text] = job.result()
            except Exception as exc:  # noqa: BLE001 - network or data: asked again the next time
                log('rematch: {0} not searched: {1!r}'.format(text, exc))
            bar.update(number * 100 // len(jobs), '{0}[CR]{1}'.format(L(30203), text[len(prefix):]))
            if bar.iscanceled():
                for other in jobs:
                    other.cancel()
                break
    finally:
        pool.shutdown()
        bar.close()
    save_json(FOUND, known)
    return found


def _same_movie(movie, proposal):
    ids = movie.get('uniqueid') or {}
    return any(str(ids.get(source) or '') == ident for source, ident in (proposal.get('ids') or {}).items())


# ------------------------------------------------------------------ correcting
def _home(path):
    """The folder of the movie: the one of its file, or the one above BDMV / VIDEO_TS."""
    folder = parent(path)
    return parent(folder) if basename(path).lower() in DISC_FILES else folder


def _split(name):
    dot = name.rfind('.')
    return (name[:dot], name[dot:].lower()) if dot > 0 else (name, '')


def folder_of(path):
    """(folder, folders in it, files in it, videos, shared) of a movie; shared: with other videos, or the source itself."""
    parts = library._split_stack(path)
    folder = _home(parts[0])
    own = set(basename(part).lower() for part in parts)
    dirs, names = xbmcvfs.listdir(folder)
    videos = [name for name in names if name.lower() in own
              or (_split(name)[1] in library.VIDEO_EXT and not TRAILER.search(_split(name)[0]))]
    sources = [library.norm(source) for _label, source in library.video_sources()]
    shared = any(name.lower() not in own for name in videos) or library.norm(folder) in sources
    return folder, dirs, names, videos, shared


def leftovers(path):
    """(files, folders) that belong to the wrong movie: all that is in the folder, except the videos (not the trailers),
    the subtitles and the sound tracks. In a folder shared with other videos, only the files with the name of this one."""
    folder, _dirs, names, videos, shared = folder_of(path)
    bases = tuple(_split(basename(part).lower())[0] for part in library._split_stack(path))
    files = []
    for name in names:
        ext = _split(re.sub(r'\.mykodi-orig\d*$', '', name))[1]
        if name in videos or ext in KEPT_EXT:
            continue
        if shared and not any(name.lower().startswith(base) and name[len(base):len(base) + 1] in ('.', '-') for base in bases):
            continue
        files.append(join(folder, name))
    # asked one by one: Kodi does not list the folders whose name starts with a dot
    pictures = [] if shared else [join(folder, name) for name in PICTURE_FOLDERS]
    return files, [name for name in pictures if xbmcvfs.exists(as_folder(name))]


def _aside(path):
    """Rename a file to .mykodi-orig (.mykodi-orig2... when there is one already); its new name, '' when it cannot."""
    target, number = path + ORIG, 1
    while xbmcvfs.exists(target):
        number += 1
        target = '{0}{1}{2}'.format(path, ORIG, number)
    return target if xbmcvfs.rename(path, target) else ''


def _forget_pictures(folder):
    """Take the pictures of the folder out of Kodi's cache: the new ones have the same names."""
    try:
        textures = rpc('Textures.GetTextures', {'properties': ['url'], 'filter': {
            'field': 'url', 'operator': 'contains', 'value': basename(folder)}}) or {}
        for texture in textures.get('textures', []):
            if library.norm(folder) + '/' in library.norm(unquote(texture.get('url') or '').replace('image://', '', 1)) + '/':
                rpc('Textures.RemoveTexture', {'textureid': texture['textureid']})
    except RpcError as exc:
        log('rematch: cached pictures of {0} not removed: {1}'.format(folder, exc))


def _save_pictures(movie, video):
    """Write next to the video the pictures Kodi got for the movie, with the names Kodi reads."""
    details = rpc('VideoLibrary.GetMovieDetails', {'movieid': movie['movieid'], 'properties': ['art']}) or {}
    base = join(_home(video), '') if basename(video).lower() in DISC_FILES else _split_path(video) + '-'
    work = []
    for kind, picture in ((details.get('moviedetails') or {}).get('art') or {}).items():
        address = unquote(picture[len('image://'):].rstrip('/')) if picture.startswith('image://') else picture
        if address.startswith(('http://', 'https://')) and re.match(r'^[a-z]+\d*$', kind):  # not "set.poster"
            ext = _split(address.split('?')[0].rsplit('/', 1)[-1])[1]
            work.append((address, base + kind + (ext if ext in ('.jpg', '.jpeg', '.png') else '.jpg')))

    def one(entry):
        try:
            with urlopen(Request(entry[0], headers={'User-Agent': identify.USER_AGENT}), timeout=identify.TIMEOUT) as answer:
                return bool(write_bytes(entry[1], answer.read()))
        except Exception as exc:  # noqa: BLE001 - network or disk: Kodi still has the picture by its address
            log('rematch: picture {0} not saved: {1!r}'.format(entry[1], exc))
            return False
    if work:
        with ThreadPoolExecutor(max_workers=4) as pool:
            log('rematch: {0} of {1} pictures saved'.format(sum(pool.map(one, work)), len(work)))


def _split_path(path):
    """The path without the extension of the file."""
    return path[:-len(_split(basename(path))[1])] if _split(basename(path))[1] else path


def _now(path):
    """The movie of that file as it is in the library now (a refresh gives it another number)."""
    params = {'properties': PROPERTIES}
    if not path.startswith('stack://'):
        params['filter'] = {'field': 'filename', 'operator': 'is', 'value': basename(path)}
    for movie in (rpc('VideoLibrary.GetMovies', params) or {}).get('movies', []):
        if movie.get('file') == path:
            return movie
    return None


def _wait(path, source, ident, old=None, limit=WAIT):
    """Wait for Kodi to have the movie with that id; old: the number it had, when it is the same movie got again."""
    monitor, bar = xbmc.Monitor(), xbmcgui.DialogProgress()
    bar.create(NAME, L(30201))
    try:
        for second in range(0, limit, 2):
            if monitor.waitForAbort(2) or bar.iscanceled():
                return None
            bar.update(second * 100 // limit, L(30201))
            movie = _now(path)
            if movie and movie['movieid'] != old and str((movie.get('uniqueid') or {}).get(source) or '') == ident:
                return movie
    finally:
        bar.close()
    return None


def write_link(path, nfo, source, ident):
    """An .nfo with only the link, for Kodi to get that movie; drop_links() takes it away."""
    if not write_bytes(nfo, (identify.link_of(source, ident, 'movie') + '\n').encode('utf-8')):
        return False
    links = load_json(LINKS, {})
    links[path] = [nfo, source, ident]
    save_json(LINKS, links)
    return True


def drop_links():
    """Delete the link files that Kodi has read; also the ones of when it took too long."""
    links = load_json(LINKS, {})
    for path, (nfo, source, ident) in list(links.items()):
        try:
            if xbmcvfs.exists(nfo) and read_bytes(nfo).decode('utf-8', 'replace').strip() == identify.link_of(source, ident, 'movie'):
                movie = _now(path)
                if not movie or str((movie.get('uniqueid') or {}).get(source) or '') != ident or not xbmcvfs.delete(nfo):
                    continue
        except RpcError as exc:
            log('rematch: {0} not checked: {1}'.format(nfo, exc))
            continue
        del links[path]  # deleted, or it is not our file any more (an export of the library wrote the whole .nfo)
        save_json(LINKS, links)


def correct(movie, source, ident):
    """Give the movie its right id: the files of the wrong one are put aside, the link goes to an .nfo and Kodi gets the
    movie again. Only when it has it are they and the link deleted, and the new pictures saved. The movie as it is then, or None."""
    path = movie['file']
    video = _first_file(path)
    folder = _home(video)
    disc = basename(video).lower() in DISC_FILES
    nfo, _folder = identify._nfo_target({'path': folder if disc else video, 'folder': folder, 'disc': disc}, 'movie')
    files, folders = leftovers(path)
    aside, failed = [], False  # [(name it had, name it has now)]
    for name in files:
        if re.search(r'\.mykodi-orig\d*$', name):  # of an earlier correction
            aside.append((name, name))
            continue
        target = _aside(name)
        if target:
            aside.append((name, target))
        else:
            failed = True
            break
    link = identify.link_of(source, ident, 'movie')
    if failed or not write_link(path, nfo, source, ident):
        if not failed:
            xbmcvfs.delete(nfo)
        for name, target in aside:
            if name != target:
                xbmcvfs.rename(target, name)
        xbmcgui.Dialog().ok(NAME, L(30168).format(folder if failed else nfo))
        return None
    log('rematch: {0} -> {1} ({2} files put aside)'.format(nfo, link, len(aside)))
    rpc('VideoLibrary.RefreshMovie', {'movieid': movie['movieid'], 'ignorenfo': False})
    done = _wait(path, source, ident)
    if not done:
        xbmcgui.Dialog().ok(NAME, L(30198))
        return None
    busy(True)
    try:
        drop_links()
        left = [target for _name, target in aside if not xbmcvfs.delete(target)]
        left += [name for name in folders if not xbmcvfs.rmdir(as_folder(name), True)]
        if left:
            log('rematch: not deleted: {0}'.format(', '.join(left)))
        _forget_pictures(folder)
        _save_pictures(done, video)
    finally:
        busy(False)
    notify(L(30197).format(_title(done)))
    return done


def unmark(movie):
    right = load_json(RIGHT, {})
    if right.get(movie['file']) == _id(movie):
        del right[movie['file']]
        save_json(RIGHT, right)


def mark_right(movie):
    right = load_json(RIGHT, {})
    right[movie['file']] = _id(movie)
    save_json(RIGHT, right)


# ------------------------------------------------------------------ windows
def marked_name(name, marked):
    return '[COLOR grey]{0}  ({1})[/COLOR]'.format(name, L(30262)) if marked else name


def _title(movie):
    return '{0} ({1})'.format(movie.get('title') or movie.get('label') or '?', movie.get('year') or '?')


def _ids(ids):
    """'tt0898367 - tmdb 20766'"""
    parts = [str(ids['imdb'])] if ids.get('imdb') else []
    return ' - '.join(parts + ['tmdb {0}'.format(ids['tmdb'])] if ids.get('tmdb') else parts) or L(30204)


def _in_kodi(movie):
    return '{0}  [{1}]'.format(_title(movie), _ids(movie.get('uniqueid') or {}))


def _database():
    return 'TMDb' if setting('tmdb_key').strip() else 'IMDb'


def _in_database(movie, proposal):
    if not proposal:
        return L(30205)
    text = '{0}  [{1}]'.format(proposal['title'], _ids(proposal['ids']))
    return '{0}  {1}'.format(text, L(30206)) if _same_movie(movie, proposal) else text if proposal.get('sure') else text + '  ?'


def _search_text(path):
    """What to search for: the name with a year, the folder first ("Road, The (2009)" -> "The Road 2009")."""
    names = names_of(path)
    title, year = next((n for n in names if n[1]), names[1])
    article = re.match(r"^(.*),\s*(the|an?|le|la|les|el|los|las|il|der|die|das|o|os|as|l')$", title, re.IGNORECASE)
    if article:
        title = '{0}{1}{2}'.format(article.group(2), '' if article.group(2).endswith("'") else ' ', article.group(1))
    return '{0} {1}'.format(title, year).strip()


def file_minutes(movie):
    """The length of the file of a movie, 0 when Kodi has not read it."""
    if 'streamdetails' not in movie:
        try:
            movie = (rpc('VideoLibrary.GetMovieDetails', {'movieid': movie['movieid'], 'properties': ['streamdetails']}) or {}).get('moviedetails') or {}
        except RpcError:
            return 0
    video = (movie.get('streamdetails') or {}).get('video') or [{}]
    return int(round((video[0].get('duration') or 0) / 60.0))


def _choose_right(movie, proposal=None):
    """proposal: taken without searching. True when the movie is settled: corrected, or it is the one Kodi has."""
    if proposal:
        source = 'tmdb' if 'tmdb' in proposal['ids'] else 'imdb'
        ident, label = proposal['ids'][source], '{0}  [{1}]'.format(proposal['title'], _ids(proposal['ids']))
    else:
        minutes = file_minutes(movie)
        chosen = identify.ask(_search_text(movie['file']), movies_only=True, note=L(30244).format(minutes) if minutes else '')
        if not chosen:
            return False
        source, ident, _kind, label = chosen
        if label != ident:
            label = '{0}  [{1}]'.format(label, _ids({source: ident}))
    if str((movie.get('uniqueid') or {}).get(source) or '') == ident:
        mark_right(movie)
        _rename(movie)
        return True
    try:
        files, folders = leftovers(movie['file'])
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return False
    names = ', '.join(basename(name) for name in files + folders) or '-'
    if not xbmcgui.Dialog().yesno(NAME, L(30196).format(_in_kodi(movie), label, _first_file(movie['file']), names)):
        return False
    try:
        done = correct(movie, source, ident)
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return False
    if done:
        _rename(done, fresh=True)
    return bool(done)


def _rename(movie, say=False, fresh=False):
    """Offer to name the folder and the files after the movie; what it is in Kodi then, or None. fresh: Kodi has just got it
    from the scraper; if not, it is asked for again, as the title can be an old one or the one of an .nfo."""
    import renamer  # it uses this module
    try:
        return renamer.offer(movie if fresh else renamer.from_scraper(movie), say)
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return None


def one_movie(movie_id):
    """From the context menu of any movie."""
    try:
        movie = (rpc('VideoLibrary.GetMovieDetails', {'movieid': movie_id, 'properties': PROPERTIES}) or {}).get('moviedetails')
    except RpcError:
        movie = None
    if not movie or not movie.get('file') or movie['file'].startswith('plugin://'):
        xbmcgui.Dialog().ok(NAME, L(30202))
        return
    _choose_right(movie)


def _other_addon(command, too_old):
    """Run something of another add-on and return when it is closed, for the list to come back then."""
    home, monitor = xbmcgui.Window(10000), xbmc.Monitor()
    home.setProperty(STATE, 'asked')
    xbmc.executebuiltin(command)
    waited = 0
    while home.getProperty(STATE) and not monitor.waitForAbort(0.2):
        waited += 1
        if waited > 75 and home.getProperty(STATE) == 'asked':  # 15 s without opening: a version without this
            home.clearProperty(STATE)
            xbmcgui.Dialog().ok(NAME, L(too_old))


def _starmovies_info(imdb):
    """The page of the movie in the Star Movies add-on."""
    _other_addon('RunPlugin(plugin://{0}/?action=info&imdb={1}&state={2})'.format(STARMOVIES, imdb, STATE), 30209)


def _clean_remove(movie):
    """The Clean Remove of the movie (its own list of files); True when the movie left the library."""
    script = 'special://home/addons/{0}/remove_movie.py'.format(CLEAN_REMOVE)
    if not xbmcvfs.exists(script):
        xbmcgui.Dialog().ok(NAME, L(30211))
        return False
    _other_addon('RunScript({0},{1},{2})'.format(script, movie['movieid'], STATE), 30211)
    return _now(movie['file']) is None


def _check():
    """(movies, proposals, marked as right). One is not in doubt when the database has the same movie for the name of its folder: "Intouchables, The"
    is "Intouchables"."""
    busy(True)
    try:
        movies, marked = suspects()
    finally:
        busy(False)
    found = proposals(movies)
    movies = [movie for movie in movies if not ((found.get(movie['file']) or {}).get('sure') and _same_movie(movie, found[movie['file']]))]
    movies.sort(key=lambda movie: _same_movie(movie, found.get(movie['file']) or {}))
    return movies, found, marked


def wrong_movies():
    """The list; the window comes back after each movie."""
    import renamer
    renamer.give_back_pending()
    drop_links()
    (movies, found, marked), position, everything = _check(), 0, False  # everything: the marked ones are in the list too
    while True:
        rows = [('check', '[B]{0}[/B]'.format(L(30024)), '', '')]
        if marked:
            rows.append(('marked', L(30261) if everything else L(30200).format(len(marked)), '', ''))
        if not movies:
            rows.append(('none', '[COLOR grey]{0}[/COLOR]'.format(L(30193)), '', ''))
        for movie in movies + (marked if everything else []):
            path = _first_file(movie['file'])
            rows.append((movie, marked_name(basename(parent(path)), any(movie is other for other in marked)), '[COLOR orange]Kodi:[/COLOR] {0}     [COLOR lightgreen]{1}:[/COLOR] {2}'.format(
                _in_kodi(movie), _database(), _in_database(movie, found.get(movie['file']))), path))
        choice = choose('{0} ({1})'.format(L(30192), len(movies)), [row[1:] for row in rows], min(position, len(rows) - 1), lines=True)
        if choice < 0:
            return
        position, what = choice, rows[choice][0]
        if what == 'none':
            continue
        if what == 'marked':  # shown or not: the marks stay
            everything = not everything
            continue
        if what == 'check':
            (movies, found, marked), everything = _check(), False
            continue
        is_marked = any(what is movie for movie in marked)
        proposal = found.get(what['file'])
        if not proposal or _same_movie(what, proposal):
            proposal = None
        actions = [('correct', L(30207).format('{0}  [{1}]'.format(proposal['title'], _ids(proposal['ids']))))] if proposal else []
        actions.append(('choose', L(30194)))
        if xbmc.getCondVisibility('System.AddonIsEnabled({0})'.format(STARMOVIES)):
            films = [('Kodi', _title(what), (what.get('uniqueid') or {}).get('imdb'))]
            if proposal:
                films.append((_database(), proposal['title'], proposal['ids'].get('imdb')))
            actions += [(('info', imdb), L(30208).format(side, title)) for side, title, imdb in films if imdb]
        actions += [('play', L(30171)), ('rename', L(30221)), ('unmark', L(30260)) if is_marked else ('right', L(30195))]
        if xbmc.getCondVisibility('System.AddonIsEnabled({0})'.format(CLEAN_REMOVE)):
            actions.append(('remove', L(30210)))
        pick = xbmcgui.Dialog().contextmenu([label for _action, label in actions])
        if pick < 0:
            continue
        action = actions[pick][0]
        if action in ('correct', 'choose'):
            if _choose_right(what, proposal if action == 'correct' else None):
                (marked if is_marked else movies).remove(what)
        elif action[0] == 'info':
            _starmovies_info(action[1])
        elif action == 'play':
            if not play(what['file']):
                return
        elif action == 'rename':
            if _rename(what, say=True):
                (marked if is_marked else movies).remove(what)
        elif action == 'remove':
            if _clean_remove(what):
                (marked if is_marked else movies).remove(what)
        elif action == 'right':
            mark_right(what)
            movies.remove(what)
            marked.append(what)
        elif action == 'unmark':  # it stays in the list until the next check, which says whether it is in doubt
            unmark(what)
            marked.remove(what)
            movies.append(what)
