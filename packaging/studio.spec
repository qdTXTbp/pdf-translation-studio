# -*- mode: python ; coding: utf-8 -*-
"""Build with the locked Windows x64 interpreter. Run from the checkout root."""
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files,collect_dynamic_libs,copy_metadata

root=Path(SPECPATH).parent
assets=root/"studio"/"assets"
datas=[(str(root/"glossary"/"*.csv"),"glossary"),(str(assets),"studio/assets")]
datas+=collect_data_files("rapidocr_onnxruntime")
datas+=collect_data_files("pymupdf",includes=["*.json"])
datas+=collect_data_files("certifi")
for distribution in ("ctranslate2","sentencepiece","rapidocr-onnxruntime","shapely","onnxruntime"):
    datas+=copy_metadata(distribution)
if (root/"build"/"notices").is_dir():datas.append((str(root/"build"/"notices"),"notices"))
binaries=collect_dynamic_libs("ctranslate2")+collect_dynamic_libs("onnxruntime")
hidden=["cv2","onnxruntime.capi._pybind_state","defusedxml.ElementTree","rapidocr_onnxruntime",
        "sentencepiece","ctranslate2._ext","PySide6.QtSvg","PySide6.QtNetwork"]
a=Analysis([str(root/"desktop.py")],pathex=[str(root)],binaries=binaries,datas=datas,hiddenimports=hidden,
 hooksconfig={},excludes=["tkinter","pydoc","pytest","PySide6.QtTest","pypdf","reportlab","matplotlib",
 "torch","tensorflow","transformers","pandas","scipy","IPython","jupyter","PIL.ImageQt","PIL.ImageTk","onnx","triton"],
 noarchive=False,optimize=1)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name="PDFTranslationStudio",debug=False,bootloader_ignore_signals=False,
 strip=False,upx=False,console=False,disable_windowed_traceback=False,icon=str(assets/"book.ico"),
 version=str(root/"packaging"/"version.txt"))
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name="PDFTranslationStudio")
