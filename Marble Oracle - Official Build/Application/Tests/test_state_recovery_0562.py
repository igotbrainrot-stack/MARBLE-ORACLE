"""0.5.6 B9: malformed JSON backup, defaults, and a visible recovery warning."""
import os,sys,tempfile,json
from pathlib import Path
APP=Path(__file__).resolve().parents[1]/'Runtime'/'Marble_Oracle_App'
sys.path.insert(0,str(APP))
os.environ.update(MARBLE_ORACLE_STATE=tempfile.mkdtemp(prefix='mo-state-'),MARBLE_ORACLE_APPEARANCE='dark',MARBLE_ORACLE_NO_WELCOME='1')
from oracle_assets import load_json,save_json,state_dir,pop_state_warnings
folder=Path(state_dir())
assert load_json('missing.json', {'ok':1})=={'ok':1}
assert not pop_state_warnings()
path=folder/'prefs.json'
bad=b'{not really json'
path.write_bytes(bad)
assert load_json('prefs.json', {'safe':True})=={'safe':True}
assert (folder/'prefs.json.bak').read_bytes()==bad
warnings=pop_state_warnings()
assert len(warnings)==1 and 'prefs.json' in warnings[0]
assert load_json('prefs.json', {})=={}
assert (folder/'prefs.json.bak').read_bytes()==bad
assert len(list(folder.glob('prefs.json.*.bak')))==1
assert pop_state_warnings()
save_json('prefs.json', {'safe':2})
assert load_json('prefs.json', {})=={'safe':2}
assert not pop_state_warnings()
from oracle_suite_guide import write_prefs,read_prefs
write_prefs(show_at_start=False)
assert read_prefs()['show_at_start'] is False
assert json.loads((folder/'welcome.json').read_text())['show_at_start'] is False
if not (os.environ.get('DISPLAY') or os.name=='nt'):
    print('SKIP GUI: no display');sys.exit(0)
(folder/'voice.json').write_bytes(b'{bad voice')
from marble_oracle import launch_plan,WindowApp
app=WindowApp(launch_plan(['--selftest','--no-network'])[1])
root=app.root
root.update()
assert (folder/'voice.json.bak').exists()
notice=app._callback_notice
assert notice.winfo_ismapped()
texts=[w.cget('text') for w in notice.winfo_children() if w.winfo_class()=='Label']
assert any('unreadable' in t for t in texts),texts
buttons=[w.cget('text') for w in notice.winfo_children() if w.winfo_class()=='Button']
assert 'Open folder' in buttons and 'Copy details' in buttons,buttons
app.quit()
print('STATE RECOVERY: unreadable JSON backed up, defaults loaded, visible warning and atomic welcome preference')
