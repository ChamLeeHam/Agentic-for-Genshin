"""Regressions observed with real text APIs; no production answer-key mappings."""
import unittest
from genshin_assistant.ai.rag.service import contextual_question
from genshin_assistant.ai.rag.public import fact_question,fact_request
from genshin_assistant.ai.rag.entities import name_hint,rewritten,CharacterResolver
from genshin_assistant.ai.rag.source_policy import needs_text_search,merge_text_sources,missing_comparison_targets,merge_comparison_sources
from genshin_assistant.ai.rag.evidence import source_paragraphs


def users(*questions):return [{'role':'user','content':q} for q in questions]


class LiveTextRegressionTests(unittest.TestCase):
    def test_pronoun_keeps_new_named_subject_and_known_partner(self):
        history=users('丝柯克怎么养？零命无专武。','沃雅妮莎呢？','她能和丝柯克同队吗？')
        self.assertEqual(contextual_question(history),'沃雅妮莎能和丝柯克同队吗？')
        self.assertEqual(name_hint(contextual_question(history)),'沃雅妮莎')
    def test_two_character_comparison_uses_user_names_and_preserves_latest_constraint(self):
        history=users('丝柯克怎么养？','沃雅妮莎呢？','她能和丝柯克同队吗？','这两个人我只能抽一个，怎么选？')
        resolved=contextual_question(history)
        self.assertIn('丝柯克',resolved);self.assertIn('沃雅妮莎',resolved);self.assertIn('只能抽一个',resolved)
        entity=CharacterResolver().resolve(resolved,{},None,None,deadline=0,guard=lambda:None)
        self.assertEqual(entity['status'],'multiple')
        self.assertEqual(entity['topics'],['丝柯克','沃雅妮莎'])
        self.assertIn('沃雅妮莎',entity['query'])
    def test_ai_invented_name_cannot_supply_followup_subject(self):
        history=[*users('你好'),{'role':'assistant','content':'角色甲可以与丝柯克同队。'},*users('她能和丝柯克同队吗？')]
        self.assertNotIn('角色甲',contextual_question(history))
    def test_typo_hint_does_not_swallow_constellation_or_equipment_condition(self):
        self.assertEqual(name_hint('芙宁那零命怎么配队？'),'芙宁那')
        self.assertEqual(name_hint('斯苛刻能用四星武器吗？'),'斯苛刻')
        self.assertEqual(name_hint('星禾现在怎么养？'),'星禾')
    def test_current_environment_qualifier_survives_query_rewrite(self):
        self.assertIn('当前版本',rewritten('刻晴现在怎么养？','刻晴'))
        self.assertNotIn('当前版本',rewritten('刻晴6.0版本攻略','刻晴'))
    def test_story_pronoun_researches_motive_instead_of_recalling_ai_answer(self):
        resolved=fact_question(users('若娜瓦是谁？她在剧情里起什么作用？','她为什么这么做？'))
        request=fact_request(resolved)
        self.assertEqual((request['topic'],request['facet']),('若娜瓦','剧情：动机'))
        resolved=fact_question(users('若娜瓦是谁？','安娜斯塔夏呢？她的身份和目的是什么？'))
        self.assertEqual(fact_request(resolved)['topic'],'安娜斯塔夏')
        self.assertEqual(fact_question(users('若娜瓦是谁？','换个话题','她为什么这么做？')),'她为什么这么做？')
    def test_video_directories_trigger_bounded_text_recovery_without_losing_text(self):
        rows=[{'url':'https://www.bilibili.com/video/'+str(i),'content':'视频目录'} for i in range(3)]
        text={'url':'https://example.org/text','content':'条件与例外'}
        self.assertTrue(needs_text_search([*rows,text]))
        merged=merge_text_sources([*rows,text],[{'url':'https://example.org/second','content':'另一段原文'}])
        self.assertEqual(merged[0]['content'],'条件与例外')
        self.assertEqual(merged[1]['content'],'另一段原文')
        self.assertLessEqual(len(merged),5)
        self.assertFalse(needs_text_search([text]))
    def test_comparison_requires_each_role_in_a_text_source_title(self):
        rows=[{'url':'https://example.org/'+str(i),'title':'沃雅妮莎攻略','content':'提到丝柯克同队'} for i in range(5)]
        self.assertEqual(missing_comparison_targets(rows,['丝柯克','沃雅妮莎']),['丝柯克'])
        extra={'url':'https://example.org/skirk','title':'丝柯克抽取建议','content':'其自身条件'}
        merged=merge_comparison_sources(rows,[extra],['丝柯克','沃雅妮莎'])
        self.assertEqual(missing_comparison_targets(merged,['丝柯克','沃雅妮莎']),[])
        self.assertEqual(len(merged),5)

    def test_source_version_claim_is_preserved_without_certifying_applicability(self):
        payload=source_paragraphs([{'id':'S1','title':'【V7.1】合成攻略','url':'https://example.org/source','content':'原文'}])
        self.assertEqual(payload[0]['source_declared_versions'],['7.1'])
        self.assertNotIn('game_version_from',payload[0])
