"""Matroska TargetTypeValue default equivalence; real tag loss stays rejected."""
import tempfile
from pathlib import Path
import unittest
from unittest import mock

import fixseek


class TagTargetTests(unittest.TestCase):
    def manifest(self, targets, *, value='Uploader', text='ZeiZ', nested=''):
        xml = ('<Tags><Tag>' + targets + '<Simple><Name>' + value
               + '</Name><String>' + text + '</String>' + nested
               + '</Simple></Tag></Tags>')
        def extract(argv):
            Path(argv[-1]).write_text(xml)
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(fixseek, '_run', side_effect=extract):
                return fixseek._semantic_tags(Path('fixture.mkv'), mkvextract='mkvextract',
                                              temporary=Path(directory))

    def test_explicit_default_equals_empty_targets(self):
        self.assertEqual(self.manifest('<Targets><TargetTypeValue>50</TargetTypeValue></Targets>'),
                         self.manifest('<Targets/>'))

    def test_explicit_default_equals_omitted_targets(self):
        self.assertEqual(self.manifest('<Targets><TargetTypeValue>50</TargetTypeValue></Targets>'),
                         self.manifest(''))

    def test_default_does_not_hide_target_level_change(self):
        self.assertNotEqual(self.manifest('<Targets/>'),
                            self.manifest('<Targets><TargetTypeValue>30</TargetTypeValue></Targets>'))

    def test_track_uid_preserved(self):
        a = '<Targets><TrackUID>123</TrackUID>{}</Targets>'
        self.assertEqual(self.manifest(a.format('<TargetTypeValue>50</TargetTypeValue>')),
                         self.manifest(a.format('')))
        self.assertNotEqual(self.manifest(a.format('')), self.manifest('<Targets/>'))

    def test_target_name_change_rejected(self):
        self.assertNotEqual(self.manifest('<Targets><TargetType>MOVIE</TargetType></Targets>'),
                            self.manifest('<Targets><TargetType>EPISODE</TargetType></Targets>'))

    def test_tag_text_change_rejected(self):
        self.assertNotEqual(self.manifest('<Targets/>'), self.manifest('<Targets/>', text='changed'))

    def test_nested_tag_loss_rejected(self):
        self.assertNotEqual(self.manifest('<Targets/>', nested='<Simple><Name>source</Name><String>x</String></Simple>'),
                            self.manifest('<Targets/>'))

    def test_unknown_target_field_loss_rejected(self):
        self.assertNotEqual(self.manifest('<Targets><Unknown>preserve</Unknown></Targets>'),
                            self.manifest('<Targets/>'))


if __name__ == '__main__':
    unittest.main()
