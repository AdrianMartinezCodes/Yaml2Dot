import re
from collections import deque
from typing import Any, Final

import networkx as nx

SEPARATOR: Final = "__"
HANDLE_COLON: Final = "---"

# Upper bound on the number of containers, keys and scalars in the input once
# YAML aliases are expanded. Anchors/aliases let a tiny document expand
# exponentially ("billion laughs"), which would make rendering hang.
MAX_EXPANDED_ELEMENTS: Final = 1_000_000

# pydot writes strings that already look like a quoted ID ("...") or an HTML
# label (<...>) verbatim, and does not escape backslashes. Input text with that
# shape could otherwise inject DOT statements or attributes (e.g. `image=`).
_PYDOT_VERBATIM = re.compile(r'".*"|<.*>', re.DOTALL)


def dot_escape(text: str) -> str:
    """Return ``text`` as a quoted, escaped DOT string."""
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
    )
    return f'"{escaped}"'


def dot_safe(text: str) -> str:
    """
    Quote and escape ``text`` when pydot would emit it unsafely or networkx
    would reject it (colons), so it is always read back as literal text.
    Plain identifiers are returned unchanged and left for pydot to quote.
    """
    if ":" in text or "\\" in text or _PYDOT_VERBATIM.fullmatch(text):
        return dot_escape(text)
    return text


def check_data_size(data: Any, limit: int = MAX_EXPANDED_ELEMENTS) -> None:
    """
    Raise ValueError if ``data`` contains a reference cycle (a recursive YAML
    anchor) or expands to more than ``limit`` elements once shared references
    (YAML aliases) are counted at every place they are used.
    """
    sizes: dict[int, int] = {}
    in_progress = set()
    stack = [(data, False)]

    def children(node):
        return node.values() if isinstance(node, dict) else node

    while stack:
        node, finished = stack.pop()
        if not isinstance(node, (dict, list)):
            continue
        node_id = id(node)
        if finished:
            in_progress.discard(node_id)
            total = 1 + (len(node) if isinstance(node, dict) else 0)
            for child in children(node):
                is_container = isinstance(child, (dict, list))
                total += sizes[id(child)] if is_container else 1
            if total > limit:
                raise ValueError(
                    f"Input expands to more than {limit} elements "
                    "(check for nested YAML aliases)."
                )
            sizes[node_id] = total
            continue
        if node_id in sizes:
            continue
        if node_id in in_progress:
            raise ValueError("Input contains a recursive YAML anchor.")
        in_progress.add(node_id)
        stack.append((node, True))
        for child in children(node):
            if isinstance(child, (dict, list)):
                if id(child) in in_progress:
                    raise ValueError("Input contains a recursive YAML anchor.")
                if id(child) not in sizes:
                    stack.append((child, False))


def _node_id(name: str) -> str:
    """Internal node ID for a path: colons are not valid in unquoted DOT IDs."""
    return name.replace(":", HANDLE_COLON)


def create_graph(rankdir: str = "LR") -> nx.MultiDiGraph:
    """
    Creates a new directed graph with specified layout direction.

    Parameters:
    - rankdir (str, optional): The direction of the graph layout. Defaults to "LR" (left to right).

    Returns:
    - nx.MultiDiGraph: A new directed graph.
    """
    graph = nx.MultiDiGraph()
    graph.graph["graph"] = {"rankdir": rankdir}
    return graph


def add_node(
    graph: nx.MultiDiGraph, node_name: str, parent: str, node_attrs: dict[str, Any]
) -> None:
    # Handle empty node names or other specific conditions
    if not node_name.strip():
        # Skip adding the node, or handle it differently based on your requirements
        return
    # Parent and child go through the same mapping so edges always connect
    # to the node that was actually added.
    node_name = _node_id(node_name)
    if graph.has_node(node_name):
        return

    graph.add_node(node_name, label=node_name, **node_attrs)

    if parent is not None:
        graph.add_edge(_node_id(parent), node_name, arrowhead="none", penwidth="2.0")


def process_data_bfs(
    data: Any,
    graph: nx.MultiDiGraph,
    node_attrs: dict[str, Any],
    file_num=0,
    multi_view=False,
    first_level=False,
) -> None:
    if multi_view:
        node = [(data, "", None)]
    else:
        node = [(data, str(file_num), None)]
    queue = deque(node)  # Initialize with the root data

    while queue:
        current_data, parent_path, parent_node = queue.popleft()

        if isinstance(current_data, dict):
            if first_level:
                first_level = False
                items = reversed(current_data.items())
            else:
                items = current_data.items()
            for key, value in items:
                child_path = f"{parent_path}{SEPARATOR}{key}" if parent_path else key
                if not graph.has_node(child_path):
                    add_node(graph, child_path, parent_node, node_attrs)

                # Process the value
                if isinstance(value, (dict, list)):
                    queue.append((value, child_path, child_path))
                else:
                    value_path = f"{child_path}{SEPARATOR}{value}"
                    if not graph.has_node(value_path):
                        add_node(graph, value_path, child_path, node_attrs)

        elif isinstance(current_data, list):
            for item in current_data[::-1]:
                if isinstance(item, (dict, list)):
                    # Enqueue the item for processing without creating a separate node for the index
                    item_path = (
                        f"{parent_path}{SEPARATOR}{item}"  # Unique path for each item
                    )
                    if not graph.has_node(item_path):
                        queue.append((item, parent_path, parent_path))
                else:
                    # Process simple list items as values directly under the parent
                    value_path = f"{parent_path}{SEPARATOR}{item}"
                    if not graph.has_node(value_path):
                        add_node(graph, value_path, parent_path, node_attrs)


def rename_nodes_for_rendering(graph: nx.MultiDiGraph) -> nx.MultiDiGraph:
    """
    Labels each node with only the last part of its path, and makes node IDs
    and labels safe to serialize as DOT. Returns the resulting graph.
    """
    for node in graph.nodes:
        # Use only the last part of the path as the label
        new_label = node.split(SEPARATOR)[-1].replace(HANDLE_COLON, ":")
        graph.nodes[node]["label"] = dot_safe(new_label)

    mapping = {node: dot_safe(node) for node in graph.nodes if dot_safe(node) != node}
    if mapping:
        graph = nx.relabel_nodes(graph, mapping, copy=True)
    return graph


def render(
    data: list[dict[str, Any]],
    user_node_attrs: dict[str, Any] | None = None,
    rankdir: str = "LR",
    multi_view=False,
    round_robin=False,
    shape="rounded",
) -> nx.MultiDiGraph:
    """
    Renders a list of Python dictionaries (from YAML documents) into a directed graph using NetworkX.

    Parameters:
    - data (List[Dict[str, Any]]): The list of Python dictionaries to render, each representing a YAML document.
    - user_node_attrs (Dict[str, Any], optional): User-defined attributes for each node.
    - rankdir (str, optional): The direction of the graph layout. Defaults to "LR" (left to right).
    - multi_view (bool, optional): Flag to indicate multiple YAML document rendering. Disables round robin style.
    - round_robin (bool,optional): Flag to indicate if the library will assign node shapes automatically
    - shape (str,optional): User specified custom shape for nodes. This option is ignored if round_robin is True.

    Returns:
    - nx.MultiDiGraph: The resulting directed graph.

    Raises:
    - ValueError: If the data has a recursive anchor or expands past MAX_EXPANDED_ELEMENTS.
    """
    check_data_size(data)
    graph = create_graph(rankdir)

    # Define default node attributes if not provided by the user
    default_node_attrs = {
        "fontname": "Fira Mono",
        "fontsize": "10",
        "margin": "0.3,0.1",
        "fillcolor": "#fafafa",
        "penwidth": 2.0,
        "style": "rounded",
        "shape": shape,
    }
    data = [data] if not isinstance(data, list) else data
    node_attrs = {**default_node_attrs, **(user_node_attrs or {})}
    if multi_view:
        round_robin = False

    shapes = ["rounded", "ellipse"]
    for index, document in enumerate(reversed(data)):
        # Select shape in a round-robin fashion from the shapes list
        if round_robin:
            shape = shapes[index % len(shapes)]
            # Update node attributes with the selected shape for this document
            document_node_attrs = {**node_attrs, "shape": shape}
        else:
            document_node_attrs = node_attrs
        process_data_bfs(
            document,
            graph,
            document_node_attrs,
            file_num=index,
            multi_view=multi_view,
            first_level=True,
        )

    return rename_nodes_for_rendering(graph)
