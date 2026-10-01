"""Chapter language equivalence must preserve all meaningful chapter metadata."""
import tempfile
from pathlib import Path
import unittest
from unittest import mock
import fixseek


class ChapterLanguageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.index = mock.patch.object(fixseek, '_language_index', return_value={
            'eng': 'en', 'en': 'en', 'spa': 'es', 'es': 'es',
            'fra': 'fr', 'fre': 'fr', 'fr': 'fr', 'zho': 'zh', 'zh': 'zh',
        })
        self.index.start()
        self.addCleanup(self.index.stop)

    def digest(self, languages, *, title='Opening', time='00:00:00.000000000', extra='', uid='1'):
        path = Path(self.tmp.name) / 'chapters.xml'
        path.write_text('<Chapters><EditionEntry><EditionUID>1</EditionUID>'
                        '<ChapterAtom><ChapterUID>' + uid + '</ChapterUID>'
                        '<ChapterTimeStart>' + time + '</ChapterTimeStart>'
                        '<ChapterDisplay><ChapterString>' + title + '</ChapterString>'
                        + languages + '</ChapterDisplay>' + extra
                        + '</ChapterAtom></EditionEntry></Chapters>')
        return fixseek._semantic_chapters_sha256(path)

    def test_ietf_only_equals_redundant_legacy(self):
        self.assertEqual(self.digest('<ChapLanguageIETF>en</ChapLanguageIETF>'),
                         self.digest('<ChapterLanguage>eng</ChapterLanguage><ChapLanguageIETF>en</ChapLanguageIETF>'))

    def test_legacy_equals_derived_ietf(self):
        self.assertEqual(self.digest('<ChapterLanguage>eng</ChapterLanguage>'),
                         self.digest('<ChapterLanguage>eng</ChapterLanguage><ChapLanguageIETF>en</ChapLanguageIETF>'))

    def test_aliases_and_case(self):
        self.assertEqual(self.digest('<ChapLanguageIETF>fra-CA</ChapLanguageIETF>'),
                         self.digest('<ChapterLanguage>fre</ChapterLanguage><ChapLanguageIETF>fr-ca</ChapLanguageIETF>'))

    def test_actual_language_change_rejected(self):
        self.assertNotEqual(self.digest('<ChapLanguageIETF>en</ChapLanguageIETF>'),
                            self.digest('<ChapLanguageIETF>es</ChapLanguageIETF>'))

    def test_region_loss_rejected(self):
        self.assertNotEqual(self.digest('<ChapterLanguage>eng</ChapterLanguage><ChapLanguageIETF>en-US</ChapLanguageIETF>'),
                            self.digest('<ChapterLanguage>eng</ChapterLanguage><ChapLanguageIETF>en</ChapLanguageIETF>'))

    def test_script_loss_rejected(self):
        self.assertNotEqual(self.digest('<ChapLanguageIETF>zh-Hant</ChapLanguageIETF>'),
                            self.digest('<ChapLanguageIETF>zh-Hans</ChapLanguageIETF>'))

    def test_unmatched_legacy_change_rejected(self):
        self.assertNotEqual(self.digest('<ChapterLanguage>eng</ChapterLanguage><ChapLanguageIETF>en</ChapLanguageIETF>'),
                            self.digest('<ChapterLanguage>spa</ChapterLanguage><ChapLanguageIETF>en</ChapLanguageIETF>'))

    def test_multiple_languages_order_and_aliases(self):
        self.assertEqual(self.digest('<ChapterLanguage>eng</ChapterLanguage><ChapterLanguage>spa</ChapterLanguage>'),
                         self.digest('<ChapLanguageIETF>es</ChapLanguageIETF><ChapLanguageIETF>en</ChapLanguageIETF>'))

    def test_multiple_languages_loss_rejected(self):
        self.assertNotEqual(self.digest('<ChapLanguageIETF>es</ChapLanguageIETF><ChapLanguageIETF>en</ChapLanguageIETF>'),
                            self.digest('<ChapLanguageIETF>en</ChapLanguageIETF>'))

    def test_non_language_changes_rejected(self):
        base = '<ChapLanguageIETF>en</ChapLanguageIETF>'
        original = self.digest(base)
        for changes in ({'title': 'Changed'}, {'time': '00:00:01.000000000'},
                        {'extra': '<ChapterFlagHidden>1</ChapterFlagHidden>'},
                        {'extra': '<ChapterAtom><ChapterTimeStart>00:00:02.000000000</ChapterTimeStart></ChapterAtom>'}):
            with self.subTest(changes=changes):
                self.assertNotEqual(original, self.digest(base, **changes))

    def test_auto_uids_still_equivalent(self):
        self.assertEqual(self.digest('<ChapLanguageIETF>en</ChapLanguageIETF>', uid='1'),
                         self.digest('<ChapLanguageIETF>en</ChapLanguageIETF>', uid='999'))

    def test_malformed_xml_rejected(self):
        path = Path(self.tmp.name) / 'bad.xml'
        path.write_text('<Chapters>')
        with self.assertRaises(Exception):
            fixseek._semantic_chapters_sha256(path)


if __name__ == '__main__':
    unittest.main()
