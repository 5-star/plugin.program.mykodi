# -*- coding: utf-8 -*-
"""The library lists, in myKodi's own window (see listwindow): the whole width of the screen, no pictures, the name
on the first line and the whole path on the second; a menu with what can be done to the chosen video."""
import time

import xbmc
import xbmcgui
import xbmcvfs

import identify
import library
import rematch
from common import L, NAME, RpcError, basename, log, notify, play, rpc
from listwindow import choose


def _open(folder):
    xbmc.executebuiltin('ActivateWindow(Videos,"{0}",return)'.format(folder))


def _grey(text):
    return '[COLOR grey]{0}[/COLOR]'.format(text)


def unrecognised():
    """Videos in the sources that are not in the library; the window comes back after each action."""
    cache = library.unrecognised()
    if cache is None:
        if not library.find_unrecognised():
            return
        cache = library.unrecognised()
    position, everything = 0, False  # everything: the ignored ones are in the list too, at the end
    while True:
        cache = cache or {'items': [], 'checked_at': 0, 'checked': 0}
        items = cache['items']
        when = time.strftime('%Y-%m-%d %H:%M', time.localtime(cache.get('checked_at', 0)))
        rows = [('rescan', '[B]{0}[/B]'.format(L(30024)), L(30036).format(when, cache.get('checked', 0)))]
        ignored = library.ignored_items()
        if ignored:
            rows.append(('ignored', L(30264) if everything else L(30033).format(len(ignored)), ''))
        if not items:
            rows.append(('none', _grey(L(30029)), ''))
        for item in items + (ignored if everything else []):
            path = item['path'].rstrip('/\\') if item.get('disc') else item['path']
            is_ignored = any(item is other for other in ignored)
            rows.append((item, _grey('{0}  ({1})'.format(basename(path), L(30263))) if is_ignored else basename(path), path))
        choice = choose('{0} ({1})'.format(L(30020), len(items)), [(a, b) for _w, a, b in rows], min(position, len(rows) - 1))
        if choice < 0:
            return
        position = choice
        what = rows[choice][0]
        if what == 'ignored':  # shown or not: they stay ignored
            everything = not everything
            continue
        if what == 'rescan':
            everything = False
            if library.find_unrecognised():
                cache = library.unrecognised()
            continue
        if what == 'none':
            continue
        if _video_menu(what, any(what is item for item in ignored)):
            return
        cache = library.unrecognised()


def _video_menu(item, ignored=False):
    """The actions for one unrecognised video; True when the window should close (playing, folder opened)."""
    actions = [('identify', L(30170)), ('play', L(30171)), ('open', L(30031)), ('scan', L(30030)),
               ('unignore', L(30265)) if ignored else ('ignore', L(30032))]
    choice = xbmcgui.Dialog().contextmenu([label for _a, label in actions])
    if choice < 0:
        return False
    action = actions[choice][0]
    if action == 'identify':
        if identify.identify(item):
            library.forget(item['path'])
    elif action == 'play':
        if item.get('disc'):
            _open(item['folder'])
            return True
        return not play(item['path'])
    elif action == 'open':
        _open(item['folder'])
        return True
    elif action == 'scan':
        library.scan(item['folder'])
    elif action == 'ignore':
        library.ignore(item['path'])
    elif action == 'unignore':
        library.stop_ignoring(item)
    return False


def duplicates():
    """Movies in the library more than once; the first line checks the library again (after removing some)."""
    position = 0
    while True:
        groups = library.duplicate_movies()
        checked = time.strftime('%Y-%m-%d %H:%M')
        movies = [movie for group in groups for movie in group]
        rows = [('[B]{0}[/B]'.format(L(30024)), L(30036).format(checked, len(movies)))]
        if not movies:
            rows.append((_grey(L(30037)), ''))
        rows += [('{0} ({1})'.format(m.get('title') or m.get('label'), m.get('year') or '?'), m.get('file') or '')
                 for m in movies]
        choice = choose('{0} ({1})'.format(L(30021), len(groups)), rows, min(position, len(rows) - 1))
        if choice < 0:
            return
        position = choice
        if choice == 0 or not movies:  # check again, or the "none" line
            continue
        movie = movies[choice - 1]
        actions = [('play', L(30171)), ('open', L(30031)), ('remove', L(30229))]
        if xbmc.getCondVisibility('System.AddonIsEnabled({0})'.format(rematch.CLEAN_REMOVE)):
            actions.append(('clean', L(30210)))
        pick = xbmcgui.Dialog().contextmenu([label for _action, label in actions])
        action = actions[pick][0] if pick >= 0 else ''
        if action == 'play':
            if not play(movie.get('file')):
                return
        if action == 'open':
            _open(library.folder_of(movie.get('file') or ''))
            return
        if action == 'remove':
            _remove_from_library(movie)
        elif action == 'clean':
            rematch._clean_remove(movie)


def _remove_from_library(movie):
    """Only the entry of the library; the file stays, and then Kodi adds it again at the next update."""
    title = '{0} ({1})'.format(movie.get('title') or movie.get('label'), movie.get('year') or '?')
    path = movie.get('file') or ''
    text = '{0}[CR]{1}'.format(L(30232).format('[B]{0}[/B]'.format(title)), path)
    if all(xbmcvfs.exists(part) for part in library._split_stack(path)):
        text += '[CR][COLOR orange]{0}[/COLOR]'.format(L(30233))
    if not xbmcgui.Dialog().yesno(NAME, text):
        return
    try:
        rpc('VideoLibrary.RemoveMovie', {'movieid': movie['movieid']})
    except RpcError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return
    log('duplicates: {0} removed from the library'.format(path))
    notify(L(30230).format(title))
