# -*- coding: utf-8 -*-
"""Identify a video the library did not recognise: find the movie or TV show (IMDb, or TMDb with an API key; TV shows
also on TheTVDB with an API key) or take an IMDb / TMDb / TheTVDB id or link, write an .nfo with its link next to the video and scan that folder. Kodi's scrapers take
the link in the .nfo instead of guessing from the name."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import xbmcgui
import xbmcvfs

from common import L, NAME, RpcError, as_folder, basename, join, log, parent, rpc, setting, write_bytes
import library
from listwindow import choose

TIMEOUT = 20
USER_AGENT = 'myKodi (Kodi)'
IMDB_ID = re.compile(r'\b(tt\d{6,10})\b', re.IGNORECASE)
TMDB_LINK = re.compile(r'themoviedb\.org/(movie|tv)/(\d+)', re.IGNORECASE)
TVDB_LINK = re.compile(r'thetvdb\.com/(?:\?tab=series&id=|.*?[?&]id=|dereferrer/series/|series/)(\d+)\b', re.IGNORECASE)
TVDB_SLUG = re.compile(r'thetvdb\.com/series/([\w-]+)', re.IGNORECASE)
TVDB_SHORT = re.compile(r'^\s*tvdb\s*[:/ ]\s*(\d+)\s*$', re.IGNORECASE)
TMDB_SHORT = re.compile(r'^\s*tmdb\s*[:/ ]\s*(movie|tv)?\s*[:/ ]?\s*(\d+)\s*$', re.IGNORECASE)
SEASON_FOLDER = re.compile(r'^(season|temporada|series|staffel|saison|s)[\s._-]*\d+$|^specials$', re.IGNORECASE)
EPISODE = re.compile(r'[Ss]\d{1,2}[ ._-]*[Ee]\d{1,3}|\b\d{1,2}x\d{2,3}\b')
# where a release name stops being the title
CAST_COUNT = 2       # main actors shown next to each result
CAST_LOOKUPS = 20    # results whose cast is asked for (TMDb / TheTVDB do not give it in the search)
NOISE_ONLY = re.compile(r'\b(2160p|1080p|720p|480p|4k|uhd|hdr|bluray|blu-ray|brrip|bdrip|'
                   r'web-?dl|webrip|hdtv|dvdrip|remux|x264|x265|h\.?264|h\.?265|hevc|xvid|proper|repack|extended|'
                   r'unrated|multi|dual)\b', re.IGNORECASE)


def _get(url, headers=None):
    head = {'User-Agent': USER_AGENT, 'Accept': 'application/json'}
    head.update(headers or {})
    with urlopen(Request(url, headers=head), timeout=TIMEOUT) as response:
        return json.loads(response.read().decode('utf-8'))


def _tmdb(path, key, params=None):
    """A TMDb API call with the key of the settings: the v3 API key, or the v4 read access token ("eyJ...")."""
    params = dict(params or {})
    headers = {}
    if key.startswith('eyJ'):
        headers['Authorization'] = 'Bearer ' + key
    else:
        params['api_key'] = key
    return _get('https://api.themoviedb.org/3' + path + ('?' + urlencode(params) if params else ''), headers)


def _with_cast(results, cast_of):
    """Add the length, the director and the main actors to the labels of the first results; cast_of(result) asks for them, in
    parallel: (directors, actors, minutes). A failed lookup only leaves that result without them."""
    def one(result):
        try:
            return cast_of(result)
        except Exception as exc:  # noqa: BLE001 - network or data: no actors for this one
            log('identify: cast of {0} not found: {1!r}'.format(result[1], exc))
            return [], [], 0
    first = results[:CAST_LOOKUPS]
    if not first:
        return results
    with ThreadPoolExecutor(max_workers=6) as pool:
        casts = list(pool.map(one, first))
    return [_label_cast(result, cast, directors, minutes) for result, (directors, cast, minutes) in zip(first, casts)] + results[CAST_LOOKUPS:]


POSTERS = {}  # (source, id) -> cover picture of a search result, shown in the results list


def _poster(source, ident, address):
    if address:
        POSTERS[(source, str(ident))] = address


def _two_lines(label):
    """A result's label as the list window's two lines: 'Title (year)' and the grey part (kind, id, actors)."""
    title, _sep, rest = label.partition('  [COLOR grey]')
    return title, rest.replace('[/COLOR]', '')


def _tmdb_people(kind, ident, key):
    """(directors, actors, minutes) of a title on TMDb, in one request. A TV show's "credits" are only its last season's: the whole show's cast, in
    billing order, is aggregate_credits, and its directors are the ones of each episode, so they are left out."""
    part = 'aggregate_credits' if kind == 'tv' else 'credits'
    data = _tmdb('/{0}/{1}'.format(kind, ident), key, {'append_to_response': part})
    credits = data.get(part) or {}
    minutes = data.get('runtime') or (data.get('episode_run_time') or [0])[0]
    directors = [] if kind == 'tv' else [c.get('name') for c in credits.get('crew') or [] if c.get('job') == 'Director']
    return directors, [c.get('name') for c in credits.get('cast') or []], minutes


def _label_cast(result, cast, directors=(), minutes=0):
    names, directors = [n for n in cast if n][:CAST_COUNT], [n for n in directors if n][:CAST_COUNT]
    if not names and not directors and not minutes:
        return result
    kind, ident, label, year, source = result
    extra = ''.join(' - ' + part for part in ('{0} min'.format(minutes) if minutes else '', L(30254).format(', '.join(directors)) if directors else '', ', '.join(names)) if part)
    label = label[:-len('[/COLOR]')] + extra + '[/COLOR]' if label.endswith('[/COLOR]') else label + extra
    return kind, ident, label, year, source


def guess(item):
    """A title and year from the file or folder name: "The.Matrix.1999.1080p.mkv" -> ("The Matrix", "1999")."""
    name = basename(item['path'])  # a disc: its folder
    if not item.get('disc') and '.' in name:
        name = name.rsplit('.', 1)[0]
    if EPISODE.search(name):  # an episode: the show is the folder (above "Season 1")
        folder = item['folder']
        if SEASON_FOLDER.match(basename(folder)):
            folder = parent(folder)
        show = basename(folder)
        name = show if show else EPISODE.split(name)[0]
    # the year in brackets, else the last one ("Blade Runner 2049 (2017)", "2001 A Space Odyssey 1968"), never the
    # first word
    years = [y for y in re.finditer(r'[\[(]?\b(19\d\d|20\d\d)\b[\])]?', name) if y.start() > 0]
    bracketed = [y for y in years if y.group(0)[0] in '[(']
    year = (bracketed or years or [None])[-1]
    end = year.start() if year else len(name)
    noise = NOISE_ONLY.search(name, 1)
    if noise and noise.start() < end:
        end = noise.start()
    title = re.sub(r'[._]+', ' ', name[:end]).strip(' -[]()')
    return title or name, year.group(1) if year else ''


def parse_id(text):
    """('imdb', 'tt0133093', None) / ('tmdb', '603', 'movie') / ('tvdb', '81189', 'tv') / ('tvdb-slug', 'breaking-bad',
    'tv') from an id or a link; None when it is a title."""
    found = TVDB_LINK.search(text) or TVDB_SHORT.match(text)
    if found:
        return 'tvdb', found.group(1), 'tv'
    found = TVDB_SLUG.search(text)
    if found:
        return 'tvdb-slug', found.group(1).lower(), 'tv'
    found = TMDB_LINK.search(text)
    if found:
        return 'tmdb', found.group(2), found.group(1).lower()
    found = TMDB_SHORT.match(text)
    if found:
        return 'tmdb', found.group(2), (found.group(1) or '').lower() or None
    found = IMDB_ID.search(text)
    if found:
        return 'imdb', found.group(1).lower(), None
    return None


def search_imdb(title):
    """[(kind, id, label)] from IMDb's search suggestions (no key needed)."""
    query = title.strip().lower()
    data = _get('https://v3.sg.media-imdb.com/suggestion/{0}/{1}.json'.format(quote(query[0]), quote(query)))
    found = []
    for entry in data.get('d', []):
        kind = {'movie': 'movie', 'tvMovie': 'movie', 'video': 'movie', 'short': 'movie',
                'tvSeries': 'tv', 'tvMiniSeries': 'tv'}.get(entry.get('qid'))
        if not kind or not str(entry.get('id', '')).startswith('tt'):
            continue
        label = '{0} ({1})  [COLOR grey]{2} - IMDb {3}[/COLOR]'.format(entry.get('l'), entry.get('y') or '?',
                                                                        L(30164) if kind == 'movie' else L(30165),
                                                                        entry['id'])
        # the suggestions give the main actors ("s"): no lookup needed
        stars = [n.strip() for n in (entry.get('s') or '').split(',')]
        picture = (entry.get('i') or {}).get('imageUrl') or ''
        _poster('imdb', entry['id'], picture.replace('._V1_.', '._V1_UX150_.'))  # a small copy
        found.append(_label_cast((kind, entry['id'], label, str(entry.get('y') or ''), 'imdb'), stars))
    return found


def search_tmdb(title, key):
    """[(kind, id, label)] from TMDb (needs the API key of the settings)."""
    data = _tmdb('/search/multi', key, {'query': title, 'include_adult': 'false'})
    found = []
    for entry in data.get('results', []):
        kind = entry.get('media_type')
        if kind not in ('movie', 'tv'):
            continue
        name = entry.get('title') or entry.get('name')
        when = (entry.get('release_date') or entry.get('first_air_date') or '')[:4]
        label = '{0} ({1})  [COLOR grey]{2} - TMDb {3}[/COLOR]'.format(name, when or '?',
                                                                        L(30164) if kind == 'movie' else L(30165),
                                                                        entry['id'])
        found.append((kind, str(entry['id']), label, when, 'tmdb'))
        if entry.get('poster_path'):
            _poster('tmdb', entry['id'], 'https://image.tmdb.org/t/p/w154' + entry['poster_path'])
    return _with_cast(found, lambda r: _tmdb_people(r[0], r[1], key))


def search_movies(title, year, key, cast=True):
    """The movies only, the ones of that year asked for by themselves: a common title ("The Road") has too many."""
    found = []
    if key:
        for params in ([{'year': year}] if year else []) + [{}]:
            data = _tmdb('/search/movie', key, dict(params, query=title, include_adult='false'))
            for entry in data.get('results', []):
                when = (entry.get('release_date') or '')[:4]
                found.append(('movie', str(entry['id']), '{0} ({1})  [COLOR grey]{2} - TMDb {3}[/COLOR]'.format(
                    entry.get('title'), when or '?', L(30164), entry['id']), when, 'tmdb'))
                if entry.get('poster_path'):
                    _poster('tmdb', entry['id'], 'https://image.tmdb.org/t/p/w154' + entry['poster_path'])
    else:
        for text in (['{0} {1}'.format(title, year)] if year else []) + [title]:
            found += [r for r in search_imdb(text) if r[0] == 'movie']
    results, seen = [], set()
    for result in sorted(found, key=lambda r: bool(year) and r[3] != year):  # the same year first
        if result[1] not in seen:
            seen.add(result[1])
            results.append(result)
    return results if not key or not cast else _with_cast(results, lambda r: _tmdb_people('movie', r[1], key))


def imdb_of_tmdb(ident, key, kind='movie'):
    """The IMDb id of a TMDb movie or TV show (kind: 'tv'), '' when it has none."""
    return _tmdb('/{0}/{1}/external_ids'.format(kind, ident), key).get('imdb_id') or ''


class TvdbError(Exception):
    pass


def _tvdb_token(key, pin):
    """Log in to TheTVDB v4 API (the key of the settings, and the subscriber PIN when the key needs one)."""
    body = {'apikey': key}
    if pin:
        body['pin'] = pin
    request = Request('https://api4.thetvdb.com/v4/login', data=json.dumps(body).encode('utf-8'), method='POST',
                      headers={'User-Agent': USER_AGENT, 'Accept': 'application/json', 'Content-Type': 'application/json'})
    try:
        with urlopen(request, timeout=TIMEOUT) as response:
            token = json.loads(response.read().decode('utf-8')).get('data', {}).get('token')
    except HTTPError as error:
        raise TvdbError('login refused (HTTP {0})'.format(error.code))
    if not token:
        raise TvdbError('no token')
    return token


def _tvdb_get(token, path):
    request = Request('https://api4.thetvdb.com/v4' + path,
                      headers={'User-Agent': USER_AGENT, 'Accept': 'application/json', 'Authorization': 'Bearer ' + token})
    with urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode('utf-8')).get('data')


def _tvdb_cast(token, ident):
    """The actors of a TheTVDB show, main ones first."""
    data = _tvdb_get(token, '/series/{0}/extended'.format(ident)) or {}
    actors = [c for c in data.get('characters') or [] if c.get('type') == 3 or c.get('peopleType') == 'Actor']
    actors.sort(key=lambda c: (not c.get('isFeatured'), c.get('sort') if c.get('sort') is not None else 999))
    names = []
    for actor in actors:
        name = actor.get('personName')
        if name and name not in names:
            names.append(name)
    return names


def search_tvdb(title, key, pin):
    """[(kind, id, label, year, source)] of the TV shows on TheTVDB."""
    token = _tvdb_token(key, pin)
    data = _tvdb_get(token, '/search?' + urlencode({'query': title, 'type': 'series'})) or []
    found = []
    for entry in data:
        ident = str(entry.get('tvdb_id') or '').strip()
        if not ident.isdigit():
            continue
        when = str(entry.get('year') or '')[:4]
        label = '{0} ({1})  [COLOR grey]{2} - TheTVDB {3}[/COLOR]'.format(entry.get('name'), when or '?', L(30165), ident)
        found.append(('tv', ident, label, when, 'tvdb'))
        _poster('tvdb', ident, entry.get('thumbnail') or entry.get('image_url'))
    return _with_cast(found, lambda r: ([], _tvdb_cast(token, r[1]), 0))


def tvdb_slug_id(slug, key, pin):
    """The number of a TheTVDB show from the name in its link (thetvdb.com/series/breaking-bad -> 81189)."""
    data = _tvdb_get(_tvdb_token(key, pin), '/series/slug/' + quote(slug)) or {}
    return str(data.get('id') or '') or None


def _nfo_target(item, kind):
    """Where the .nfo goes and the folder to scan: next to a movie (movie.nfo for a disc), tvshow.nfo in the show
    folder (above a "Season 1" folder)."""
    if kind == 'tv':
        show = item['folder']
        if SEASON_FOLDER.match(basename(show)):
            show = parent(show)
        show = as_folder(show)
        return join(show, 'tvshow.nfo'), show
    if item.get('disc'):
        return join(item['folder'], 'movie.nfo'), as_folder(item['folder'])
    path = item['path']
    base = path.rsplit('.', 1)[0] if '.' in basename(path) else path
    return base + '.nfo', as_folder(item['folder'])


def ask(text, movies_only=False, note='', shows_only=False):
    """(source, id, kind, label) of the movie or TV show the user chooses, starting from a title; None when cancelled.
    note: shown beside the heading of the results."""
    dialog = xbmcgui.Dialog()
    text = dialog.input(L(30160), text)
    if not text or not text.strip():
        return None
    text, label = text.strip(), ''
    choice = parse_id(text)
    if choice:
        source, ident, kind = choice
        if movies_only:
            if kind == 'tv':
                dialog.ok(NAME, L(30162).format(text))
                return None
            kind = 'movie'
        if shows_only:
            if kind == 'movie':
                dialog.ok(NAME, L(30162).format(text))
                return None
            kind = 'tv'
        if kind is None:  # an IMDb id or a bare TMDb number: movie or TV show?
            pick = dialog.select(L(30163), [L(30164), L(30165)])
            if pick < 0:
                return None
            kind = 'movie' if pick == 0 else 'tv'
    else:
        key = setting('tmdb_key').strip()
        tvdb_key, tvdb_pin = setting('tvdb_key').strip(), setting('tvdb_pin').strip()
        # only a year at the end is a year: "Blade Runner 2049 2017", "1917 2019", "2012"
        found_year = re.search(r'\s[(]?(19\d\d|20\d\d)[)]?$', text)
        words = text[:found_year.start()].strip() if found_year else text
        try:
            if movies_only:
                results = search_movies(words, found_year.group(1) if found_year else '', key)
            else:
                results = search_tmdb(words, key) if key else search_imdb(words)
        except (HTTPError, URLError, OSError, ValueError) as exc:
            log('identify: search failed: {0!r}'.format(exc))
            dialog.ok(NAME, L(30161))
            return None
        if tvdb_key and not movies_only:  # the TV shows of TheTVDB after the others; a failure there does not lose the rest
            try:
                results += search_tvdb(words, tvdb_key, tvdb_pin)
            except (TvdbError, HTTPError, URLError, OSError, ValueError) as exc:
                log('identify: TheTVDB search failed: {0!r}'.format(exc))
                if not results:
                    dialog.ok(NAME, L(30174) if isinstance(exc, TvdbError) else L(30161))
                    return None
        if shows_only:
            results = [result for result in results if result[0] == 'tv']
        if found_year:  # the same year first
            results.sort(key=lambda r: r[3] != found_year.group(1))
        if not results:
            dialog.ok(NAME, L(30162).format(text))
            return None
        # myKodi's own window: the whole width of the screen and a selected line that can be read
        pick = choose(L(30166).format(text) + ('  -  ' + note if note else ''), [_two_lines(r[2]) + (POSTERS.get((r[4], r[1]), ''),) for r in results],
                      thumbs=True)
        if pick < 0:
            return None
        kind, ident, label, _year, source = results[pick]

    if source == 'tvdb-slug':
        # a name link: the number when there is a key (both TV scrapers take it); the TheTVDB scraper takes the name too
        tvdb_key = setting('tvdb_key').strip()
        number = None
        if tvdb_key:
            try:
                number = tvdb_slug_id(ident, tvdb_key, setting('tvdb_pin').strip())
            except (TvdbError, HTTPError, URLError, OSError, ValueError) as exc:
                log('identify: TheTVDB name {0} not found: {1!r}'.format(ident, exc))
        if number:
            source, ident = 'tvdb', number
    return source, ident, kind, _two_lines(label)[0] or ident


def link_of(source, ident, kind):
    """The link Kodi's scrapers read in an .nfo."""
    if source == 'imdb':
        return 'https://www.imdb.com/title/{0}/'.format(ident)
    if source == 'tvdb':
        return 'https://thetvdb.com/?tab=series&id={0}'.format(ident)
    if source == 'tvdb-slug':
        return 'https://thetvdb.com/series/{0}'.format(ident)
    return 'https://www.themoviedb.org/{0}/{1}'.format(kind, ident)


def identify(item):
    """Ask, write the .nfo and scan the folder; True when something was written."""
    chosen = ask('{0} {1}'.format(*guess(item)).strip())
    return bool(chosen) and write(item, *chosen[:3])


def write(item, source, ident, kind):
    """Write the .nfo of what was chosen and scan the folder; False when it was not written."""
    dialog = xbmcgui.Dialog()
    link = link_of(source, ident, kind)
    nfo, folder = _nfo_target(item, kind)
    if xbmcvfs.exists(nfo):
        if not dialog.yesno(NAME, L(30167).format(nfo)):
            return False
        # the old one is kept next to it (Kodi does not read that name), then removed: writing the new one as a new
        # file changes the folder's date, so the scanner looks at the folder again
        if not xbmcvfs.exists(nfo + '.mykodi-orig'):
            xbmcvfs.copy(nfo, nfo + '.mykodi-orig')
        xbmcvfs.delete(nfo)
    if not write_bytes(nfo, (link + '\n').encode('utf-8')):
        dialog.ok(NAME, L(30168).format(nfo))
        return False
    log('identify: {0} -> {1}'.format(nfo, link))
    if kind == 'tv':
        _existing_show(folder, source, ident)
        if not item.get('show') and not EPISODE.search(basename(item['path'])):
            dialog.ok(NAME, L(30169))
    library.scan(folder)
    return True


def _existing_show(folder, source, ident):
    """A show already in the library does not read a new tvshow.nfo: refresh it when it was another show, and give it
    the episode guide of the id, which is what finds its new episodes."""
    try:
        show = library.show_in_folder(folder)
        if not show:
            return
        ids = show.get('uniqueid') or {}
        if source not in library.GUIDE_IDS:  # a TheTVDB name link: the refresh reads it from the .nfo
            rpc('VideoLibrary.RefreshTVShow', {'tvshowid': show['tvshowid'], 'ignorenfo': False})
            guide = ''
        elif str(ids.get(source) or '') != ident:  # it was taken for another show
            rpc('VideoLibrary.RefreshTVShow', {'tvshowid': show['tvshowid'], 'ignorenfo': False})
            guide = library.guide_of({source: ident})
        else:  # the same show: all its ids, so either TV scraper finds it
            guide = library.guide_of(ids)
        if guide:
            library.set_guide(show['tvshowid'], guide)
        library.mark_changed(folder)
    except (RpcError, OSError) as exc:
        log('identify: show in {0} not updated: {1}'.format(folder, exc))


# ------------------------------------------------------------------ settings: test the keys
def test_tmdb():
    """Settings > Test the TMDb key: one call that needs the key."""
    key = setting('tmdb_key').strip()
    if not key:
        xbmcgui.Dialog().ok(NAME, L(30185))
        return
    try:
        _tmdb('/configuration', key)
    except HTTPError as error:
        xbmcgui.Dialog().ok(NAME, L(30187) if error.code == 401 else L(30189).format('TMDb', 'HTTP {0}'.format(error.code)))
        return
    except (URLError, OSError, ValueError) as exc:
        xbmcgui.Dialog().ok(NAME, L(30189).format('TMDb', getattr(exc, 'reason', exc)))
        return
    xbmcgui.Dialog().ok(NAME, L(30186))


def test_tvdb():
    """Settings > Test the TheTVDB key: log in with the key (and PIN) and run a search."""
    key, pin = setting('tvdb_key').strip(), setting('tvdb_pin').strip()
    if not key:
        xbmcgui.Dialog().ok(NAME, L(30185))
        return
    try:
        token = _tvdb_token(key, pin)
        _tvdb_get(token, '/search?' + urlencode({'query': 'the office', 'type': 'series', 'limit': 1}))
    except TvdbError:
        xbmcgui.Dialog().ok(NAME, L(30174))
        return
    except HTTPError as error:
        xbmcgui.Dialog().ok(NAME, L(30189).format('TheTVDB', 'HTTP {0}'.format(error.code)))
        return
    except (URLError, OSError, ValueError) as exc:
        xbmcgui.Dialog().ok(NAME, L(30189).format('TheTVDB', getattr(exc, 'reason', exc)))
        return
    xbmcgui.Dialog().ok(NAME, L(30188))
