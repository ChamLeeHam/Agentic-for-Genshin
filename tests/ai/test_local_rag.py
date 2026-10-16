"""Local model installation/inference and grounded two-step character retrieval."""
import hashlib,json,subprocess,tempfile,time,unittest
from pathlib import Path
from unittest.mock import Mock,patch
import numpy as np
from langchain_core.messages import AIMessage
from genshin_assistant.ai.client import LLMClient
from genshin_assistant.ai.rag.config import DEFAULTS
from genshin_assistant.ai.rag.entities import CharacterResolver,explicit_names
from tests.fixtures.postgres import POSTGRES_CONFIGURED
from genshin_assistant.ai.rag.postgres import PostgreSQLGuides
from genshin_assistant.ai.rag.store import GuideChunk,space_name
from genshin_assistant.ai.rag.service import KnowledgeBase,clean_guides,eligible
from genshin_assistant.ai.rag.install import install
from genshin_assistant.tools.providers.local_embeddings import LocalEmbeddings,MODEL_ID,DIMENSIONS,locate,provider_attempts
from genshin_assistant.tools.providers.embeddings import EmbeddingError
from genshin_assistant.tools.providers.embedding_probe import healthy
from tests.ai.test_llm_api import CONFIG,response

try:
    locate();HAS_MODEL=True
except EmbeddingError:HAS_MODEL=False

LOCAL={**DEFAULTS,'enabled':True,'device':'cpu'}
URL='https://www.gamersky.com/handbook/202610/123.shtml'
TEXT='丝柯克是原神中的冰元素角色。养成玩法示例：根据队伍安排站场输出，选择适合站场技能伤害的武器，圣遗物主词条和副词条注意攻击、暴击与暴击伤害，按角色技能条件选择冰与水元素队友，操作循环以技能说明及实际队伍能量为准。'


class ConfigurationTests(unittest.TestCase):
    def test_short_mac_query_uses_dynamic_cpu_without_loading_fixed_gpu_graph(self):
        embedding=LocalEmbeddings(device='auto');cpu=Mock();cpu.embed.return_value=[[1.,0.]];cpu.runtime={'preferred_device':'cpu'}
        with patch('genshin_assistant.tools.providers.local_embeddings.sys.platform','darwin'),patch('genshin_assistant.tools.providers.local_embeddings.LocalEmbeddings',return_value=cpu) as factory,patch.object(embedding,'_load') as load:
            self.assertEqual(embedding.embed(['short query'],query=True,deadline=time.monotonic()+10),[[1.,0.]])
            factory.assert_called_once_with(None,device='cpu');load.assert_not_called()
    def test_oversized_embedding_is_rejected_before_loading_model(self):
        embedding=LocalEmbeddings()
        with patch.object(embedding,'_load') as load:
            with self.assertRaises(EmbeddingError):embedding.embed(['x'*1000000],deadline=time.monotonic()+30)
            with self.assertRaises(EmbeddingError):embedding.split('x'*2000001)
            load.assert_not_called()
    def test_unknown_english_name_is_preserved_after_game_prefix(self):
        store=Mock();store.known_topics.return_value={}
        embedding=Mock()
        result=CharacterResolver().resolve('Genshin Impact FictionalNew build guide',LOCAL,embedding,store,deadline=time.monotonic()+30,guard=lambda:None)
        self.assertEqual(result['status'],'unknown_named')
        self.assertEqual(result['name_hint'],'FictionalNew')
        self.assertIn('FictionalNew',result['query']);embedding.embed.assert_not_called()
        self.assertIn('中文攻略',result['query']);self.assertNotIn('build guide',result['query'])
    def test_local_needs_no_api_and_legacy_api_is_preserved(self):
        with tempfile.TemporaryDirectory() as folder:
            client=LLMClient(folder)
            try:
                result=client.configure({**CONFIG,'rag':{'provider':'local','enabled':True}})
                self.assertEqual(result['rag']['model'],MODEL_ID);self.assertEqual(result['rag']['dimensions'],DIMENSIONS)
                self.assertEqual(result['rag']['base_url'],'');self.assertFalse(result['rag']['has_key'])
                legacy={'enabled':True,'base_url':'https://embed.example/v1','api_key':'embedding-fixture','model':'other','dimensions':3}
                result=client.configure({**CONFIG,'rag':legacy})
                self.assertEqual(result['rag']['provider'],'api');self.assertEqual(result['rag']['dimensions'],3)
                self.assertNotEqual(space_name(result['rag']),space_name(LOCAL))
            finally:client.close()
    def test_accelerator_preference_and_cpu_override(self):
        attempts=provider_attempts(['CPUExecutionProvider','CoreMLExecutionProvider','CUDAExecutionProvider'],Path('/tmp/cache'))
        self.assertEqual([label for label,_ in attempts],['cuda','coreml','cpu'])
        self.assertEqual(attempts[1][1][0][1]['MLComputeUnits'],'CPUAndGPU')
        self.assertEqual(provider_attempts(['CoreMLExecutionProvider'],Path('/tmp/cache'),'cpu'),[('cpu',['CPUExecutionProvider'])])
    def test_previous_local_model_settings_select_new_vector_space(self):
        with tempfile.TemporaryDirectory() as folder:
            client=LLMClient(folder)
            try:
                old={**LOCAL,'model':'multilingual-e5-base-fp16','dimensions':768,'threshold':.80}
                result=client.configure({**CONFIG,'rag':old})['rag']
                self.assertEqual(result['model'],MODEL_ID)
                self.assertEqual(result['dimensions'],512)
                self.assertEqual(result['threshold'],.70)
                self.assertNotEqual(space_name(result),space_name(old))
                result=client.configure({**CONFIG,'rag':{**old,'threshold':.85}})['rag']
                self.assertEqual(result['threshold'],.85)
            finally:client.close()
    def test_descriptive_questions_enter_rag_and_multiple_names_not_forced(self):
        self.assertTrue(eligible([{'role':'user','content':'穿特殊外套的角色怎么用'}]))
        self.assertEqual(explicit_names('丝柯克和莫娜怎么配队'),['丝柯克','莫娜'])
        self.assertFalse(eligible([{'role':'user','content':'你好'}]))
    def test_public_identity_quotes_must_exist_in_source(self):
        guide={'guides':[{'topic':'Skirk','section':'操作','text':TEXT,'source_ids':['S1'],'identity_quote':'丝柯克是原神中的冰元素角色。'}]}
        sources=[{'id':'S1','url':URL,'title':'示例','content':TEXT}]
        chunks=clean_guides(AIMessage(content=json.dumps(guide,ensure_ascii=False)),sources,(),chunk_size=300)
        self.assertEqual(chunks[0].topic,'丝柯克');self.assertIn('冰元素',chunks[0].identity_quote)
        guide['guides'][0]['identity_quote']='不存在的外观描述'
        with self.assertRaises(ValueError):clean_guides(AIMessage(content=json.dumps(guide)),sources,())
    def test_aliases_must_be_in_actual_source(self):
        sources=[{'id':'S1','url':URL,'title':'角色甲 (FictionalOne)','content':TEXT}]
        guide={'guides':[{'topic':'角色甲','section':'操作','text':TEXT,'source_ids':['S1'],'aliases':['FictionalOne','InventedAlias']}]}
        chunks=clean_guides(AIMessage(content=json.dumps(guide)),sources,())
        self.assertEqual(json.loads(chunks[0].aliases),['FictionalOne'])
    def test_local_chunking_preserves_all_text_without_truncation(self):
        text=TEXT*8
        guide={'guides':[{'topic':'丝柯克','section':'操作','text':text,'source_ids':['S1']}]}
        chunks=clean_guides(AIMessage(content=json.dumps(guide)),[{'id':'S1','url':URL,'title':'示例','content':text}],(),chunk_size=300)
        self.assertGreater(len(chunks),1)
        self.assertEqual(''.join(c.text.split('\n',1)[1] for c in chunks),text)


class InstallerTests(unittest.TestCase):
    def session(self,payload):
        session=Mock();session.__enter__=Mock(return_value=session);session.__exit__=Mock(return_value=False)
        response=Mock();response.__enter__=Mock(return_value=response);response.__exit__=Mock(return_value=False)
        response.iter_content.return_value=[payload];session.get.return_value=response
        return session
    def test_verified_install_is_idempotent_and_repairs_file(self):
        payload=b'test-only-model';spec={'model.onnx':('model.onnx',hashlib.sha256(payload).hexdigest(),len(payload))}
        session=self.session(payload)
        with tempfile.TemporaryDirectory() as folder,patch('genshin_assistant.ai.rag.install.FILES',spec):
            install(folder,session_factory=lambda:session)
            self.assertEqual(session.get.call_count,1)
            install(folder,session_factory=lambda:session);self.assertEqual(session.get.call_count,1)
            (Path(folder)/MODEL_ID/'model.onnx').write_bytes(b'bad')
            install(folder,session_factory=lambda:session);self.assertEqual(session.get.call_count,2)
            self.assertFalse(list(Path(folder).rglob('*.partial')))
    def test_corrupt_download_is_never_promoted(self):
        payload=b'test-only-model';spec={'model.onnx':('model.onnx','0'*64,len(payload))}
        with tempfile.TemporaryDirectory() as folder,patch('genshin_assistant.ai.rag.install.FILES',spec):
            with self.assertRaises(EmbeddingError):install(folder,session_factory=lambda:self.session(payload))
            self.assertFalse(list(Path(folder).rglob('*.partial')))
            self.assertFalse((Path(folder)/MODEL_ID/'model.onnx').exists())


class AcceleratorProbeTests(unittest.TestCase):
    def setUp(self):
        platform_patch=patch('genshin_assistant.tools.providers.embedding_probe.platform.platform',return_value='test-platform')
        platform_patch.start();self.addCleanup(platform_patch.stop)
    def test_success_is_cached_without_restarting_child(self):
        child=Mock(returncode=0);child.communicate.return_value=(b'{"healthy":true}',b'')
        with tempfile.TemporaryDirectory() as folder,patch('genshin_assistant.tools.providers.embedding_probe.subprocess.Popen',return_value=child) as launch:
            self.assertTrue(healthy(folder,folder,'coreml','test-v1'))
            self.assertTrue(healthy(folder,folder,'coreml','test-v1'))
            self.assertEqual(launch.call_count,1)
    def test_native_crash_is_quarantined(self):
        child=Mock(returncode=-6);child.communicate.return_value=(b'',b'native assertion')
        with tempfile.TemporaryDirectory() as folder,patch('genshin_assistant.tools.providers.embedding_probe.subprocess.Popen',return_value=child) as launch:
            self.assertFalse(healthy(folder,folder,'coreml','test-v1'))
            self.assertFalse(healthy(folder,folder,'coreml','test-v1'))
            self.assertEqual(launch.call_count,1)
    def test_timeout_kills_child_and_falls_back(self):
        child=Mock();child.communicate.side_effect=[subprocess.TimeoutExpired('probe',15),(b'',b'')]
        with tempfile.TemporaryDirectory() as folder,patch('genshin_assistant.tools.providers.embedding_probe.subprocess.Popen',return_value=child):
            self.assertFalse(healthy(folder,folder,'cuda','test-v1'))
            child.kill.assert_called_once()


@unittest.skipUnless(HAS_MODEL,'Run scripts/install-local-embedding.py for offline model tests')
@unittest.skipUnless(POSTGRES_CONFIGURED,'Configure PostgreSQL/pgvector for storage tests')
class OfflineModelTests(unittest.TestCase):
    def setUp(self):self.tmp=tempfile.TemporaryDirectory();self.store=PostgreSQLGuides(self.tmp.name);self.embedding=LocalEmbeddings(device='cpu')
    def tearDown(self):self.store.clear();self.store.close();self.tmp.cleanup()
    def resolve(self,text):return CharacterResolver().resolve(text,LOCAL,self.embedding,self.store,deadline=time.monotonic()+30,guard=lambda:None)
    def test_real_local_vectors_dimension_norm_and_query_prefix(self):
        docs=self.embedding.embed(['丝柯克原神攻略','莫娜原神攻略'],deadline=time.monotonic()+30)
        self.assertEqual(np.array(docs).shape,(2,DIMENSIONS))
        self.assertTrue(np.allclose(np.linalg.norm(docs,axis=1),1,atol=1e-5))
        query=self.embedding.embed(['丝柯克原神攻略'],query=True,deadline=time.monotonic()+30)[0]
        self.assertFalse(np.allclose(query,docs[0]))
        with self.assertRaises(EmbeddingError):self.embedding.embed(['原神'*1000],deadline=time.monotonic()+30)
    def test_bge_vectors_use_cls_and_are_invariant_to_batch_padding(self):
        text='治疗角色的圣遗物优先考虑生命值与治疗加成。'
        batch=self.embedding.embed([text,TEXT],deadline=time.monotonic()+30)
        model,tokenizer,_=self.embedding._components()
        encoded=tokenizer.encode(text)
        inputs={
            'input_ids':np.array([encoded.ids],dtype=np.int64),
            'attention_mask':np.array([encoded.attention_mask],dtype=np.int64),
            'token_type_ids':np.array([encoded.type_ids],dtype=np.int64),
        }
        hidden=model.run(None,{item.name:inputs[item.name] for item in model.get_inputs()})[0]
        cls=hidden[0,0].astype(np.float32);cls/=np.linalg.norm(cls)
        self.assertTrue(np.allclose(batch[0],cls,atol=1e-5))
        mean=hidden[0].mean(axis=0);mean/=np.linalg.norm(mean)
        self.assertFalse(np.allclose(batch[0],mean,atol=1e-3))
    def test_no_builtin_description_mapping(self):
        self.assertEqual(self.resolve('穿有特殊图案衣服的角色怎么用')['status'],'missing')
        self.assertEqual(self.store.collection(LOCAL).count(),0)
    def test_new_corpus_names_and_foreign_aliases_are_shared(self):
        chunk=GuideChunk(TEXT,'合成角色攻略',URL,int(time.time()),'合成角色甲','操作',aliases='["FictionalOne"]')
        self.store.upsert(LOCAL,[chunk],self.embedding.embed([TEXT],deadline=time.monotonic()+30))
        self.assertEqual(self.resolve('FictionalOne guide')['topic'],'合成角色甲')
        self.assertEqual(self.resolve('合成角色甲攻略')['topic'],'合成角色甲')
        self.assertEqual(self.resolve('幻想乙攻略')['status'],'unknown_named')
    def test_chinese_queries_rank_chinese_gameplay_passages(self):
        documents=['治疗角色为受伤的队友恢复生命，治疗加成可以提高治疗量。',
                   '护盾角色保护场上角色免受伤害，提高防御力可以让护盾更厚。',
                   '单手剑输出角色依靠暴击率和暴击伤害提升输出。']
        vectors=np.array(self.embedding.embed(documents,deadline=time.monotonic()+60))
        queries=['给队友恢复生命的治疗角色怎么培养','怎么提高护盾保护能力']
        queries=np.array(self.embedding.embed(queries,query=True,deadline=time.monotonic()+60))
        self.assertEqual(np.argmax(queries@vectors.T,axis=1).tolist(),[0,1])
    def test_identity_candidates_require_public_quotes(self):
        quote='合成角色甲身穿蓝绿色斗篷，佩戴黄铜单片眼镜。'
        chunk=GuideChunk(TEXT,'合成身份来源',URL,int(time.time()),'角色甲','操作',quote)
        self.store.upsert(LOCAL,[chunk],self.embedding.embed([TEXT],deadline=time.monotonic()+30))
        result=self.resolve('戴黄铜单片眼镜披蓝绿斗篷的角色怎么用')
        self.assertEqual(result['status'],'candidates')
        self.assertEqual(result['candidates'][0]['topic'],'角色甲')
        self.assertEqual(result['candidates'][0]['quote'],quote)
    def test_token_chunking_preserves_multilingual_content(self):
        text=('English guide: choose a shield for defense. 中文攻略说明护盾与防御。 日本語の攻略。 '*60)
        parts=self.embedding.split(text)
        self.assertGreater(len(parts),1);self.assertEqual(''.join(parts),text)
        self.assertEqual(len(self.embedding.embed(parts,deadline=time.monotonic()+90)),len(parts))
    def test_learned_identity_profiles_come_from_public_quotes(self):
        quote='丝柯克的外观描述节选'
        chunk=GuideChunk(TEXT,'示例',URL,int(time.time()),'丝柯克','操作',quote)
        vector=self.embedding.embed([TEXT],deadline=time.monotonic()+30)
        self.store.upsert(LOCAL,[chunk],vector)
        profile=self.store.learned_profiles(LOCAL)[0]
        self.assertEqual(profile['source'],'public_quote');self.assertIn(quote,profile['description'])

if __name__=='__main__':unittest.main()
