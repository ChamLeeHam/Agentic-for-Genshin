"""Foreground evidence reuse must preserve public facts, never cached chat text."""
import json,unittest
from unittest.mock import patch
from genshin_assistant.ai.rag.evidence import source_paragraphs,parse_evidence,OPEN,CLOSE
from genshin_assistant.ai.rag.preview import AnswerPreview

TEXT='The item grants 20% damage only while a shield is active. Without a shield, this bonus does not apply. This exception must remain in the reusable evidence.'
SOURCE={'id':'S1','title':'Public guide','url':'https://example.com/en/character/fictionalone','content':TEXT}


class EvidenceTests(unittest.TestCase):
    def content(self,**extra):
        row={'topic':'角色甲','section':'武器','source_id':'S1','paragraph_ids':[1],**extra}
        return 'PRIVATE personal answer [S1]\n'+OPEN+json.dumps({'evidence':[row]},ensure_ascii=False)+CLOSE
    def test_only_source_text_is_saved_and_conditions_survive(self):
        answer,chunks,status=parse_evidence(self.content(),source_paragraphs([SOURCE]),'角色甲',())
        self.assertEqual(status,'validated');self.assertIn('PRIVATE',answer)
        self.assertEqual(chunks[0].text.split('\n',1)[1],TEXT)
        self.assertEqual(chunks[0].content_kind,'source');self.assertNotIn('PRIVATE',chunks[0].text)
    def test_forged_text_invalid_refs_and_wrong_topic_cannot_enter_corpus(self):
        for change in ({'text':'Invented item grants 999%'},{'paragraph_ids':[999]},{'source_id':'other'},{'topic':'其他角色'}):
            with self.subTest(change=change):
                answer,chunks,status=parse_evidence(self.content(**change),source_paragraphs([SOURCE]),'角色甲',())
                self.assertEqual(chunks,[]);self.assertEqual(status,'invalid_index');self.assertIn('personal answer',answer)
    def test_missing_and_incomplete_index_keep_answer(self):
        for value in ('Answer', 'Answer'+OPEN+'{"evidence":'):
            answer,chunks,status=parse_evidence(value,source_paragraphs([SOURCE]),'角色甲',())
            self.assertEqual(answer,'Answer');self.assertEqual(chunks,[])
    def test_partial_opening_tag_is_hidden_and_never_cached(self):
        for size in range(5,len(OPEN)):
            with self.subTest(size=size):
                answer,chunks,status=parse_evidence('Answer [S1]\n'+OPEN[:size],source_paragraphs([SOURCE]),'角色甲',(),finished=False)
                self.assertEqual(answer,'Answer [S1]');self.assertEqual(chunks,[])
                self.assertEqual(status,'incomplete_index')
    def test_missing_optional_index_uses_cited_public_source_without_answer_text(self):
        answer,chunks,status=parse_evidence('PRIVATE personalised answer [S1]',source_paragraphs([SOURCE]),'角色甲',(),allow_source_fallback=True)
        self.assertEqual(status,'cited_source_fallback');self.assertNotIn('PRIVATE',chunks[0].text)
        self.assertIn(TEXT,chunks[0].text)
    def test_one_invalid_reference_does_not_discard_valid_evidence(self):
        data={'evidence':[{'section':'武器','source_id':'S1','paragraph_ids':[1]},
                          {'section':'配队','source_id':'S1','paragraph_ids':[999]}]}
        _,chunks,status=parse_evidence('Answer'+OPEN+json.dumps(data)+CLOSE,source_paragraphs([SOURCE]),'角色甲',())
        self.assertEqual(status,'validated_partial');self.assertEqual(len(chunks),1)
    def test_preview_hides_machine_index_and_partial_secret_across_chunks(self):
        events=[];secret='secret-with-many-characters'
        with patch('genshin_assistant.ai.rag.preview.time.perf_counter',side_effect=[1.,1.2,1.4,1.6]):
            preview=AnswerPreview(events.append,[secret])
            preview.publish('Public answer '*8+secret[:12])
            preview.publish('Public answer '*8+secret+OPEN[:7])
            preview.publish('Public answer '*8+secret+OPEN+'{"evidence":[]}'+CLOSE)
        self.assertTrue(events)
        for event in events:
            self.assertNotIn(secret[:12],event['text']);self.assertNotIn('<rag_',event['text'])
    def test_public_paragraphs_preserve_long_mixed_text(self):
        text=('中文 condition: only while active.\n'*200)
        payload=source_paragraphs([{**SOURCE,'content':text}])
        paragraphs=payload[0]['paragraphs']
        self.assertEqual(''.join(paragraphs.values()),text)
        self.assertLessEqual(max(map(len,paragraphs.values())),900)
    def test_unreleased_marker_never_caches_story_as_gameplay(self):
        data={'gameplay_available':False,'evidence':[{'section':'机制','source_id':'S1','paragraph_ids':[1]}]}
        text,chunks,status=parse_evidence('尚无已实装玩法。'+OPEN+json.dumps(data)+CLOSE,source_paragraphs([SOURCE]),'角色甲',())
        self.assertEqual(text,'尚无已实装玩法。');self.assertEqual(chunks,[]);self.assertEqual(status,'no_gameplay')
    def test_missing_index_fallback_keeps_source_facets_and_paragraph_citations(self):
        source={**SOURCE,'content':'武器、圣遗物和配队的公开玩法说明。'+TEXT}
        _,chunks,status=parse_evidence('回答 [S1-2]',source_paragraphs([source]),'角色甲',(),allow_source_fallback=True)
        self.assertEqual(status,'cited_source_fallback')
        self.assertEqual({c.section for c in chunks},{'武器','圣遗物','配队'})
    def test_declined_team_answer_without_index_never_uses_citation_fallback(self):
        text='无法给出「最强配队」。资料只提供剧情身份，尚无己方可用角色的技能依据。[S1]'
        _,chunks,status=parse_evidence(text,source_paragraphs([SOURCE]),'角色甲',(),allow_source_fallback=True)
        self.assertEqual(chunks,[]);self.assertEqual(status,'no_gameplay')
        _,chunks,status=parse_evidence('可以讲述其剧情身份。[S1]',source_paragraphs([SOURCE]),'未知角色',())
        self.assertEqual(chunks,[]);self.assertEqual(status,'missing_index')


if __name__=='__main__':unittest.main()
