"""Window geometry and last workspace, safely persisted outside the release folder.

The standard non-bezel window remembers its size, position, maximised state and
workspace. A saved position outside the current primary display is centred
instead. Fullscreen, wallpaper and CRT modes keep their special geometry.
"""
from __future__ import annotations

import os
from oracle_assets import load_json, save_json

FILE = 'window.json'
WORKSPACES = ('home', 'ogg', 'eido', 'aug', 'ovc', 'dk', 'touch')


def eligible(opts):
    """Don't change CRT, fullscreen, wallpaper or isolated self-test windows."""
    return (not opts.get('bezel') and not opts.get('fullscreen') and not opts.get('wallpaper')
            and (not opts.get('selftest') or bool(os.getenv('MARBLE_ORACLE_TEST_WINDOW_STATE'))))


def read():
    data = load_json(FILE, {})
    return data if isinstance(data, dict) else {}


def geometry(data, screen_width, screen_height):
    """Return a safe Tk geometry string or None for invalid state."""
    try:
        w, h, x, y = (int(data[k]) for k in ('width', 'height', 'x', 'y'))
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if not (w > 0 and h > 0 and screen_width >= 640 and screen_height >= 460):
        return None
    w = max(640, min(w, screen_width))
    h = max(460, min(h, screen_height))
    # Avoid restoring completely or mostly off-screen (monitor unplugged etc).
    outside = x < -w // 2 or y < -h // 2 or x > screen_width - 80 or y > screen_height - 80
    if outside:
        x, y = max(0, (screen_width - w) // 2), max(0, (screen_height - h) // 2)
    else:
        x, y = min(max(0, x), screen_width - w), min(max(0, y), screen_height - h)
    return f'{w}x{h}+{x}+{y}'


def apply(root, saved):
    geo = geometry(saved, root.winfo_screenwidth(), root.winfo_screenheight())
    if geo:
        root.geometry(geo)
        if saved.get('maximised'):
            try:
                root.state('zoomed')
            except Exception:
                pass
    return geo


def snapshot(root, scene):
    try:
        # winfo_* is more portable than parsing Tk's geometry string.
        return {'width': max(640, root.winfo_width()), 'height': max(460, root.winfo_height()),
                'x': root.winfo_x(), 'y': root.winfo_y(),
                'maximised': root.state() == 'zoomed',
                'workspace': (scene._which_overlay() or 'home')}
    except Exception:
        return None


def write(state):
    if not isinstance(state, dict):
        return
    save_json(FILE, state)
