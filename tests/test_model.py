"""Offline tests: no contest quota is used."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from agent import model


class ModelTests(unittest.TestCase):
    def test_key_from_private_file_and_environment(self):
        with TemporaryDirectory() as d:
            key_file = Path(d) / "key"
            key_file.write_text("test-key\n")
            with patch.object(model, "KEY_FILE", key_file), patch.dict(os.environ, {}, clear=True):
                self.assertEqual(model.get_api_key(), "test-key")
                with patch.dict(os.environ, {"TEAM_API_KEY": "env-key"}):
                    self.assertEqual(model.get_api_key(), "env-key")
                key_file.write_text("")
                with self.assertRaises(RuntimeError):
                    model.get_api_key()

    def test_chat_parameters_and_streaming(self):
        client = Mock()
        messages = [{"role": "user", "content": "test"}]
        tools = [{"type": "function", "function": {"name": "try_test"}}]
        result = model.chat(messages, max_tokens=32, stream=True,
                            client=client, tools=tools)
        client.chat.completions.create.assert_called_once_with(
            model="Qwen/Qwen3-Coder-Next", messages=messages, max_tokens=32,
            stream=True, tools=tools)
        self.assertIs(result, client.chat.completions.create.return_value)

    def test_ask(self):
        client = Mock()
        response = Mock()
        response.choices = [Mock(message=Mock(content="OK"))]
        client.chat.completions.create.return_value = response
        self.assertEqual(model.ask("test", client=client), "OK")

    def test_client_configuration(self):
        # The actual SDK is optional for offline core tests.
        import importlib.util
        if importlib.util.find_spec("openai") is None:
            self.skipTest("openai SDK not installed")
        with patch.object(model, "get_api_key", return_value="test-key"), patch("openai.OpenAI") as factory:
            model.get_client()
            factory.assert_called_once_with(
                base_url="https://hack-contest.hse-hack-club.ru/v1",
                api_key="test-key", timeout=90.0, max_retries=0)
