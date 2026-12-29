# -*- coding: utf-8 -*-
"""Runs with Kodi: takes out of the library the videos whose file is gone (resources/lib/vanished.py)."""
import os
import sys

import xbmcaddon

sys.path.insert(0, os.path.join(xbmcaddon.Addon('plugin.program.mykodi').getAddonInfo('path'), 'resources', 'lib'))

import central  # noqa: E402
import vanished  # noqa: E402

if __name__ == '__main__':
    central.show_folder()  # chosen in a version that did not have this line in the settings
    vanished.run()
