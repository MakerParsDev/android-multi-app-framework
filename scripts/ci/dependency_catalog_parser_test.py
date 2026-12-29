#!/usr/bin/env python3
"""Unit tests for dependency_catalog_parser.py."""

from __future__ import annotations

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))

import dependency_catalog_parser


class DependencyCatalogParserTest(unittest.TestCase):
    def test_strip_comment_removes_unquoted_comment(self) -> None:
        line = 'name = "value" # trailing comment'
        self.assertEqual(
            dependency_catalog_parser.strip_comment(line),
            'name = "value"',
        )

    def test_strip_comment_keeps_hash_inside_double_quotes(self) -> None:
        line = 'pattern = "foo#bar" # real comment'
        self.assertEqual(
            dependency_catalog_parser.strip_comment(line),
            'pattern = "foo#bar"',
        )

    def test_strip_comment_keeps_hash_inside_single_quotes(self) -> None:
        line = "pattern = 'foo#bar' # real comment"
        self.assertEqual(
            dependency_catalog_parser.strip_comment(line),
            "pattern = 'foo#bar'",
        )

    def test_strip_comment_ignores_comment_marker_after_escaped_quote(self) -> None:
        line = r'value = "escaped \" quote # not a comment" # comment'
        self.assertEqual(
            dependency_catalog_parser.strip_comment(line),
            r'value = "escaped \" quote # not a comment"',
        )

    def test_strip_comment_returns_empty_for_comment_only_line(self) -> None:
        self.assertEqual(
            dependency_catalog_parser.strip_comment("   # full line comment"),
            "",
        )


if __name__ == "__main__":
    unittest.main()
