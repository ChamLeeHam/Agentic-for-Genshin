import copy,json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from genshin_assistant.features.panels.metadata import MetadataStore,SOURCES,read_json,atomic_json,get_public_json,ELEMENT_MAP
from genshin_assistant.features.panels.showcase import Metadata,PanelService,PanelError,normalize,IconCache
from tests.features.test_character_panel import fixture,UID,skirk_screenshot,HERE

def newer_character(identity=10000150):
    # Synthetic gear values, real public equipment IDs/names. No real profile/UID.
    raw=fixture();raw['avatarId']=identity;raw['skillLevelMap']={'11501':6,'11502':8,'11505':6} if identity==10000150 else {'11401':6,'11402':8,'11405':6}
    raw['talentIdList']=[];raw['skillDepotId']=15001 if identity==10000150 else 14001
    for item,num in zip(raw['equipList'],[48544,48523,48553,48514,38533,11521]):
        item['itemId']=num;item['flat']['nameTextMapHash']='missing';item['flat']['setNameTextMapHash']='missing'
    return raw

def public_tables(bundle):
    inv={v:k for k,v in ELEMENT_MAP.items()}
    chars={key:{'name':v['name'],'elem':inv[v['Element']],'talentId':{str(i):kind for group,kind in zip(v['SkillCandidates'],('a','e','q')) for i in group},'talentCons':v['TalentCons']} for key,v in bundle['supplement']['characters'].items()}
    sets={}
    slots=['EQUIP_BRACER','EQUIP_NECKLACE','EQUIP_SHOES','EQUIP_RING','EQUIP_DRESS']
    for key,row in bundle['supplement']['artifacts'].items():
        sets.setdefault(row['set'],{'name':row['set'],'idxs':{}})['idxs'][str(slots.index(row['slot'])+1)]={'id':int(key)*10,'name':row['name']}
    stat={'hp':'生命值','atk':'攻击力','def':'防御力','cpct':'暴击率','cdmg':'暴击伤害','mastery':'元素精通','recharge':'元素充能效率'}
    weights={name:{stat[k]:v/100 for k,v in row.items()} for name,row in bundle['weights'].items()}
    weapon={k:{'name':v} for k,v in bundle['supplement']['weapons'].items()}
    return {'characters':bundle['characters'],'loc':{'zh-cn':bundle['loc']},'affixes':bundle['affixes'],'supplement':chars,'artifacts':sets,'weights':weights,**{kind:weapon for kind in ('sword','bow','polearm','claymore','catalyst')}}

def vesna_character():
    raw=newer_character();raw['avatarId']=10000143;raw['skillDepotId']=14301
    raw['skillLevelMap']={'11431':6,'11432':9,'11435':8}
    # Vary both elemental mastery and energy recharge; health/defense stay useless.
    for item,stats in zip(raw['equipList'][:2],[
        [('FIGHT_PROP_CRITICAL',7.4),('FIGHT_PROP_CRITICAL_HURT',14.8),('FIGHT_PROP_ATTACK_PERCENT',9.9),('FIGHT_PROP_ELEMENT_MASTERY',40)],
        [('FIGHT_PROP_CHARGE_EFFICIENCY',6.5),('FIGHT_PROP_CRITICAL',9.3),('FIGHT_PROP_CRITICAL_HURT',18.6),('FIGHT_PROP_HP_PERCENT',9.9)],
    ]):
        item['reliquary'].pop('appendPropIdList',None)
        item['flat']['reliquarySubstats']=[{'appendPropId':p,'statValue':v} for p,v in stats]
    return raw

class MetadataTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.tmp.name);self.service=PanelService(self.root/'data')
        value={'uid':UID,'raw':{'playerInfo':{'nickname':'示例'},'avatarInfoList':[newer_character(),newer_character(10000140),skirk_screenshot()]},'fetched_at':'2026-10-08T00:00:00','retry_at':time.time()+10000}
        atomic_json(self.service.path(UID),value)
    def tearDown(self):self.tmp.cleanup()
    def test_new_character_names_element_talents_equipment_and_guides(self):
        report=normalize(newer_character(),UID,'示例','自动',self.service.meta)
        self.assertEqual(report['name'],'奥黛塔');self.assertEqual(report['element'],'Ice');self.assertEqual(report['talents'],['6','8','6'])
        self.assertEqual(report['weapon']['name'],'星锋剑');self.assertEqual(report['artifacts'][0]['name'],'熔铸者的揣度');self.assertEqual(report['artifacts'][0]['set'],'炉火融炼之心')
        self.assertEqual(report['artifacts'][4]['set'],'黑曜秘典');self.assertEqual(report['artifacts'][4]['name'],'诸圣的礼冠')
        self.assertIn('推定',report['rule']);self.assertIsNotNone(report['score']);self.assertIn('并非',report['notice'])
        self.assertEqual(report['icon'],'MIAO_CHAR_10000150')
        other=normalize(newer_character(10000140),UID,'示例','自动',self.service.meta)
        self.assertEqual(other['name'],'沃雅妮莎');self.assertEqual(other['weights']['hp'],100);self.assertEqual(other['weights']['cpct'],0)
    def test_talent_constellation_bonus_only_on_supplemented_characters(self):
        raw=newer_character();raw['talentIdList']=[1,2,3]
        report=normalize(raw,UID,'示例','自动',self.service.meta);self.assertEqual(report['talents'],['6','11','6'])
        raw['talentIdList']=[1,2,3,4,5];self.assertEqual(normalize(raw,UID,'示例','自动',self.service.meta)['talents'],['6','11','9'])
    def test_vesna_auto_scores_mastery_and_recharge_without_health_or_defense(self):
        raw=vesna_character();report=normalize(raw,UID,'示例','自动',self.service.meta)
        self.assertEqual(report['name'],'薇斯纳');self.assertEqual(report['element'],'Wind');self.assertEqual(report['talents'],['6','9','8'])
        self.assertEqual(report['weights'],{'hp':0,'atk':75,'def':0,'cpct':100,'cdmg':100,'mastery':75,'recharge':35})
        self.assertIn('养成参考（推定）',report['rule']);self.assertIn('并非',report['notice']);self.assertIn('武器',report['notice'])
        self.assertIsNotNone(report['score']);self.assertEqual(report['icon'],'MIAO_CHAR_10000143')
        self.assertEqual(report['artifacts'][0]['score'],49);self.assertEqual(report['artifacts'][1]['score'],40)
        self.assertTrue(report['artifacts'][0]['substats'][-1]['effective']);self.assertTrue(report['artifacts'][1]['substats'][0]['effective'])
        self.assertFalse(report['artifacts'][1]['substats'][-1]['effective']);self.assertFalse(report['artifacts'][2]['substats'][-1]['effective'])
        self.assertGreater(report['effective_groups']['mastery'],0);self.assertGreater(report['effective_groups']['recharge'],0)
        with patch("genshin_assistant.features.panels.showcase.requests.get") as get:
            self.assertIsNotNone(self.service.icons.get(report['icon'],network=False));get.assert_not_called()
    def test_vesna_manual_override_and_reset_are_shared_without_changing_skirk(self):
        value=read_json(self.service.path(UID));value['raw']['avatarInfoList'].append(vesna_character());atomic_json(self.service.path(UID),value)
        default=self.service.report(UID,'10000143',network=False)['report']
        weights={k:0 for k in default['weights']};weights.update(cpct=100,cdmg=100)
        self.service.configure_weights(UID,'10000143',weights,'自定义')
        second=PanelService(self.root/'data');changed=second.report(UID,'10000143',network=False)['report']
        self.assertLess(changed['score'],default['score']);self.assertNotIn('mastery',changed['effective_groups']);self.assertNotIn('recharge',changed['effective_groups'])
        second.configure_weights(UID,'10000143',reset=True)
        restored=self.service.report(UID,'10000143',network=False)['report'];self.assertEqual(restored['score'],default['score']);self.assertIn('推定',restored['rule'])
        self.assertEqual(second.report(UID,'10000114',network=False)['report']['score'],238)
    def test_reference_weights_take_priority_over_guide_inference(self):
        m=self.service.meta;m.guide['10000114']={'weights':{'atk':200},'label':'推定','note':'test'}
        report=normalize(skirk_screenshot(),UID,'示例','自动',m)
        self.assertEqual(report['weights']['atk'],75);self.assertEqual(report['score'],238);self.assertEqual(report['effective'],34.5)
    def test_custom_percentages_persist_and_are_shared_with_bot_service(self):
        old=self.service.weight_view(UID,'10000150');weights={k:0 for k in old['weights']};weights.update(cpct=100,cdmg=100)
        self.service.configure_weights(UID,'10000150',weights,'提瓦特小助手')
        second=PanelService(self.root/'data');view=second.weight_view(UID,'10000150')
        self.assertEqual(view['weights'],weights);self.assertIn('手动录入',view['rule'])
        self.assertLess(second.report(UID,'10000150',network=False)['report']['score'],self.service.report(UID,'10000150','攻击双暴',network=False)['report']['score'])
        self.assertEqual(second.weight_view(UID,'10000140')['weights']['hp'],100)
        second.configure_weights(UID,'10000150',reset=True);self.assertIn('推定',self.service.weight_view(UID,'10000150')['rule'])
    def test_bad_weights_or_foreign_character_cannot_change_stored_configuration(self):
        weights=self.service.weight_view(UID,'10000150')['weights'];path=self.service.meta.override_path()
        for value in (float('nan'),float('inf'),True,-1,201,'75'):
            bad={**weights,'atk':value}
            with self.assertRaises(PanelError):self.service.configure_weights(UID,'10000150',bad)
        with self.assertRaises(PanelError):self.service.configure_weights(UID,'99999999',weights)
        with self.assertRaises(PanelError):self.service.configure_weights(UID,'10000150',weights,'https://invalid')
        self.assertFalse(path.exists())
    def test_offline_preview_does_not_request_metadata_or_account(self):
        with patch("genshin_assistant.features.panels.metadata.requests.get") as get,patch("genshin_assistant.features.panels.showcase.requests.get") as icons:
            self.assertEqual(self.service.view(UID)['characters'][0]['name'],'奥黛塔')
            self.assertEqual(self.service.report(UID,'10000150',network=False)['report']['name'],'奥黛塔')
            get.assert_not_called();icons.assert_not_called()
    def test_remote_update_is_validated_atomic_and_keeps_personal_weights(self):
        self.service.configure_weights(UID,'10000150',self.service.weight_view(UID,'10000150')['weights'],'自定义');before=self.service.meta.override_path().read_bytes()
        old=self.service.meta.store.load();data=public_tables(old);url_keys={url:key for key,url in SOURCES.items()}
        with patch("genshin_assistant.features.panels.metadata.get_public_json",side_effect=lambda url:data[url_keys[url]]) as request:
            result=self.service.refresh_metadata();self.assertIn('已更新',result['message']);self.assertEqual(request.call_count,len(SOURCES))
        path=self.service.meta.store.folder/'metadata-v1.json';self.assertTrue(path.is_file());committed=path.read_bytes()
        broken=copy.deepcopy(data);broken['supplement']['10000150']['talentId']={'evil':'q'}
        with patch("genshin_assistant.features.panels.metadata.get_public_json",side_effect=lambda url:broken[url_keys[url]]):
            result=self.service.refresh_metadata();self.assertIn('未完成',result['message'])
        self.assertEqual(path.read_bytes(),committed);self.assertEqual(self.service.meta.override_path().read_bytes(),before)
    def test_public_source_is_anonymous_bounded_and_never_executes_js(self):
        class Response:
            status_code=200
            def __enter__(self):return self
            def __exit__(self,*_):pass
            def iter_content(self,*_):yield b'{"safe":1}'
        with patch("genshin_assistant.features.panels.metadata.requests.get",return_value=Response()) as get:
            self.assertEqual(get_public_json(SOURCES['characters']),{'safe':1})
            args=get.call_args.kwargs;self.assertNotIn('Cookie',args['headers']);self.assertNotIn('Authorization',args['headers']);self.assertFalse(args['allow_redirects'])
            with self.assertRaises(ValueError):get_public_json('https://invalid/weights.js')
            self.assertEqual(get.call_count,1)
    def test_corrupt_or_stale_disk_cache_uses_bundled_snapshot(self):
        store=self.service.meta.store;path=store.folder/'metadata-v1.json';old=store.load()
        atomic_json(path,{'schema':1,'characters':{'../../secret':{}}});self.assertEqual(store.load()['updated_at'],old['updated_at'])
        stale=copy.deepcopy(old);stale['updated_at']-=1000;atomic_json(path,stale);self.assertEqual(store.load()['updated_at'],old['updated_at'])

if __name__=='__main__':unittest.main()
