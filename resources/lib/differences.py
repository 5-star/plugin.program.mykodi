# -*- coding: utf-8 -*-
"""Differences between the movies and TV shows of Kodi and the library of the StarMovies site, and how to solve each one.

- a title of the site that Kodi does not have. When Kodi has another one with that name and year, one of the two is wrong:
  the length of the file tells which;
- a title of Kodi that the site does not have. A TV show that IMDb does not have can be there as movies, one for each episode;
- a file whose length is far from the one of the movie Kodi took it for (another movie with the same name and year, another
  cut, or a file that is not complete).

The site is only reached through the Star Movies add-on, which has the key: it writes its library to a file and makes the
changes."""
import json
import time

import xbmc
import xbmcgui
import xbmcvfs

import identify
import library
import rematch
from common import L, NAME, RpcError, as_folder, basename, load_json, log, notify, parent, play, rpc, save_json, setting
from listwindow import choose

IGNORED = 'differences_ignored.json'
SITE_FILE = 'special://profile/addon_data/{0}/site_library.json'.format(rematch.STARMOVIES)
FAR_MINUTES, FAR_SHARE = 15, 0.15  # both: how far the length of a file has to be from the one of the movie
PAL = 0.96  # a film at 25 frames per second is 4% shorter
# what a line is, in the order of the list: (colour, string)
KINDS = {'kodi': ('orange', 30238), 'ask': ('yellow', 30239), 'time': ('yellow', 30240), 'site': ('lightskyblue', 30241),
         'absent': ('lightskyblue', 30242), 'unsent': ('lightgreen', 30243)}
ORDER = list(KINDS)


# ------------------------------------------------------------------ the site, through its add-on
def _site(query):
    """Ask something of the Star Movies add-on; True when it was done. What went wrong is shown."""
    home, name = xbmcgui.Window(10000), rematch.STATE + '.answer'
    home.setProperty(name, '?')
    rematch._other_addon('RunPlugin(plugin://{0}/?{1}&state={2})'.format(rematch.STARMOVIES, query, rematch.STATE), 30209)
    answer = home.getProperty(name)
    home.clearProperty(name)
    if answer and answer != '?':  # '?': it did not run, already said
        xbmcgui.Dialog().ok(NAME, 'StarMovies: {0}'.format(answer))
    return not answer


def _site_library():
    bar = xbmcgui.DialogProgressBG()
    bar.create(NAME, L(30235))
    try:
        if not _site('action=library_export'):
            return None
        with open(xbmcvfs.translatePath(SITE_FILE), encoding='utf-8') as handle:
            return json.load(handle)
    except (OSError, ValueError) as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return None
    finally:
        bar.close()


# ------------------------------------------------------------------ comparing
def _minutes(item):
    """The length of the file; a TV show and nothing have none."""
    return rematch.file_minutes(item) if item.get('streamdetails') else 0


def _off(minutes, runtime):
    return min(abs(minutes - runtime), abs(minutes - runtime * PAL))


def _far(minutes, runtime):
    off = _off(minutes, runtime)
    return off > FAR_MINUTES and off > FAR_SHARE * runtime


def _judge(minutes, site, kodi):
    """Which one is wrong, by the length of the file and of the two movies: 'kodi', 'site', or 'ask' when it cannot tell."""
    if not minutes:  # a short film with the name of a feature
        return 'site' if 0 < site < 40 <= kodi else 'ask'
    if site and kodi:
        if _off(minutes, site) + 5 < _off(minutes, kodi) and not _far(minutes, site):
            return 'kodi'
        if _off(minutes, kodi) + 5 < _off(minutes, site) and not _far(minutes, kodi):
            return 'site'
        return 'ask'
    return 'site' if site and _far(minutes, site) else 'ask'


def _imdb(item):
    return str((item.get('uniqueid') or {}).get('imdb') or '')


def _names(item, tv):
    """[(words, year)] of a title in Kodi: its own and the ones of the folder and the file."""
    names = [(rematch._words(title), item.get('year') or 0) for title in (item.get('title'), item.get('originaltitle')) if title]
    if not tv:
        names += [(rematch._words(title), int(year or 0) or item.get('year') or 0) for title, year in rematch.names_of(item['file'])]
    return names


def _twin(title, known, runtime, there):
    """The title of Kodi with the name and year of that one of the site: the same words first, then the closest length.
    One that the site has too, in its own right, or whose folder and file agree with what Kodi took it for, only counts with
    the same words: "Destricted" is not "Restricted"."""
    words, found = rematch._words(title['title']), []
    for item, names in known:
        near = [other for other, year in names if other and (not year or not title['year'] or abs(year - title['year']) <= 1)]
        if any(rematch._same_title(other, words) for other in near):
            exact = any(sorted(other) == sorted(words) for other in near)
            if not exact and _imdb(item) and (_imdb(item) in there or runtime and not rematch.doubt(item)):
                continue
            found.append((not exact, _off(_minutes(item), title['runtime']) if runtime and title['runtime'] else 0, len(found), item))
    return min(found)[3] if found else None


def compare(site, movies, shows):
    """[{'what', 'kind': movies or shows, 'title': of the site, 'movie': of Kodi, 'key': to ignore it,
    'marked': the user said it is right}]"""
    rows, paired = [], set()
    right = load_json(rematch.RIGHT, {})
    ignored = set(load_json(IGNORED, []))
    by_id = {title['id']: title for title in site['movies']}
    for kind, items in (('movies', movies), ('shows', shows)):
        ids = set(_imdb(item) for item in items)
        if kind == 'movies':
            ids.update(imdb for show in shows for imdb in show.get('as_movies') or ())
        there = set(title['id'] for title in site[kind])
        known = [(item, _names(item, kind == 'shows')) for item in items]
        for title in site[kind]:
            if title['id'] in ids:
                continue
            twin = _twin(title, known, kind == 'movies', there)
            what = 'absent'
            if twin:
                what = 'ask'
                if kind == 'movies':
                    what = _judge(_minutes(twin), title['runtime'], (by_id.get(_imdb(twin)) or {}).get('runtime') or 0)
                    paired.add(twin['file'])
            rows.append({'what': what, 'kind': kind, 'title': title, 'movie': twin, 'key': 'site:' + title['id']})
        for item in items:
            if any(imdb in by_id for imdb in item.get('as_movies') or ()):  # its episodes are there
                continue
            # the catalogue of the site does not have everything: one the user said is right is no longer a doubt
            if _imdb(item) not in there and item['file'] not in paired:
                rows.append({'what': 'unsent', 'kind': kind, 'title': None, 'movie': item, 'key': 'kodi:' + (_imdb(item) or item['file'])})
    for movie in movies:
        title, minutes = by_id.get(_imdb(movie)), _minutes(movie)
        if title and title['runtime'] and minutes and movie['file'] not in paired and _far(minutes, title['runtime']):
            rows.append({'what': 'time', 'kind': 'movies', 'title': None, 'movie': movie,
                         'key': 'time:{0}|{1}'.format(movie['file'], title['id'])})
    for row in rows:
        row['marked'] = row['key'] in ignored or (not row['title'] and right.get(row['movie']['file']) == rematch._id(row['movie']))
        row['known'] = by_id.get(_imdb(row['movie'] or {})) if row['kind'] == 'movies' else None  # what the site says of Kodi's
        row['minutes'] = _minutes(row['movie'] or {})
    rows.sort(key=lambda row: (ORDER.index(row['what']), _heading(row).casefold()))
    return rows


def check():
    """The rows, or None."""
    if not xbmc.getCondVisibility('System.AddonIsEnabled({0})'.format(rematch.STARMOVIES)):
        xbmcgui.Dialog().ok(NAME, L(30236))
        return None
    site = _site_library()
    if not site:
        return None
    try:
        movies = (rpc('VideoLibrary.GetMovies', {'properties': rematch.PROPERTIES + ['director', 'streamdetails']}) or {}).get('movies', [])
        shows = (rpc('VideoLibrary.GetTVShows', {'properties': ['title', 'originaltitle', 'year', 'uniqueid', 'file']}) or {}).get('tvshows', [])
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return None
    try:
        for show in shows:
            if not _imdb(show):
                episodes = (rpc('VideoLibrary.GetEpisodes', {'tvshowid': show['tvshowid'], 'properties': ['uniqueid']}) or {}).get('episodes', [])
                show['as_movies'] = [_imdb(episode) for episode in episodes if _imdb(episode)]
    except RpcError as exc:
        log('differences: episodes not read: {0}'.format(exc))
    movies = [movie for movie in movies if movie.get('file') and not movie['file'].startswith('plugin://')]
    rows = compare(site, movies, [show for show in shows if show.get('file')])
    log('differences: {0}'.format(', '.join('{0} {1}'.format(sum(row['what'] == what and not row['marked'] for row in rows), what) for what in ORDER)))
    return rows


# ------------------------------------------------------------------ the list
def _heading(row):
    """The folder in Kodi, else the title of the site."""
    if not row['movie']:
        return rematch._title(row['title'])
    path = rematch._first_file(row['movie']['file'])
    return basename(path if row['kind'] == 'shows' else parent(path))


def _about(title, ident, who, minutes):
    return ' · '.join(part for part in ('{0}  [{1}]'.format(title, ident or L(30204)), who, '{0} min'.format(minutes) if minutes else '') if part)


def _lines(row):
    colour, text = KINDS[row['what']]
    movie, title = row['movie'], row['title'] or row['known']
    first = '{0}  [COLOR {1}]{2}[/COLOR]'.format(rematch.marked_name(_heading(row), row['marked']), colour, L(text))
    if row['minutes']:
        first += '  [COLOR grey]{0}[/COLOR]'.format(L(30244).format(row['minutes']))
    kodi = site = '[COLOR grey]{0}[/COLOR]'.format(L(30245))
    if movie:
        # the length the movie should have: Kodi only has the one of the file
        kodi = _about(rematch._title(movie), _imdb(movie), ', '.join((movie.get('director') or [])[:2]), (row['known'] or {}).get('runtime'))
    if title:
        site = _about(rematch._title(title), title['id'], title.get('by'), title.get('runtime'))
    path = rematch._first_file(movie['file']) if movie else ''
    return first, '[COLOR orange]Kodi:[/COLOR] {0}'.format(kodi), '[COLOR lightgreen]StarMovies:[/COLOR] {0}'.format(site), path


def _ignore(row):
    save_json(IGNORED, sorted(set(load_json(IGNORED, [])) | {row['key']}))
    row['marked'] = True


def _unmark(row):
    save_json(IGNORED, sorted(set(load_json(IGNORED, [])) - {row['key']}))
    if not row['title']:
        rematch.unmark(row['movie'])
    row['marked'] = False


def _drop(rows):
    """Take titles out of the library of the site; the ones that went."""
    gone = []
    for row in rows:
        if not _site('action=library_set&kind={0}&imdb={1}&keep=0'.format(row['kind'], row['title']['id'])):
            break  # the others would most likely fail too
        gone.append(row)
    if gone:
        notify(L(30249).format(len(gone)))
    return gone


def _drop_one(row):
    """The same for one, when the user agrees."""
    name = '{0}  [{1}]'.format(rematch._title(row['title']), row['title']['id'])
    return _drop([row]) if xbmcgui.Dialog().yesno(NAME, L(30250).format(name)) else []


def _is_right(film):
    """Whether the movie Kodi had is the one the user chose; its file can have another name since."""
    right, ident = load_json(rematch.RIGHT, {}), rematch._id(film)
    return right.get(film['file']) == ident or (film['file'] not in right and ident in right.values())


def _drop_some(rows):
    """Choose which ones; the ones that seem wrong or that Kodi has nothing for come marked."""
    labels = ['{0} [{1}]  [COLOR grey]{2}[/COLOR]'.format(rematch._title(row['title']), row['title']['id'], L(KINDS[row['what']][1])) for row in rows]
    picked = xbmcgui.Dialog().multiselect(L(30246), labels, preselect=[i for i, row in enumerate(rows) if row['what'] in ('site', 'absent')])
    if not picked or not xbmcgui.Dialog().yesno(NAME, L(30250).format(len(picked))):
        return []
    return _drop([rows[i] for i in picked])


def _forget_wrong(row):
    """Kodi has another movie for the file now: the one it had leaves the site, unless another file is that one."""
    wrong = _imdb(row['movie'])
    if not row['known'] or not wrong:
        return
    try:
        movies = (rpc('VideoLibrary.GetMovies', {'properties': ['uniqueid']}) or {}).get('movies', [])
    except RpcError as exc:
        log('differences: {0} not taken out of the site: {1}'.format(wrong, exc))
        return
    if not any(_imdb(movie) == wrong for movie in movies):
        _site('action=library_set&kind=movies&imdb={0}&keep=0'.format(wrong))


def _choose_show(show, proposal=None):
    """As rematch._choose_right, for a TV show: its id or link can be of IMDb, TMDb or TheTVDB."""
    folder = as_folder(show['file'])
    if proposal:
        source, ident = 'imdb', proposal['ids']['imdb']
    else:
        chosen = identify.ask(' '.join(str(part) for part in (show.get('title'), show.get('year')) if part), shows_only=True)
        if not chosen:
            return False
        source, ident, _kind, _label = chosen
    if str((show.get('uniqueid') or {}).get(source) or '') == ident:
        rematch.mark_right(show)
        return True
    return identify.write({'path': folder, 'folder': folder, 'show': True}, source, ident, 'tv')


def _find_imdb(row):
    """The site only has titles with an IMDb id: look for the one of a title that is right in Kodi and has none, or say that
    it stays only in Kodi."""
    item, show = row['movie'], row['kind'] == 'shows'
    tmdb, key, imdb = (item.get('uniqueid') or {}).get('tmdb'), setting('tmdb_key').strip(), ''
    if tmdb and key:
        try:
            imdb = identify.imdb_of_tmdb(tmdb, key, 'tv' if show else 'movie')
        except (OSError, ValueError) as exc:  # network: nothing is known
            log('differences: IMDb id of {0} not found: {1!r}'.format(item.get('title'), exc))
            return
    if not imdb:
        xbmcgui.Dialog().ok(NAME, L(30258).format(rematch._title(item)))
        return
    ident = 'tvshowid' if show else 'movieid'
    try:
        rpc('VideoLibrary.SetTVShowDetails' if show else 'VideoLibrary.SetMovieDetails', {ident: item[ident], 'uniqueid': {'imdb': imdb}})
    except RpcError as exc:  # the movie was renamed meanwhile and has another number
        log('differences: IMDb id {0} not saved in {1}: {2}'.format(imdb, item.get('title'), exc))


def _solve(row):
    """The menu of a line. The lines that are settled; None to close the window."""
    movie, title = row['movie'], row['title']
    film = movie if row['kind'] == 'movies' else None
    actions = []
    if movie and title:
        actions.append(('correct', L(30207).format('{0}  [{1}]'.format(rematch._title(title), title['id']))))
    if movie:
        actions.append(('choose', L(30194 if film else 30257)))
    if title:
        actions.append(('drop', L(30247)))
    elif row['what'] == 'unsent' and _imdb(movie):
        actions.append(('add', L(30248)))
    films = [('Kodi', movie, _imdb(movie or {})), ('StarMovies', title, (title or {}).get('id'))]
    actions += [(('info', imdb), L(30208).format(side, rematch._title(item))) for side, item, imdb in films if item and imdb]
    if film:
        actions.append(('play', L(30171)))
    if row['marked']:
        actions.append(('unmark', L(30260)))
    else:
        actions.append(('ignore', L(30259 if title else 30195)))  # a title of the site: it stays there without being in Kodi
    if film and xbmc.getCondVisibility('System.AddonIsEnabled({0})'.format(rematch.CLEAN_REMOVE)):
        actions.append(('remove', L(30210)))
    pick = xbmcgui.Dialog().contextmenu([label for _action, label in actions])
    action = actions[pick][0] if pick >= 0 else ''
    if action in ('correct', 'choose'):
        proposal = {'title': rematch._title(title), 'ids': {'imdb': title['id']}} if action == 'correct' else None
        if not (rematch._choose_right if film else _choose_show)(movie, proposal):
            return []
        kept = action == 'choose' and _is_right(movie)
        if kept and not title and not _imdb(movie):
            _find_imdb(row)
        if not kept:
            _forget_wrong(row)
        # Kodi was right: the title of the site is the wrong one, and the line stays until it is taken out there
        return _drop_one(row) if kept and title else [row]
    if action == 'drop':
        return _drop_one(row)
    if action == 'add':
        return [row] if _site('action=library_set&kind={0}&imdb={1}&keep=1'.format(row['kind'], _imdb(movie))) else []
    if action == 'play':
        return [] if play(movie['file']) else None
    if action == 'ignore':
        _ignore(row)
        return []
    if action == 'unmark':
        _unmark(row)
        return []
    if action == 'remove':
        return [row] if rematch._clean_remove(film) else []
    if action:
        rematch._starmovies_info(action[1])
    return []


def differences():
    """The list; the window comes back after each action."""
    rows, position, everything = check(), 0, False  # everything: the marked ones are in the list too, at the end
    when = time.strftime('%Y-%m-%d %H:%M')
    while rows is not None:
        lines = [('check', ('[B]{0}[/B]'.format(L(30024)), L(30237).format(when), ''))]
        shown, marked = [row for row in rows if not row['marked']], [row for row in rows if row['marked']]
        extra = [row for row in shown if row['title']]
        if extra:
            lines.append(('drop', ('[B]{0}[/B]'.format(L(30246)), L(30251).format(len(extra)), '')))
        if marked:
            lines.append(('marked', (L(30261) if everything else L(30252).format(len(marked)), '', '')))
        if not shown:
            lines.append(('none', ('[COLOR grey]{0}[/COLOR]'.format(L(30253)), '', '')))
        lines += [(row, _lines(row)) for row in shown + (marked if everything else [])]
        choice = choose('{0} ({1})'.format(L(30234), len(shown)), [line for _what, line in lines], min(position, len(lines) - 1), lines=4)
        if choice < 0:
            return
        position, what = choice, lines[choice][0]
        if what == 'marked':  # shown or not: the marks stay
            everything = not everything
            continue
        if what == 'check':
            everything = False
            again = check()
            if again is not None:
                rows, when = again, time.strftime('%Y-%m-%d %H:%M')
            continue
        if what == 'none':
            continue
        settled = _drop_some(extra) if what == 'drop' else _solve(what)
        if settled is None:
            return
        rows = [row for row in rows if not any(row is other for other in settled)]
