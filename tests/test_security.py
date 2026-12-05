"""Untrusted YAML must not inject DOT syntax or hang the renderer."""

import networkx as nx
import pydot
import pytest
import yaml
from click.testing import CliRunner

from yaml2dot import legacy_renderer, renderer
from yaml2dot.__main__ import render_yaml

INJECTION_KEYS = [
    '"q:" [image="/etc/passwd"]; "z"',  # looks pre-quoted, used to be emitted verbatim
    '<x> [image="/etc/hosts"]; <y>',  # looks like an HTML ID/label
    '<<IMG SRC="/etc/passwd"/>>',  # HTML label that reads a local file
    "tail\\",  # trailing backslash escaped the closing quote
    'x" image="/etc/passwd" label="pwn',
    "multi\nline:value",
]


def _round_trip(graph: nx.MultiDiGraph) -> pydot.Dot:
    dot = nx.drawing.nx_pydot.to_pydot(graph).to_string()
    parsed = pydot.graph_from_dot_data(dot)
    assert parsed, f"Generated DOT does not parse:\n{dot}"
    return parsed[0]


@pytest.mark.parametrize("render", [renderer.render, legacy_renderer.render])
@pytest.mark.parametrize("key", INJECTION_KEYS)
def test_untrusted_text_cannot_inject_dot(render, key):
    data = {key: {key: key}} if render is renderer.render else {key: key}
    graph = _round_trip(render(data))

    allowed = {
        "label",
        "fontname",
        "fontsize",
        "margin",
        "fillcolor",
        "penwidth",
        "style",
        "shape",
    }
    for node in graph.get_nodes():
        assert set(node.get_attributes()) <= allowed
        label = node.get_attributes().get("label", "")
        assert not label.startswith("<"), "label must not be an HTML label"
    for edge in graph.get_edges():
        assert set(edge.get_attributes()) <= {"key", "arrowhead", "penwidth"}


def test_colon_key_with_children_connects_to_real_node():
    graph = renderer.render([{"a:b": {"c": "d"}}])
    # Every edge endpoint must be a real, labelled node (no phantom nodes).
    for source, target in graph.edges():
        assert "label" in graph.nodes[source]
        assert "label" in graph.nodes[target]


@pytest.mark.parametrize("render", [renderer.render, legacy_renderer.render])
def test_recursive_anchor_is_rejected(render):
    data = yaml.safe_load("a: &a [*a]")
    with pytest.raises(ValueError, match="recursive"):
        render(data)


def _alias_bomb(levels: int) -> str:
    doc = "a0: &a0 [x,x,x,x,x,x,x,x,x,x]\n"
    for i in range(1, levels + 1):
        doc += f"a{i}: &a{i} [" + ",".join([f"*a{i - 1}"] * 10) + "]\n"
    return doc


@pytest.mark.parametrize("render", [renderer.render, legacy_renderer.render])
def test_alias_bomb_is_rejected(render):
    data = yaml.safe_load(_alias_bomb(9))
    with pytest.raises(ValueError, match="expands to more than"):
        render(data)


def test_shared_aliases_within_limit_still_render():
    data = yaml.safe_load("base: &b {x: 1}\none: *b\ntwo: *b\n")
    graph = renderer.render([data])
    assert graph.number_of_nodes() > 0


def test_cli_reports_rejected_input(tmp_path):
    bad = tmp_path / "bomb.yaml"
    bad.write_text("a: &a [*a]\n")
    result = CliRunner().invoke(
        render_yaml,
        [f"--input-file={bad}", f"--output-file={tmp_path / 'out.dot'}"],
    )
    assert result.exit_code != 0
    assert "recursive" in result.output
