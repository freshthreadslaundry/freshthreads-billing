"""Verify a billing-issued handoff and consume it exactly once in private SQLite."""
from contextlib import closing
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sqlite3
import time

class HandoffError(ValueError): pass

def verify(ticket,secret,used_db,now=None):
    if len(secret)<32 or not isinstance(ticket,str) or len(ticket)>4000: raise HandoffError('Invalid staff handoff.')
    try: encoded,signature=ticket.split('.')
    except ValueError: raise HandoffError('Invalid staff handoff.') from None
    expected=hmac.new(secret.encode(),encoded.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected,signature): raise HandoffError('Invalid staff handoff.')
    try: data=json.loads(base64.b64decode(encoded+'='*(-len(encoded)%4),altchars=b'-_',validate=True))
    except (ValueError,TypeError): raise HandoffError('Invalid staff handoff.') from None
    now=int(time.time() if now is None else now)
    if not isinstance(data,dict) or data.get('aud')!='freshthreads-customer-portal': raise HandoffError('Invalid staff handoff.')
    if not isinstance(data.get('iat'),int) or not isinstance(data.get('exp'),int) or not now-60<=data['iat']<=now+5 or not now<data['exp']<=data['iat']+60:
        raise HandoffError('Staff link expired. Open the customer again from the billing app.')
    if type(data.get('customerId')) is not int or data['customerId']<1 or not isinstance(data.get('phone'),str) or not isinstance(data.get('actor'),str) or not data['actor'] or not re.fullmatch(r'[\w-]{20,100}',str(data.get('nonce',''))):
        raise HandoffError('Invalid staff handoff.')
    used_db=Path(used_db)
    # Private store, separate from the business snapshot. Unique nonce works across workers/restarts.
    fd=os.open(used_db,os.O_WRONLY|os.O_CREAT,0o600);os.close(fd)
    with closing(sqlite3.connect(used_db)) as conn, conn:
        conn.execute('CREATE TABLE IF NOT EXISTS handoffs (nonce TEXT PRIMARY KEY, expires INTEGER NOT NULL, actor TEXT NOT NULL, customer_id INTEGER NOT NULL, used_at INTEGER NOT NULL)')
        try:conn.execute('INSERT INTO handoffs VALUES (?,?,?,?,?)',(data['nonce'],data['exp'],data['actor'],data['customerId'],now))
        except sqlite3.IntegrityError:raise HandoffError('Staff link already used. Open the customer again from the billing app.') from None
    return data
