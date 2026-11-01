import json
import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).parent
NODE = os.environ.get('PROVENANCE_NODE', '/run/current-system/sw/bin/node')
PARSER = os.environ.get('PROVENANCE_PARSER', '/nix/store/90jcg19xa9lg2r0s6cr9098dxgp6hh5q-omniroute-runtime-cf690178-public-manifests/node_modules/@babel/parser/lib/index.js')


def classify(source, match, secret, line=1, rule='generic-api-key'):
    payload = {'source': source, 'match': match, 'secret': secret, 'line': line, 'rule': rule}
    result = subprocess.run([NODE, str(ROOT/'classify-ast.cjs'), PARSER], input=json.dumps(payload), capture_output=True, text=True, timeout=10)
    if result.returncode != 0:
        raise AssertionError(f'classifier failed with code {result.returncode}')
    return json.loads(result.stdout)['nonliteral']


class ScannerAstTest(unittest.TestCase):
    def test_valid_declarator(self):
        self.assertTrue(classify('var z=q.exampleProperty;', 'z=q.exampleProperty', 'z=q.exampleProperty'))

    def test_valid_member(self):
        self.assertTrue(classify('var z=q.exampleProperty;', 'z=q.exampleProperty', 'q.exampleProperty'))

    def test_string_comment_and_unsafe_node(self):
        cases = [
            ('var z="z=q.exampleProperty";', 'z=q.exampleProperty', 'z=q.exampleProperty'),
            ('/* z=q.exampleProperty */ var x=0;', 'z=q.exampleProperty', 'z=q.exampleProperty'),
            ('var z=q["exampleProperty"];', 'z=q["exampleProperty"]', 'z=q["exampleProperty"]'),
            ('var z=q.exampleProperty();', 'z=q.exampleProperty()', 'z=q.exampleProperty()'),
        ]
        for args in cases:
            with self.subTest(source=args[0]): self.assertFalse(classify(*args))

    def test_fail_closed_ambiguity_and_wrong_rule(self):
        self.assertFalse(classify('var z=q.exampleProperty; var z=q.exampleProperty;', 'z=q.exampleProperty', 'z=q.exampleProperty'))
        self.assertFalse(classify('var z=q.exampleProperty;', 'z=q.exampleProperty', 'z=q.exampleProperty', rule='private-key'))
        self.assertFalse(classify('var z=q.exampleProperty;', 'z=q.exampleProperty', 'z=q.exampleProperty', line=2))

    def test_literal_on_same_line_is_not_hidden(self):
        source = 'var z=q.exampleProperty; const x="synthetic-private-key-like-literal";'
        self.assertTrue(classify(source,'z=q.exampleProperty','z=q.exampleProperty'))
        self.assertFalse(classify(source,'x="synthetic-private-key-like-literal"','synthetic-private-key-like-literal'))


if __name__ == '__main__': unittest.main()
