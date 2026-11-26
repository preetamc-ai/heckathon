import os
import sys
import tempfile
from pathlib import Path

import pytest

_TMP = Path(tempfile.mkdtemp(prefix="onboardmate-test-"))
os.environ.update({
    "DATA_DIR": str(_TMP),
    "ENTERPRISE_MOCK_DB": str(_TMP / "enterprise.db"),
    "ENTERPRISE_BASE_URL": "http://enterprise-mock",
    "OLLAMA_EMBED_MODEL": "hash-test",
    "RAG_MIN_SCORE": "0.15",
    "LANGFUSE_PUBLIC_KEY": "",
    "LANGFUSE_SECRET_KEY": "",
})
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
from enterprise_mock import seed as mock_seed  # noqa: E402
from enterprise_mock.main import app as mock_app  # noqa: E402

from app.integrations import clients  # noqa: E402
from app.llm import providers  # noqa: E402
from tests.fakes import HashEmbeddings, ScriptedChat  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def environment():
    mock_seed.seed(reset=True)
    clients.set_transport(httpx.ASGITransport(app=mock_app))
    providers.set_overrides(chat=lambda json_mode: ScriptedChat(json_mode=json_mode), embed=lambda: HashEmbeddings())
    from app.rag.store import build_index

    build_index()
    yield


@pytest.fixture(scope="session")
def client(environment):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(persistent_checkpoints=False)) as c:
        yield c


def login(client, username: str) -> dict:
    r = client.post("/api/auth/login", json={"username": username, "password": "Onboard@2026"})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}
