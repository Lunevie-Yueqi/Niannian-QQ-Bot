import unittest
from unittest.mock import patch

from common import local_settings


class LocalSettingsTests(unittest.TestCase):
    def test_environment_overrides_file_including_explicit_empty_value(self):
        with patch.dict(local_settings._file_values, {"TEST_SETTING": "file"}, clear=True):
            with patch.dict(local_settings.os.environ, {}, clear=True):
                self.assertEqual("file", local_settings.get_setting("TEST_SETTING"))
            with patch.dict(local_settings.os.environ, {"TEST_SETTING": "env"}, clear=True):
                self.assertEqual("env", local_settings.get_setting("TEST_SETTING"))
            with patch.dict(local_settings.os.environ, {"TEST_SETTING": ""}, clear=True):
                self.assertEqual("", local_settings.get_setting("TEST_SETTING", "default"))

    def test_missing_setting_uses_default(self):
        with patch.dict(local_settings._file_values, {}, clear=True):
            with patch.dict(local_settings.os.environ, {}, clear=True):
                self.assertEqual("default", local_settings.get_setting("TEST_SETTING", "default"))
                self.assertEqual([], local_settings.get_json_setting("TEST_SETTING", []))

    def test_json_values_keep_expected_type(self):
        with patch.object(local_settings, "get_setting", return_value='["example"]'):
            self.assertEqual(["example"], local_settings.get_json_setting("TEST_SETTING", []))
        with patch.object(local_settings, "get_setting", return_value='{"example": 1}'):
            with self.assertRaisesRegex(ValueError, "配置类型不正确"):
                local_settings.get_json_setting("TEST_SETTING", [])

    def test_invalid_json_error_does_not_echo_private_value(self):
        with patch.object(local_settings, "get_setting", return_value="private-test-value"):
            with self.assertRaises(ValueError) as raised:
                local_settings.get_json_setting("TEST_SETTING", [])
        self.assertNotIn("private-test-value", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
