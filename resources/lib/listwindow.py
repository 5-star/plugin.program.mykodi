# -*- coding: utf-8 -*-
"""myKodi's own list window (resources/skins/default/1080i/mykodi-list.xml): the whole width of the screen and no
pictures, so long paths fit; Kodi's choice window is narrow and the skins' folder views keep a thumbnail box."""
import xbmcgui

from common import ADDON

ACTION_BACK = (9, 10, 92)  # parent folder, previous menu, back
ACTION_CONTEXT = (101, 117)  # mouse right click, context menu


class _ListWindow(xbmcgui.WindowXMLDialog):
    # the data is set after creating the window: Kodi's constructor takes only its own arguments
    heading, rows, preselect, chosen = '', (), 0, -1

    def onInit(self):
        self.getControl(1).setLabel(self.heading)
        control = self.getControl(50)
        control.reset()
        control.addItems([xbmcgui.ListItem(label, second, offscreen=True) for label, second in self.rows])
        if self.rows:
            control.selectItem(max(0, min(self.preselect, len(self.rows) - 1)))
        self.setFocusId(50)

    def onClick(self, control_id):
        if control_id == 50:
            self.chosen = self.getControl(50).getSelectedPosition()
            self.close()

    def onAction(self, action):
        if action.getId() in ACTION_BACK:
            self.close()
        elif action.getId() in ACTION_CONTEXT and self.getFocusId() == 50:
            self.onClick(50)


def choose(heading, rows, preselect=0):
    """rows: [(first line, second line)]; the position chosen, or -1."""
    window = _ListWindow('mykodi-list.xml', ADDON.getAddonInfo('path'), 'default', '1080i')
    window.heading, window.rows, window.preselect, window.chosen = heading, list(rows), preselect, -1
    window.doModal()
    chosen = window.chosen
    del window
    return chosen
