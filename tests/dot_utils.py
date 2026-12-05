"""Helpers for comparing DOT files by graph structure rather than raw text.

pydot's serializer changes attribute order, quoting and whitespace between
releases, so byte-for-byte comparison of DOT output is brittle. These helpers
parse a DOT file and reduce it to a canonical, comparable form.
"""

from collections import Counter
from pathlib import Path

import pydot


def _unquote(value) -> str:
    text = str(value)
    if len(text) >= 2 and text[0] == text[-1] == '"':
        text = text[1:-1]
    return text


def _attrs(obj) -> frozenset:
    return frozenset(
        (_unquote(k), _unquote(v)) for k, v in obj.get_attributes().items()
    )


def canonical_dot(path: str | Path) -> dict:
    """Parse a DOT file into a canonical structure of graph, node and edge attrs."""
    graphs = pydot.graph_from_dot_file(str(path))
    assert graphs, f"Could not parse DOT file: {path}"
    graph = graphs[0]

    nodes = {
        _unquote(node.get_name()): _attrs(node)
        for node in graph.get_nodes()
        if _unquote(node.get_name()) not in ("node", "edge", "graph")
    }
    edges = Counter(
        (_unquote(edge.get_source()), _unquote(edge.get_destination()), _attrs(edge))
        for edge in graph.get_edges()
    )
    return {
        "directed": graph.get_type() == "digraph",
        "graph_attrs": _attrs(graph),
        "nodes": nodes,
        "edges": edges,
    }


def assert_dot_equivalent(actual: str | Path, expected: str | Path):
    assert canonical_dot(actual) == canonical_dot(expected)
