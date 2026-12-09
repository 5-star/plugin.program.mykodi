# -*- coding: utf-8 -*-
"""The library lists in Kodi's choice window: plain lines with the whole path and no picture (a folder listing gets
the skin's thumbnail box), and a menu with what can be done to the chosen video."""
import time

import xbmc
import xbmcgui

import identify
import library
from common import L, NAME


def _open(folder):
    xbmc.executebuiltin('ActivateWindow(Videos,"{0}",return)'.format(folder))


def unrecognised():
    """Videos in the sources that are not in the library; the window comes back after each action."""
    dialog = xbmcgui.Dialog()
    cache = library.unrecognised()
    if cache is None:
        if not library.find_unrecognised():
            return
        cache = library.unrecognised()
    position = 0
    while True:
        cache = cache or {'items': [], 'checked_at': 0, 'checked': 0}
        items = cache['items']
        when = time.strftime('%Y-%m-%d %H:%M', time.localtime(cache.get('checked_at', 0)))
        lines = [('rescan', '[B]{0}[/B]  [COLOR grey]{1}[/COLOR]'.format(L(30024), L(30036).format(when, cache.get('checked', 0))))]
        ignored = library.ignored_count()
        if ignored:
            lines.append(('unignore', '[COLOR grey]{0}[/COLOR]'.format(L(30033).format(ignored))))
        if not items:
            lines.append(('none', '[COLOR grey]{0}[/COLOR]'.format(L(30029))))
        lines += [(item, item['path'].rstrip('/\\') if item.get('disc') else item['path']) for item in items]
        heading = '{0} ({1})'.format(L(30020), len(items))
        choice = dialog.select(heading, [label for _w, label in lines], preselect=min(position, len(lines) - 1))
        if choice < 0:
            return
        position = choice
        what = lines[choice][0]
        if what == 'rescan':
            if library.find_unrecognised():
                cache = library.unrecognised()
            continue
        if what == 'unignore':
            library.clear_ignored()
            if library.find_unrecognised():
                cache = library.unrecognised()
            continue
        if what == 'none':
            continue
        if _video_menu(what):
            return
        cache = library.unrecognised()


def _video_menu(item):
    """The actions for one unrecognised video; True when the window should close (playing, folder opened)."""
    actions = [('identify', L(30170)), ('play', L(30171)), ('open', L(30031)), ('scan', L(30030)), ('ignore', L(30032))]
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
        else:
            xbmc.Player().play(item['path'])
        return True
    elif action == 'open':
        _open(item['folder'])
        return True
    elif action == 'scan':
        library.scan(item['folder'])
    elif action == 'ignore':
        library.ignore(item['path'])
    return False


def duplicates():
    dialog = xbmcgui.Dialog()
    groups = library.duplicate_movies()
    if not groups:
        dialog.ok(NAME, L(30037))
        return
    movies = [movie for group in groups for movie in group]
    lines = ['{0} ({1})  [COLOR grey]{2}[/COLOR]'.format(m.get('title') or m.get('label'), m.get('year') or '?',
                                                         m.get('file')) for m in movies]
    position = 0
    while True:
        choice = dialog.select('{0} ({1})'.format(L(30021), len(groups)), lines, preselect=position)
        if choice < 0:
            return
        position = choice
        movie = movies[choice]
        pick = dialog.contextmenu([L(30171), L(30031)])
        if pick == 0:
            xbmc.Player().play(movie.get('file'))
            return
        if pick == 1:
            _open(library.folder_of(movie.get('file') or ''))
            return
