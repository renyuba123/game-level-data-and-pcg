import gzip
import json
from pathlib import Path
import sys
import streamlit as st

base = Path(__file__).resolve().parent
project = str(base / "03_PCG工程")
if project not in sys.path:
    sys.path.insert(0, project)
from full_pcg.viewer.app import main

runs = base / "04_PCG实验输出" / "runs"

@st.cache_resource
def prepare_layouts():
    with gzip.open(base / "layouts.json.gz", "rt", encoding="utf8") as stream:
        for run, layouts in json.load(stream).items():
            for key, layout in layouts.items():
                path = runs / run / "packages" / key / "layout.json"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(dict(layout_hash=key, layout=layout), ensure_ascii=False), encoding="utf8")
    return True

prepare_layouts()
main(["--runs", str(runs)])
