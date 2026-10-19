"""Public equipment facts are bounded, cached, and never inferred from roles."""
import json,tempfile,time,unittest
from pathlib import Path
from unittest.mock import patch
from genshin_assistant.tools.providers.equipment_reference import EquipmentReferences,rarity_conflicts


class EquipmentReferenceTests(unittest.TestCase):
    def test_reference_rarity_flags_a_conflicting_source_group_without_rewriting_source(self):
        source={'url':'https://example.org/guide','content':'其他五星\n合成法器乙\n四星武器\n合成法器甲\n八、圣遗物推荐\n合成套装甲'}
        original=dict(source)
        self.assertEqual(rarity_conflicts([source],{'合成法器甲'},3),[{'来源':source['url'],'来源分组星级':4,'数据星级':3}])
        self.assertEqual(source,original)
        self.assertEqual(rarity_conflicts([source],{'合成套装甲'},3),[])
        traditional={'content':'四星武器\n四星則可以選：\n合成法器甲'}
        self.assertEqual(rarity_conflicts([traditional],{'合成法器甲'},3)[0]['来源分组星级'],4)
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.reference=EquipmentReferences(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def data(self,folder,query,language,deadline,guard):
        if query=='names':return ['合成法器甲'] if folder=='weapons' else ['合成套装甲']
        if folder=='weapons':return {'id':1,'name':'合成法器甲','rarity':3,'weaponText':'法器','r1':{'description':'切换后给队友提供增益。'},'story':'不应进入参考缓存的长故事。'}
        return {'id':2,'name':'合成套装甲','effect2Pc':'提升技能伤害。','effect4Pc':'在后台进一步提升技能伤害。'}
    def sources(self,reference=None,network=True):
        return (reference or self.reference).sources('公开攻略提到合成法器甲和合成套装甲。',('武器','圣遗物'),deadline=time.monotonic()+7,guard=lambda:None,allow_network=network)
    def test_weapon_secondary_stat_is_separate_from_passive_hp_bonus(self):
        original=self.data
        def with_stat(*args):
            value=original(*args)
            if args[0]=='weapons' and args[1]!='names':
                value={**value,'mainStatText':'暴击率','r1':{'description':'生命值提升20%。'}}
            return value
        with patch.object(self.reference,'_fetch',side_effect=with_stat):rows=self.sources()
        weapon=next(row for row in rows if '武器' in row['content'])
        self.assertIn('"副属性": "暴击率"',weapon['content'])
        self.assertIn('生命值提升20%',weapon['content'])
        reopened=EquipmentReferences(self.tmp.name)
        self.assertIn('"副属性": "暴击率"',self.sources(reopened,network=False)[0]['content'])

    def test_structured_facts_survive_reopen_without_network_or_narrative(self):
        with patch.object(self.reference,'_fetch',side_effect=self.data):rows=self.sources()
        self.assertEqual(len(rows),2)
        self.assertIn('"星级": 3',rows[0]['content']);self.assertIn('四件套效果',rows[1]['content'])
        self.assertNotIn('长故事',Path(self.reference.path).read_text())
        reopened=EquipmentReferences(self.tmp.name)
        with patch.object(reopened,'_fetch') as fetch:
            self.assertEqual(self.sources(reopened,network=False),rows);fetch.assert_not_called()
    def test_offline_missing_or_expired_data_never_makes_a_request(self):
        with patch.object(self.reference,'_fetch') as fetch:
            self.assertEqual(self.sources(network=False),[]);fetch.assert_not_called()
        with patch.object(self.reference,'_fetch',side_effect=self.data):self.sources()
        for value in self.reference.cache.values():value['stamp']=int(time.time())-181*86400
        with patch.object(self.reference,'_fetch') as fetch:
            self.assertEqual(self.sources(network=False),[]);fetch.assert_not_called()
    def test_unknown_names_do_not_autocomplete_or_send_a_private_question(self):
        with patch.object(self.reference,'_fetch',side_effect=self.data) as fetch:
            rows=self.reference.sources('未收录的名字 PRIVATE 不应成为查询。',('武器',),deadline=time.monotonic()+7,guard=lambda:None,allow_network=True)
        self.assertEqual(rows,[])
        self.assertTrue(all(call.args[1]=='names' for call in fetch.call_args_list))
    def test_malformed_records_cannot_become_reference_evidence(self):
        def invalid(*args):
            if args[1]=='names':return ['合成法器甲']
            return {'id':1,'name':'合成法器甲','rarity':True,'r1':'invalid'}
        with patch.object(self.reference,'_fetch',side_effect=invalid):self.assertEqual(self.sources(),[])
    def test_cancelled_request_is_not_hidden_by_optional_data_enrichment(self):
        def cancelled():raise RuntimeError('cancelled fixture')
        with self.assertRaisesRegex(RuntimeError,'cancelled'):
            self.reference.sources('合成法器甲',('武器',),deadline=time.monotonic()+7,guard=cancelled,allow_network=False)
    def test_clear_removes_disk_cache_and_invalidates_inflight_public_data(self):
        with patch.object(self.reference,'_fetch',side_effect=self.data):self.sources()
        self.assertTrue(self.reference.path.exists())
        self.assertEqual(self.reference.clear(),2)
        self.assertFalse(self.reference.path.exists())
        def clear_during_fetch(*args):
            self.reference.clear();return self.data(*args)
        with patch.object(self.reference,'_fetch',side_effect=clear_during_fetch):self.assertEqual(self.sources(),[])
        self.assertEqual(self.reference.cache,{})
        self.assertFalse(self.reference.path.exists())
