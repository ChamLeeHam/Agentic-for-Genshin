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
        answer,chunks,status=parse_evidence('PRIVATE personalised answer [S1]',source_paragraphs([SOURCE]),'角色甲',())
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


if __name__=='__main__':unittest.main()
