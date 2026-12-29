# -*- coding: utf-8 -*-
"""myKodi: maintenance tools for Kodi (library, clean-up, subtitles, settings between Kodis, log)."""
import os
import sys
from urllib.parse import parse_qsl, urlencode

import xbmcaddon
import xbmcgui
import xbmcplugin

sys.path.insert(0, os.path.join(xbmcaddon.Addon().getAddonInfo('path'), 'resources', 'lib'))

import browse  # noqa: E402
import central  # noqa: E402
import cleanup  # noqa: E402
import differences  # noqa: E402
import identify  # noqa: E402
import library  # noqa: E402
import logview  # noqa: E402
import orphans  # noqa: E402
import rematch  # noqa: E402
import subtitles  # noqa: E402
import sync  # noqa: E402
from common import ADDON, L  # noqa: E402

BASE = sys.argv[0]
HANDLE = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].lstrip('-').isdigit() else -1
PARAMS = dict(parse_qsl(sys.argv[2][1:])) if len(sys.argv) > 2 else {}


def url(**params):
    return BASE + '?' + urlencode(params)


def add(label, action=None, folder=True, icon='DefaultFolder.png', path=None, info=None, context=None, **params):
    item = xbmcgui.ListItem(label)
    if icon:
        item.setArt({'icon': icon, 'thumb': icon})
    if info:
        item.setInfo('video', info)
    if context:
        item.addContextMenuItems(context)
    if path:  # a video: played directly
        item.setProperty('IsPlayable', 'true')
        target = path
    else:
        target = url(action=action, **params)
    xbmcplugin.addDirectoryItem(HANDLE, target, item, isFolder=folder and not path)


def end(content='files'):
    xbmcplugin.setContent(HANDLE, content)
    xbmcplugin.endOfDirectory(HANDLE, cacheToDisc=False)


# ------------------------------------------------------------------ menus
def main_menu():
    add(L(30002), 'library', icon='DefaultMovies.png')
    add(L(30003), 'cleanup', icon='DefaultAddonService.png')
    add(L(30005), 'sync', icon='DefaultNetwork.png')
    add(L(30006), 'log', folder=False, icon='DefaultIconError.png')
    add(L(30007), 'settings', folder=False, icon='DefaultAddonProgram.png')
    end()


def library_menu():
    add(L(30020), 'unrecognised', folder=False, icon='DefaultVideo.png')
    add(L(30222), 'orphans', folder=False, icon='DefaultVideo.png')
    add(L(30021), 'duplicates', folder=False, icon='DefaultMovies.png')
    add(L(30192), 'wrong', folder=False, icon='DefaultMovies.png')
    add(L(30234), 'differences', folder=False, icon='DefaultMovies.png')
    add(L(30022), 'scan', folder=False, icon='DefaultAddonsUpdates.png')
    add(L(30023), 'clean', folder=False, icon='DefaultAddonService.png')
    end()


def cleanup_menu():
    add(L(30040), 'thumbnails', folder=False, icon='DefaultPicture.png')
    add(L(30041), 'packages', folder=False, icon='DefaultAddon.png')
    end()


def heading(label):
    """A line that only separates the sections of a menu."""
    add('[COLOR orange][B]{0}[/B][/COLOR]'.format(label), 'none', folder=False, icon=None)


def sync_menu():
    heading(L(30281))
    add(L(30269), 'central_get', folder=False, icon='DefaultNetwork.png')
    if central.is_reference():
        add(L(30270), 'central_copy', folder=False, icon='DefaultNetwork.png')
    heading(L(30282))
    add(L(30080), 'send', folder=False, icon='DefaultNetwork.png')
    add(L(30081), 'receive', folder=False, icon='DefaultNetwork.png')
    end()


ROUTES = {
    'library': library_menu,
    'cleanup': cleanup_menu,
    'sync': sync_menu,
    'unrecognised': browse.unrecognised,
    'orphans': orphans.not_in_sources,
    'duplicates': browse.duplicates,
    'wrong': rematch.wrong_movies,
    'differences': differences.differences,
    'test_tmdb': identify.test_tmdb,
    'test_tvdb': identify.test_tvdb,
    'scan': lambda: library.scan(PARAMS.get('directory')),
    'clean': library.clean,
    'thumbnails': cleanup.thumbnails,
    'packages': cleanup.packages,
    'subtitles': subtitles.align,
    'send': sync.send,
    'receive': sync.receive,
    'central_get': central.get,
    'central_copy': central.copy,
    'central_folder': central.choose_folder,
    'log': logview.errors,
    'settings': ADDON.openSettings,
    'none': lambda: None,
}


if __name__ == '__main__':
    handler = ROUTES.get(PARAMS.get('action'))
    if handler is None:
        main_menu()
    else:
        handler()
