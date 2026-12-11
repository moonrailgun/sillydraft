"""Local-only, transparent recording proxy for explicitly requested benchmark runs."""
import argparse
import http.server
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid


AGY_SEMAPHORE = threading.Semaphore(4)


def agy_prompt(messages):
    parts = [
        "你现在处于无工具纯文本评审模式。严禁调用任何工具、严禁读写任何文件或命令，只根据下方系统指令和输入材料直接输出最终结果。"
    ]
    for msg in messages:
        role = msg.get("role", "user")
        content = msg.get("content", "")
        if isinstance(content, list):
            content = "\n".join(c.get("text", "") for c in content if isinstance(c, dict))
        if role == "system":
            parts.append(f"<system_instructions>\n{content}\n</system_instructions>")
        else:
            parts.append(content)
    return "\n\n".join(parts)


def agy_sse_payload(model, data):
    usage_in = data.get("usage") or {}
    prompt_tokens = usage_in.get("input_tokens") or 0
    completion_tokens = usage_in.get("output_tokens") or 0
    chunk = {
        "id": data.get("conversation_id") or f"agy-{uuid.uuid4().hex[:12]}",
        "object": "chat.completion.chunk",
        "model": model,
        "choices": [{
            "index": 0,
            "delta": {"role": "assistant", "content": data.get("response", "")},
            "finish_reason": "stop",
        }],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": usage_in.get("total_tokens") or (prompt_tokens + completion_tokens),
            "thinking_tokens": usage_in.get("thinking_tokens") or 0,
            "cache_read_tokens": usage_in.get("cache_read_tokens") or 0,
        },
    }
    return f"data: {json.dumps(chunk, ensure_ascii=False)}\n\ndata: [DONE]\n\n".encode("utf-8")


def call_agy(model, payload, timeout=360, runner=None):
    target = model[len("agy/"):]
    prompt = agy_prompt(payload.get("messages") or [])
    sandbox_dir = pathlib.Path(tempfile.gettempdir()) / "agy-judge-empty"
    sandbox_dir.mkdir(parents=True, exist_ok=True)
    cmd = [
        "agy",
        "--model", target,
        "--disable-slash-commands",
        "--output-format", "json",
        "--sandbox",
        "--print-timeout", f"{timeout}s",
        "-p", prompt,
    ]
    with AGY_SEMAPHORE:
        if runner is not None:
            raw_out = runner(cmd, str(sandbox_dir), timeout)
        else:
            proc = subprocess.run(
                cmd,
                cwd=str(sandbox_dir),
                capture_output=True,
                text=True,
                timeout=timeout + 30,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"agy exited {proc.returncode}: {(proc.stderr or proc.stdout).strip()[:400]}")
            raw_out = proc.stdout
    # agy --output-format json prints a single JSON object (occasionally preceded by status lines)
    text = raw_out.strip()
    start = text.rfind("\n{")
    json_str = text[start + 1:] if start != -1 else text
    data = json.loads(json_str)
    if data.get("status") != "SUCCESS":
        raise RuntimeError(f"agy status={data.get('status')}: {json_str[:400]}")
    return agy_sse_payload(model, data)


def route(path):
    match = re.fullmatch(r"/([a-z0-9_-]+)/v1/(chat/completions|models)", path)
    if not match:
        raise ValueError("Invalid benchmark route")
    return match.group(1), "/v1/" + match.group(2)


def upstream_url(upstream, endpoint):
    base = upstream.rstrip("/")
    if base.endswith("/v1") and endpoint.startswith("/v1/"):
        return base + endpoint[3:]
    return base + endpoint


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.forward()

    def do_GET(self):
        self.forward()

    def log_message(self, *_):
        pass

    def forward(self):
        try:
            tag, endpoint = route(self.path)
        except ValueError:
            self.send_error(404)
            return
        directory = self.server.output / tag / "http"
        directory.mkdir(parents=True, exist_ok=True)
        stem = directory / f"{time.time_ns()}-{uuid.uuid4().hex[:8]}"
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        stem.with_suffix(".request.json").write_bytes(body or b"{}")
        started = time.monotonic()
        metadata = {"endpoint": endpoint, "startedAt": time.time(), "complete": False}
        connected = True
        try:
            payload_obj = None
            if self.command == "POST" and endpoint == "/v1/chat/completions" and body:
                try:
                    payload_obj = json.loads(body.decode("utf-8"))
                except Exception:
                    payload_obj = None
            if isinstance(payload_obj, dict) and str(payload_obj.get("model", "")).startswith("agy/"):
                model_name = str(payload_obj["model"])
                sse_bytes = call_agy(
                    model_name,
                    payload_obj,
                    timeout=getattr(self.server, "timeout", 360),
                    runner=getattr(self.server, "agy_runner", None),
                )
                stem.with_suffix(".response").write_bytes(sse_bytes)
                metadata["status"] = 200
                metadata["via"] = "agy"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(sse_bytes)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    connected = False
                metadata["complete"] = True
                return

            auth = f"Bearer {self.server.api_key}"
            if getattr(self.server, "pass_auth", False) and self.headers.get("Authorization"):
                auth = self.headers["Authorization"]
            request = urllib.request.Request(
                upstream_url(self.server.upstream, endpoint),
                data=body if self.command == "POST" else None,
                headers={"Content-Type": "application/json", "Authorization": auth,
                         "User-Agent": "SillyDraft-Benchmark/1.0"},
                method=self.command,
            )
            try:
                response = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    request, timeout=getattr(self.server, "timeout", 900)
                )
            except urllib.error.HTTPError as error:
                response = error
            with response, stem.with_suffix(".response").open("wb") as output:
                metadata["status"] = response.status
                self.send_response(response.status)
                self.send_header("Content-Type", response.headers.get("Content-Type", "application/json"))
                self.send_header("Connection", "close")
                self.end_headers()
                while chunk := response.read1(65536):
                    output.write(chunk)
                    output.flush()
                    if connected:
                        try:
                            self.wfile.write(chunk)
                            self.wfile.flush()
                        except (BrokenPipeError, ConnectionResetError):
                            connected = False
                metadata["complete"] = True
        except Exception as error:
            metadata["error"] = str(error)
        finally:
            self.close_connection = True
            metadata.update(elapsedSeconds=time.monotonic() - started, clientConnected=connected)
            stem.with_suffix(".meta.json").write_text(json.dumps(metadata, ensure_ascii=False, indent=2))
            print(json.dumps({"tag": tag, **metadata}), flush=True)


def self_check():
    assert route("/sample-1/v1/chat/completions") == ("sample-1", "/v1/chat/completions")
    assert route("/model_a-1/v1/models") == ("model_a-1", "/v1/models")
    assert upstream_url("http://127.0.0.1:3425", "/v1/chat/completions") == "http://127.0.0.1:3425/v1/chat/completions"
    assert upstream_url("https://api.example.com/v1/", "/v1/chat/completions") == "https://api.example.com/v1/chat/completions"
    for invalid in ("/../v1/models", "/sample/v1/other", "/sample/v1/models?key=x"):
        try:
            route(invalid)
            raise AssertionError("Unsafe route accepted")
        except ValueError:
            pass
    payload = 'data: {"text":"中文"}\n\ndata: [DONE]\n\n'.encode()
    seen = []
    seen_headers = []

    class Stub(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            seen.append(self.rfile.read(int(self.headers["Content-Length"])))
            seen_headers.append(self.headers)
            self.send_response(200 if len(seen) == 1 else 429)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for byte in payload:
                self.wfile.write(bytes([byte]))

    with tempfile.TemporaryDirectory() as temporary:
        upstream = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        proxy.output = pathlib.Path(temporary)
        proxy.upstream = f"http://127.0.0.1:{upstream.server_port}/v1"
        proxy.api_key = "test-key"
        proxy.pass_auth = False
        proxy.timeout = 30
        proxy.agy_runner = lambda cmd, cwd, timeout: json.dumps({
            "conversation_id": "conv-stub",
            "status": "SUCCESS",
            "response": '{"ok":true}',
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        })
        threads = [threading.Thread(target=s.serve_forever) for s in (upstream, proxy)]
        for thread in threads:
            thread.start()
        try:
            for expected_status in (200, 429):
                request = urllib.request.Request(f"http://127.0.0.1:{proxy.server_port}/test/v1/chat/completions",
                                                 data=b'{"model":"stub"}')
                try:
                    response = urllib.request.urlopen(request)
                except urllib.error.HTTPError as error:
                    response = error
                with response:
                    assert response.status == expected_status
                    assert response.read() == payload
            assert seen == [b'{"model":"stub"}'] * 2
            assert all(h["User-Agent"] == "SillyDraft-Benchmark/1.0" for h in seen_headers), seen_headers
            assert all(h["Authorization"] == "Bearer test-key" for h in seen_headers)
            agy_req = urllib.request.Request(
                f"http://127.0.0.1:{proxy.server_port}/agytest/v1/chat/completions",
                data=json.dumps({"model": "agy/gemini-4-carbon-high", "messages": [{"role": "user", "content": "hi"}]}).encode(),
            )
            with urllib.request.urlopen(agy_req) as agy_resp:
                assert agy_resp.status == 200
                agy_body = agy_resp.read().decode("utf-8")
                assert '"content": "{\\"ok\\":true}"' in agy_body and "data: [DONE]" in agy_body
        finally:
            for server in (proxy, upstream):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join()
        captures = sorted(proxy.output.glob("test/http/*.response"))
        assert len(captures) == 2 and all(p.read_bytes() == payload for p in captures)
        metadata = [json.loads(p.read_text()) for p in proxy.output.glob("test/http/*.meta.json")]
        assert len(metadata) == 2 and all(m["complete"] for m in metadata)
        assert sorted(m["status"] for m in metadata) == [200, 429]
    print("route, upstream headers, streaming bytes and HTTP error self-checks passed")


if __name__ == "__main__":
    if sys.argv[1:] == ["--self-check"]:
        self_check()
    else:
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument("output", type=pathlib.Path)
        parser.add_argument("--upstream", default=os.environ.get("NOVEL_BENCHMARK_UPSTREAM", "http://127.0.0.1:3425"))
        parser.add_argument("--api-key", default=os.environ.get("NOVEL_BENCHMARK_API_KEY", "magpie"))
        parser.add_argument("--pass-auth", action="store_true", help="Forward client Authorization header if present")
        parser.add_argument("--timeout", type=int, default=900)
        args = parser.parse_args()
        output = args.output.resolve()
        output.mkdir(parents=True, exist_ok=True)
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.output = output
        server.upstream = args.upstream
        server.api_key = args.api_key
        server.pass_auth = args.pass_auth
        server.timeout = args.timeout
        (output / "proxy.json").write_text(json.dumps({
            "baseUrl": f"http://127.0.0.1:{server.server_port}",
            "upstream": args.upstream,
        }))
        print(f"Capture proxy: 127.0.0.1:{server.server_port} -> {args.upstream}", flush=True)
        server.serve_forever()
