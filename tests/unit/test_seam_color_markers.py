"""Test seam-face selection without importing Blender."""

import ast
from pathlib import Path
from types import SimpleNamespace
import unittest


class SeamColorMarkerTests(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).resolve().parents[2] / "scripts/blender/003_cloth_setup.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        wanted = {"is_semantic_seam_group", "_seam_memberships", "semantic_seam_edges", "seam_lengths"}
        nodes = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in wanted
        ]
        namespace = {}
        exec(compile(ast.Module(body=nodes, type_ignores=[]), str(path), "exec"), namespace)
        self.select = namespace["semantic_seam_edges"]
        self.lengths = namespace["seam_lengths"]

    def test_shared_seam_endpoints_are_not_cross_connected(self):
        groups = [SimpleNamespace(name=name, index=i)
                  for i, name in enumerate(("S001_AA", "S002_BB", "S001_AA_A"))]
        vertices = [
            SimpleNamespace(index=i, groups=[SimpleNamespace(group=j, weight=w) for j, w in weights])
            for i, weights in enumerate(([(0, 1), (2, 1)], [(0, 1), (1, 1)],
                                         [(1, 1), (0, .001), (2, 1)]))
        ]
        obj = SimpleNamespace(vertex_groups=groups, data=SimpleNamespace(
            vertices=vertices, polygons=[SimpleNamespace(vertices=(0, 1, 2))]))
        self.assertEqual(self.select(obj), ({(0, 1), (1, 2)}, 3))

    def test_lengths_count_shared_edges_once_per_group_and_exclude_springs(self):
        class Position(float):
            def __sub__(self, other):
                return SimpleNamespace(length=abs(float(self) - float(other)))

        class World:
            def __matmul__(self, x):
                return Position(2 * x)

        names = ("S001_LEFT", "S002_LEFT")
        groups = [SimpleNamespace(name=name, index=i) for i, name in enumerate(names)]
        vertices = [SimpleNamespace(index=i, co=i, groups=[
            SimpleNamespace(group=j, weight=1) for j in memberships])
            for i, memberships in enumerate(((0, 1), (0, 1), (1,)))]
        edges = [SimpleNamespace(vertices=(i, j), is_loose=loose)
                 for i, j, loose in ((0, 1, False), (1, 2, False), (0, 2, True))]
        obj = SimpleNamespace(vertex_groups=groups, matrix_world=World(),
                              data=SimpleNamespace(vertices=vertices, edges=edges))
        self.assertEqual(self.lengths(obj, [names]), {"S001_LEFT": 2, "S002_LEFT": 4})

    def test_marks_only_faces_containing_a_semantic_seam_edge(self):
        groups = [SimpleNamespace(name="S001_TOP", index=2)]
        vertices = [
            SimpleNamespace(index=0, groups=[SimpleNamespace(group=2, weight=1.0)]),
            SimpleNamespace(index=1, groups=[SimpleNamespace(group=2, weight=1.0)]),
            SimpleNamespace(index=2, groups=[]),
            SimpleNamespace(index=3, groups=[SimpleNamespace(group=2, weight=1.0)]),
            SimpleNamespace(index=4, groups=[]),
        ]
        polygons = [
            SimpleNamespace(index=0, vertices=(0, 1, 2)),
            SimpleNamespace(index=1, vertices=(0, 2, 4)),
        ]
        obj = SimpleNamespace(
            vertex_groups=groups,
            data=SimpleNamespace(vertices=vertices, polygons=polygons),
        )

        edges, vertex_count = self.select(obj)

        self.assertEqual(edges, {(0, 1)})
        self.assertEqual(vertex_count, 3)


if __name__ == "__main__":
    unittest.main()
