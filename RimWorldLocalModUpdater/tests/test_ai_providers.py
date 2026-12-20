"""Offline protocol, storage and routing tests. No real credentials or services."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import updater_ai as api
import updater_auto as auto
from updater_catalog import LocalMod
from updater_core import UpdateError

ROWS=[["Sample title","demo.sample"]]
TEXT='{"q":["Sample Mod"]}'


class Providers(unittest.TestCase):
    def test_prefix_only_when_distinct(self):
        for prefix, provider in api.PREFIXES:
            self.assertEqual(api.detect(prefix+"example"),provider)
        for secret in ("sk-example","unknown",""):
            self.assertFalse(api.detect(secret))

    def test_origin_safety(self):
        for base in ["https://example.com?key=secret", "http://example.org/v1",
                     "https://user@example.org/v1", "http://127.0.0.1.example.org",
                     "https://example.org#key", "https://example.org/../v1",
                     "https://example.org/v1/chat/completions", "https://localhost:99999",
                     "https://example.org/a\nb", "https://example.org\\host"]:
            with self.subTest(base=base), self.assertRaises(UpdateError):
                api.service("custom",base)
        self.assertEqual(api.service("openai","https://example.org"),api.DEFAULT)
        self.assertTrue(api.service("custom","http://[::1]:1234/v1").optional_key)
        self.assertTrue(api.service("azure","https://demo.openai.azure.com").base.endswith("/openai/v1"))

    def test_model_filters(self):
        rows=[{"id":"model-a"},{"id":"model-a"},{"id":"openai/gpt-test:free"},{"id":"text-embedding-3-small"},
              {"id":"rerank-1"},{"id":"model-b","active":False},{"id":"model-c","capabilities":{"completion_chat":False}},
              {"id":"bad\nstring"},{"id":"whisper-1"},{"id":"gpt-image-1"},{"id":"text/../bad"},{"id":"X","architecture":{"output_modalities":["image"]}}]
        with patch.object(api,"_request",return_value={"data":rows}) as req:
            self.assertEqual(api.models(api.service("openrouter"),"fake"),["model-a","openai/gpt-test:free"])
            self.assertEqual(req.call_args.args[-1],"/models/user")

    def test_gemini_pages(self):
        pages=[{"models":[{"name":"models/gemini-flash","supportedGenerationMethods":["generateContent"]},
                          {"name":"models/other","supportedGenerationMethods":["embedContent"]}],"nextPageToken":"a+b"},
               {"models":[{"name":"models/gemini-lite"}]}]
        with patch.object(api,"_request",side_effect=pages) as req:
            self.assertEqual(api.models(api.service("google"),"fake"),["gemini-flash","gemini-lite"])
            self.assertIn("pageToken=a%2Bb",req.call_args.args[-1])

    def test_claude_pages(self):
        with patch.object(api,"_request",side_effect=[{"data":[{"id":"claude-a"}],"has_more":True,"last_id":"A"},
                                                      {"data":[{"id":"claude-b"}]}]) as req:
            self.assertEqual(api.models(api.service("anthropic"),"fake"),["claude-a","claude-b"])
            self.assertIn("after_id=A",req.call_args.args[-1])

    def test_cyclic_cursor(self):
        with patch.object(api,"_request",return_value={"data":[],"has_more":True,"last_id":"A"}):
            with self.assertRaises(UpdateError):
                api.models(api.service("anthropic"),"test")

    def test_http_routes(self):
        for provider,svc in api.SERVICES.items():
            with self.subTest(provider=provider):
                conn=Mock()
                res=conn.getresponse.return_value
                res.status=200
                res.read.return_value=b'{"data":[{"id":"text-model"}]}'
                transport="HTTPConnection" if svc.optional_key else "HTTPSConnection"
                with patch.object(api.http.client,transport,return_value=conn) as client:
                    api.models(svc,"" if svc.optional_key else "secret-123")
                    self.assertEqual(client.call_args.args[0],api.urlsplit(svc.base).hostname)
                    method,path,body,headers=conn.request.call_args.args
                    self.assertEqual(method,"GET")
                    self.assertNotIn("secret",path)
                    self.assertIsNone(body)
                    if svc.optional_key:
                        self.assertNotIn("Authorization",headers)
                    elif provider=="google":
                        self.assertEqual(headers["x-goog-api-key"],"secret-123")
                    elif provider=="anthropic":
                        self.assertEqual(headers["x-api-key"],"secret-123")
                    else:
                        self.assertEqual(headers["Authorization"],"Bearer secret-123")
                    conn.close.assert_called_once()

    def test_http_error_is_private(self):
        for code in (301,400,401,403,404,429,500):
            with self.subTest(status=code),patch.object(api.http.client,"HTTPSConnection") as client:
                res=client.return_value.getresponse.return_value
                res.status=code
                res.read.return_value=b"secret-123"
                with self.assertRaises(api.NoCatalog if code==404 else UpdateError) as exc:
                    api.models(api.DEFAULT,"secret-123")
                self.assertNotIn("secret-123",str(exc.exception))
                client.assert_called_once()
                res.read.assert_not_called()

    def test_native_and_compatible_generation(self):
        fragments=[{"type":"text","text":TEXT}]
        counts={"input_tokens":40,"output_tokens":10}
        chat={"choices":[{"message":{"content":"```json\n"+TEXT+"\n```"}}],"usage":{"total_tokens":50}}
        for svc,reply,path in [
                (api.service("anthropic"),{"content":fragments,"usage":counts},"/messages"),
                (api.service("google"),{"candidates":[{"content":{"parts":[{"thought":True,"text":"hidden"},{"text":TEXT}]}}],
                                        "usageMetadata":{"totalTokenCount":50}},"/models/demo:generateContent"),
                (api.service("cohere"),{"message":{"content":fragments},"usage":{"tokens":counts}},"/v2/chat"),
                (api.service("custom","https://example.com/v1"),chat,"/chat/completions"),
                (api.service("responses","https://example.com/v1"),
                 {"output":[{"type":"message","content":[{"type":"output_text","text":TEXT}]}],"usage":{"total_tokens":50}},
                 "/responses"),
                (api.service("ollama"),chat,"/chat/completions"),
                (api.service("openrouter"),chat,"/chat/completions")]:
            with self.subTest(svc=svc), patch.object(api,"_request",return_value=reply) as req:
                self.assertEqual(api.generate(ROWS,"sample-key","demo",svc),(["Sample Mod"],50))
                req.assert_called_once()
                self.assertEqual(req.call_args.args[2],path)
                body=req.call_args.args[3]
                self.assertNotIn("sample-key",json.dumps(body))
                self.assertIn("demo.sample",json.dumps(body))
                self.assertNotIn("tools",body)

    def test_windows_vault_legacy_and_separation(self):
        with tempfile.TemporaryDirectory() as t, patch.object(api,"account_file",return_value=Path(t)/"CloudBackup/account.bin"), \
                patch.object(api,"protect",side_effect=lambda data,decrypt=False:data[::-1]):
            old=api.key_file()
            old.parent.mkdir(parents=True)
            old.write_bytes(b"old-openai-key"[::-1])
            self.assertEqual(api.load_key(),"old-openai-key")
            google=api.service("google")
            self.assertEqual(api.load_key(google),"")
            api.save_key("google-test-key",google)
            self.assertEqual(api.load_key(google),"google-test-key")
            self.assertEqual(api.load_key(),"old-openai-key")
            a=api.service("custom","https://example.com/v1")
            b=api.service("custom","https://example.com/proxy/v1")
            api.save_key("custom-test-key",a)
            self.assertEqual(api.load_key(b),"")
            api.key_file(b).write_bytes(api.key_file(a).read_bytes())
            with self.assertRaises(UpdateError):
                api.load_key(b)

    def test_keyless_discovery_and_separate_caches(self):
        with tempfile.TemporaryDirectory() as t,patch.object(auto,"discover_sources",return_value=((),())), \
                patch.object(api,"generate",return_value=(["Sample Mod"],40)) as ask:
            mod=LocalMod(Path("Private"),"demo.sample","Title",{})
            def run(svc):
                return auto.discover_all([mod],[],Mock(),threading.Event(),Path(t)/"terms.json",model="shared",svc=svc)
            run(None)
            ask.assert_not_called()
            run(api.service("ollama"))
            run(api.service("ollama"))
            ask.assert_called_once()
            run(api.service("lmstudio"))
            self.assertEqual(ask.call_count,2)
