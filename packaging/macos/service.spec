"""Build a self-contained backend for the host macOS architecture."""
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata
from pathlib import Path
root = Path(SPECPATH).resolve().parents[1]
datas = collect_data_files('rapidocr') + collect_data_files('jsonschema_specifications') + collect_data_files('pypinyin') + [(str(root / 'assets'), 'assets')]
from genshin_assistant.tools.providers.local_embeddings import MODEL_ID
model_dir = root / '.models' / 'embedding' / MODEL_ID
if model_dir.is_dir():
    datas += [(str(model_dir), 'embedding/' + MODEL_ID)]

for package in ('langchain', 'langchain-core', 'langgraph', 'langgraph-prebuilt', 'langgraph-checkpoint', 'langgraph-sdk', 'langsmith', 'pydantic', 'psycopg', 'psycopg-binary'):
    datas += copy_metadata(package)
a = Analysis([str(root / 'run_service.py')], pathex=[str(root / 'src')],
    binaries=collect_dynamic_libs('onnxruntime') + collect_dynamic_libs('psycopg_binary'), datas=datas,
    hiddenimports=collect_submodules('rapidocr') + collect_submodules('langgraph') + collect_submodules('langchain.agents') + collect_submodules('psycopg') + collect_submodules('psycopg_binary') + collect_submodules('tokenizers') + collect_submodules('pypinyin'),
    excludes=['tkinter', '_tkinter', 'tkinterdnd2', 'matplotlib', 'scipy', 'pandas', 'torch', 'paddle', 'openvino', 'tensorflow'], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='assistant_service', console=True,
    strip=False, upx=False, target_arch=None)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='assistant_service')
