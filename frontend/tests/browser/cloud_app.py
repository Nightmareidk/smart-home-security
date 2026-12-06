"""The real server, for the browser checks only: the cloud model's questions go to the pretend Groq (fake_groq.py).

The server has no setting for Groq's address (it is fixed in backend/app/llm.py), so these checks replace it here, before
the server starts. Only an address on 127.0.0.1 is accepted, so this can never send anything to another computer.
"""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "backend"))

from app import llm  # noqa: E402

FAKE = os.environ.get("FAKE_GROQ_URL", "")
if not FAKE.startswith("http://127.0.0.1:"):
    raise SystemExit("cloud_app.py only sends questions to a pretend Groq on 127.0.0.1")
llm.GROQ_URL = FAKE

from app.main import app  # noqa: E402,F401
