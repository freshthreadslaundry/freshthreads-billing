"""Synthetic, loopback-only tagging demo. Does not use the business database."""
import argparse
import hashlib
import os
from pathlib import Path
import sqlite3
from werkzeug.security import generate_password_hash
import tag_printing

ROOT=Path(__file__).resolve().parent
DB=ROOT/'tag-demo'/'demo.db'

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command',choices=['init','serve'])
    args=parser.parse_args()
    if args.command=='init':
        if DB.exists():parser.error('Demo database exists; refusing to overwrite')
        DB.parent.mkdir(exist_ok=True)
        with sqlite3.connect(DB) as db:
            db.executescript((ROOT/'tests'/'schema.sql').read_text())
            db.execute("INSERT INTO services(name,rate) VALUES ('Shirt - Dry Cleaning',90),('Wash and Fold KG',100)")
        tag_printing.initialize(DB)
        print('Initialized synthetic tag demo; no business data copied.')
        return
    if not DB.exists():parser.error('Run init first')
    os.environ.update(FT_DB_PATH=str(DB),FT_SECRET_KEY='synthetic-tags-demo-only',
        FT_LOGIN_USERNAME='demo',FT_LOGIN_PASSWORD_HASH=generate_password_hash('local-label-demo'),
        FT_ADMIN_PASSWORD_HASH=generate_password_hash('local-label-demo'),FT_PUBLIC_ORIGIN='http://127.0.0.1:5003')
    import app as application
    application.app.config.update(TAGS_ENABLED=True,TAG_PROFILE={},TAG_AGENT_TOKEN_HASH=hashlib.sha256(b'local-demo-agent-only').hexdigest())
    application.app.run(host='127.0.0.1',port=5003,debug=False)
if __name__=='__main__':main()
