"""Optional Streamlit interface. Install the ui extra before running this file."""

import sys
from pathlib import Path

import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.models import RETRIEVAL_MODE_OPTIONS
from app.core.runtime import build_runtime


def main():
    st.set_page_config(page_title="FireLens", layout="wide")
    st.title("FireLens")
    runtime = build_runtime()
    roots = runtime.settings.allowed_roots
    indexed = runtime.list_available_indexes()
    known = [item.repository_path for item in indexed]
    with st.sidebar:
        selected = st.selectbox("Repository", ["Choose path", *known])
        root = (
            st.text_input("Path", str(roots[0]))
            if selected == "Choose path"
            else selected
        )
        if st.button("Check status"):
            st.json(runtime.get_index_status(root).model_dump())
        if st.button("Refresh index"):
            with st.spinner("Building local index"):
                result = runtime.index_repository(root)
            st.success(f"{result.file_count} files · {result.symbol_count} symbols")
            for message in result.warnings:
                st.warning(message)
    mode = st.segmented_control("Mode", options=RETRIEVAL_MODE_OPTIONS, default="auto")
    query = st.text_input("Symbol or text")
    path = st.text_input("Path filter")
    if query:
        result = runtime.search_code(
            root, query, mode=mode or "auto", path=path or None
        )
        for warning in result.warnings:
            st.warning(warning)
        for hit in result.ranked_results:
            st.subheader(f"{hit.file_path}:{hit.start_line}")
            st.caption(hit.evidence)
            st.code(hit.snippet, language=hit.language)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as error:
        st.error(str(error))
