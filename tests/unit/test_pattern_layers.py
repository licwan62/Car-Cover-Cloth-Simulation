"""The sewing solver must see panels only, even when artwork is nested."""

import unittest
import xml.etree.ElementTree as ET

from scripts.illustrator import generate_sewing_svg as svg


class PatternLayers(unittest.TestCase):
    def test_artwork_survives_pairing_and_viewport_conversion(self):
        source = ET.fromstring("""
        <svg width="500mm" height="500mm" viewBox="10 5 100 100">
          <g id="Panels">
            <path d="M10 5H110L100 25H20Z"/>
            <path d="M10 45V55H110V45Z"/>
            <path d="M10 75H110L100 95H20Z"/>
            <g transform="translate(10 5)">
              <g data-name="DECO-2">
                <polygon points="50,70 45,78.66 55,78.66"/>
                <polygon style="display:none" points="0,0 1,0 0,1"/>
              </g>
            </g>
          </g>
          <g id="dimension">
            <path d="M40 95c0 -3 2 -5 5 -5s5 2 5 5Z" stroke-width=".5"/>
            <line x1="20" x2="20" y1="95" y2="105"/>
            <text x="32.5" y="100">12.5</text>
            <text>title</text>
            <polygon points="0,0 1,0 0,1"/>
          </g>
        </svg>""")
        before = ET.tostring(source)
        clean = svg.without_dimensions(source)
        result = svg.convert_tree(source)
        self.assertEqual(ET.tostring(source), before)
        self.assertEqual(
            [ET.tostring(g) for g in result[:3]], [ET.tostring(g) for g in svg.convert_tree(clean)]
        )
        defs = result[3]
        self.assertEqual(defs.get("data-mm-per-unit"), "5.0")
        self.assertEqual([g.get("id") for g in defs], ["Deco", "Dimensions"])
        self.assertEqual(len(defs[0]), 1)
        self.assertEqual(defs[0][0].get("transform"), "translate(10 5)")
        self.assertEqual(len(defs[1]), 3)
        self.assertEqual(defs[1][-1].text, "12.5")
        self.assertEqual(defs[1][0].get("d").count("C"), 2)
        rebuilt = ET.Element("svg", {"data-stitch-layout": "reconstructed-mm"})
        svg.carry_artwork(source, rebuilt, 10)
        self.assertEqual(rebuilt[0].get("data-to-panel"), "matrix(5.0 0 0 5.0 -50.0 -25.0)")
