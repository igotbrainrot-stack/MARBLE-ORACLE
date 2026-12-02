"""Launch blockers: data casing, callback error visibility and recovery (0.5.6 stage 1).

A regression test must fail on the 0.5.5 baseline where HUMBLE. is rewritten
and where callbacks only log silently. Runs with real Tk, offline, clean state.
"""
import os
import sys
import tempfile
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / 'Runtime' / 'Marble_Oracle_App'
sys.path.insert(0, str(APP))
os.environ['MARBLE_ORACLE_STATE'] = tempfile.mkdtemp(prefix='mo-launch-')
os.environ['MARBLE_ORACLE_APPEARANCE'] = 'dark'
os.environ['MARBLE_ORACLE_NO_WELCOME'] = '1'

if not (os.environ.get('DISPLAY') or os.name == 'nt'):
    print('SKIP: no Tk display')
    sys.exit(0)

import tkinter as tk
from marble_oracle import launch_plan, WindowApp
from oracle_assets import state_dir
from oracle_appearance import KeepCase, display

assert display(KeepCase('HUMBLE.')) == 'HUMBLE.'
assert display(KeepCase('DNA.')) == 'DNA.'
assert display(KeepCase('MOVIE.MKV')) == 'MOVIE.MKV'
assert display('START QUEUE') == 'Start queue'

app = WindowApp(launch_plan(['--selftest', '--no-network'])[1])
root, scene = app.root, app.scene
root.geometry('1216x848+0+0')
root.update()
# Tk needs its first layout before a workspace can be constructed.
scene.resized(*app.canvas_size())
root.update()

label = tk.Label(root, text=KeepCase('HUMBLE.'))
assert label.cget('text') == 'HUMBLE.'
label.configure(text=KeepCase('DNA.'))
assert label.cget('text') == 'DNA.'

def walk(widget):
    yield widget
    for child in widget.winfo_children():
        yield from walk(child)

def pump():
    for _ in range(12):
        root.update()
        if scene.W == 0 or getattr(scene, 'need_build', False):
            scene.resized(*app.canvas_size())
        scene.tick()

scene.act('tab_oggcultist')
import time
bars = []
deadline = time.monotonic() + 5
while time.monotonic() < deadline and not bars:
    pump()
    bars = [w for w in walk(root) if type(w).__name__ == 'NowPlayingBar']
    if not bars:
        time.sleep(.05)
if not bars:
    status = getattr(getattr(scene, 'ogg', None), 'frame', None)
    detail = status.status.get() if status is not None else 'No Oggcultist panel'
    raise AssertionError('Oggcultist now-playing bar not found: ' + detail)
bar = bars[0]
bar.title_var.set('HUMBLE.')
bar.detail_var.set('DNA.')
bar._fit_info()
assert bar._title_label.cget('text') == 'HUMBLE.', bar._title_label.cget('text')
assert bar._detail_label.cget('text') == 'DNA.', bar._detail_label.cget('text')

scene.act('tab_eidolith')
pump()
preview = scene.eido.frame.name_preview
assert getattr(preview, '_marble_keep_case', False) or preview.cget('text').startswith('Output:')
preview.configure(text='Output: MOVIE.MKV')
assert preview.cget('text') == 'Output: MOVIE.MKV', preview.cget('text')

before = app._callback_errors
def crash():
    raise RuntimeError('callback regression fixture')

button = tk.Button(root, text='Run fixture', command=crash)
button.invoke()
root.update()
assert app._callback_errors == before + 1
assert 'callback regression fixture' in Path(state_dir(), 'callback_error.log').read_text(encoding='utf-8')
notice = app._callback_notice
assert notice.winfo_ismapped() and 'Something went wrong' in ' '.join(
    child.cget('text') for child in notice.winfo_children() if isinstance(child, tk.Label))
captions = [child.cget('text') for child in notice.winfo_children() if isinstance(child, tk.Button)]
assert 'Copy details' in captions and 'Open log' in captions and 'Dismiss' in captions
assert root.winfo_exists()
next(c for c in notice.winfo_children() if isinstance(c, tk.Button) and c.cget('text') == 'Dismiss').invoke()
root.update()
assert not notice.winfo_exists()
app.quit()
print('LAUNCH BLOCKERS: data case preserved; callback error visible, logged and dismissible')
