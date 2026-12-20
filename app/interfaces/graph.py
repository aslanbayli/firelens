"""Self-contained graph export for local browsers."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def write_graph(graph: dict, data_dir: Path, output: str | None) -> Path:
    # A filename or symbol can contain HTML, including a closing script tag.
    payload = json.dumps(graph, separators=(",", ":")).replace("<", "\\u003c")
    template = Path(__file__).with_name("graph.html").read_text(encoding="utf-8")
    html = template.replace("__GRAPH__", payload)
    if output:
        path = Path(output).expanduser().absolute()
        if path.suffix.lower() != ".html":
            raise ValueError("Choose a new .html file for --output")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(html)
        return path

    directory = data_dir.resolve() / "graphs"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=directory, suffix=".html", mode="w", encoding="utf-8", delete=False
    ) as stream:
        stream.write(html)
        return Path(stream.name)
