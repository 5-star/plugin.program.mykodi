# -*- coding: utf-8 -*-
"""The titles of the movies already in the library: the original one for the movies made in some languages, the English one
for all the others. MyMovieScraper (metadata.mymoviescraper) has the same rule for the ones Kodi gets from now on;
with another scraper, a movie that is refreshed goes back to the title that one gives."""
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.error import HTTPError

import xbmcaddon
import xbmcgui

import identify
import rematch
from common import L, NAME, RpcError, load_json, log, notify, play, rpc, save_json, setting
from listwindow import choose

SCRAPER = 'metadata.mymoviescraper'
LANGUAGES = 'pt, en, it, fr, es'  # when that scraper is not there to say
ENGLISH_SPEAKING = ('US', 'GB', 'CA', 'AU')
RIGHT = 'right_titles.json'  # {file: title the rule gives, when the user kept the one it has}
FOUND = 'right_titles_found.json'  # {id: [language, original title, English title]}


def _languages():
    try:
        text = xbmcaddon.Addon(SCRAPER).getSetting('original_languages')
    except RuntimeError:  # not installed
        text = ''
    return set(re.findall(r'[a-z]{2}', (text or LANGUAGES).lower()))


def _readable(title):
    """In Latin letters, or without letters at all ("1917")."""
    letters = [c for c in title if c.isalpha()]
    return not letters or any('LATIN' in unicodedata.name(c, '') for c in letters)


def _english(data):
    """The English title; without a translation TMDb gives the original one, which can be in another alphabet."""
    title = data.get('title') or ''
    if title and _readable(title):
        return title
    others = (data.get('alternative_titles') or {}).get('titles') or []
    for country in ENGLISH_SPEAKING:
        for other in others:
            if other.get('iso_3166_1') == country and other.get('title') and _readable(other['title']):
                return other['title']
    return title


def _look_up(ident, key):
    """[language, original title, English title] of a TMDb or IMDb id; None when TMDb does not have it."""
    try:
        if ident.startswith('tt'):
            results = identify._tmdb('/find/' + ident, key, {'external_source': 'imdb_id'}).get('movie_results') or []
            if not results:
                return None
            ident = results[0]['id']
        data = identify._tmdb('/movie/{0}'.format(ident), key, {'language': 'en-US', 'append_to_response': 'alternative_titles'})
    except HTTPError as error:
        if error.code == 404:
            return None
        raise
    return [data.get('original_language') or '', data.get('original_title') or '', _english(data)]


def _ident(movie):
    ids = movie.get('uniqueid') or {}
    return str(ids.get('tmdb') or ids.get('imdb') or '')


def _look_up_all(idents, key):
    """{id: what TMDb has}; what was found is kept, so only the new ones are asked for."""
    known = load_json(FOUND, {})
    waiting = sorted(set(ident for ident in idents if ident not in known))
    if not waiting:
        return known
    bar = xbmcgui.DialogProgress()
    bar.create(NAME, L(30256))
    pool, failed = ThreadPoolExecutor(max_workers=6), 0
    try:
        jobs = {pool.submit(_look_up, ident, key): ident for ident in waiting}
        for number, job in enumerate(as_completed(jobs), 1):
            try:
                known[jobs[job]] = job.result()
            except Exception as exc:  # noqa: BLE001 - network or data: asked again the next time
                failed += 1
                log('titles: {0} not found: {1!r}'.format(jobs[job], exc))
            bar.update(number * 100 // len(jobs), '{0}[CR]{1} / {2}'.format(L(30256), number, len(jobs)))
            if bar.iscanceled():
                for other in jobs:
                    other.cancel()
                break
    finally:
        pool.shutdown()
        bar.close()
    save_json(FOUND, known)
    if failed:
        notify(L(30257).format(failed), xbmcgui.NOTIFICATION_WARNING)
    return known


def check():
    """[(movie, the title it should have, language)], or None."""
    key = setting('tmdb_key').strip()
    if not key:
        xbmcgui.Dialog().ok(NAME, L(30258))
        return None
    try:
        movies = (rpc('VideoLibrary.GetMovies', {'properties': rematch.PROPERTIES}) or {}).get('movies', [])
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return None
    # with the same title in both there is nothing to choose, unless it cannot be read
    movies = [movie for movie in movies if movie.get('file') and not movie['file'].startswith('plugin://') and _ident(movie) and movie.get('title')
              and (movie['title'] != movie.get('originaltitle') or not _readable(movie['title']))]
    found, wanted, right, rows = _look_up_all([_ident(movie) for movie in movies], key), _languages(), load_json(RIGHT, {}), []
    for movie in movies:
        language, original, english = found.get(_ident(movie)) or ['', '', '']
        title = (original if language in wanted else english) if language else ''
        if title and title != movie['title'] and right.get(movie['file']) != title:
            rows.append((movie, title, language))
    rows.sort(key=lambda row: row[1].casefold())
    return rows


def _give(movie, title):
    rpc('VideoLibrary.SetMovieDetails', {'movieid': movie['movieid'], 'title': title})
    log('titles: {0} -> {1} ({2})'.format(movie['title'], title, movie['file']))


def _give_all(rows):
    """The rows that were done."""
    if not xbmcgui.Dialog().yesno(NAME, L(30259).format(len(rows))):
        return []
    bar, done = xbmcgui.DialogProgress(), []
    bar.create(NAME, L(30255))
    try:
        for row in rows:
            bar.update(len(done) * 100 // len(rows), row[1])
            if bar.iscanceled():
                break
            _give(row[0], row[1])
            done.append(row)
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
    finally:
        bar.close()
    notify(L(30260).format(len(done)))
    return done


def _rename_too(movie, title):
    """Give the title, and offer to name the folder and the files after it."""
    _give(movie, title)
    done = rematch._rename(dict(movie, title=title))
    if done and done.get('title') != title:  # Kodi got the movie again, with the title of its scraper
        _give(done, title)


def _solve(row):
    """The menu of a line. True when it is settled, False when not; None to close the window."""
    movie, title, _language = row
    actions = [('give', L(30261).format(title)), ('rename', L(30262)), ('play', L(30171)), ('right', L(30263).format(movie['title']))]
    pick = xbmcgui.Dialog().contextmenu([label for _action, label in actions])
    action = actions[pick][0] if pick >= 0 else ''
    try:
        if action == 'give':
            _give(movie, title)
        elif action == 'rename':
            _rename_too(movie, title)
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return False
    if action == 'play':
        return False if play(movie['file']) else None
    if action == 'right':
        save_json(RIGHT, dict(load_json(RIGHT, {}), **{movie['file']: title}))
    return bool(action)


def titles():
    """The list; the window comes back after each action."""
    rows, position = check(), 0
    while rows is not None:
        lines = [('check', ('[B]{0}[/B]'.format(L(30024)), L(30264).format(', '.join(sorted(_languages()))), ''))]
        if rows:
            lines.append(('all', ('[B]{0}[/B]'.format(L(30265).format(len(rows))), L(30266), '')))
        kept = load_json(RIGHT, {})
        if kept:
            lines.append(('unmark', (L(30267).format(len(kept)), '', '')))
        if not rows:
            lines.append(('none', ('[COLOR grey]{0}[/COLOR]'.format(L(30268)), '', '')))
        for row in rows:
            movie, title, language = row
            lines.append((row, (rematch._title(dict(movie, title=title)), '[COLOR orange]Kodi:[/COLOR] {0}     [COLOR grey]{1}[/COLOR]'.format(
                movie['title'], language), rematch._first_file(movie['file']))))
        choice = choose('{0} ({1})'.format(L(30255), len(rows)), [line for _what, line in lines], min(position, len(lines) - 1), lines=True)
        if choice < 0:
            return
        position, what = choice, lines[choice][0]
        if what in ('check', 'unmark'):
            if what == 'unmark':
                save_json(RIGHT, {})
            again = check()
            rows = rows if again is None else again
        elif what == 'all':
            done = _give_all(rows)
            rows = [row for row in rows if not any(row is other for other in done)]
        elif what != 'none':
            settled = _solve(what)
            if settled is None:
                return
            if settled:
                rows = [row for row in rows if row is not what]
