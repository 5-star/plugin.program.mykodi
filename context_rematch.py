# -*- coding: utf-8 -*-
"""Context menu of a movie: choose which movie it really is."""
import os
import sys

import xbmc
import xbmcaddon

sys.path.insert(0, os.path.join(xbmcaddon.Addon('plugin.program.mykodi').getAddonInfo('path'), 'resources', 'lib'))

import rematch  # noqa: E402

if __name__ == '__main__':
    dbid = xbmc.getInfoLabel('ListItem.DBID')
    if not dbid.isdigit() and hasattr(sys, 'listitem'):
        dbid = str(sys.listitem.getVideoInfoTag().getDbId())
    if dbid.isdigit():
        rematch.one_movie(int(dbid))
