# -*- coding: utf-8 -*-
"""myKodi's own list window (resources/skins/default/1080i/mykodi-list.xml): the whole width of the screen and no
pictures, so long paths fit; Kodi's choice window is narrow and the skins' folder views keep a thumbnail box.
mykodi-list-thumbs.xml is the same with taller lines and a picture on the left (search results and their cover)."""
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
        items = []
        for row in self.rows:
            item = xbmcgui.ListItem(row[0], row[1], offscreen=True)
            if len(row) > 2 and row[2]:
                item.setArt({'thumb': row[2]})
                item.setProperty('line3', row[2])  # the window has one or the other
            if len(row) > 3:
                item.setProperty('line4', row[3])
            items.append(item)
        control.addItems(items)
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


def choose(heading, rows, preselect=0, thumbs=False, lines=False):
    """rows: [(first line, second line)], or with thumbs [(first line, second line, picture)] in taller lines with the
    picture on the left (mykodi-list-thumbs.xml), or with lines [(first, second, third line)] (mykodi-list-lines.xml),
    or with lines=4 one more (mykodi-list-lines4.xml); the position chosen, or -1."""
    xml = 'mykodi-list-thumbs.xml' if thumbs else 'mykodi-list-lines4.xml' if lines == 4 else 'mykodi-list-lines.xml' if lines else 'mykodi-list.xml'
    window = _ListWindow(xml, ADDON.getAddonInfo('path'), 'default', '1080i')
    window.heading, window.rows, window.preselect, window.chosen = heading, list(rows), preselect, -1
    window.doModal()
    chosen = window.chosen
    del window
    return chosen
