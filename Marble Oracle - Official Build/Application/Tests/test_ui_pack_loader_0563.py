"""An optional UI pack must never break the old code-drawn interface."""
import json,os,sys,tempfile
from pathlib import Path
APP=Path(__file__).resolve().parents[1]/'Runtime'/'Marble_Oracle_App'
sys.path.insert(0,str(APP))
if not (os.environ.get('DISPLAY') or os.name=='nt'):
    print('SKIP GUI: no Tk display');sys.exit(0)
import tkinter as tk
from PIL import Image
folder=Path(tempfile.mkdtemp(prefix='mo-ui-'))
os.environ['MARBLE_ORACLE_UI_PACK']=str(folder)
from oracle_ui_pack import icon_photo,button_photo
root=tk.Tk()
canvas=tk.Canvas(root)
assert icon_photo(canvas,'home',16,'#FF9F0A') is None
assert button_photo(root,90,35,'secondary','rest','dark') is None
(folder/'icons/png').mkdir(parents=True)
(folder/'controls/dark').mkdir(parents=True)
assets=[]
def png(name,w,h,colour,**k):
    path=folder/name
    Image.new('RGBA',(w,h),colour).save(path)
    assets.append(dict(file=name,format='png',size=[w,h],**k))
png('icons/png/icon-home-16.png',16,16,(255,255,255,255),name='home',template=True,scale=1)
png('icons/png/icon-home-16@2x.png',32,32,(255,255,255,255),name='home',template=True,scale=2)
png('controls/dark/button-secondary-rest.png',64,30,(58,58,60,255),
    name='button-secondary',look='dark',state='rest',scale=1,nine_slice=[10,10,10,10])
(folder/'manifest.json').write_text(json.dumps(dict(pack='marble-oracle-ui-assets',version=1,assets=assets)))
photo=icon_photo(canvas,'home',17,'#FF9F0A')
assert photo is not None and photo.width()==17
assert icon_photo(canvas,'home',17,'#FF9F0A') is photo
assert button_photo(root,100,36,'secondary','rest','dark').width()==100
assert button_photo(root,100,36,'primary','rest','dark') is None
from oracle_sidebar import draw_icon
ids=draw_icon(canvas,'home',30,30,17,'#FF9F0A',('chrome',))
assert len(ids)==1 and canvas.type(ids[0])=='image'
os.environ['MARBLE_ORACLE_UI_PACK']=str(folder/'missing')
ids=draw_icon(canvas,'home',60,60,17,'#FF9F0A',('chrome',))
assert ids and canvas.type(ids[0])!='image'
root.destroy()
print('UI PACK: optional icon tint, nine-slice button, code fallback pass')
