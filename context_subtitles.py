# -*- coding: utf-8 -*-
"""Context menu of a movie or an episode: the timing of its subtitles (myKodi's subtitles.align for that video)."""
import os
import sys

import xbmc
import xbmcaddon

sys.path.insert(0, os.path.join(xbmcaddon.Addon('plugin.program.mykodi').getAddonInfo('path'), 'resources', 'lib'))

import subtitles  # noqa: E402

if __name__ == '__main__':
    video = xbmc.getInfoLabel('ListItem.FileNameAndPath')
    if not video and hasattr(sys, 'listitem'):
        video = sys.listitem.getPath()
    subtitles.align(video)
