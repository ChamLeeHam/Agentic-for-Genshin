import unittest
from unittest.mock import Mock
from genshin_assistant.ai.rag.identity import confirmed_name,confirmed_game,genshin_source
from genshin_assistant.ai.rag.entities import CharacterResolver,spelling_candidate,name_hint,rewritten
from genshin_assistant.ai.rag.config import DEFAULTS


class IdentityTests(unittest.TestCase):
    def test_cross_game_navigation_does_not_establish_genshin_provenance(self):
        self.assertFalse(genshin_source({'title':'合成游戏的人物攻略','url':'https://example.org/other','content':'首页 原神 导航 原神 其他游戏'}))
        self.assertTrue(genshin_source({'title':'角色甲资料','url':'https://wiki.biligame.com/ys/角色甲'}))
        self.assertTrue(genshin_source({'title':'原神角色甲攻略','url':'https://example.org/guide'}))
    def test_game_scope_needs_a_verbatim_quote_with_game_and_person(self):
        sources=[{'id':'S1','title':'合成甲来自《合成游戏》','content':'公开原文。'}]
        data={'game_name':'合成游戏','source_id':'S1','quote':'合成甲来自《合成游戏》'}
        self.assertEqual(confirmed_game(data,sources,'合成甲')[0],'合成游戏')
        for changed in ({'game_name':'原神'},{'source_id':'S99'},{'quote':'合成乙来自《合成游戏》'}):
            with self.subTest(changed=changed),self.assertRaises(ValueError):confirmed_game({**data,**changed},sources,'合成甲')
    def test_spelling_candidates_are_generic_phonetics_and_ambiguity_is_not_guessed(self):
        self.assertEqual(spelling_candidate('合城甲',{'合成甲':'合成甲'}),'合成甲')
        self.assertIsNone(spelling_candidate('合城甲',{'合成甲':'合成甲','何成甲':'何成甲'}))
        self.assertIsNone(spelling_candidate('全新名字',{'合成甲':'合成甲'}))

    def test_name_confirmation_requires_original_quote_and_source(self):
        source={'id':'S1','title':'合成甲的培养攻略','content':'合成甲的公开玩法说明。'}
        data={'topic':'合成甲','source_id':'S1','quote':'合成甲的培养攻略','confidence':.95}
        self.assertEqual(confirmed_name(data,[source]),'合成甲')
        for change in ({'topic':'另一个角色'},{'quote':'合成甲的虚构引文'},{'source_id':'S99'},{'confidence':.5},{'confidence':True}):
            with self.subTest(change=change),self.assertRaises(ValueError):confirmed_name({**data,**change},[source])

    def test_primary_request_is_not_replaced_by_a_missing_teammate(self):
        store=Mock();store.known_topics.return_value={}
        result=CharacterResolver().resolve('刻晴怎么玩？我没有纳西妲。',DEFAULTS,Mock(),store,deadline=100,guard=lambda:None)
        self.assertEqual(result['topic'],'刻晴')
        result=CharacterResolver().resolve('那维莱特攻略',DEFAULTS,Mock(),store,deadline=100,guard=lambda:None)
        self.assertEqual(result['topic'],'那维莱特')
        result=CharacterResolver().resolve('幻象甲攻略，没有刻晴。',DEFAULTS,Mock(),store,deadline=100,guard=lambda:None)
        self.assertEqual(result['status'],'unknown_named');self.assertEqual(result['name_hint'],'幻象甲')
        self.assertIsNone(result.get('topic'))

    def test_gameplay_query_keeps_flow_and_weapon_restriction(self):
        self.assertIn('专武名称',rewritten('合成甲的专武叫什么？四星替代怎么选？','合成甲'))
        query=rewritten('刻晴怎么玩？主要打激化，只有四星武器。','刻晴')
        for term in ('刻晴','激化','四星','武器','圣遗物','配队'):self.assertIn(term,query)
        for text in ('合成甲怎么配队？','合成甲攻略，没有刻晴','原神 合成甲 武器呢'):
            self.assertEqual(name_hint(text),'合成甲')
    def test_unseen_names_are_kept_for_natural_training_and_game_scoped_requests(self):
        store=Mock();store.known_topics.return_value={};store.resolve_name_hint.return_value=None
        for question in ('合成甲怎么养？想知道武器和配队。','合成甲在原神怎么配队？',
                         '合成甲适合什么队伍？','合成甲怎么玩？零命怎么选？'):
            with self.subTest(question=question):
                self.assertEqual(name_hint(question),'合成甲')
                result=CharacterResolver().resolve(question,DEFAULTS,Mock(),store,deadline=100,guard=lambda:None)
                self.assertEqual(result['status'],'unknown_named')
                self.assertEqual(result['name_hint'],'合成甲')
                self.assertIn('合成甲',result['query'])


if __name__=='__main__':unittest.main()
