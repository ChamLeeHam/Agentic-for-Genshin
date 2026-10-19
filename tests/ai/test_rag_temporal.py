"""Version applicability is independent of a newly downloaded snapshot."""
import time,unittest
from unittest.mock import Mock
from genshin_assistant.ai.rag.temporal import matches_version,review_reason,source_rank
from genshin_assistant.ai.rag.store import GuideChunk,GuideStore
from genshin_assistant.ai.rag.context import compact_evidence
from tests.ai.test_rag import RAG


class TemporalPolicyTests(unittest.TestCase):
    def setUp(self):
        self.now=int(time.time())
        self.row=GuideChunk('条件原文','来源','https://example.org/guide',self.now,'角色甲','配队',
            applicable_version='6.0',game_version_from='6.0',game_version_to='6.1',verified_at=self.now-60,
            release_status='released',dependencies='["装备甲","队友乙"]').__dict__
    def reason(self,row=None,metadata=None,target='6.0',**kwargs):
        return review_reason(row or self.row,metadata or {},target,self.now,180,**kwargs)
    def test_numeric_closed_version_ranges_and_unknown(self):
        self.assertTrue(matches_version(self.row,'6.1'))
        self.assertFalse(matches_version(self.row,'6.2'))
        self.assertFalse(matches_version({},'6.0'))
        self.assertFalse(matches_version({'game_version_from':'6.0'},'6.1'))
        self.assertTrue(matches_version({'game_version_from':'6.9','game_version_to':'6.10'},'6.10'))
    def test_fetching_old_article_does_not_renew_review_or_rank(self):
        old={**self.row,'verified_at':self.now-43*86400,'source_updated_at':self.now-100*86400}
        self.assertEqual(self.reason(old),'review_expired')
        refreshed={**old,'fetched_at':self.now+1}
        self.assertEqual(source_rank(old),source_rank(refreshed))
        self.assertEqual(self.reason({**old,'verified_at':0}),'review_expired')
    def test_environment_and_stable_mechanics_have_separate_windows(self):
        old={**self.row,'verified_at':self.now-50*86400}
        self.assertEqual(self.reason(old),'review_expired')
        self.assertEqual(self.reason({**old,'update_policy':'stable_mechanics'}),'')
        self.assertEqual(self.reason({**old,'verified_at':self.now-181*86400,'update_policy':'stable_mechanics'}),'review_expired')
    def test_events_review_related_entities_and_dependencies_but_preserve_history(self):
        for kind in ('equipment_added','teammate_added','mechanics_changed'):
            event={'game_version':'6.1','kind':kind,'entities':['装备甲'],'recorded_at':self.now-30}
            metadata={'version_events':[event]}
            self.assertEqual(self.reason(metadata=metadata,target='6.1'),'change_requires_review')
            self.assertEqual(self.reason(metadata=metadata,target='6.0'),'')
            self.assertEqual(self.reason({**self.row,'verified_at':self.now},metadata,'6.1'),'')
            stable={**self.row,'update_policy':'stable_mechanics'}
            self.assertEqual(self.reason(stable,metadata,'6.1'),'change_requires_review' if kind=='mechanics_changed' else '')
    def test_historical_version_keeps_snapshot_after_review_window(self):
        old={**self.row,'verified_at':self.now-200*86400}
        self.assertEqual(self.reason(old,historical=True),'')
        self.assertEqual(self.reason(old,target='6.2',historical=True),'version_unknown_or_mismatch')
    def test_unknown_and_unreleased_cannot_be_used_as_current_verified_gameplay(self):
        self.assertEqual(self.reason({**self.row,'applicable_version':'','game_version_from':'','game_version_to':''}),'version_unknown_or_mismatch')
        self.assertEqual(self.reason({**self.row,'release_status':'speculative'}),'not_released')
        self.assertEqual(self.reason({**self.row,'verified_at':self.now+60}),'invalid_verification')
    def test_compaction_keeps_different_versions_and_verifications_separate(self):
        row={'source_id':'S1','sections':['配队'],'text':'原文条件','fetched_at':self.now,'applicable_version':'6.0'}
        self.assertEqual(len(compact_evidence([row,{**row,'applicable_version':'6.1'}])),2)
        self.assertEqual(len(compact_evidence([row,{**row,'verified_at':self.now}])),2)


class TemporalRetrievalTests(unittest.TestCase):
    def setUp(self):
        self.collection=Mock();self.collection.metadata={'baseline':{'release_id':'new','game_version':'6.1'},
            'releases':{'old':{'release_id':'old','game_version':'6.0'},'new':{'release_id':'new','game_version':'6.1'}}}
        self.collection.count.return_value=3
        self.store=GuideStore('/tmp/temporal-tests');self.store.collection=Mock(return_value=self.collection)
    def test_historical_read_filter_includes_retained_releases_without_age_gate(self):
        where=self.store._read_filter({**RAG,'_requested_versions':['6.0']})
        self.assertNotIn('fetched_at',str(where));self.assertIn('old',str(where))
        self.assertNotIn('old',str(self.store._read_filter(RAG)))
    def test_current_retrieval_filters_before_ranking_and_fetch_has_no_preference(self):
        now=int(time.time())
        rows=[{'url':'https://example.org/'+str(i),'section':'配队','topic':'角色甲','fetched_at':now-i,
               'applicable_version':v,'verified_at':now-age,'review_status':'stable','release_id':'new'}
              for i,(v,age) in enumerate((('6.0',0),('6.1',90),('6.1',60)))]
        self.collection.query.return_value={'documents':[['旧版本','较旧核验','较新核验']], 'metadatas':[rows], 'distances':[[0.,0.,0.]]}
        hits=self.store.query(RAG,[1.,0.])
        self.assertEqual([h['text'] for h in hits],['较新核验','较旧核验'])
