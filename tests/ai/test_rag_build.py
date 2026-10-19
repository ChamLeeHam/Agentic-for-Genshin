"""Formal corpus gates, pending isolation and atomic pgvector activation."""
import copy,hashlib,json,subprocess,tempfile,time,unittest,threading,sys
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock,patch
from genshin_assistant.ai.rag.build import BaseBuilder,corpus_status,validate_manifest,digest,load_plan,template
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
from genshin_assistant.ai.rag.store import LazyWriter
from tests.fixtures.rag_base import corpus_fixture,save_manifest,approve_required
from tests.fixtures.postgres import POSTGRES_CONFIGURED
from tests.ai.test_rag import RAG,chunk
import tests.ai.test_rag as rag
from tests.paths import REPO_ROOT


class BuildValidationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=REPO_ROOT/'tmp');self.root=Path(self.temp.name)
        self.path,self.plan,self.manifest=corpus_fixture(self.root)
    def tearDown(self):self.temp.cleanup()
    def check(self):
        save_manifest(self.path,self.manifest)
        return validate_manifest(self.path,self.plan)
    def test_complete_coverage_requires_typical_role_and_deterministic_sample_reviews(self):
        checked=self.check();self.assertTrue(checked.report['valid']);self.assertEqual(checked.report['covered_cells'],12)
        self.assertEqual(sum(i['review_required'] for i in checked.report['entries']),7)
        self.assertEqual(len(checked.chunks),12)
        self.assertEqual({c.section for c in checked.chunks},{'机制','武器','圣遗物','配队','操作','天赋'})
        self.assertTrue(all(c.review_status=='stable' and c.applicable_version=='6.0' for c in checked.chunks))
    def test_temporal_metadata_is_bound_to_reviews_and_persisted(self):
        source=self.manifest['sources'][0];item=self.manifest['entries'][0]
        source.update(source_published_at=int(time.time())-1000,source_updated_at=int(time.time())-100)
        item.update(game_version_from='6.0',game_version_to='6.1',release_status='released',
                    update_policy='stable_mechanics',dependencies=['装备甲','队友乙'])
        self.assertFalse(self.check().report['valid'])
        approve_required(self.path,self.plan,self.manifest)
        checked=self.check();self.assertTrue(checked.report['valid'])
        row=checked.chunks[0]
        self.assertEqual(row.source_updated_at,source['source_updated_at'])
        self.assertEqual(row.game_version_to,'6.1');self.assertGreater(row.verified_at,0)
        self.assertEqual(json.loads(row.dependencies),['装备甲','队友乙'])
        item['release_status']='speculative'
        self.assertFalse(self.check().report['valid'])

    def test_missing_facets_and_unapproved_items_cannot_count_as_coverage(self):
        self.manifest['entries'].pop();self.manifest['reviews']={}
        report=self.check().report;self.assertFalse(report['valid'])
        self.assertIn('coverage_gap',{e['code'] for e in report['errors']})
        self.assertIn('manual_review_required',{e['code'] for e in report['errors']})
    def test_partial_roster_never_claims_global_completion(self):
        path,plan,manifest=corpus_fixture(self.root/'pilot',characters=['角色甲'])
        report=validate_manifest(path,plan).report
        self.assertTrue(report['valid']);self.assertEqual(report['covered_cells'],6)
        self.assertEqual(report['target_characters'],2);self.assertEqual(report['unbuilt_characters'],['角色乙'])
    def test_changed_snapshot_or_source_declaration_invalidates_review(self):
        source=self.manifest['sources'][0];source['url']='https://example.org/changed'
        report=self.check().report;self.assertFalse(report['valid'])
        self.assertIn('invalid_or_stale_review',{e['code'] for e in report['errors']})
        source['sha256']='0'*64
        self.assertIn('invalid_source_snapshot',{e['code'] for e in self.check().report['errors']})
    def test_unknown_version_and_derived_summaries_fail_closed(self):
        self.manifest['entries'][0]['applicable_versions']=[]
        self.manifest['sources'][1]['kind']='derived_summary'
        report=self.check().report;self.assertFalse(report['valid'])
        self.assertIn('invalid_entry',{e['code'] for e in report['errors']})
        self.assertIn('invalid_source_snapshot',{e['code'] for e in report['errors']})
    def test_future_expired_private_and_escaping_sources_are_rejected(self):
        mutations=[('fetched_at',int(time.time())+3600),('fetched_at',int(time.time())-181*86400),
                   ('url','http://127.0.0.1/private'),('url','http://example.org/public'),('file','../outside.txt')]
        original=copy.deepcopy(self.manifest)
        for field,value in mutations:
            with self.subTest(field=field,value=value):
                self.manifest=copy.deepcopy(original);self.manifest['sources'][0][field]=value
                self.assertFalse(self.check().report['valid'])
    def test_policy_change_requires_new_plan_binding_and_reviews(self):
        self.plan['min_chars']=90
        report=self.check().report;self.assertFalse(report['valid'])
        self.assertIn('plan_changed',{e['code'] for e in report['errors']})
    def test_sampling_is_not_changed_by_manifest_order(self):
        before={i['id']:i['review_required'] for i in self.check().report['entries']}
        self.manifest['entries'].reverse();self.manifest['sources'].reverse()
        report=self.check().report
        self.assertTrue(report['valid']);self.assertEqual(before,{i['id']:i['review_required'] for i in report['entries']})
    def test_same_evidence_cannot_fill_all_six_facets(self):
        item=self.manifest['entries'][0];quote='角色甲 机制 武器 圣遗物 配队 循环 天赋。'+('保留公开原文条件和限制。'*20)
        source=self.manifest['sources'][0];raw=quote.encode();(self.root/source['file']).write_bytes(raw);source['sha256']=hashlib.sha256(raw).hexdigest()
        for entry in self.manifest['entries'][:6]:entry.update(source_id=source['id'],quote=quote)
        save_manifest(self.path,self.manifest);approve_required(self.path,self.plan,self.manifest)
        report=self.check().report;self.assertFalse(report['valid'])
        self.assertIn('duplicate_evidence',{e['code'] for e in report['errors']})
    def test_named_facets_without_minimum_detail_do_not_pass_coverage(self):
        source=self.manifest['sources'][4];item=self.manifest['entries'][4]
        quote='角色甲的循环操作说明。'+('这是一段用于离线验证的公开原文，只有笼统介绍而未提供关键细项。'*5)
        (self.root/source['file']).write_text(quote);source['sha256']=hashlib.sha256(quote.encode()).hexdigest();item['quote']=quote
        approve_required(self.path,self.plan,self.manifest)
        report=self.check().report;self.assertFalse(report['valid'])
        cell=next(r for r in report['coverage'] if r['character']=='角色甲' and r['section']=='循环')
        self.assertIn('energy',cell['missing_points'])

    def test_cli_validate_is_offline_and_outputs_actionable_review_digests(self):
        self.manifest['reviews']={};save_manifest(self.path,self.manifest)
        planpath=self.root/'plan.json';planpath.write_text(json.dumps(self.plan))
        reportpath=self.root/'report.json'
        result=subprocess.run([sys.executable,str(REPO_ROOT/'scripts/build-rag-base.py'),'validate',
             '--plan',str(planpath),'--manifest',str(self.path),'--report',str(reportpath)],capture_output=True,text=True)
        self.assertEqual(result.returncode,2);report=json.loads(reportpath.read_text())
        self.assertFalse(report['valid']);self.assertEqual(len(report['entries']),12)
        self.assertTrue(all(len(i['review_digest'])==64 for i in report['entries']))


@unittest.skipUnless(POSTGRES_CONFIGURED,'Requires isolated PostgreSQL/pgvector integration namespaces')
class BasePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(dir=REPO_ROOT/'tmp');self.root=Path(self.temp.name)
        self.path,self.plan,self.manifest=corpus_fixture(self.root/'input')
        self.store=PostgreSQLGuides(self.root/'store');self.embedding=Mock();self.embedding.embed.side_effect=lambda texts,**kw:[[1.,0.] for _ in texts]
        self.builder=BaseBuilder(self.store,RAG,self.embedding)
    def tearDown(self):self.store.clear();self.store.close();self.temp.cleanup()
    def build(self,release='fixture-1'):
        self.manifest['release_id']=release;save_manifest(self.path,self.manifest)
        return validate_manifest(self.path,self.plan)
    def test_pending_same_source_cannot_replace_stable_or_count_as_coverage(self):
        self.store.upsert(RAG,[chunk()],[[1.,0.]])
        self.assertTrue(self.store.has_guides(RAG))
        checked=self.build();self.builder.publish(checked)
        writer=LazyWriter(self.store)
        try:
            writer.submit(RAG,[replace(checked.chunks[0],text='新发现但尚未验证的资料')],self.embedding)
            writer.jobs.join()
            status=corpus_status(self.store,RAG)
            self.assertEqual(status['layers'],{'pending':1,'legacy':1,'stable':12})
            self.assertEqual(status['covered_cells'],12);self.assertEqual(status['coverage_gaps'],[])
            hits=self.store.query(RAG,[1.,0.],topic='角色甲',sections=('机制',),expand=True)
            self.assertEqual([h['text'] for h in hits],[checked.chunks[0].text])
            self.assertTrue(all(h['review_status']=='stable' for h in hits))
        finally:writer.close()
    def test_recorded_change_blocks_current_evidence_but_preserves_historical_release(self):
        self.builder.publish(self.build())
        event=self.store.record_version_event(RAG,game_version='6.1',kind='equipment_added',entities=['角色甲'])
        self.assertEqual(event,self.store.record_version_event(RAG,game_version='6.1',kind='equipment_added',entities=['角色甲']))
        self.assertEqual(self.store.query(RAG,[1.,0.],topic='角色甲',sections=('武器',),expand=True),[])
        historical={**RAG,'_requested_versions':['6.0']}
        hits=self.store.query(historical,[1.,0.],topic='角色甲',sections=('武器',),expand=True)
        self.assertTrue(hits);self.assertTrue(all(h['applicable_version']=='6.0' for h in hits))
        self.assertEqual(self.store.collection(RAG).count(),12)
        self.assertGreater(len(corpus_status(self.store,RAG)['coverage_gaps']),0)
        with self.assertRaises(ValueError):self.builder.activate('fixture-1')
        with self.assertRaises(ValueError):self.store.record_version_event(RAG,game_version='6.0',kind='teammate_added',entities=['角色甲'])

    def test_new_runtime_evidence_is_pending_and_unavailable_to_normal_retrieval(self):
        writer=LazyWriter(self.store)
        try:
            writer.submit(RAG,[chunk()],self.embedding);writer.jobs.join()
            self.assertFalse(self.store.has_guides(RAG));self.assertEqual(self.store.query(RAG,[1.,0.]),[])
            self.assertEqual(corpus_status(self.store,RAG)['layers']['pending'],1)
        finally:writer.close()
    def test_invalid_manifest_stops_before_embedding_and_sql_publish(self):
        self.manifest['reviews']={};checked=self.build()
        with self.assertRaises(ValueError):self.builder.publish(checked)
        self.embedding.embed.assert_not_called()
        self.assertFalse(self.store.has_guides(RAG))
    def test_embedding_and_sql_failure_preserve_previous_active_release(self):
        self.builder.publish(self.build());before=self.store.collection(RAG).count()
        self.embedding.embed.side_effect=ValueError('offline embedding failure')
        with self.assertRaises(ValueError):self.builder.publish(self.build('failed-embedding'))
        self.assertEqual(corpus_status(self.store,RAG)['active_release']['release_id'],'fixture-1')
        self.embedding.embed.side_effect=lambda texts,**kw:[[1.,0.] for _ in texts]
        original=self.store.upsert
        def fail_after_write(*args):original(*args);raise ValueError('offline transaction failure')
        with patch.object(self.store,'upsert',side_effect=fail_after_write),self.assertRaises(ValueError):
            self.builder.publish(self.build('failed-sql'))
        self.assertEqual(self.store.collection(RAG).count(),before)
        self.assertEqual(corpus_status(self.store,RAG)['active_release']['release_id'],'fixture-1')
    def test_release_ids_are_immutable_and_activation_is_explicit(self):
        first=self.build();self.builder.publish(first)
        self.builder.publish(self.build('fixture-2'))
        self.assertEqual(self.store.collection(RAG).count(),24)
        self.builder.activate('fixture-1')
        self.assertEqual(corpus_status(self.store,RAG)['active_release']['release_id'],'fixture-1')
        self.assertEqual({h['release_id'] for h in self.store.query(RAG,[1.,0.])},{'fixture-1'})
        self.manifest['sources'][0]['url']='https://example.org/new-location'
        approve_required(self.path,self.plan,self.manifest)
        with self.assertRaises(ValueError):self.builder.publish(self.build('fixture-1'))
        self.assertEqual(corpus_status(self.store,RAG)['active_release']['release_id'],'fixture-1')
    def test_expired_base_is_reported_not_deleted_or_replaced_by_legacy(self):
        checked=self.build();self.builder.publish(checked)
        collection=self.store.collection(RAG)
        self.store.client.execute("UPDATE ga_rag_chunks SET metadata=jsonb_set(metadata,'{fetched_at}',%s::jsonb) WHERE namespace=%s AND space=%s AND metadata->>'section'='机制'",(str(int(time.time())-181*86400),self.store.namespace,collection.name))
        self.store.upsert(RAG,[chunk()],[[1.,0.]])
        status=corpus_status(self.store,RAG)
        self.assertEqual(status['layers']['stable'],12);self.assertEqual(len(status['coverage_gaps']),2)
        self.assertEqual(self.store.query(RAG,[1.,0.],topic='角色甲',sections=('机制',),expand=True),[])
        with self.assertRaises(ValueError):self.builder.activate('fixture-1')
    def test_repeat_publish_is_idempotent_before_embedding_and_retirement_protects_active(self):
        checked=self.build();self.builder.publish(checked);calls=self.embedding.embed.call_count
        self.builder.publish(checked);self.assertEqual(self.embedding.embed.call_count,calls)
        self.builder.publish(self.build('fixture-2'))
        with self.assertRaises(ValueError):self.builder.retire('fixture-2')
        self.builder.retire('fixture-1');self.assertEqual(self.store.collection(RAG).count(),12)
        with self.assertRaises(ValueError):self.builder.activate('fixture-1')

    def test_partial_chunk_loss_is_a_gap_even_if_other_evidence_remains(self):
        self.builder.publish(self.build());collection=self.store.collection(RAG)
        identity=collection.get(where={'topic':'角色甲','section':'机制'},include=[])['ids'][0]
        collection.delete(ids=[identity])
        status=corpus_status(self.store,RAG)
        self.assertEqual(len(status['coverage_gaps']),1)
        with self.assertRaises(ValueError):self.builder.activate('fixture-1')
        with self.assertRaises(ValueError):self.builder.publish(self.build())

    def test_concurrent_publish_cannot_mix_release_rows_or_active_metadata(self):
        checked=self.build();other=PostgreSQLGuides(self.root/'store')
        barrier=threading.Barrier(2)
        def embed(texts,**kwargs):barrier.wait(5);return [[1.,0.] for _ in texts]
        embedding=Mock();embedding.embed.side_effect=embed
        first=BaseBuilder(self.store,RAG,embedding);second=BaseBuilder(other,RAG,embedding)
        try:
            with ThreadPoolExecutor(2) as pool:
                a=pool.submit(first.publish,checked);b=pool.submit(second.publish,checked)
                self.assertEqual(a.result(10)['release_id'],b.result(10)['release_id'])
            self.assertEqual(self.store.collection(RAG).count(),12)
        finally:other.close()

    def test_clear_removes_releases_candidates_and_all_other_embedding_spaces(self):
        self.builder.publish(self.build());self.store.upsert({**RAG,'model':'other'},[chunk()],[[1.,0.]])
        self.store.clear();status=corpus_status(self.store,RAG)
        self.assertEqual(status['active_release'],{});self.assertEqual(status['layers'],{'pending':0,'legacy':0,'stable':0})
        self.assertEqual(status['covered_cells'],0)


class VersionedRetrievalTests(unittest.TestCase):
    def setUp(self):rag.RagIntegrationTests.setUp(self)
    def tearDown(self):rag.RagIntegrationTests.tearDown(self)
    def test_requested_version_cannot_be_answered_from_another_base_version(self):
        self.store.query.return_value=[{**h,'review_status':'stable','release_id':'base-old','applicable_version':'6.0'} for h in rag.full_hits()]
        self.client.agent.search.search.return_value={'status':'ok','results':[{**rag.SOURCE,'content':'刻晴的公开资料。'+rag.TEXT}]}
        self.http.post.return_value=rag.response(rag.indexed('依据新版本来源回答',topic='刻晴'))
        result=self.client.chat([{'role':'user','content':'刻晴6.1版本攻略'}])
        self.assertEqual(result['rag']['status'],'version_miss')
        self.assertIn('6.1版本',self.client.agent.search.search.call_args.args[0])
    def test_version_comparison_does_not_treat_one_version_as_complete_evidence(self):
        self.client.configure({**rag.CONFIG,'rag':{'provider':'local','enabled':True}})
        self.store.query.return_value=[{**h,'review_status':'stable','applicable_version':'6.0'} for h in rag.full_hits()]
        result=self.client.chat([{'role':'user','content':'刻晴6.0版本与6.1版本攻略比较'}],web=False)
        self.assertEqual(result['rag']['status'],'local_miss')
        self.http.post.assert_not_called()

    def test_matching_version_keeps_stable_hit_and_exposes_version(self):
        self.store.query.return_value=[{**h,'review_status':'stable','release_id':'base-current','applicable_version':'6.0'} for h in rag.full_hits()]
        self.http.post.return_value=rag.response('按照基础库说明')
        result=self.client.chat([{'role':'user','content':'刻晴6.0版本攻略'}])
        self.assertEqual(result['rag']['status'],'hit');self.assertEqual(result['rag']['applicable_version'],'6.0')
        self.client.agent.search.search.assert_not_called()


@unittest.skipUnless(POSTGRES_CONFIGURED,'Requires isolated PostgreSQL/pgvector integration namespaces')
class BuildCliTests(unittest.TestCase):
    def test_publish_status_and_candidate_export_use_same_data_namespace(self):
        class EmbeddingFixture(BaseHTTPRequestHandler):
            def do_POST(self):
                body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
                raw=json.dumps({'data':[{'index':i,'embedding':[1.,0.]} for i,_ in enumerate(body['input'])]}).encode()
                self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
            def log_message(self,*args):pass
        server=ThreadingHTTPServer(('127.0.0.1',0),EmbeddingFixture)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            with tempfile.TemporaryDirectory(dir=REPO_ROOT/'tmp') as folder:
                root=Path(folder);path,plan,manifest=corpus_fixture(root/'input')
                planpath=root/'plan.json';planpath.write_text(json.dumps(plan))
                configpath=root/'embedding.json';configpath.write_text(json.dumps({**RAG,'base_url':f'http://127.0.0.1:{server.server_port}/v1','api_key':''}))
                data=root/'data';store=PostgreSQLGuides(data/'知识库'/'postgres')
                common=['--data-dir',str(data),'--embedding-config',str(configpath),'--plan',str(planpath)]
                def cli(command,*args):
                    result=subprocess.run([sys.executable,str(REPO_ROOT/'scripts/build-rag-base.py'),command,*common,*args],capture_output=True,text=True,timeout=30)
                    self.assertEqual(result.returncode,0,result.stderr);return json.loads(result.stdout)
                try:
                    receipt=cli('publish','--manifest',str(path),'--report',str(root/'published.json'))
                    self.assertEqual(receipt['covered_cells'],12)
                    self.assertEqual(cli('status')['covered_cells'],12)
                    writer=LazyWriter(store)
                    try:
                        embedding=Mock();embedding.embed.side_effect=lambda texts,**kw:[[1.,0.] for _ in texts]
                        writer.submit(RAG,[validate_manifest(path,plan).chunks[0]],embedding);writer.jobs.join()
                        # Export uses the same embedding identity as the CLI.
                        # Insert a candidate into that exact space as well.
                        config={**RAG,'base_url':f'http://127.0.0.1:{server.server_port}/v1','api_key':''}
                        writer.submit(config,[validate_manifest(path,plan).chunks[0]],embedding);writer.jobs.join()
                        output=root/'export'
                        result=cli('export-candidates','--output-dir',str(output),'--release-id','candidate-review','--game-version','6.0','--characters','角色甲')
                        self.assertEqual(result['exported_entries'],1)
                        exported=json.loads((output/'manifest.json').read_text())
                        self.assertEqual(exported['entries'][0]['applicable_versions'],[])
                        self.assertEqual(exported['reviews'],{})
                        self.assertFalse(validate_manifest(output/'manifest.json',plan).report['valid'])
                    finally:writer.close()
                finally:store.clear();store.close()
        finally:server.shutdown();server.server_close();thread.join(2)
