"""Input savings without shorter answers or loss of source qualifications."""
import unittest
from genshin_assistant.ai.rag.context import answer_messages,compact_evidence
from genshin_assistant.ai.rag.service import eligible,contextual_question
from genshin_assistant.ai.rag.entities import name_hint,rewritten,team_partners


def user(text):return {'role':'user','content':text}


class ContextTests(unittest.TestCase):
    def test_compound_name_followup_keeps_relation_and_searches_both_characters(self):
        for current in ('沃雅妮莎呢？能一队吗？','沃亚妮莎呢?能一队吗?',
                        '沃雅妮莎呢，能一队吗？','沃雅妮莎呢？可以同队吗？'):
            messages=[user('丝柯克攻略'),{'role':'assistant','content':'模型提到了甘雨和莫娜'},user(current)]
            question=contextual_question(messages)
            self.assertTrue(eligible(messages),current)
            self.assertEqual(name_hint(question),current.split('呢')[0])
            self.assertEqual(team_partners(question,name_hint(question)),['丝柯克'])
            query=rewritten(question,name_hint(question))
            self.assertIn('丝柯克',query);self.assertIn(name_hint(question),query);self.assertIn('配队',query)
            self.assertNotIn('甘雨',query);self.assertNotIn('莫娜',query)
            self.assertIn(current.split('呢')[1].lstrip('，,？?'),question)

    def test_explicit_teammate_wins_over_previous_topic(self):
        question=contextual_question([user('丝柯克攻略'),user('沃雅妮莎呢？能和甘雨一队吗？')])
        self.assertEqual(team_partners(question,'沃雅妮莎'),['甘雨'])
        self.assertNotIn('丝柯克',rewritten(question,'沃雅妮莎'))
        next_question=contextual_question([user('丝柯克攻略'),user('沃雅妮莎呢？能一队吗？'),user('武器呢')])
        self.assertEqual(name_hint(next_question),'沃雅妮莎')

    def test_unknown_character_followup_enters_rag_without_inheriting_old_name(self):
        messages=[user('丝柯克攻略'),{'role':'assistant','content':'模型误写了另一个角色的名字'},user('沃亚妮莎呢')]
        self.assertTrue(eligible(messages))
        self.assertEqual(contextual_question(messages),'沃亚妮莎攻略')
        self.assertEqual(name_hint(contextual_question(messages)),'沃亚妮莎')
        self.assertFalse(eligible([user('讲个笑话'),user('沃亚妮莎呢')]))
        self.assertFalse(eligible([user('丝柯克攻略'),user('讲个笑话')]))

    def test_facet_followup_keeps_user_named_target(self):
        for question in ('武器呢','圣遗物呢','配队呢'):
            messages=[user('丝柯克攻略'),{'role':'assistant','content':'提到了队友莫娜'},user(question)]
            self.assertEqual(contextual_question(messages),'原神 丝柯克 '+question)
        self.assertIsNone(name_hint('武器呢'))
        self.assertEqual(contextual_question([user('莫娜攻略'),user('丝柯克呢')]),'丝柯克攻略')
        self.assertEqual(contextual_question([user('丝柯克攻略'),user('沃亚妮莎呢'),user('武器呢')]),'原神 沃亚妮莎 武器呢')
        self.assertEqual(contextual_question([user('丝柯克攻略'),user('沃亚妮莎呢'),user('武器呢'),user('圣遗物呢')]),'原神 沃亚妮莎 圣遗物呢')

    def test_explicit_new_target_omits_generated_history_but_keeps_user_constraints(self):
        messages=[user('我只有四星武器，预算有限'),{'role':'assistant','content':'旧攻略'*2000},user('丝柯克攻略')]
        compact=answer_messages(messages,explicit_target=True)
        self.assertEqual(compact,[messages[0],messages[2]])
        self.assertEqual(answer_messages(messages),messages)
        messages[-1]=user('丝柯克和上面第二个方案相比呢')
        self.assertEqual(answer_messages(messages,explicit_target=True),messages)
    def test_missing_teammate_followup_inherits_target_and_flow(self):
        text=contextual_question([user('刻晴怎么玩？主要打激化。'),user('我没有纳西妲，能用草主吗？')])
        self.assertTrue(text.startswith('刻晴攻略，'))
        self.assertIn('激化',text);self.assertIn('我没有纳西妲',text)
        text=contextual_question([user('甘雨怎么玩？想打融化队。'),user('那四星武器怎么选？')])
        self.assertIn('甘雨',text);self.assertIn('融化',text);self.assertIn('四星武器',text)

    def test_overlap_merges_only_same_source_with_both_passages_intact(self):
        shared='仅限护盾生效；无盾不获得增益。'
        first='首选武器甲。\n'+shared
        second=shared+'\n队伍中需要护盾角色。'
        rows=[{'source_id':'S1','sections':['武器'],'text':first,'fetched_at':20},
              {'source_id':'S1','sections':['配队'],'text':second,'fetched_at':10},
              {'source_id':'S2','sections':['武器'],'text':'另一来源：无盾时也生效。','fetched_at':30}]
        result=compact_evidence(rows)
        self.assertEqual(len(result),2)
        self.assertIn(first,result[0]['text']);self.assertIn(second,result[0]['text'])
        self.assertEqual(result[0]['text'].count(shared),1)
        self.assertEqual(result[0]['sections'],['武器','配队'])
        self.assertEqual(result[0]['fetched_at'],10)
        self.assertEqual(result[1],rows[2])
        self.assertEqual(rows[0]['text'],first)

    def test_internal_repetitions_and_distinct_sources_keep_their_order(self):
        rows=[{'source_id':source,'sections':['操作'],'text':'普攻\n闪避\n普攻','fetched_at':1} for source in ('S1','S2')]
        result=compact_evidence(rows)
        self.assertEqual(result,rows)


if __name__=='__main__':unittest.main()
