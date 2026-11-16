from __future__ import annotations

from collections import deque
from dataclasses import dataclass, replace
from typing import Any

from .builders import _node, _p, _port

_CATEGORY = "Discrete Math & Networks"
_NETWORK_INPUT = [_port("graph", "Network Graph", "mobject", required=True, requires_capabilities=["network_graph"])]
_UNDIRECTED_INPUT = [_port("graph", "Undirected Network", "mobject", required=True,
                           requires_capabilities=["network_graph", "undirected_network"])]
_DEFAULT_EDGES = [[1, 2], [1, 3], [2, 4], [3, 4], [3, 5]]
_TOPOLOGY = {
    "vertex_count": _p("integer", 5, min=2, max=9),
    "edges": _p("vector_list", _DEFAULT_EDGES, min_items=0, max_items=24),
    "weights": _p("number_list", [], min_items=0, max_items=24, min_value=-100, max_value=100),
    "show_vertex_numbers": _p("boolean", True),
    "size": _p("number", 2.4, min=1, max=3.4),
    "vertex_color": _p("color", "#e1e8f1"),
    "edge_color": _p("color", "#aab6c6"),
}
_LAYOUT = _p("enum", "circular", options=["circular", "spiral", "shell"])
_START = _p("integer", 1, min=1, max=9)
_ACCENT = _p("color", "#f1c27d")
_OTHER = _p("color", "#58a6ff")
_SELECTION = _p("number_list", [2, 4], min_items=1, max_items=9, min_value=1, max_value=9)
_EDGE_SELECTION = _p("vector_list", [[1, 2], [1, 3]], min_items=1, max_items=24)
_ROUTE = _p("number_list", [1, 3, 4], min_items=2, max_items=12, min_value=1, max_value=9)
_LABELS = _p("text_list", ["A", "B", "C", "D", "E"], min_items=1, max_items=24, max_length=18)


def _network(name: str, title: str, description: str, params: dict[str, Any], tags: list[str], subcategory: str,
             *, source: bool = False) -> dict[str, Any]:
    capabilities = ["network_graph"] if name == "directed_edges" else ["network_graph", "undirected_network"]
    return _node(f"network.{name}", title, _CATEGORY, description, f"network_{name}", params,
                 inputs=[] if source else _UNDIRECTED_INPUT if name == "minimum_spanning_tree" else _NETWORK_INPUT,
                 outputs=[_port("object", "Network Graph", "mobject", capabilities=capabilities)] if source else None,
                 tags=tags, subcategory=subcategory)


NETWORK_COMPONENTS = [
    _network("graph", "Undirected Network", "Build a network from numbered vertices and unordered edge pairs. Optional weights follow the same edge order.",
             {**_TOPOLOGY, "layout": _LAYOUT}, ["graph theory", "undirected graph", "network", "edges"], "Graph Structures", source=True),
    _network("directed_edges", "Directed Network", "Connect numbered vertices with arrows. Each edge pair goes from its first vertex to its second.",
             {**_TOPOLOGY, "layout": _LAYOUT}, ["digraph", "directed graph", "arrows", "network"], "Graph Structures", source=True),
    _network("tree", "Rooted Tree", "Arrange a connected acyclic graph in levels beneath a selected root vertex.",
             {**_TOPOLOGY, "edges": {**_TOPOLOGY["edges"], "default": [[1, 2], [1, 3], [2, 4], [2, 5]]},
              "root_vertex": _START}, ["tree", "root", "hierarchy", "parent child"], "Graph Structures", source=True),
    _network("breadth_first", "Breadth First Traversal", "Label visits in breadth-first order from a chosen vertex, one distance layer at a time.",
             {"start_vertex": _START, "color": _ACCENT}, ["BFS", "breadth first search", "traversal", "visit order"], "Traversal"),
    _network("depth_first", "Depth First Traversal", "Label visits in depth-first order by following each branch before backtracking.",
             {"start_vertex": _START, "color": _ACCENT}, ["DFS", "depth first search", "backtracking", "visit order"], "Traversal"),
    _network("path", "Shortest Hop Path", "Highlight a path with the fewest edges between two vertices, respecting arrow directions.",
             {"start_vertex": _START, "end_vertex": {**_START, "default": 4}, "color": _ACCENT},
             ["shortest path", "fewest hops", "unweighted path", "route"], "Traversal"),
    _network("spanning_tree", "Breadth First Spanning Tree", "Highlight the discovery edges of a breadth-first search that reaches all vertices.",
             {"start_vertex": _START, "color": _ACCENT}, ["spanning tree", "discovery edges", "breadth first"], "Traversal"),
    _network("minimum_spanning_tree", "Minimum Spanning Tree", "Connect all vertices at the lowest total edge cost and highlight that tree.",
             {"color": _ACCENT}, ["Kruskal", "MST", "minimum total weight", "edge costs", "weighted graph"], "Traversal"),
    _network("cycle_highlight", "Highlight a Cycle", "Find and highlight a cycle in a network, following arrows when the graph is directed.",
             {"color": _ACCENT}, ["cycle", "closed path", "graph cycle"], "Traversal"),
    _network("connected_components", "Connected Components", "Give each connected region its own color. Directed networks are grouped by weak connectivity.",
             {"color": _ACCENT}, ["components", "connected regions", "disconnected graph", "weak connectivity"], "Graph Properties"),
    _network("bipartition", "Bipartition", "Show two sets of vertices so every edge crosses between the sets. Reports an odd-cycle conflict.",
             {"color": _ACCENT, "other_color": _OTHER}, ["bipartite graph", "two coloring", "odd cycle", "partition"], "Graph Properties"),
    _network("adjacency_matrix", "Adjacency Matrix", "Build a labeled matrix whose rows are sources and columns are destinations. A 1 marks an edge.",
             {"color": _ACCENT}, ["adjacency matrix", "0 1 matrix", "graph representation"], "Graph Properties"),
    _network("adjacency_list", "Adjacency List", "List each vertex and its outgoing neighbors, including vertices without neighbors.",
             {"color": _ACCENT}, ["adjacency list", "neighbors", "graph representation"], "Graph Properties"),
    _network("node_labels", "Vertex Labels", "Place a custom text label beneath each vertex, in vertex number order.",
             {"labels": _LABELS, "color": _ACCENT}, ["vertex labels", "node names", "network labels"], "Annotations"),
    _network("edge_labels", "Edge Labels", "Add a custom text label beside each edge, in the order the edges were entered.",
             {"labels": _LABELS, "color": _ACCENT}, ["edge labels", "relationship names", "network labels"], "Annotations"),
    _network("weight_labels", "Edge Weight Labels", "Display each weight stored on the connected network beside its edge.",
             {"color": _ACCENT}, ["edge weights", "weighted graph", "cost labels", "edge labels"], "Annotations"),
    _network("degree_labels", "Vertex Degree Labels", "Display degrees on undirected vertices and in/out degree pairs on directed vertices.",
             {"color": _ACCENT}, ["vertex degree", "in degree", "out degree", "degree count"], "Annotations"),
    _network("highlight_vertices", "Highlight Vertices", "Ring selected vertices on the connected network.",
             {"vertices": _SELECTION, "color": _ACCENT}, ["highlight vertices", "mark nodes", "vertex subset"], "Annotations"),
    _network("highlight_edges", "Highlight Edges", "Trace selected existing edges on the connected network in an accent color.",
             {"edges": _EDGE_SELECTION, "color": _ACCENT}, ["highlight edges", "mark edges", "edge subset"], "Annotations"),
    _network("route_arrows", "Route Arrows", "Draw arrows in the order of a chosen walk. Each pair of consecutive vertices must have an edge.",
             {"route": _ROUTE, "color": _ACCENT}, ["route arrows", "graph walk", "walk direction", "path direction"], "Annotations"),
]

NETWORK_MANIM_SYMBOLS = {
    "network.graph": ("Graph",),
    "network.directed_edges": ("DiGraph",),
    "network.tree": ("Graph",),
    "network.breadth_first": ("Graph", "Text", "VGroup"),
    "network.depth_first": ("Graph", "Text", "VGroup"),
    "network.path": ("Graph", "Line", "VGroup"),
    "network.spanning_tree": ("Graph", "Line", "VGroup"),
    "network.minimum_spanning_tree": ("Graph", "Line", "VGroup"),
    "network.cycle_highlight": ("Graph", "Line", "VGroup"),
    "network.connected_components": ("Graph", "Circle", "VGroup"),
    "network.bipartition": ("Graph", "Circle", "VGroup"),
    "network.adjacency_matrix": ("Graph", "Table", "Text"),
    "network.adjacency_list": ("Graph", "Text", "VGroup"),
    "network.node_labels": ("Graph", "Text", "VGroup"),
    "network.edge_labels": ("Graph", "Text", "VGroup"),
    "network.weight_labels": ("Graph", "Text", "VGroup"),
    "network.degree_labels": ("Graph", "Text", "VGroup"),
    "network.highlight_vertices": ("Graph", "Circle", "VGroup"),
    "network.highlight_edges": ("Graph", "Line", "VGroup"),
    "network.route_arrows": ("Graph", "Arrow", "VGroup"),
}
NETWORK_SOURCE_KINDS = {item["kind"] for item in NETWORK_COMPONENTS if not item["inputs"]}
NETWORK_OPERATION_KINDS = {item["kind"] for item in NETWORK_COMPONENTS if item["inputs"]}


@dataclass(frozen=True)
class NetworkTopology:
    vertices: tuple[int, ...]
    edges: tuple[tuple[int, int], ...]
    weights: tuple[float, ...]
    directed: bool

    def check_vertex(self, number: float) -> int:
        if int(number) != number or int(number) not in self.vertices:
            raise ValueError(f"Vertex {number:g} is not in the connected graph. Use 1 through {self.vertices[-1]}.")
        return int(number)

    def edge_key(self, start: int, end: int) -> tuple[int, int]:
        return (start, end) if self.directed or start < end else (end, start)

    def neighbors(self, vertex: int, *, weak: bool = False) -> list[int]:
        result = [end for start, end in self.edges if start == vertex]
        if not self.directed or weak:
            result.extend(start for start, end in self.edges if end == vertex)
        return sorted(set(result))

    def breadth_first(self, start: int, *, weak: bool = False) -> dict[int, int | None]:
        parents: dict[int, int | None] = {start: None}
        queue = deque([start])
        while queue:
            vertex = queue.popleft()
            for neighbor in self.neighbors(vertex, weak=weak):
                if neighbor not in parents:
                    parents[neighbor] = vertex
                    queue.append(neighbor)
        return parents


def build_network_topology(kind: str, p: dict[str, Any]) -> NetworkTopology:
    vertices = tuple(range(1, int(p["vertex_count"]) + 1))
    directed = kind == "network_directed_edges"
    edges = []
    for start, end in p["edges"]:
        if any(int(v) != v or int(v) not in vertices for v in (start, end)):
            raise ValueError(f"Edge endpoints must be whole vertex numbers from 1 through {vertices[-1]}.")
        if start == end:
            raise ValueError("An edge must join two different vertices.")
        edges.append((int(start), int(end)) if directed or start < end else (int(end), int(start)))
    if len(set(edges)) != len(edges):
        raise ValueError("Each edge may appear only once.")
    weights = p["weights"]
    if weights and len(weights) != len(edges):
        raise ValueError("Provide one weight per edge, or leave weights empty for unit weights.")
    topology = NetworkTopology(vertices, tuple(edges), tuple(float(w) for w in weights) if weights else (1.0,) * len(edges), directed)
    if kind == "network_tree":
        root = topology.check_vertex(p["root_vertex"])
        if len(edges) != len(vertices) - 1 or len(topology.breadth_first(root)) != len(vertices):
            raise ValueError("A tree must connect every vertex with no cycles.")
    return topology


def _path_edges(graph: NetworkTopology, parents: dict[int, int | None], end: int) -> list[tuple[int, int]]:
    route = []
    child = end
    while (parent := parents[child]) is not None:
        route.append(graph.edge_key(parent, child))
        child = parent
    return list(reversed(route))


def _minimum_spanning_tree(graph: NetworkTopology) -> list[tuple[int, int]]:
    if graph.directed:
        raise ValueError("Minimum spanning tree requires an undirected network.")
    group = {vertex: vertex for vertex in graph.vertices}
    selected = []
    for _weight, (start, end) in sorted(zip(graph.weights, graph.edges, strict=True)):
        source, target = group[start], group[end]
        if source != target:
            selected.append((start, end))
            for vertex in graph.vertices:
                if group[vertex] == target:
                    group[vertex] = source
    if len(selected) != len(graph.vertices) - 1:
        raise ValueError("Minimum spanning tree requires a connected network.")
    return selected


def _bipartition(graph: NetworkTopology) -> list[tuple[int, int]]:
    sides: dict[int, int] = {}
    for root in graph.vertices:
        if root in sides:
            continue
        queue = deque([root])
        sides[root] = 0
        while queue:
            vertex = queue.popleft()
            for neighbor in graph.neighbors(vertex, weak=True):
                if neighbor not in sides:
                    sides[neighbor] = 1 - sides[vertex]
                    queue.append(neighbor)
                elif sides[neighbor] == sides[vertex]:
                    raise ValueError("This network has an odd cycle, so it cannot be split into two sets.")
    return sorted(sides.items())


def resolve_network_operation(kind: str, p: dict[str, Any], graph: NetworkTopology) -> Any:
    if kind == "network_breadth_first":
        start = graph.check_vertex(p["start_vertex"])
        return tuple(graph.breadth_first(start))
    if kind == "network_depth_first":
        visited: dict[int, None] = {}

        def visit(vertex: int) -> None:
            visited[vertex] = None
            for neighbor in graph.neighbors(vertex):
                if neighbor not in visited:
                    visit(neighbor)

        visit(graph.check_vertex(p["start_vertex"]))
        return tuple(visited)
    if kind == "network_path":
        start, end = (graph.check_vertex(p[key]) for key in ("start_vertex", "end_vertex"))
        if start == end:
            raise ValueError("Choose two different vertices for the shortest path.")
        parents = graph.breadth_first(start)
        if end not in parents:
            raise ValueError(f"No path goes from vertex {start} to vertex {end}.")
        return _path_edges(graph, parents, end)
    if kind == "network_spanning_tree":
        parents = graph.breadth_first(graph.check_vertex(p["start_vertex"]))
        if len(parents) != len(graph.vertices):
            raise ValueError("Choose a start vertex that can reach all vertices in the network.")
        return [graph.edge_key(parent, child) for child, parent in parents.items() if parent is not None]
    if kind == "network_minimum_spanning_tree":
        return _minimum_spanning_tree(graph)
    if kind == "network_cycle_highlight":
        for start, end in graph.edges:
            remaining = replace(graph, edges=tuple(edge for edge in graph.edges if edge != (start, end)))
            parents = remaining.breadth_first(end)
            if start in parents:
                return [(start, end), *_path_edges(remaining, parents, start)]
        raise ValueError("The connected network contains no cycle.")
    if kind == "network_connected_components":
        groups: dict[int, int] = {}
        color_index = 0
        for vertex in graph.vertices:
            if vertex not in groups:
                groups.update(dict.fromkeys(graph.breadth_first(vertex, weak=True), color_index))
                color_index += 1
        return sorted(groups.items())
    if kind == "network_bipartition":
        return _bipartition(graph)
    if kind == "network_adjacency_matrix":
        return [[int(column in graph.neighbors(row)) for column in graph.vertices] for row in graph.vertices]
    if kind == "network_adjacency_list":
        return [f"{vertex}: {', '.join(map(str, graph.neighbors(vertex))) or '—'}" for vertex in graph.vertices]
    if kind == "network_node_labels":
        if len(p["labels"]) != len(graph.vertices):
            raise ValueError("Provide one label per vertex in the connected graph.")
        return list(zip(graph.vertices, p["labels"], strict=True))
    if kind == "network_degree_labels":
        return [(vertex, f"{sum(end == vertex for _, end in graph.edges)} / {len(graph.neighbors(vertex))}"
                 if graph.directed else str(len(graph.neighbors(vertex)))) for vertex in graph.vertices]
    if kind in {"network_edge_labels", "network_weight_labels"}:
        labels = p["labels"] if kind == "network_edge_labels" else [f"{weight:g}" for weight in graph.weights]
        if len(labels) != len(graph.edges):
            raise ValueError("Provide one label per edge in the connected graph.")
        return list(zip(graph.edges, labels, strict=True))
    if kind == "network_highlight_vertices":
        return [(vertex, 0) for vertex in dict.fromkeys(graph.check_vertex(value) for value in p["vertices"])]
    if kind in {"network_highlight_edges", "network_route_arrows"}:
        pairs = p["edges"] if kind == "network_highlight_edges" else zip(p["route"], p["route"][1:])
        selection = []
        for source, target in pairs:
            start, end = graph.check_vertex(source), graph.check_vertex(target)
            edge = graph.edge_key(start, end)
            if edge not in graph.edges:
                raise ValueError(f"The connected network has no edge from vertex {start} to vertex {end}.")
            selection.append(edge if kind == "network_highlight_edges" else (start, end))
        return list(dict.fromkeys(selection))
    raise ValueError(f"Unsupported network operation {kind}.")

# Editor presentation overrides (see app/catalog/presentation.py). Only what differs from the shared glossary.
NETWORK_PRESENTATION: dict[str, dict] = {
    "network.directed_edges": {"parameters": {"edges": {"help": "Pairs of vertex numbers. Each arrow goes from the first to the second."}}},
    "network.highlight_edges": {"parameters": {"edges": {"help": "Edges to trace. Each pair must already be an edge of the network."}}},
    "network.node_labels": {"parameters": {"labels": {"help": "One label per vertex, in vertex number order."}}},
    "network.edge_labels": {"parameters": {"labels": {"help": "One label per edge, in the order the edges were entered."}}},
    "network.path": {"parameters": {"start_vertex": {"help": "Number of the vertex where the path starts."}}},
    "network.bipartition": {"parameters": {"color": {"label": "First color", "help": "Color of the first set of vertices."}}},
}
