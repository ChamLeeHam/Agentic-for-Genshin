"""Input savings without shorter answers or loss of source qualifications."""
import unittest
from genshin_assistant.ai.rag.context import answer_messages,compact_evidence,source_references,requested_rarity_headings
from genshin_assistant.ai.rag.service import eligible,contextual_question
from genshin_assistant.ai.rag.entities import name_hint,rewritten,team_partners


def user(text):return {'role':'user','content':text}


class ContextTests(unittest.TestCase):
    def test_source_labels_are_scoped_and_paragraph_labels_do_not_invent_urls(self):
        sources=[{'id':'S1'},{'id':'S2'}]
        text=source_references('甲[S1, 3]乙[S1, S2]丙[S2-4]丁[S99]戊[C2, 3]',sources)
        self.assertEqual(text,'甲[S1]乙[S1][S2]丙[S2]丁戊')
    def test_unrequested_rarity_heading_cannot_override_item_data_in_a_mixed_list(self):
        text='**四星实用替代**\n合成法器甲：这是三星武器。'
        self.assertEqual(requested_rarity_headings(text,'没有专武怎么选？'),'**实用替代**\n合成法器甲：这是三星武器。')
        self.assertEqual(requested_rarity_headings(text,'只考虑四星武器'),text)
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
    def test_conditional_omission_does_not_replace_target_with_excluded_teammate(self):
        for question in ('如果不带钟离，循环和充能要怎么改？','假如不用钟离，怎么安排？','要是我没有钟离呢？'):
            text=contextual_question([user('甘雨融化流怎么玩？'),user(question)])
            self.assertEqual(name_hint(text),'甘雨')
            self.assertIn('融化',text)
            query=rewritten(text,'甘雨')
            self.assertIn('甘雨',query);self.assertIn('钟离',query)
    def test_unknown_named_gear_and_team_requests_cannot_bypass_rag(self):
        for question in ('合成甲配装和循环该怎么安排？','合成甲适合什么队伍？','合成甲怎么养？',
                         '合成甲没有专武，武器怎么选？','我有合成甲，没专武该带什么？'):
            self.assertTrue(eligible([user(question)]),question)
    def test_resolved_task_only_keeps_constraints_not_old_questions_or_source_maps(self):
        messages=[user('合成甲攻略，我只有四星武器，预算有限。'),
                  {'role':'assistant','content':'旧攻略 [S1]'},user('合成乙呢？能和她一队吗？'),
                  {'role':'assistant','content':'旧配队 [S1]'},user('武器呢？')]
        rows=answer_messages(messages,explicit_target=True,current_question='原神 合成乙 武器呢？')
        self.assertEqual(rows[-1]['content'],'原神 合成乙 武器呢？')
        self.assertIn('我只有四星武器',rows[0]['content'])
        self.assertIn('预算有限',rows[0]['content'])
        self.assertNotIn('能和她一队吗',str(rows));self.assertNotIn('[S1]',str(rows))
    def test_references_to_previous_answer_keep_choices_but_not_stale_source_ids(self):
        rows=answer_messages([user('合成甲攻略'),{'role':'assistant','content':'第一种选项。第二种选项。[S1]\n\n参考来源：\n[S1] 旧来源\nhttps://example.org/old'},user('上面第二种有什么条件？')],explicit_target=True)
        self.assertIn('第二种选项',rows[1]['content'])
        self.assertNotIn('[S1]',rows[1]['content']);self.assertNotIn('https://example.org/old',rows[1]['content'])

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
