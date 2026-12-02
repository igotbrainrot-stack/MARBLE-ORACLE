"""Optional, offline UI asset manifest reader.

Missing, corrupt or uninstalled assets never break the existing code-drawn
Tk interface. The independently delivered pack is owner-reviewed first.
"""
import json
import os
from pathlib import Path
from functools import lru_cache

BASE=Path(__file__).resolve().parent

def root():
    path=Path(os.environ.get('MARBLE_ORACLE_UI_PACK') or BASE/'assets'/'ui')
    nested=path/'marble-oracle-ui-assets-v1'
    return nested if not (path/'manifest.json').exists() and (nested/'manifest.json').exists() else path

@lru_cache(maxsize=8)
def _index(folder):
    try:
        m=json.loads((Path(folder)/'manifest.json').read_text(encoding='utf-8'))
        if m.get('pack')!='marble-oracle-ui-assets' or m.get('version')!=1:return {}
        return {x['file']:x for x in m['assets'] if isinstance(x,dict) and isinstance(x.get('file'),str)}
    except (OSError,ValueError,KeyError,TypeError):
        return {}

def _raster(name):
    folder=root()
    if name.startswith('/') or '..' in Path(name).parts:return None
    record=_index(str(folder)).get(name)
    if not record or record.get('format')!='png':return None
    file=folder/name
    try:
        from PIL import Image
        if file.stat().st_size>200000:return None
        with Image.open(file) as image:
            if image.width>512 or image.height>512:return None
            result=image.convert('RGBA')
        if record.get('size')!=list(result.size):return None
        return result,record
    except (OSError,ValueError,ImportError):
        return None

ALIAS=dict(note='oggcultist',film='eidolith',chart='augurspex',cloud='overcast',
           key='passphrase',keys='touch-type',help='guide',sliders='appearance')

def icon_photo(widget,kind,size,colour):
    """Return a tinted icon PhotoImage or None. Widget holds the image lifetime."""
    name=ALIAS.get(kind,kind)
    size=max(12,int(round(size)))
    canonical=min((16,20,24),key=lambda v:abs(v-size))
    key=(name,size,str(colour),str(root()))
    cache=getattr(widget,'_marble_asset_icons',None)
    if cache is None:
        cache={}
        widget._marble_asset_icons=cache
    if key in cache:return cache[key]
    item=_raster(f'icons/png/icon-{name}-{canonical}@2x.png')
    if item is None:item=_raster(f'icons/png/icon-{name}-{canonical}.png')
    if item is None:return None
    try:
        from PIL import Image,ImageColor,ImageTk
        picture,_=item
        rgb=ImageColor.getrgb(str(colour))
        image=Image.new('RGBA',picture.size,(*rgb[:3],0))
        image.putalpha(picture.getchannel('A'))
        image=image.resize((size,size),Image.Resampling.LANCZOS)
        photo=ImageTk.PhotoImage(image,master=widget)
        cache[key]=photo
        return photo
    except (OSError,ValueError,ImportError):
        return None

def _nine_slice(image,w,h,margins):
    from PIL import Image
    if len(margins)!=4:return None
    l,t,r,b=[int(n) for n in margins]
    sw,sh=image.size
    if min(l,t,r,b)<0 or min(sw-l-r,sh-t-b,w-l-r,h-t-b)<1:return None
    src_x=(0,l,sw-r,sw); src_y=(0,t,sh-b,sh)
    dst_x=(0,l,w-r,w); dst_y=(0,t,h-b,h)
    result=Image.new('RGBA',(w,h))
    for i in range(3):
        for j in range(3):
            patch=image.crop((src_x[j],src_y[i],src_x[j+1],src_y[i+1]))
            size=(dst_x[j+1]-dst_x[j],dst_y[i+1]-dst_y[i])
            if patch.size!=size:patch=patch.resize(size,Image.Resampling.BILINEAR)
            result.paste(patch,(dst_x[j],dst_y[i]))
    return result

def button_photo(widget,w,h,role,state,look,accent='amber'):
    """Load a nine-sliced face, returning None for Classic or any unsupported face."""
    if look not in ('dark','light') or role not in ('primary','secondary'):
        return None
    if state not in ('rest','hover','pressed','disabled'):return None
    name=f'controls/{look}/button-{role}-{state}'
    if role=='primary':name+='-'+accent.lower()
    item=_raster(name+'.png')
    if item is None:return None
    try:
        from PIL import ImageTk
        image,meta=item
        stretched=_nine_slice(image,int(w),int(h),meta.get('nine_slice',()))
        return ImageTk.PhotoImage(stretched,master=widget) if stretched is not None else None
    except (OSError,ValueError,ImportError):
        return None
