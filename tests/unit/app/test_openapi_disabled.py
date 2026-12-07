# -*- coding: utf-8 -*-
"""API documentation must remain unavailable even with the legacy flag."""

import os
import subprocess
import sys


def test_openapi_endpoints_disabled_when_legacy_flag_enabled():
    env = os.environ.copy()
    env["SWE_OPENAPI_DOCS"] = "true"
    env["PYTHONPATH"] = os.pathsep.join(sys.path)
    script = """
from fastapi.testclient import TestClient
from swe.app._app import app

client = TestClient(app)
for path in ("/docs", "/redoc", "/openapi.json"):
    response = client.get(path)
    assert response.status_code == 404, (path, response.status_code)
assert app.swagger_ui_oauth2_redirect_url is None
"""
    subprocess.run([sys.executable, "-c", script], env=env, check=True)
