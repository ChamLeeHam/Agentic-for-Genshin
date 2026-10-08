from PyInstaller.utils.hooks import collect_data_files,collect_dynamic_libs,collect_submodules,copy_metadata
datas=collect_data_files('rapidocr')+[('assets','assets')]
for package in ('langchain','langchain-core','langgraph','langgraph-prebuilt','langgraph-checkpoint','langgraph-sdk','langsmith','pydantic'):
 datas+=copy_metadata(package)
a=Analysis(['native_service.py'],pathex=[],binaries=collect_dynamic_libs('onnxruntime'),datas=datas,
 hiddenimports=collect_submodules('rapidocr')+collect_submodules('langgraph')+collect_submodules('langchain.agents'),hookspath=[],hooksconfig={},runtime_hooks=[],
 excludes=['tkinter','_tkinter','tkinterdnd2','matplotlib','scipy','pandas','torch','paddle','openvino','tensorflow'],noarchive=False)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='assistant_service',debug=False,
 bootloader_ignore_signals=False,strip=False,upx=False,console=True,icon='assets/app.ico')
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='assistant_service')
