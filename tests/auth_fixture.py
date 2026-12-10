# /tests/auth_fixture.py
"""Test-only TOTP provisioning with deterministic advancing time; never imported by application."""
import os
from marketmirror import totp
SECRET='GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
def fresh_code():
    return totp.code_at(SECRET,totp.counter_now())
