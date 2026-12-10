# /tests/conftest.py
pytest_plugins = ['scripts.pytest_policy']

import pytest
from marketmirror import totp
from auth_fixture import SECRET
@pytest.fixture(autouse=True)
def test_authenticator(monkeypatch):
    monkeypatch.setenv('MM_ADMIN_TOTP_SECRET',SECRET)
    monkeypatch.setenv('MM_ADMIN_TOTP_ENABLED','true')
    monkeypatch.setenv('MM_DEPLOYMENT','development')
    # Simulate a 30-second step between independent test requests while keeping
    # generation and verification within the accepted adjacent time window.
    counter=[60000000]
    def clock():
        counter[0]+=1
        return counter[0]
    monkeypatch.setattr(totp,'counter_now',clock)
