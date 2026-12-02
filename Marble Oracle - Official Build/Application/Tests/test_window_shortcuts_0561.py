"""0.5.6 B2/B3: geometry persistence and suite keyboard navigation."""
import json, os, sys, tempfile
from pathlib import Path
APP=Path(__file__).resolve().parents[1]/'Runtime'/'Marble_Oracle_App'
sys.path.insert(0,str(APP))
os.environ.update(MARBLE_ORACLE_STATE=tempfile.mkdtemp(prefix='mo-window-'),
                  MARBLE_ORACLE_APPEARANCE='dark',MARBLE_ORACLE_NO_WELCOME='1',
                  MARBLE_ORACLE_TEST_WINDOW_STATE='1')
from oracle_window_state import geometry, write, read
from oracle_suite_shortcuts import editing, TABS
assert len(TABS)==7
assert geometry({'width':1000,'height':650,'x':23,'y':50},1920,1080)=='1000x650+23+50'
assert geometry({'width':1000,'height':650,'x':100000,'y':100000},1920,1080)=='1000x650+460+215'
assert geometry({'width':3000,'height':1500,'x':0,'y':0},1920,1080)=='1920x1080+0+0'
assert geometry({'width':'bad','height':650,'x':0,'y':0},1920,1080) is None
write({'width':1000,'height':650,'x':23,'y':50,'workspace':'eido','maximised':False})
assert read()['workspace']=='eido'
if not (os.environ.get('DISPLAY') or os.name=='nt'):
    print('SKIP GUI: no display')
    sys.exit(0)
import tkinter as tk
from marble_oracle import launch_plan, WindowApp
from oracle_suite_shortcuts import shortcut, show
app=WindowApp(launch_plan(['--selftest','--no-network'])[1])
root,scene=app.root,app.scene
root.update()
if scene.W == 0 or getattr(scene, 'need_build', False):
    scene.resized(*app.canvas_size())
app._restore_last_workspace()   # run() schedules this after the first frame in production
root.update()
assert abs(root.winfo_width()-1000)<=3,root.geometry()
assert abs(root.winfo_height()-650)<=3,root.geometry()
root.update_idletasks()
root.update()
assert scene._which_overlay()=='eido',scene._which_overlay()
shortcut(app,'tab_touch_type')
root.update()
assert scene._which_overlay()=='touch'
entry=tk.Entry(root)
entry.pack()
entry.focus_set()
root.update()
assert editing(entry)
assert shortcut(app,'tab_augurspex') is None
assert scene._which_overlay()=='touch'
entry.destroy()
root.focus_set()
root.update()
assert shortcut(app,'tab_augurspex')=='break'
root.update()
assert scene._which_overlay()=='aug'
sheet=show(root)
root.update()
assert sheet.winfo_exists()
sheet.event_generate('<Escape>')
root.update()
assert not sheet.winfo_exists()
root.geometry('1200x710+30+35')
root.update()
scene.act('tab_oggcultist')
root.update()
app.quit()
saved=read()
assert saved['workspace']=='ogg',saved
assert abs(saved['width']-1200)<5 and abs(saved['height']-710)<5,saved
print('WINDOW + SHORTCUTS: saved geometry, last workspace, off-screen safety, editable-focus guard, shortcut sheet')
