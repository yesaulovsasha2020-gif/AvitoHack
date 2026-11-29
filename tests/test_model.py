"""Offline tests: no contest quota is used."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from agent import model


class ModelTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"AVITOHACK_API_PROVIDER": "contest", "AVITOHACK_DIRECT_HTTP": "0"})
        env.start()
        self.addCleanup(env.stop)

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

    def test_groq_provider_is_opt_in_and_separate(self):
        with TemporaryDirectory() as d:
            key = Path(d) / "groq"
            key.write_text("test-groq")
            with patch.dict(os.environ, {"AVITOHACK_API_PROVIDER":"groq","TEAM_API_KEY":"contest"}, clear=True), patch.object(model,"GROQ_KEY_FILE",key):
                self.assertEqual(model.get_api_key(),"test-groq")
                self.assertEqual(model.connection_settings()[0],"https://api.groq.com/openai/v1")
                client=Mock()
                model.chat([{"role":"user","content":"JSON please"}],client=client,max_tokens=256,response_format={"type":"json_object"})
                args=client.chat.completions.create.call_args.kwargs
                self.assertEqual(args["model"],"openai/gpt-oss-120b")
                self.assertEqual(args["max_completion_tokens"],256)
                self.assertEqual(args["reasoning_effort"],"low")
                self.assertNotIn("max_tokens",args)

    def test_openrouter_free_backend_and_local_file(self):
        with TemporaryDirectory() as d:
            fallback = Path(d) / "router-api.txt"
            fallback.write_text("test-router")
            private = Path(d) / "private"
            with patch.dict(os.environ, {"AVITOHACK_API_PROVIDER":"openrouter","TEAM_API_KEY":"contest"}, clear=True), patch.object(model,"OPENROUTER_KEY_FILE",private), patch.object(model,"OPENROUTER_LOCAL_FILE",fallback):
                self.assertEqual(model.get_api_key(),"test-router")
                private.write_text("test-private")
                self.assertEqual(model.get_api_key(),"test-private")
                second = Path(d) / "api2.txt"
                second.write_text("test-second")
                with patch.dict(os.environ, {"AVITOHACK_OPENROUTER_KEY_FILE":str(second)}):
                    self.assertEqual(model.get_api_key(),"test-second")
                    with patch.dict(os.environ, {"OPENROUTER_API_KEY":"test-env"}):
                        self.assertEqual(model.get_api_key(),"test-env")
                self.assertEqual(model.connection_settings()[0],"https://openrouter.ai/api/v1")
                client=Mock()
                model.chat([{"role":"user","content":"JSON please"}],client=client,max_tokens=256,response_format={"type":"json_object"})
                args=client.chat.completions.create.call_args.kwargs
                self.assertEqual(args["model"],"particle-ai/particle-1:free")
                self.assertEqual(args["max_tokens"],256)
                self.assertNotIn("reasoning_effort",args)
                with patch.dict(os.environ, {"AVITOHACK_OPENROUTER_MODEL":"qwen/qwen3-coder-next"}):
                    with self.assertRaises(RuntimeError):
                        model.connection_settings()
                with patch.dict(os.environ, {"AVITOHACK_OPENROUTER_MODEL":"google/gemma-4-31b-it:free"}):
                    self.assertEqual(model.connection_settings()[1],"google/gemma-4-31b-it:free")

    def test_api_error_diagnostics_do_not_include_exception_text(self):
        from agent.api_errors import error_info
        try:
            raise ValueError("private-test-value")
        except ValueError as exc:
            info=error_info(exc)
        self.assertEqual(info["type"],"ValueError")
        self.assertTrue(info["trace_locations"])
        self.assertNotIn("private-test-value",str(info))

    def test_explicit_direct_http_client(self):
        with patch.dict(os.environ, {"AVITOHACK_DIRECT_HTTP":"1"}), patch.object(model,"get_api_key",return_value="test-key"), patch("openai.DefaultHttpxClient") as http, patch("openai.OpenAI") as factory:
            model.get_client()
            http.assert_called_once_with(trust_env=False)
            self.assertIs(factory.call_args.kwargs["http_client"],http.return_value)

    def test_invalid_proxy_error_is_sanitized(self):
        with patch.dict(os.environ, {"AVITOHACK_DIRECT_HTTP":"0"}), patch.object(model,"get_api_key",return_value="test-key"), patch("openai.OpenAI",side_effect=ValueError("Unknown scheme for proxy URL private-test-value")):
            with self.assertRaisesRegex(RuntimeError,"Invalid system proxy scheme") as ctx:
                model.get_client()
            self.assertNotIn("private-test-value",str(ctx.exception))

    def test_ollama_local_backend(self):
        with patch.dict(os.environ, {"AVITOHACK_API_PROVIDER":"ollama"}, clear=True):
            self.assertEqual(model.connection_settings()[0],"http://127.0.0.1:11434/v1")
            self.assertEqual(model.get_api_key(),"ollama")
            client=Mock()
            model.chat([{"role":"user","content":"JSON"}],client=client,max_tokens=256,response_format={"type":"json_object"})
            args=client.chat.completions.create.call_args.kwargs
            self.assertEqual(args["model"],"avitohack-qwen35:4b")
            self.assertEqual(args["reasoning_effort"],"none")
            self.assertEqual(args["max_tokens"],256)
