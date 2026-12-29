#!/usr/bin/env python3
"""Run with python3 tests/test_orientation.py, without Calibre installed."""
import importlib.util
from pathlib import Path
from xml.etree import ElementTree

spec = importlib.util.spec_from_file_location(
    'orientation_engine', Path(__file__).resolve().parents[1] / 'orientation_engine.py')
engine = importlib.util.module_from_spec(spec)
spec.loader.exec_module(engine)


def test_tcy_preserves_character_references():
    source = '<p>Q&amp;A&#160;&#xA0;12</p>'
    wrapped = engine._html_wrap_tcy(source)
    assert wrapped == (
        '<p><span class="tcy">Q</span>&amp;<span class="tcy">A</span>'
        '&#160;&#xA0;<span class="tcy">12</span></p>'
    ), wrapped
    assert ''.join(ElementTree.fromstring(wrapped).itertext()) == ElementTree.fromstring(source).text
    assert engine._html_wrap_tcy(wrapped) == wrapped
    assert engine._html_unwrap_tcy(wrapped) == source


if __name__ == '__main__':
    test_tcy_preserves_character_references()
