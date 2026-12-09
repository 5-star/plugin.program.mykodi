# -*- coding: utf-8 -*-
"""The errors of Kodi's log (kodi.log of this run), each with the lines that follow it (tracebacks)."""
import re

import xbmcgui

from common import L, NAME, translate

STAMP = re.compile(r'^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}')
LEVEL = re.compile(r'\b(ERROR|FATAL|SEVERE)\b(?=\s*[<:])', re.IGNORECASE)  # Kodi 19+ writes the level in lower case
MAX_SHOWN = 300


def errors():
    try:
        with open(translate('special://logpath/kodi.log'), encoding='utf-8', errors='replace') as handle:
            lines = handle.read().splitlines()
    except OSError as exc:
        xbmcgui.Dialog().ok(NAME, L(30132).format(exc))
        return
    blocks, current = [], None
    for line in lines:
        if STAMP.match(line):
            current = [line] if LEVEL.search(line[:80]) else None
            if current is not None:
                blocks.append(current)
        elif current is not None and line.strip():
            current.append(line)
    if not blocks:
        xbmcgui.Dialog().ok(NAME, L(30110))
        return
    # The same error repeats a lot (e.g. every few seconds): each distinct one once, with how many times and when
    # it last happened, the latest first
    grouped = {}
    for order, block in enumerate(blocks):
        match = LEVEL.search(block[0])
        key = (block[0][match.end():].strip(), tuple(l.strip() for l in block[1:]))
        entry = grouped.setdefault(key, {'count': 0})
        entry.update(count=entry['count'] + 1, last=block[0][:19], order=order, block=block)
    entries = sorted(grouped.values(), key=lambda e: -e['order'])[:MAX_SHOWN]
    text = '\n\n'.join('[COLOR red]{0}[/COLOR]{1}\n{2}{3}'.format(
        e['last'], '  [COLOR grey]{0}[/COLOR]'.format(L(30112).format(e['count'])) if e['count'] > 1 else '',
        e['block'][0][match_end(e['block'][0]):].strip(),
        ''.join('\n' + l for l in e['block'][1:])) for e in entries)
    xbmcgui.Dialog().textviewer(L(30111).format(len(grouped), len(blocks)), text, True)


def match_end(line):
    match = LEVEL.search(line)
    return match.end() if match else 0
