"""Render the current FireLens index with Graphify's native viewer."""

from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import networkx as nx
from graphify.cluster import cluster, label_communities_by_hub
from graphify.exporters.html import _viz_node_limit, to_html


def write_graph(graph: dict, data_dir: Path, output: str | None) -> Path:
    if output:
        path = Path(output).expanduser().absolute()
        if path.suffix.lower() != ".html":
            raise ValueError("Choose a new .html file for --output")
    else:
        directory = data_dir.resolve() / "graphs"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = directory / f"{uuid4().hex}.html"

    limit = _viz_node_limit()
    if limit <= 0:
        raise ValueError("GRAPHIFY_VIZ_NODE_LIMIT disables HTML visualization")

    # Keep parallel call sites and different relations between the same symbols.
    network = nx.MultiDiGraph()
    for node in graph["nodes"]:
        network.add_node(
            node["id"],
            label=node["name"],
            source_file=f'{node["path"]}:{node["start"]}',
            file_type="code",
        )
    for edge in graph["edges"]:
        network.add_edge(
            edge["source"],
            edge["target"],
            relation=edge["kind"],
            source_location=edge["line"],
            confidence="EXTRACTED" if edge["confidence"] == "explicit" else "INFERRED",
        )

    communities = cluster(network)
    labels = label_communities_by_hub(network, communities)
    # Graphify replaces its output. Publish only complete, private files and
    # never replace an existing destination, including a symlink.
    with TemporaryDirectory(dir=path.parent) as tmp:
        rendered = Path(tmp) / "graph.html"
        if not to_html(
            network,
            communities,
            str(rendered),
            community_labels=labels,
            node_limit=limit,
            learning_overlay={},
        ):
            raise ValueError("Graphify could not generate a community overview")
        rendered.chmod(0o600)
        path.hardlink_to(rendered)
    return path
