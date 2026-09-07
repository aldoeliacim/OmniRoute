import unittest
from qbt_policy import enforce

SAMPLE = '[Preferences]\nWebUI\\AuthSubnetWhitelistEnabled=true\nWebUI\\AuthSubnetWhitelist=0.0.0.0/0\nWebUI\\Password_PBKDF2=@ByteArray(synthetic%value)\nWebUI\\LocalHostAuth=true\n[BitTorrent]\nSession\\TempPath=/wrong\nSession\\TempPathEnabled=false\nSession\\ExcludedFileNames=*.exe\n'

class PolicyTests(unittest.TestCase):
    def test_remote_bypass_disabled_without_destroying_local_integrations(self):
        result = enforce(SAMPLE)
        self.assertIn('WebUI\\AuthSubnetWhitelistEnabled=false\n', result)
        self.assertIn('WebUI\\AuthSubnetWhitelist=127.0.0.1/32\n', result)
        self.assertIn('WebUI\\LocalHostAuth=false\n', result)

    def test_staging_is_on_download_filesystem(self):
        result = enforce(SAMPLE)
        self.assertIn('Session\\TempPath=/downloads/qbt/incomplete\n', result)
        self.assertIn('Session\\TempPathEnabled=true\n', result)

    def test_credentials_and_unrelated_qt_values_survive_byte_exact(self):
        result = enforce(SAMPLE)
        self.assertIn('WebUI\\Password_PBKDF2=@ByteArray(synthetic%value)\n', result)
        self.assertIn('Session\\ExcludedFileNames=*.exe\n', result)
        self.assertEqual(enforce(result), result)

    def test_missing_sections_are_rejected_not_replaced_with_defaults(self):
        with self.assertRaises(ValueError):
            enforce('[Preferences]\nX=y\n')

if __name__ == '__main__':
    unittest.main()
