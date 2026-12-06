"""Outbound-only store print agent. Mock by default; no listening ports."""
import argparse
import base64
from contextlib import contextmanager
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import sqlite3
import subprocess
import tempfile
import time
from urllib.parse import urlsplit
from urllib.request import Request,build_opener,HTTPRedirectHandler
import uuid

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

class Client:
    def __init__(self,origin,token):
        parts=urlsplit(origin)
        if parts.query or parts.fragment or parts.username or parts.password or parts.path not in ('','/'):
            raise ValueError('Use an HTTPS origin without credentials, path, query or fragment')
        if parts.scheme!='https' and not (parts.scheme=='http' and parts.hostname in ('127.0.0.1','localhost','::1')):
            raise ValueError('HTTPS is required except for a loopback demo')
        if not token: raise ValueError('Set FT_TAG_AGENT_TOKEN in the agent environment')
        self.origin=origin.rstrip('/'); self.token=token
        self.opener=build_opener(NoRedirect())

    def post(self,path,body):
        req=Request(self.origin+'/api/tag-agent/'+path,data=json.dumps(body).encode(),headers={
            'Authorization':'Bearer '+self.token,'Content-Type':'application/json'},method='POST')
        with self.opener.open(req,timeout=30) as response:
            if response.status==204: return None
            return json.loads(response.read(80*1024*1024))

@contextmanager
def exclusive(path):
    path=Path(path); path.parent.mkdir(parents=True,exist_ok=True)
    fd=os.open(str(path)+'.lock',os.O_RDWR|os.O_CREAT,0o600)
    file=os.fdopen(fd,'r+b')
    try:
        if os.name=='nt':
            import msvcrt
            if not file.read(1): file.write(b'0'); file.flush()
            file.seek(0); msvcrt.locking(file.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl
            fcntl.flock(file,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        file.close()

class Journal:
    def __init__(self,path):
        fd=os.open(path,os.O_RDWR|os.O_CREAT,0o600); os.close(fd)
        self.db=sqlite3.connect(path)
        self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('CREATE TABLE IF NOT EXISTS journal (id INTEGER PRIMARY KEY CHECK(id=1), data TEXT)')
        self.db.commit()
    def get(self):
        row=self.db.execute('SELECT data FROM journal WHERE id=1').fetchone()
        return json.loads(row[0]) if row else None
    def put(self,data):
        with self.db:
            self.db.execute('INSERT OR REPLACE INTO journal VALUES(1,?)',(json.dumps(data),))
    def clear(self):
        with self.db: self.db.execute('DELETE FROM journal')
    def close(self): self.db.close()

class MockPrinter:
    def __init__(self,directory):
        self.directory=Path(directory)
    def preflight(self,profile):
        self.directory.mkdir(parents=True,exist_ok=True)
    def send(self,payload,job_id):
        # Stable filename also deduplicates mock artifacts across retries.
        target=self.directory/f'job-{job_id}.tspl'
        fd=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as output:
            output.write(payload); output.flush(); os.fsync(output.fileno())
        return 'mock_completed'

class HardwarePrinter:
    def __init__(self,mode,target,validated=False,cutter_validated=False):
        self.mode,self.target,self.validated,self.cutter_validated=mode,target,validated,cutter_validated
    def preflight(self,profile):
        if not self.validated: raise ValueError('Hardware verification flag required')
        if profile.get('cutter') and not self.cutter_validated: raise ValueError('Textile cutter verification flag required')
        if self.mode=='cups':
            if not re.fullmatch(r'[A-Za-z0-9_.-]+',self.target): raise ValueError('Invalid CUPS queue')
            subprocess.run(['lpstat','-p',self.target],check=True,timeout=10,capture_output=True)
        elif self.mode=='tcp':
            address=ipaddress.ip_address(self.target)
            if not (address.is_private or address.is_loopback) or address.is_unspecified or address.is_multicast:
                raise ValueError('Printer TCP target must be an explicit private LAN IP')
        else: raise ValueError('Unsupported transport')
    def send(self,payload,job_id):
        if self.mode=='cups':
            with tempfile.NamedTemporaryFile(suffix='.tspl') as stream:
                stream.write(payload); stream.flush()
                subprocess.run(['lp','-d',self.target,'-o','raw',stream.name],check=True,timeout=30,capture_output=True)
        else:
            with socket.create_connection((self.target,9100),timeout=10) as connection:
                connection.settimeout(30); connection.sendall(payload)
        # OS/socket acceptance is not evidence that fabric has emerged.
        return 'submitted'


def run_once(client,journal,printer):
    entry=journal.get()
    if entry is None:
        entry={'claim_key':uuid.uuid4().hex,'phase':'claim'}; journal.put(entry)
    if entry['phase']=='claim':
        job=client.post('claim',{'claim_key':entry['claim_key']})
        if not job:
            journal.clear(); return False
        entry.update(job=job,phase='claimed'); journal.put(entry)
    job=entry['job']
    if entry['phase']=='sending':
        # Crash after recording intent may mean that any/all bytes reached the printer.
        entry.update(phase='result',result='uncertain',error='Agent interrupted while sending; inspect physical output before reprint')
        journal.put(entry)
    if entry['phase']=='claimed':
        if job['state'] not in ('claimed','authorized'):
            journal.clear(); return True
        try:
            payload=base64.b64decode(job['payload'],validate=True)
            if hashlib.sha256(payload).hexdigest()!=job['digest']: raise ValueError('Payload checksum mismatch')
            printer.preflight(job['profile'])
        except Exception as exc:
            entry.update(phase='result',result='failed',error=str(exc)[:300]); journal.put(entry)
        else:
            # Re-authorize immediately before dispatch to check cancellation/edits.
            try:
                client.post(f"{job['id']}/authorize",{'token':job['token']})
            except Exception as exc:
                from urllib.error import HTTPError
                if isinstance(exc,HTTPError) and exc.code==409:
                    journal.clear(); return True
                raise
            entry['phase']='sending'; journal.put(entry)
            try:
                result=printer.send(payload,job['id']); error=''
            except Exception as exc:
                result,error='uncertain',str(exc)[:300]
            entry.update(phase='result',result=result,error=error); journal.put(entry)
    if entry['phase']=='result':
        client.post(f"{job['id']}/result",{'token':job['token'],'state':entry['result'],'error':entry.get('error','')})
        # If this acknowledgement is lost, resubmit the result, never the printer bytes.
        journal.clear()
    return True


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--server',required=True)
    parser.add_argument('--journal',default='tag-agent-state.sqlite')
    parser.add_argument('--mode',choices=['mock','cups','tcp'],default='mock')
    parser.add_argument('--target',default='mock-tags')
    parser.add_argument('--hardware-validated',action='store_true')
    parser.add_argument('--cutter-validated',action='store_true')
    parser.add_argument('--once',action='store_true')
    args=parser.parse_args()
    client=Client(args.server,os.environ.get('FT_TAG_AGENT_TOKEN',''))
    printer=MockPrinter(args.target) if args.mode=='mock' else HardwarePrinter(args.mode,args.target,args.hardware_validated,args.cutter_validated)
    with exclusive(args.journal):
        journal=Journal(args.journal)
        try:
            while True:
                try:
                    found=run_once(client,journal,printer)
                    if args.once: break
                    if not found: time.sleep(2)
                except KeyboardInterrupt: break
                except Exception as exc:
                    print(f'Agent paused: {type(exc).__name__}. Journal retained; retrying without resending print output.',flush=True)
                    if args.once: raise
                    time.sleep(10)
        finally: journal.close()
if __name__=='__main__': main()
