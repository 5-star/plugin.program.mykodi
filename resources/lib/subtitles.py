# -*- coding: utf-8 -*-
"""Subtitle timing (SRT, ASS/SSA): move by some seconds, or sync with what is being said in the playing video.

Every change is computed from the original file (kept next to it as <name>.mykodi-orig the first time) with
time' = speed * time + shift. Two sync points far apart also fix the speed (subtitles that drift, e.g. made for
25 fps and played at 23.976)."""
import codecs
import re

import xbmc
import xbmcgui
import xbmcvfs

from common import L, NAME, basename, join, load_json, parent, read_bytes, save_json, write_bytes

SUB_EXT = ('.srt', '.ass', '.ssa')
ORIG = '.mykodi-orig'
STATE = 'subtitles.json'
SRT_TIME = re.compile(r'(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})')
ASS_TIME = re.compile(r'^\s*(\d+):(\d{2}):(\d{2})[.,](\d{1,3})\s*$')
TAGS = re.compile(r'\{[^}]*\}|<[^>]+>')


# ------------------------------------------------------------------ file format
def decode(data):
    if data.startswith(codecs.BOM_UTF8):
        return data[3:].decode('utf-8', 'replace'), 'utf-8-sig'
    for encoding in ('utf-8', 'cp1252'):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            pass
    return data.decode('latin-1'), 'latin-1'


def encode(text, encoding):
    return text.encode(encoding, 'replace')


def _is_ass(path):
    return path.lower().endswith(('.ass', '.ssa'))


def _seconds(match):
    hours, minutes, secs, frac = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + int(secs) + int(frac) / (10.0 ** len(frac))


def _srt_time(value):
    millis = int(round(max(value, 0) * 1000))
    return '{0:02d}:{1:02d}:{2:02d},{3:03d}'.format(millis // 3600000, millis // 60000 % 60, millis // 1000 % 60,
                                                   millis % 1000)


def _ass_time(value):
    cents = int(round(max(value, 0) * 100))
    return '{0:d}:{1:02d}:{2:02d}.{3:02d}'.format(cents // 360000, cents // 6000 % 60, cents // 100 % 60, cents % 100)


def cues(text, ass):
    """[(start seconds, text)] in file order."""
    found = []
    lines = text.splitlines()
    for number, line in enumerate(lines):
        if ass:
            if line.startswith('Dialogue:'):
                fields = line.split(',', 9)
                match = ASS_TIME.match(fields[1]) if len(fields) == 10 else None
                if match:
                    found.append((_seconds(match), TAGS.sub('', fields[9]).replace('\\N', ' ').replace('\\n', ' ')))
        elif '-->' in line:
            match = SRT_TIME.search(line)
            if match:
                words = []
                for following in lines[number + 1:]:
                    if not following.strip():
                        break
                    words.append(TAGS.sub('', following.strip()))
                found.append((_seconds(match), ' '.join(words)))
    return found


def retime(text, ass, func):
    """The text with every cue time t replaced by func(t)."""
    out = []
    for line in text.splitlines(True):
        if ass and line.startswith('Dialogue:'):
            fields = line.split(',', 9)
            if len(fields) == 10:
                for i in (1, 2):
                    match = ASS_TIME.match(fields[i])
                    if match:
                        fields[i] = _ass_time(func(_seconds(match)))
                line = ','.join(fields)
        elif not ass and '-->' in line:
            line = SRT_TIME.sub(lambda m: _srt_time(func(_seconds(m))), line)
        out.append(line)
    return ''.join(out)


# ------------------------------------------------------------------ state of a file
def _state(path):
    return load_json(STATE, {}).get(path, {'speed': 1.0, 'shift': 0.0, 'points': []})


def _save_state(path, state):
    data = load_json(STATE, {})
    if state is None:
        data.pop(path, None)
    else:
        data[path] = state
    save_json(STATE, data)


def _original(path):
    """The original bytes (from the backup when the file was already changed)."""
    backup = path + ORIG
    return read_bytes(backup if xbmcvfs.exists(backup) else path)


def _write(path, state):
    original = _original(path)
    backup = path + ORIG
    if not xbmcvfs.exists(backup) and not write_bytes(backup, original):
        return False
    text, encoding = decode(original)
    speed, shift = state['speed'], state['shift']
    if not write_bytes(path, encode(retime(text, _is_ass(path), lambda t: speed * t + shift), encoding)):
        return False
    _save_state(path, state)
    return True


def _fit(points):
    """(speed, shift) through the points [(original, wanted)]; only the shift when the speed looks wrong."""
    count = len(points)
    mean_o = sum(p[0] for p in points) / count
    mean_w = sum(p[1] for p in points) / count
    var = sum((p[0] - mean_o) ** 2 for p in points)
    if count < 2 or var < 3600:  # points less than about a minute apart cannot tell the speed
        return 1.0, points[-1][1] - points[-1][0]
    speed = sum((p[0] - mean_o) * (p[1] - mean_w) for p in points) / var
    if not 0.8 < speed < 1.25:
        return 1.0, points[-1][1] - points[-1][0]
    return speed, mean_w - speed * mean_o


def _clock(seconds):
    seconds = int(max(seconds, 0))
    return '{0:d}:{1:02d}:{2:02d}'.format(seconds // 3600, seconds // 60 % 60, seconds % 60)


# ------------------------------------------------------------------ the dialogs
def _first_part(video):
    """A stack (a film in several files) by its first file."""
    if video.startswith('stack://'):
        return video[len('stack://'):].split(' , ')[0]
    return video


def _choose_file(video):
    """The subtitle of a video: the subtitle files next to it with its name ("Film.srt", "Film.pt.srt"...), one asked
    for when there are several; None (after saying so) when there is none."""
    video = _first_part(video)
    streamed = video.startswith(('http://', 'https://', 'plugin://', 'pvr://', 'rtmp://', 'rtsp://', 'udp://'))
    folder = parent(video) if video and not streamed else ''
    names = []
    if folder:
        base = basename(video).rsplit('.', 1)[0].lower()
        try:
            names = sorted(n for n in xbmcvfs.listdir(folder)[1]
                           if n.lower().endswith(SUB_EXT) and n.lower().startswith(base))
        except Exception:
            names = []
    if not names:
        xbmcgui.Dialog().ok(NAME, L(30191))
        return None
    choice = xbmcgui.Dialog().select(L(30060), names) if len(names) > 1 else 0
    return join(folder, names[choice]) if choice >= 0 else None


def align(video=None):
    """Timing of the subtitles of a video (from its context menu), or of the one playing; syncing with what is being
    said is offered when that video is the one playing."""
    player = xbmc.Player()
    playing_file = player.getPlayingFile() if player.isPlayingVideo() else ''
    video = video or playing_file
    if not video:
        return
    path = _choose_file(video)
    if not path:
        return
    playing = bool(playing_file) and _first_part(playing_file) == _first_part(video)
    has_backup = xbmcvfs.exists(path + ORIG)
    actions = [('shift', L(30062))]
    if playing:
        actions.insert(0, ('now', L(30063)))
    if has_backup:
        actions.append(('restore', L(30064)))
    choice = xbmcgui.Dialog().select(basename(path), [label for _a, label in actions])
    if choice < 0:
        return
    action = actions[choice][0]
    state = _state(path)

    if action == 'restore':
        if write_bytes(path, read_bytes(path + ORIG)):
            xbmcvfs.delete(path + ORIG)
            _save_state(path, None)
            _reload(player, path, playing)
            xbmcgui.Dialog().notification(NAME, L(30071))
        else:
            xbmcgui.Dialog().ok(NAME, L(30074))
        return

    if action == 'shift':
        text = xbmcgui.Dialog().input(L(30065), defaultt='0')
        if not text:
            return
        try:
            delta = float(text.replace(',', '.'))
        except ValueError:
            xbmcgui.Dialog().ok(NAME, L(30072))
            return
        state['shift'] += delta
        state['points'] = [[o, w + delta] for o, w in state['points']]
        message = L(30067).format(delta)
    else:
        if not xbmc.getCondVisibility('Player.Paused'):
            player.pause()
        now = player.getTime()
        lines = cues(decode(_original(path))[0], _is_ass(path))
        if not lines:
            xbmcgui.Dialog().ok(NAME, L(30069))
            return
        speed, shift = state['speed'], state['shift']
        shown = [speed * start + shift for start, _text in lines]
        closest = min(range(len(lines)), key=lambda i: abs(shown[i] - now))
        labels = ['[COLOR grey]{0}[/COLOR]  {1}'.format(_clock(shown[i]), lines[i][1]) for i in range(len(lines))]
        choice = xbmcgui.Dialog().select(L(30066).format(_clock(now)), labels, preselect=closest)
        if choice < 0:
            return
        point = [lines[choice][0], now]
        previous = [p for p in state['points'] if abs(p[0] - point[0]) >= 60]
        if previous and xbmcgui.Dialog().yesno(NAME, L(30073).format(_clock(previous[-1][1]))):
            points = previous + [point]
        else:
            points = [point]
        state['speed'], state['shift'] = _fit(points)
        state['points'] = points
        message = (L(30068).format(len(points), state['shift'], state['speed']) if len(points) > 1
                   else L(30067).format(state['shift']))
    if not _write(path, state):
        xbmcgui.Dialog().ok(NAME, L(30074))
        return
    _reload(player, path, playing)
    xbmcgui.Dialog().notification(NAME, message, xbmcgui.NOTIFICATION_INFO, 5000)


def _reload(player, path, playing):
    if playing:
        player.setSubtitles(path)
        if xbmc.getCondVisibility('Player.Paused'):
            player.pause()  # resume
