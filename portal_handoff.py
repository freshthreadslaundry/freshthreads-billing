"""Mint a customer-scoped, short-lived staff handoff after billing authentication."""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import time
from urllib.parse import urlsplit


def settings(config):
    origin = os.environ.get('FT_PORTAL_ORIGIN') or config.get('PORTAL_ORIGIN', '')
    secret = os.environ.get('FT_PORTAL_HANDOFF_SECRET', '')
    secret_file = os.environ.get('FT_PORTAL_HANDOFF_SECRET_FILE') or config.get('PORTAL_HANDOFF_SECRET_FILE', '')
    if not secret and secret_file:
        try: secret = Path(secret_file).read_text().strip()
        except OSError: secret = ''
    if config.get('PORTAL_STAFF_ENABLED') and not secret:
        from customer_portal.server import secret as portal_secret
        secret=portal_secret()
    parsed = urlsplit(origin)
    local = parsed.hostname in {'localhost','127.0.0.1'}
    if not parsed.netloc or parsed.path not in {'','/','/customer-portal','/customer-portal/'} or parsed.query or parsed.fragment or parsed.username or parsed.password:
        return None
    if parsed.scheme != 'https' and not (local and parsed.scheme == 'http'): return None
    if len(secret) < 32: return None
    return origin.rstrip('/'), secret


def mint(customer_id, phone, actor, secret, now=None, staff_session=None):
    now = int(time.time() if now is None else now)
    payload = dict(aud='freshthreads-customer-portal', customerId=customer_id, phone=phone,
                   actor=str(actor), iat=now, exp=now+60, nonce=secrets.token_urlsafe(24))
    if staff_session is not None:payload['staffSession']=staff_session
    encoded = base64.urlsafe_b64encode(json.dumps(payload,separators=(',',':')).encode()).decode().rstrip('=')
    signature = hmac.new(secret.encode(),encoded.encode(),hashlib.sha256).hexdigest()
    return encoded+'.'+signature
