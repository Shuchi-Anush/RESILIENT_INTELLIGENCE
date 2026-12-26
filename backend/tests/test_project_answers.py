"""Qualification for project question jobs and explicit loopback model transport."""
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
from socket import socket
from threading import Event, Thread
from time import monotonic, sleep

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from ri import project_answers
from ri.product import create_product_app


def _api():
    return TestClient(create_product_app(), base_url="http://127.0.0.1")


def _wait(api, path, timeout=20):
    end = monotonic() + timeout
    while monotonic() < end:
        reply = api.get(path)
        assert reply.status_code == 200
        result = reply.json()
        if result["state"] not in {"queued", "running"}:
            return result
        sleep(0.05)
    raise TimeoutError(path)


def _ask(api, project, question, provider="structural"):
    answer = api.post(f"{project}/answers", json={"question": question, "provider": provider})
    assert answer.status_code == 202, answer.text
    result = _wait(api, f"{project}/answers/{answer.json()['id']}")
    assert result["state"] == "complete", result
    return result["result"]


def _configure(tmp_path, monkeypatch, port):
    origin = tmp_path / "origins" / "project"
    origin.mkdir(parents=True)
    for directory in ("registry", "data", "empty"):
        (tmp_path / directory).mkdir()
    for name, value in {
        "RI_IMPORT_ROOTS": str(origin.parent),
        "RI_PROJECTS_DIR": str(tmp_path / "registry"),
        "RI_DATA_DIR": str(tmp_path / "data"),
        "RI_DATABASE_PATH": str(tmp_path / "data" / "ledger.db"),
        "RI_CODEBASE_PATH": str(tmp_path / "empty"),
        "RI_REDIS_ENABLED": "0",
        "RI_OLLAMA_MODEL": "fixture-small:tiny",
        "RI_OLLAMA_PORT": str(port),
        "GRAPHIFY_BACKEND": "none",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("RI_DATABASE_URL", raising=False)
    return origin


def test_structural_answers_validated_and_stale_with_stopped_model(tmp_path, monkeypatch):
    # Reserve an explicitly selected port without listening. Nothing can
    # accidentally expose a real model at this stopped-service address.
    with socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        origin = _configure(tmp_path, monkeypatch, unavailable.getsockname()[1])
        (origin / "pricing.py").write_text("def calculate_total(quantity):\n    return quantity * 3\n", encoding="utf8")
        (origin / "receipts.py").write_text(
            "from pricing import calculate_total\n\ndef prepare_receipt():\n    return calculate_total(2)\n",
            encoding="utf8",
        )
        with _api() as api:
            imported = api.post("/api/projects", json={"path": str(origin)})
            assert imported.status_code == 201, imported.text
            path = "/api/projects/" + imported.json()["id"]
            assert _ask(api, path, "What calls calculate_total?")["outcome"] == "insufficient_evidence"
            index = api.post(path + "/operations", json={"kind": "index"})
            assert index.status_code == 202, index.text
            indexed = _wait(api, f"{path}/operations/{index.json()['id']}", timeout=90)
            assert indexed["state"] == "succeeded", indexed
            assert api.get(path + "/answers/capabilities").json()["ollama_available"] is False
            committed = api.get(path + "/workspace/api/assertions").json()
            direct = _ask(api, path, "What calls calculate_total?")
            assert direct["outcome"] == "evidence", direct
            assert any("prepare_receipt" in fact["text"] and "calculate_total" in fact["text"]
                       and fact["citation"]["path"] == "receipts.py" for fact in direct["facts"])
            assert all(fact["text"].split("→")[-1].strip().startswith("calculate_total") for fact in direct["facts"])
            for fact in direct["facts"]:
                citation = fact["citation"]
                raw = (origin / citation["path"]).read_bytes()
                assert hashlib.sha256(raw).hexdigest() == citation["sha256"]
                assert raw.decode().splitlines()[citation["line"] - 1] == citation["excerpt"]
            fallback = _ask(api, path, "What calls calculate_total?", "ollama")
            assert fallback["provider"] == "structural" and fallback["requested_provider"] == "ollama"
            assert "stopped" in fallback["fallback_reason"]
            assert fallback["facts"] == direct["facts"]
            assert fallback["snapshot"] == direct["snapshot"]
            outgoing = _ask(api, path, "What does prepare_receipt call?")
            assert outgoing["outcome"] == "evidence"
            assert all(fact["text"].startswith("prepare_receipt") for fact in outgoing["facts"])
            assert _ask(api, path, "xqzrunknowablesymbol")["outcome"] == "unknown"
            assert api.get(path + "/workspace/api/assertions").json() == committed
            (origin / "pricing.py").write_text("def calculate_total(quantity):\n    return quantity * 5\n", encoding="utf8")
            stale = _ask(api, path, "What calls calculate_total?")
            assert stale["outcome"] == "stale_snapshot" and stale["facts"] == []


@contextmanager
def _local_protocol():
    observed = {"ids": ["f1"]}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, obj):
            data = (json.dumps(obj) + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            assert self.path == "/api/tags"
            self.send_json({"models": [{
                "name": "fixture-small:tiny", "size": 1024 * 1024, "details": {"format": "gguf"},
            }]})

        def do_POST(self):
            assert self.path == "/api/generate"
            observed["request"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            self.send_json({"response": json.dumps({"ids": observed["ids"]}), "done": True})

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield project_answers.LocalModel("fixture-small:tiny", server.server_port), observed
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_model_transport_accepts_only_selected_known_fact_ids(monkeypatch):
    monkeypatch.setenv("RI_OLLAMA_MODEL", "anything:cloud")
    assert "local model" in project_answers.LocalModel.from_env().probe()
    monkeypatch.setenv("RI_OLLAMA_MODEL", "fixture-small:tiny")
    monkeypatch.setenv("RI_OLLAMA_PORT", "bad-port")
    assert "between" in project_answers.LocalModel.from_env().probe()
    fact = project_answers.AnswerFact(id="f1", text="Recorded call", citation=project_answers.Citation(
        id="c1", path="app.py", line=8, sha256="0" * 64, excerpt="    call()", excerpt_truncated=False,
    ))
    with _local_protocol() as (model, observed):
        assert model.probe() is None
        assert model.select("Where is the call?", [fact], Event()) == [fact]
        request = observed["request"]
        assert request["options"]["num_gpu"] == 0 and request["options"]["num_predict"] < 120
        assert request["keep_alive"] == 0 and request["stream"] is True
        assert json.loads(request["prompt"])["evidence"][0]["citation"]["path"] == "app.py"
        observed["ids"] = ["unverified"]
        with pytest.raises(ValueError, match="invalid citation selection"):
            model.select("Where is the call?", [fact], Event())


def test_cancelled_job_discards_inflight_result(monkeypatch):
    class Store:
        def get(self, project_id):
            return project_id

    started = Event()
    release = Event()

    def answer(store, project_id, request, model, cancel):
        started.set()
        assert release.wait(4)
        return project_answers.Answer(outcome="unknown", message="Must be discarded.", requested_provider="structural")

    monkeypatch.setattr(project_answers, "_answer", answer)
    app = FastAPI()
    app.include_router(project_answers.routes(Store()))
    with TestClient(app) as api:
        start = api.post("/api/projects/one/answers", json={"question": "Test cancellation"}).json()
        url = f"/api/projects/one/answers/{start['id']}"
        try:
            assert started.wait(2)
            assert api.get(url.replace("/one/", "/two/")).status_code == 404
            assert api.post(url + "/cancel").json()["state"] == "cancelled"
        finally:
            release.set()
        assert api.get(url).json() == {"id": start["id"], "state": "cancelled", "result": None, "error": None}


@contextmanager
def _multi_model_protocol():
    state = {"models_seen": [], "requests": [], "ids": ["f1", "f2"]}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def send_json(self, obj):
            data = (json.dumps(obj) + "\n").encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            assert self.path == "/api/tags"
            self.send_json({
                "models": [
                    {
                        "name": "nomic-embed-text:latest",
                        "size": 274_302_450,
                        "details": {"format": "gguf", "family": "nomic-bert", "parameter_size": "137M", "quantization_level": "F16"},
                    },
                    {
                        "name": "gemma3:4b",
                        "size": 3_338_801_804,
                        "details": {"format": "gguf", "family": "gemma3", "parameter_size": "4.3B", "quantization_level": "Q4_K_M"},
                    },
                    {
                        "name": "llava:7b",
                        "size": 4_733_363_377,
                        "details": {"format": "gguf", "family": "llama", "parameter_size": "7B", "quantization_level": "Q4_0"},
                    },
                    {
                        "name": "oversized:14b",
                        "size": 8 * 1024 ** 3,
                        "details": {"format": "gguf", "family": "qwen2", "parameter_size": "14B", "quantization_level": "Q4_0"},
                    },
                ]
            })

        def do_POST(self):
            assert self.path == "/api/generate"
            req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state["models_seen"].append(req["model"])
            state["requests"].append(req)
            if "format" in req:
                self.send_json({"response": json.dumps({"ids": state["ids"]}), "done": True})
            else:
                self.send_json({
                    "response": "prepare_receipt (receipts.py:4) calls calculate_total (pricing.py:1) and helper_tax.",
                    "done": True,
                })

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port, state
        finally:
            server.shutdown()
            thread.join(timeout=2)


def test_native_routing_modes_produce_cited_facts_without_mutating_ledger(tmp_path, monkeypatch):
    with socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        origin = _configure(tmp_path, monkeypatch, unavailable.getsockname()[1])
        (origin / "pricing.py").write_text(
            "def apply_discount(amount):\n    return amount * 0.9\n\n"
            "def calculate_total(quantity):\n    return apply_discount(quantity * 3)\n",
            encoding="utf8",
        )
        (origin / "receipts.py").write_text(
            "from pricing import calculate_total\n\n"
            "def prepare_receipt():\n    return calculate_total(2)\n",
            encoding="utf8",
        )
        (origin / "second.py").write_text("def compute_corpus_identity():\n    return 0\n", encoding="utf8")
        (origin / "live_pipeline.py").write_text("def compute_corpus_identity():\n    return 1\n", encoding="utf8")
        (origin / "test_pricing.py").write_text(
            "from pricing import calculate_total\n\n"
            "def test_total():\n    assert calculate_total(2) == 5.4\n",
            encoding="utf8",
        )
        with _api() as api:
            imported = api.post("/api/projects", json={"path": str(origin)})
            assert imported.status_code == 201, imported.text
            path = "/api/projects/" + imported.json()["id"]
            index = api.post(path + "/operations", json={"kind": "index"})
            assert index.status_code == 202
            indexed = _wait(api, f"{path}/operations/{index.json()['id']}", timeout=90)
            assert indexed["state"] == "succeeded", indexed
            committed = api.get(path + "/workspace/api/assertions").json()

            defn = _ask(api, path, "Where is calculate_total defined?")
            assert defn["outcome"] == "evidence" and defn["routed_strategy"] == "terse:def"
            assert defn["matched_operations"] == ["terse:def"]
            assert any(f["citation"]["path"] == "pricing.py" for f in defn["facts"])

            importers = _ask(api, path, "Who imports pricing.py?")
            assert importers["outcome"] == "evidence" and importers["routed_strategy"] == "terse:importers"

            tests = _ask(api, path, "What tests call calculate_total?")
            assert tests["outcome"] == "evidence" and tests["routed_strategy"] == "terse:tests"
            assert any(f["citation"]["path"] == "test_pricing.py" for f in tests["facts"])

            outline = _ask(api, path, "Outline of receipts.py")
            assert outline["outcome"] == "evidence" and outline["routed_strategy"] == "terse:outline"
            assert any("prepare_receipt" in f["text"] for f in outline["facts"])

            chain = _ask(api, path, "Path from prepare_receipt to apply_discount")
            assert chain["outcome"] == "evidence" and chain["routed_strategy"] == "path_trace"
            assert chain["structural_summary"]

            impact = _ask(api, path, "What breaks if calculate_total changes?")
            assert impact["outcome"] == "evidence" and impact["routed_strategy"] == "impact"
            assert impact["matched_operations"] == ["affected"]

            missing = _ask(api, path, "Explain compute_source_snapshot_identity and live_pipeline")
            assert missing["outcome"] == "unknown" and not missing["facts"]
            exact = _ask(api, path, "Where is live_pipeline.py:compute_corpus_identity defined?")
            assert exact["outcome"] == "evidence" and exact["facts"][0]["citation"]["path"] == "live_pipeline.py"
            ambiguous = _ask(api, path, "Explain compute_corpus_identity and live_pipeline")
            assert ambiguous["outcome"] == "insufficient_evidence" and not ambiguous["facts"]
            broad = _ask(api, path, "Explain calculate_total pricing flow")
            assert broad["outcome"] == "evidence" and broad["routed_strategy"] == "broad_graph_query"
            assert "vocab_expansion" in broad["matched_operations"]
            assert "pricing" in broad["vocab_tokens"]
            assert broad["structural_summary"]
            assert broad["explanation"] is None
            assert api.get(path + "/workspace/api/assertions").json() == committed


def test_multi_model_inventory_selection_and_non_authoritative_explanation(tmp_path, monkeypatch):
    with _multi_model_protocol() as (port, state):
        origin = _configure(tmp_path, monkeypatch, port)
        monkeypatch.setenv("RI_OLLAMA_MODEL", "")
        (origin / "pricing.py").write_text(
            "def apply_discount(amount):\n    return amount * 0.9\n\n"
            "def calculate_total(quantity):\n    return apply_discount(quantity * 3)\n",
            encoding="utf8",
        )
        (origin / "receipts.py").write_text(
            "from pricing import calculate_total\n\n"
            "def prepare_receipt():\n    return calculate_total(2)\n",
            encoding="utf8",
        )
        with _api() as api:
            imported = api.post("/api/projects", json={"path": str(origin)})
            assert imported.status_code == 201
            path = "/api/projects/" + imported.json()["id"]
            index = api.post(path + "/operations", json={"kind": "index"})
            indexed = _wait(api, f"{path}/operations/{index.json()['id']}", timeout=90)
            assert indexed["state"] == "succeeded", indexed
            committed = api.get(path + "/workspace/api/assertions").json()

            caps = api.get(path + "/answers/capabilities").json()
            assert caps["ollama_available"] is True
            assert caps["model"] == "gemma3:4b"
            assert "path_trace" in caps["routing_modes"]
            by_name = {m["name"]: m for m in caps["installed_models"]}
            assert by_name["nomic-embed-text:latest"]["role"] == "embedding"
            assert by_name["nomic-embed-text:latest"]["selectable"] is False
            assert by_name["gemma3:4b"]["selectable"] is True and by_name["gemma3:4b"]["role"] == "chat_code"
            assert by_name["llava:7b"]["selectable"] is True and by_name["llava:7b"]["role"] == "multimodal_vision"
            assert by_name["oversized:14b"]["selectable"] is False

            # Attempting to select an embedding model rejects model use and falls back cleanly to structural
            embed_resp = api.post(path + "/answers", json={
                "question": "Explain prepare_receipt pricing flow",
                "provider": "ollama",
                "model": "nomic-embed-text:latest",
            })
            assert embed_resp.status_code == 202
            embed_done = _wait(api, f"{path}/answers/{embed_resp.json()['id']}")["result"]
            assert embed_done["provider"] == "structural"
            assert "embedding model" in (embed_done["fallback_reason"] or "")

            # The model selects fact IDs only. Its adversarial prose branch must never run.
            gemma_resp = api.post(path + "/answers", json={
                "question": "Explain prepare_receipt pricing flow",
                "provider": "ollama",
                "model": "gemma3:4b",
            })
            assert gemma_resp.status_code == 202
            gemma_done = _wait(api, f"{path}/answers/{gemma_resp.json()['id']}")["result"]
            assert gemma_done["provider"] == "ollama"
            assert gemma_done["model_used"] == "gemma3:4b"
            assert gemma_done["explanation_non_authoritative"] is True
            assert gemma_done["facts"]
            assert gemma_done["explanation"] == "\n".join(
                f"{fact['text']} ({fact['citation']['path']}:{fact['citation']['line']})"
                for fact in gemma_done["facts"]
            )
            assert "helper_tax" not in gemma_done["explanation"]
            assert state["models_seen"] == ["gemma3:4b"]
            assert api.get(path + "/workspace/api/assertions").json() == committed


def test_explicit_identifier_resolution_compound_backtick_camelcase_and_unavailable_fallback(tmp_path, monkeypatch):
    with socket() as unavailable:
        unavailable.bind(("127.0.0.1", 0))
        origin = _configure(tmp_path, monkeypatch, unavailable.getsockname()[1])
        shared = (
            "class Record:\n"
            "    def __init__(self, key):\n"
            "        self.key = key\n\n"
            "    def load(self):\n"
            "        return self.key\n"
        )
        (origin / "adapter.py").write_text(shared, encoding="utf8")
        (origin / "belief_dag.py").write_text(shared, encoding="utf8")
        (origin / "pricing.py").write_text(
            "def apply_discount(amount):\n    return amount * 0.9\n\n"
            "def calculate_total(quantity):\n    return apply_discount(quantity * 3)\n",
            encoding="utf8",
        )
        (origin / "receipts.py").write_text(
            "from pricing import calculate_total\n\n"
            "class PricingEngine:\n"
            "    def run(self):\n"
            "        return calculate_total(2)\n\n"
            "def prepare_receipt():\n    return PricingEngine().run()\n",
            encoding="utf8",
        )
        (origin / "live_pipeline.py").write_text("def compute_corpus_identity():\n    return 1\n", encoding="utf8")
        (origin / "second.py").write_text("def compute_corpus_identity():\n    return 0\n", encoding="utf8")

        with _api() as api:
            imported = api.post("/api/projects", json={"path": str(origin)})
            assert imported.status_code == 201, imported.text
            path = "/api/projects/" + imported.json()["id"]
            index = api.post(path + "/operations", json={"kind": "index"})
            assert index.status_code == 202
            indexed = _wait(api, f"{path}/operations/{index.json()['id']}", timeout=90)
            assert indexed["state"] == "succeeded", indexed
            committed = api.get(path + "/workspace/api/assertions").json()

            # 1-5: Previously failing / mishandled D01-R compound, backtick, and CamelCase queries
            for query_text in (
                "Explain `load` and `Record`",
                "Explain load and Record",
                "Explain `Record`",
            ):
                ambig = _ask(api, path, query_text)
                assert ambig["outcome"] == "insufficient_evidence", (query_text, ambig)
                assert ambig["facts"] == []
                assert "Record" in ambig["message"]

            nonexistent_mixed = _ask(api, path, "Explain NonExistentClass and adapter")
            assert nonexistent_mixed["outcome"] == "unknown", nonexistent_mixed
            assert nonexistent_mixed["facts"] == []
            assert "NonExistentClass" in nonexistent_mixed["message"]

            mixed_ambig = _ask(api, path, "Explain calculate_total and load")
            assert mixed_ambig["outcome"] == "insufficient_evidence", mixed_ambig
            assert mixed_ambig["facts"] == []
            assert "load" in mixed_ambig["message"] and "calculate_total" in mixed_ambig["message"]

            # 6: Backticked single-token (missing vs resolved)
            backtick_missing = _ask(api, path, "Explain `MissingToken`")
            assert backtick_missing["outcome"] == "unknown" and backtick_missing["facts"] == []
            backtick_single = _ask(api, path, "Explain `PricingEngine`")
            assert backtick_single["outcome"] == "evidence"
            assert any(f["citation"]["path"] == "receipts.py" for f in backtick_single["facts"])

            # 7: Unquoted nonexistent CamelCase identifier
            camel_missing = _ask(api, path, "Explain MissingComponent")
            assert camel_missing["outcome"] == "unknown" and camel_missing["facts"] == []

            # 8: Exact existing class and function resolve cleanly together
            exact_pair = _ask(api, path, "Explain PricingEngine and apply_discount")
            assert exact_pair["outcome"] == "evidence", exact_pair
            pair_files = {f["citation"]["path"] for f in exact_pair["facts"]}
            assert {"receipts.py", "pricing.py"} <= pair_files

            # 9: Same-name snake_case ambiguity
            ambig_snake = _ask(api, path, "Explain compute_corpus_identity and live_pipeline")
            assert ambig_snake["outcome"] == "insufficient_evidence" and ambig_snake["facts"] == []

            # 10: Source-qualified disambiguation selects only the qualified module
            qualified = _ask(api, path, "Explain adapter.py:Record and adapter.py:load")
            assert qualified["outcome"] == "evidence", qualified
            assert qualified["facts"]
            assert all(f["citation"]["path"] == "adapter.py" for f in qualified["facts"])

            # 11: Mixed resolved and unresolved explicit identifiers
            mixed_unresolved = _ask(api, path, "Explain calculate_total and NonExistentClass")
            assert mixed_unresolved["outcome"] == "unknown" and mixed_unresolved["facts"] == []
            assert "NonExistentClass" in mixed_unresolved["message"]
            assert "calculate_total" in mixed_unresolved["message"]

            # 12: Ordinary natural-language broad queries remain functional
            broad = _ask(api, path, "Explain calculate_total pricing flow")
            assert broad["outcome"] == "evidence" and "vocab_expansion" in broad["matched_operations"]
            prose = _ask(api, path, "Explain how pricing and receipts work")
            assert prose["outcome"] == "evidence" and prose["facts"]

            # 13: Previous compute_source_snapshot_identity regression
            snapshot_miss = _ask(api, path, "Explain compute_source_snapshot_identity and live_pipeline")
            assert snapshot_miss["outcome"] == "unknown" and snapshot_miss["facts"] == []

            # 14: Genuine unavailable loopback endpoint fallback + unsupported synthesis safeguard + ledger invariance
            fallback = _ask(api, path, "Explain PricingEngine and apply_discount", provider="ollama")
            assert fallback["provider"] == "structural" and fallback["requested_provider"] == "ollama"
            assert "stopped" in (fallback["fallback_reason"] or "")
            assert fallback["facts"] == exact_pair["facts"]
            assert fallback["explanation"] is None
            assert api.get(path + "/workspace/api/assertions").json() == committed
