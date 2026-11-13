from __future__ import annotations

import importlib.util
import unittest

from catalog_fixture_utils import execute_construct_without_render, object_fixture

from app.compiler import compile_graph
from app.registry import COMPONENT_BY_ID
from app.validator import validate_graph


class StatisticsCatalogTests(unittest.TestCase):
    def histogram(self):
        graph, timeline, config = object_fixture(COMPONENT_BY_ID["statistics.histogram"])
        graph.nodes[0].parameters.update(samples=[0, 1, 1, 3, 4], minimum=0, maximum=4, bins=4)
        return graph, timeline, config

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_histogram_bins_respect_edges_and_connected_axes(self) -> None:
        graph, timeline, config = self.histogram()
        axes_node = next(node for node in graph.nodes if node.component_id == "geometry.axes")
        axes_node.parameters.update(x_min=-1, x_max=5, y_min=0, y_max=4, x_length=12, y_length=4)
        result = compile_graph(graph, timeline, config)
        self.assertTrue(result.valid, result.issues)
        scene = execute_construct_without_render(result.code or "")
        axes, histogram = scene.mobjects
        self.assertEqual(len(histogram), 3)  # The [2, 3) bin is empty.
        centers = [axes.p2c(bar.get_center())[:2].tolist() for bar in histogram]
        for actual, expected in zip(centers, [[0.5, 0.5], [1.5, 1], [3.5, 1]], strict=True):
            self.assertAlmostEqual(actual[0], expected[0])
            self.assertAlmostEqual(actual[1], expected[1])
        self.assertAlmostEqual(histogram[0].width, 2)
        self.assertAlmostEqual(histogram[-1].height, 2)  # The maximum belongs to the final bin.

    def test_histogram_reports_samples_outside_bin_range_on_its_node(self) -> None:
        graph, timeline, _ = self.histogram()
        graph.nodes[0].parameters["maximum"] = 3
        result = validate_graph(graph, timeline)
        self.assertFalse(result.valid)
        self.assertTrue(any(issue.node_id == "result" and "sample" in issue.message.lower()
                            for issue in result.issues), result.issues)

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_regression_and_residuals_use_the_same_fit_in_data_coordinates(self) -> None:
        expected = {
            "statistics.regression_line": [[-2, -3], [2, 5]],
            "statistics.residual_plot": [[-2, -1], [0, 2], [2, -1]],
        }
        for component_id, coordinates in expected.items():
            with self.subTest(component=component_id):
                graph, timeline, config = object_fixture(COMPONENT_BY_ID[component_id])
                graph.nodes[0].parameters["points"] = [[-2, -4], [0, 3], [2, 4]]
                result = compile_graph(graph, timeline, config)
                self.assertTrue(result.valid, result.issues)
                axes, result_object = execute_construct_without_render(result.code or "").mobjects
                points = ([result_object.get_start(), result_object.get_end()]
                          if component_id.endswith("regression_line")
                          else [dot.get_center() for dot in result_object])
                for point, (x, y) in zip(points, coordinates, strict=True):
                    actual_x, actual_y = axes.p2c(point)[:2]
                    self.assertAlmostEqual(actual_x, x)
                    self.assertAlmostEqual(actual_y, y)

    @unittest.skipUnless(importlib.util.find_spec("manim"), "ManimCE is required")
    def test_empirical_cdf_jumps_once_for_tied_samples(self) -> None:
        graph, timeline, config = object_fixture(COMPONENT_BY_ID["statistics.ecdf"])
        graph.nodes[0].parameters.update(samples=[-2, 0, 0, 2])
        result = compile_graph(graph, timeline, config)
        self.assertTrue(result.valid, result.issues)
        axes, cdf = execute_construct_without_render(result.code or "").mobjects
        segments = []
        for segment in cdf:
            start = axes.p2c(segment.get_start())[:2]
            end = axes.p2c(segment.get_end())[:2]
            segments.append(tuple(round(float(value), 8) for value in (*start, *end)))
        self.assertEqual(segments, [
            (-2, 0, -2, 0.25), (-2, 0.25, 0, 0.25),
            (0, 0.25, 0, 0.75), (0, 0.75, 2, 0.75), (2, 0.75, 2, 1),
        ])
