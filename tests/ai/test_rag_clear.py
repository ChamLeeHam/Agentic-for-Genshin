"""Clearing persistent guides must also invalidate delayed background updates."""
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock

from genshin_assistant.ai.client import LLMClient
from genshin_assistant.ai.rag.service import KnowledgeBase
from tests.fixtures.postgres import POSTGRES_CONFIGURED
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
from genshin_assistant.ai.rag.store import space_name
from tests.ai.test_rag import RAG, chunk


@unittest.skipUnless(POSTGRES_CONFIGURED,'Configure PostgreSQL/pgvector for storage tests')
class ClearKnowledgeTests(unittest.TestCase):
    def test_clear_all_spaces_and_identities_persists_but_preserves_other_data(self):
        with tempfile.TemporaryDirectory() as directory:
            store=PostgreSQLGuides(Path(directory)/'postgres')
            model=Path(directory)/'embedding'/'model.onnx'
            model.parent.mkdir();model.write_bytes(b'model fixture')
            try:
                store.upsert(RAG,[chunk()],[[1.,0.]])
                other={**RAG,'model':'another-model'}
                store.upsert(other,[chunk()],[[1.,0.]])
                store.client.get_or_create_collection(space_name(RAG)+'_entities',embedding_function=None).upsert(
                    ids=['identity'],embeddings=[[1.,0.]],documents=['learned identity'])
                store.client.get_or_create_collection('unrelated',embedding_function=None)
                self.assertTrue(store.known_topics(RAG))
                self.assertEqual(store.clear(),{'deleted_collections':3,'deleted_chunks':3})
                self.assertEqual(store.known_topics(RAG),{})
                self.assertFalse(store.has_guides(RAG))
                self.assertEqual(store.query(other,[1.,0.]),[])
                self.assertEqual(model.read_bytes(),b'model fixture')
                self.assertIn('unrelated',[c.name for c in store.client.list_collections()])
                self.assertEqual(store.clear()['deleted_chunks'],0)
            finally:store.close()
            reopened=PostgreSQLGuides(Path(directory)/'postgres')
            try:self.assertFalse(reopened.has_guides(RAG))
            finally:reopened.close()

    def test_inflight_queued_and_deferred_updates_cancel_then_new_writes_work(self):
        with tempfile.TemporaryDirectory() as directory:
            knowledge=KnowledgeBase(directory);writer=knowledge.writer
            entered=threading.Event();release=threading.Event()
            slow=Mock()
            def embed(*args,**kwargs):
                entered.set();release.wait(5);return [[1.,0.]]
            slow.embed.side_effect=embed
            fast=Mock();fast.embed.return_value=[[1.,0.]]
            generation=writer.revision()
            try:
                writer.submit(RAG,[chunk()],slow)
                self.assertTrue(entered.wait(2))
                writer.submit(RAG,[chunk('queued old guide')],fast)
                knowledge.query_vectors['fixture']=[1.,0.]
                knowledge.clear()
                self.assertEqual(knowledge.query_vectors,{})
                self.assertEqual(writer.submit(RAG,[chunk()],fast,generation=generation),'cancelled')
                release.set();writer.jobs.join()
                fast.embed.assert_not_called()
                self.assertFalse(knowledge.store.has_guides(RAG))
                self.assertEqual(writer.snapshot()['status'],'cleared')
                self.assertEqual(writer.snapshot()['failed_updates'],0)
                self.assertEqual(writer.submit(RAG,[chunk()],fast),'queued')
                writer.jobs.join()
                self.assertFalse(knowledge.store.has_guides(RAG))
                candidates=knowledge.store.collection(RAG).get(where={'review_status':'pending'})
                self.assertEqual(len(candidates['ids']),1)
            finally:release.set();writer.close();knowledge.store.close()

    def test_client_clear_preserves_configuration_and_disabled_rag_can_be_cleared(self):
        with tempfile.TemporaryDirectory() as directory:
            client=LLMClient(directory)
            try:
                original=client.snapshot()
                client.knowledge.store.upsert(RAG,[chunk()],[[1.,0.]])
                self.assertEqual(client.rag_clear()['deleted_chunks'],1)
                self.assertEqual(client.snapshot(),original)
                self.assertFalse(client.knowledge.store.has_guides(RAG))
            finally:client.close()
