from __future__ import annotations

from typing import Any

from .compiler import ObjectEmitter, _color, _input_id, _num, _var


def _make_network(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    topology = p["__network_topology__"]
    constructor = "DiGraph" if topology.directed else "Graph"
    layout = f"layout='tree', root_vertex={int(p['root_vertex'])}" if "root_vertex" in p else f"layout={p['layout']!r}"
    return (f"{constructor}({list(topology.vertices)!r}, {list(topology.edges)!r}, "
            f"{layout}, layout_scale={_num(p['size'])}, labels={p['show_vertex_numbers']!r}, "
            f"vertex_config={{'color': {_color(p['vertex_color'])}}}, "
            f"edge_config={{'color': {_color(p['edge_color'])}, 'stroke_width': 3}})")


def _traversal(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    graph = _var(_input_id(inputs, "graph"))
    color = _color(p["color"])
    labels = (f"Text({str(index)!r}, color={color}, font_size=26).next_to({graph}.vertices[{vertex}], UP, buff=0.09)"
              for index, vertex in enumerate(p["__network_selection__"], start=1))
    return f"VGroup({', '.join(labels)})"


def _edge_highlights(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    graph, color = _var(_input_id(inputs, "graph")), _color(p["color"])
    edges = (f"{graph}.edges[{key!r}].copy().set_color({color}).set_stroke(width=7)"
             for key in p["__network_selection__"])
    return f"VGroup({', '.join(edges)})"


def _vertex_rings(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    graph = _var(_input_id(inputs, "graph"))
    palette = [p["color"], p.get("other_color", "#58a6ff"), "#91d4bd", "#cc98ff", "#ff8099",
               "#ffe37b", "#53d6de", "#ff9866", "#b1d66e"]
    rings = []
    for vertex, index in p["__network_selection__"]:
        marker = f"{graph}.vertices[{vertex}]"
        rings.append(f"Circle(radius={marker}.width / 2 + 0.07, color={_color(palette[index])}, "
                     f"stroke_width=5).move_to({marker})")
    return f"VGroup({', '.join(rings)})"


def _label_vertices(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    graph, color = _var(_input_id(inputs, "graph")), _color(p["color"])
    labels = (f"Text({label!r}, color={color}, font_size=22).next_to({graph}.vertices[{vertex}], DOWN, buff=0.1)"
              for vertex, label in p["__network_selection__"])
    return f"VGroup({', '.join(labels)})"


def _label_edges(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    graph, color = _var(_input_id(inputs, "graph")), _color(p["color"])
    labels = (f"Text({label!r}, color={color}, font_size=22).move_to({graph}.edges[{edge!r}].get_center() + UP * 0.18)"
              for edge, label in p["__network_selection__"])
    return f"VGroup({', '.join(labels)})"


def _arrows(p: dict[str, Any], inputs: dict[str, str | list[str]]) -> str:
    graph, color = _var(_input_id(inputs, "graph")), _color(p["color"])
    arrows = (f"Arrow({graph}.vertices[{start}], {graph}.vertices[{end}], buff=0.12, color={color})"
              for start, end in p["__network_selection__"])
    return f"VGroup({', '.join(arrows)})"


def _adjacency_list(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    color = _color(p["color"])
    rows = (f"Text({line!r}, color={color}, font_size=28)" for line in p["__network_selection__"])
    return f"VGroup({', '.join(rows)}).arrange(DOWN, aligned_edge=LEFT, buff=0.18)"


def _adjacency_matrix(p: dict[str, Any], _inputs: dict[str, str | list[str]]) -> str:
    entries = p["__network_selection__"]
    color = _color(p["color"])
    labels = f"[Text(str(vertex), color={color}, font_size=22) for vertex in range(1, {len(entries) + 1})]"
    return (f"Table({entries!r}, row_labels={labels}, col_labels={labels}, "
            f"top_left_entry=Text('v', color={color}, font_size=22), h_buff=0.2, v_buff=0.2, "
            "element_to_mobject=lambda value: Text(str(value), font_size=22), include_outer_lines=True)")


NETWORK_OBJECT_EMITTERS: dict[str, ObjectEmitter] = {
    "network_graph": _make_network,
    "network_directed_edges": _make_network,
    "network_tree": _make_network,
    "network_breadth_first": _traversal,
    "network_depth_first": _traversal,
    "network_path": _edge_highlights,
    "network_spanning_tree": _edge_highlights,
    "network_minimum_spanning_tree": _edge_highlights,
    "network_cycle_highlight": _edge_highlights,
    "network_connected_components": _vertex_rings,
    "network_bipartition": _vertex_rings,
    "network_adjacency_matrix": _adjacency_matrix,
    "network_adjacency_list": _adjacency_list,
    "network_node_labels": _label_vertices,
    "network_edge_labels": _label_edges,
    "network_weight_labels": _label_edges,
    "network_degree_labels": _label_vertices,
    "network_highlight_vertices": _vertex_rings,
    "network_highlight_edges": _edge_highlights,
    "network_route_arrows": _arrows,
}
