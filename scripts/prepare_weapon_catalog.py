"""Build a small attributed weapon icon index from public data on drive D:."""
from pathlib import Path
import requests,json,re
from concurrent.futures import ThreadPoolExecutor

root=Path(__file__).resolve().parents[1]
assert root.drive.upper()=='D:'
sources={
 'weapons':'https://raw.githubusercontent.com/EnkaNetwork/API-docs/master/store/gi/weapons.json',
 'images':'https://raw.githubusercontent.com/theBowja/genshin-db/main/src/data/image/weapons.json',
 'names':'https://raw.githubusercontent.com/theBowja/genshin-db/main/src/data/index/ChineseSimplified/weapons.json',
 'english':'https://raw.githubusercontent.com/theBowja/genshin-db/main/src/data/index/English/weapons.json',
 'license':'https://raw.githubusercontent.com/theBowja/genshin-db/main/LICENSE',
}
def get(entry):
    key,url=entry;response=requests.get(url,timeout=(8,25));response.raise_for_status()
    assert len(response.content)<1024**2
    return key,response.content.decode('utf-8')
with ThreadPoolExecutor(max_workers=4) as pool:raw=dict(pool.map(get,sources.items()))
weapons=json.loads(raw['weapons']);images=json.loads(raw['images']);names=json.loads(raw['names'])['namemap'];english=json.loads(raw['english'])['namemap']
filenames={row['filename_icon']:key for key,row in images.items()}
items=[]
for identity,row in weapons.items():
    filename=row['Icon'].split('/')[-1].removesuffix('.png');key=filenames.get(filename)
    if not re.fullmatch(r'UI_EquipIcon_[A-Za-z0-9_]+',filename):continue
    items.append({'id':identity,'name':names.get(key,''),'names':[n for n in (names.get(key,''),english.get(key,'')) if n],'icon':filename,'rarity':row['Rarity']})
assert len(items)>200 and any(r['name']=='以理服人' for r in items) and any(r['name']=='天空之刃' for r in items)
asset=root/'native_ui/Assets/weapon-icons.json'
asset.write_text(json.dumps({'schema':1,'sources':{k:v for k,v in sources.items() if k!='license'},'items':items},ensure_ascii=False,separators=(',',':')),encoding='utf-8')
(root/'native_ui/Assets/weapon-icons-LICENSE.txt').write_text('Weapon name/image mapping: theBowja/genshin-db (MIT).\n'+raw['license']+'\nWeapon IDs/icon filenames: EnkaNetwork/API-docs public game-data index.\nGame imagery belongs to HoYoverse; images are read from its public CDN on demand.\n',encoding='utf-8')
print(json.dumps({'weapon_count':len(items),'named_weapons':sum(bool(r['name']) for r in items),'catalog_bytes':asset.stat().st_size}))
