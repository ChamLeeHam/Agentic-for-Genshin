from tests.paths import REPO_ROOT
import copy,io,json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
from PIL import Image
from genshin_assistant.features.panels.showcase import Metadata,PanelService,PanelError,IconCache,normalize,render,public_json,uid_check,SLOTS,display_round

HERE=REPO_ROOT;UID='123456789'
def fixture():
    # A +20 five-star item with nine rolls: three CR, two CD, two ATK%, two DEF.
    meta=Metadata();ids=['501204','501204','501204','501224','501224','501064','501064','501084','501084'];sums={}
    from genshin_assistant.features.panels.showcase import PROPS,percent
    for identity in ids:
        r=meta.affixes[identity];prop=PROPS[r['PropType']];sums[prop]=sums.get(prop,0)+r['Value']*(100 if percent(prop) else 1)
    equipment=[]
    for i,slot in enumerate(SLOTS):
        main_prop=['FIGHT_PROP_HP','FIGHT_PROP_ATTACK','FIGHT_PROP_CHARGE_EFFICIENCY','FIGHT_PROP_ICE_ADD_HURT','FIGHT_PROP_HP_PERCENT'][i]
        equipment.append({'reliquary':{'level':21,'appendPropIdList':[int(v) for v in ids]},'flat':{'nameTextMapHash':0,'setNameTextMapHash':0,'rankLevel':5,'equipType':slot,'icon':'UI_RelicIcon_15001_4','reliquaryMainstat':{'mainPropId':main_prop,'statValue':[4780,311,51.8,46.6,46.6][i]},'reliquarySubstats':[{'appendPropId':p,'statValue':round(v,1)} for p,v in sums.items()]}})
    equipment.append({'weapon':{'level':90,'affixMap':{'1':0}},'flat':{'nameTextHashMap':0,'icon':'UI_EquipIcon_Sword_Dvalin'}})
    return {'avatarId':10000002,'propMap':{'4001':{'val':'90'}},'fightPropMap':{'1':13000,'4':800,'7':750,'2000':20000,'2001':2200,'2002':950,'28':50,'20':0.5,'22':2.1,'23':1.3,'46':0.466},'talentIdList':[1,2],'skillLevelMap':{'10024':10,'10018':10,'10019':10},'equipList':equipment}

def skirk_screenshot(previous=False):
    """User screenshots, only displayed equipment values; fake UID/profile in tests.

    No invented roll IDs or real player authorization. Latest comparison changes
    the sands; this tests the formula, not a hard-coded character score.
    """
    values=[[(23,5.8),(6,10.5),(20,6.2),(22,26.4)],[(20,10.5),(22,21),(3,4.1),(6,9.9)],
            [(5,18),(22,13.2),(28,44),(20,13.2)],[(20,11.3),(22,15.5),(8,23),(3,5.3)],
            [(20,11.3),(6,11.7),(5,18),(3,9.9)]]
    if previous:values[2]=[(3,4.1),(22,26.4),(5,35),(20,5.8)]
    from genshin_assistant.features.panels.showcase import PROPS
    raw=fixture();meta=Metadata()
    raw['avatarId']=next(int(k) for k,v in meta.characters.items() if '-' not in k and meta.name(v.get('NameTextMapHash'),'')=='丝柯克')
    raw['propMap']['4001']['val']='100';raw['talentIdList']=list(range(6))
    for i,item in enumerate(raw['equipList'][:5]):
        item['reliquary'].pop('appendPropIdList',None)
        item['flat']['reliquarySubstats']=[{'appendPropId':PROPS[p],'statValue':v} for p,v in values[i]]
        item['flat']['reliquaryMainstat']={'mainPropId':['FIGHT_PROP_HP','FIGHT_PROP_ATTACK','FIGHT_PROP_ATTACK_PERCENT','FIGHT_PROP_ICE_ADD_HURT','FIGHT_PROP_CRITICAL_HURT'][i],'statValue':[4780,311,46.6,46.6,62.2][i]}
    return raw

class Response:
    def __init__(self,value,status=200):self.raw=json.dumps(value).encode();self.status_code=status
    def __enter__(self):return self
    def __exit__(self,*_):pass
    def iter_content(self,*_):yield self.raw

class PanelTests(unittest.TestCase):
    def setUp(self):self.temp=tempfile.TemporaryDirectory(dir=HERE/'tmp');self.root=Path(self.temp.name);self.meta=Metadata()
    def tearDown(self):self.temp.cleanup()
    def test_actual_roll_ids_counts_weighted_score_flat_def_ineffective(self):
        report=normalize(fixture(),UID,'示例','攻击双暴',self.meta)
        art=report['artifacts'][0];self.assertEqual(art['effective_rolls'],7);self.assertEqual(art['effective_types'],3)
        self.assertEqual(art['score'],51);self.assertEqual(report['effective'],41.2)
        self.assertEqual(report['score'],253);self.assertEqual(art['effective'],8.2)
        self.assertFalse(art['substats'][-1]['effective']);self.assertEqual(art['substats'][-1]['score'],0)
    def test_hp_and_defense_strategy_change_useful_stats_not_raw_equipment(self):
        raw=fixture();attack=normalize(raw,UID,'示例','攻击双暴',self.meta);defense=normalize(raw,UID,'示例','防御双暴',self.meta)
        self.assertFalse(attack['artifacts'][0]['substats'][-1]['effective']);self.assertTrue(defense['artifacts'][0]['substats'][-1]['effective'])
        self.assertFalse(defense['artifacts'][0]['substats'][2]['effective']);self.assertEqual(defense['artifacts'][0]['substats'][-1]['weight'],1)
        self.assertLess(defense['artifacts'][0]['substats'][-1]['entries_raw'],1)
        self.assertEqual(raw,fixture())
    def test_main_stat_does_not_raise_score_and_invalid_roll_counts_are_unknown(self):
        raw=fixture();original=normalize(raw,UID,'示例','攻击双暴',self.meta)
        raw['equipList'][0]['flat']['reliquaryMainstat']['statValue']=9999;raw['equipList'][0]['reliquary']['appendPropIdList']=[999999]
        report=normalize(raw,UID,'示例','攻击双暴',self.meta);self.assertEqual(report['score'],original['score']);self.assertEqual(report['effective'],original['effective']);self.assertIsNone(report['artifacts'][0]['effective_rolls'])
    def test_latest_teyvat_screenshot_exact_piece_total_and_fractional_entries(self):
        report=normalize(skirk_screenshot(),UID,'截图校验示例','自动',self.meta)
        self.assertEqual([a['score'] for a in report['artifacts']],[49,52,42,38,57])
        self.assertEqual(report['score'],238);self.assertEqual(report['effective'],34.5)
        self.assertEqual(report['effective_groups'],{'atk':7.1,'crit':27.4})
        self.assertEqual(report['weights']['atk'],75);self.assertEqual(report['weights']['recharge'],0)
        self.assertEqual(report['artifacts'][4]['main_bonus'],20)
        self.assertFalse(report['artifacts'][2]['substats'][2]['effective'])
    def test_previous_screenshot_uses_same_formula_without_character_total_override(self):
        report=normalize(skirk_screenshot(True),UID,'截图校验示例','自动',self.meta)
        self.assertEqual([a['score'] for a in report['artifacts']],[49,52,43,38,57])
        self.assertEqual(report['score'],239);self.assertEqual(report['effective'],34.6)
        self.assertEqual(report['effective_groups'],{'atk':7.4,'crit':27.2})
        raw=skirk_screenshot();raw['equipList'][0]['flat']['reliquarySubstats'][2]['statValue']+=3.3
        changed=normalize(raw,UID,'截图校验示例','自动',self.meta)
        self.assertEqual(changed['score'],245);self.assertEqual(changed['effective'],35.5)
    def test_score_is_independent_of_base_attack_and_circlet_bonus_is_limited(self):
        raw=skirk_screenshot();before=normalize(raw,UID,'示例','自动',self.meta)
        raw['fightPropMap']['4']=5000
        self.assertEqual(normalize(raw,UID,'示例','自动',self.meta)['score'],before['score'])
        raw['equipList'][4]['reliquary']['level']=20
        lower=normalize(raw,UID,'示例','自动',self.meta)
        self.assertEqual(lower['artifacts'][4]['main_bonus'],0);self.assertEqual(lower['score'],218)
        raw=skirk_screenshot();raw['equipList'][4]['flat']['reliquaryMainstat']['mainPropId']='FIGHT_PROP_DEFENSE_PERCENT'
        wrong=normalize(raw,UID,'示例','自动',self.meta)
        self.assertEqual(wrong['artifacts'][4]['main_bonus'],0);self.assertEqual(wrong['score'],218)
    def test_round_total_before_display_and_traveler_element_weight(self):
        self.assertEqual(display_round(2.5),3);self.assertEqual(display_round(4.25,1),4.3)
        raw=skirk_screenshot()
        # Fractional pieces must sum before display rounding: 2 x +0.399 = +0.798.
        for art in raw['equipList'][:2]:
            next(s for s in art['flat']['reliquarySubstats'] if s['appendPropId']=='FIGHT_PROP_ATTACK_PERCENT')['statValue']+=0.4
        report=normalize(raw,UID,'示例','自动',self.meta)
        self.assertEqual(report['score'],239)
        raw=fixture();raw['avatarId']=10000005;raw['skillDepotId']=504
        wind=normalize(raw,UID,'示例','自动',self.meta)
        raw['skillDepotId']=503;water=normalize(raw,UID,'示例','自动',self.meta)
        self.assertEqual(wind['weights']['mastery'],75);self.assertEqual(water['weights']['mastery'],0)
    def test_missing_equipment_not_full_score_unknown_role_not_scored(self):
        raw=fixture();raw['equipList']=raw['equipList'][1:];report=normalize(raw,UID,'示例','攻击双暴',self.meta)
        self.assertIsNone(report['artifacts'][0]);self.assertIsNone(report['score']);self.assertIsNone(report['effective'])
        raw['avatarId']=19999999;report=normalize(raw,UID,'示例','自动',self.meta);self.assertIsNone(report['score']);self.assertIn('尚无',report['notice'])
    def test_duplicate_substat_slot_nonfinite_and_invalid_uid_rejected(self):
        for mutator in (lambda r:r['equipList'].insert(0,copy.deepcopy(r['equipList'][0])),lambda r:r['equipList'][0]['flat']['reliquarySubstats'].append(r['equipList'][0]['flat']['reliquarySubstats'][0]),lambda r:r['fightPropMap'].__setitem__('20',float('nan'))):
            raw=fixture();mutator(raw)
            with self.assertRaises(PanelError):normalize(raw,UID,'示例','自动',self.meta)
        for uid in ('../123456789','000000000','12345678','123456789012',True):
            with self.assertRaises(PanelError):uid_check(uid)
    def test_ttl_cache_no_repeated_request_private_headers_or_unneeded_profile(self):
        session=Mock();session.get.return_value=Response({'uid':UID,'ttl':120,'playerInfo':{'nickname':'测试','signature':'omit-signature'},'owner':{'secret':'omit-owner'},'avatarInfoList':[fixture()]})
        service=PanelService(self.root,session);service.fetch(UID);self.assertTrue(service.fetch(UID)['cached']);session.get.assert_called_once()
        self.assertEqual(session.get.call_args.args[0],'https://enka.network/api/uid/'+UID);kwargs=session.get.call_args.kwargs
        self.assertFalse(kwargs['allow_redirects']);self.assertNotIn('Cookie',kwargs['headers']);self.assertNotIn('Authorization',kwargs['headers']);self.assertIn('GenshinAssistant',kwargs['headers']['User-Agent'])
        cached=service.path(UID).read_text('utf-8');self.assertNotIn('omit-',cached)
    def test_mismatched_uid_and_hidden_showcase_do_not_replace_prior_cache(self):
        session=Mock();service=PanelService(self.root,session)
        for data in ({'uid':'987654321','playerInfo':{},'avatarInfoList':[fixture()]},{'uid':UID,'playerInfo':{},'avatarInfoList':[]}):
            session.get.return_value=Response(data)
            with self.assertRaises(PanelError):service.fetch(UID)
            self.assertFalse(service.path(UID).exists())
    def test_network_limits_and_error_details_are_controlled(self):
        for status in (404,424,429,500,503,302):
            session=Mock();session.get.return_value=Response({'secret':'raw-error'},status)
            with self.assertRaises(PanelError) as error:public_json('https://enka.network/api/uid/'+UID+'/',10000,session)
            self.assertNotIn('raw-error',str(error.exception))
        session=Mock();session.get.return_value=Response({'large':'x'*300})
        with self.assertRaises(PanelError):public_json('https://enka.network/api/uid/'+UID+'/',100,session)
    def test_image_export_and_character_uid_separation(self):
        session=Mock();session.get.return_value=Response({'uid':UID,'ttl':120,'playerInfo':{'nickname':'示例'},'avatarInfoList':[fixture()]});service=PanelService(self.root,session);service.fetch(UID)
        report=service.report(UID,'10000002','攻击双暴',network=False)
        with Image.open(report['image']) as image:self.assertEqual(image.size,(1500,1140));self.assertEqual(image.format,'PNG')
        jpeg=service.qq_image(report['image'])
        with Image.open(io.BytesIO(jpeg)) as image:self.assertEqual(image.format,'JPEG')
        with self.assertRaises(PanelError):service.report('987654321','10000002')
        with self.assertRaises(PanelError):service.report(UID,'不存在')
    def test_icon_name_cannot_read_local_paths_or_arbitrary_hosts(self):
        cache=IconCache(self.root/'icons')
        with patch("genshin_assistant.features.panels.showcase.requests.get") as get:
            for name in ('../../secret','https://evil/a','UI_test/abc','file://D:/secret'):self.assertIsNone(cache.get(name))
            get.assert_not_called()

if __name__=='__main__':unittest.main()
