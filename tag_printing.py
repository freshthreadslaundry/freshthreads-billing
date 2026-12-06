"""Additive SQLite label snapshots, durable jobs, and outbound agent protocol."""
import hashlib
import hmac
import json
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from io import BytesIO
from flask import abort, jsonify, render_template, request, redirect, url_for, send_file
from tag_render import Profile, png, tspl, a4_pdf

SCHEMA='''
CREATE TABLE IF NOT EXISTS tag_batches (
 bill_id INTEGER PRIMARY KEY REFERENCES bills(id), fingerprint TEXT NOT NULL,
 error TEXT, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
CREATE TABLE IF NOT EXISTS tag_labels (
 id TEXT PRIMARY KEY, bill_id INTEGER NOT NULL REFERENCES bills(id), item_id INTEGER NOT NULL,
 sequence INTEGER NOT NULL, total INTEGER NOT NULL, service TEXT NOT NULL,
 UNIQUE(bill_id,sequence));
CREATE TABLE IF NOT EXISTS tag_jobs (
 id INTEGER PRIMARY KEY, bill_id INTEGER NOT NULL REFERENCES bills(id), request_key TEXT NOT NULL UNIQUE,
 label_ids TEXT NOT NULL, profile TEXT NOT NULL, payload BLOB NOT NULL, digest TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('pending','claimed','authorized','mock_completed','submitted','failed','uncertain','cancelled')),
 agent TEXT, claim_key TEXT UNIQUE, claim_token TEXT, error TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
'''

@contextmanager
def database(path):
    db=sqlite3.connect(path,timeout=10); db.row_factory=sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize(path):
    with database(path) as db:
        db.executescript(SCHEMA)


def source(db,bill_id):
    bill=db.execute('SELECT void FROM bills WHERE id=?',(bill_id,)).fetchone()
    if not bill:
        raise ValueError('Invoice does not exist')
    if bill['void']:
        raise ValueError('Cancelled invoice: printing blocked')
    rows=[dict(r) for r in db.execute('''SELECT id,service_id,service_name,qty,items FROM bill_items bi
        WHERE bill_id=? ORDER BY id''',(bill_id,))]
    fingerprint=hashlib.sha256(json.dumps(rows,sort_keys=True).encode()).hexdigest()
    return rows,fingerprint


def prepare(db,bill_id,profile):
    rows,fingerprint=source(db,bill_id)
    batch=db.execute('SELECT * FROM tag_batches WHERE bill_id=?',(bill_id,)).fetchone()
    if batch:
        if batch['fingerprint']!=fingerprint:
            raise ValueError('Garment details changed after tags were prepared. Original IDs retained; reconcile with staff before replacement.')
        return batch['error']
    error=None; counts=[]
    # Exactly the same stored pieces summed by invoice.html's Total Items.
    # Never infer counts from a service name, weight or financial category.
    for row in rows:
        count=row['items']
        if count is None or not isinstance(count,(int,float)) or count<0 or int(count)!=count:
            error='Invalid Total Items count; invoice saved, tags blocked for staff review.'
            break
        counts.append(int(count))
    if sum(counts)>2000:
        error='More than 2000 garments requires staff review.'
    db.execute('INSERT INTO tag_batches(bill_id,fingerprint,error) VALUES (?,?,?)',(bill_id,fingerprint,error))
    if error:
        return error
    total=sum(counts); sequence=0
    for row,count in zip(rows,counts):
        for _ in range(count):
            sequence+=1
            db.execute('INSERT INTO tag_labels VALUES (?,?,?,?,?,?)',
                (uuid.uuid4().hex,bill_id,row['id'],sequence,total,row['service_name']))
    if total:
        queue(db,bill_id,'initial:'+str(bill_id),profile)
    return None


def checked(db,bill_id):
    rows,fingerprint=source(db,bill_id)
    batch=db.execute('SELECT * FROM tag_batches WHERE bill_id=?',(bill_id,)).fetchone()
    if not batch or batch['fingerprint']!=fingerprint or batch['error']:
        raise ValueError(batch['error'] if batch and batch['error'] else 'Tags missing or garment details changed; original IDs retained. Reconcile before printing.')
    expected=sum(row['items'] for row in rows)
    labels=db.execute('SELECT sequence,total FROM tag_labels WHERE bill_id=? ORDER BY sequence',(bill_id,)).fetchall()
    if len(labels)!=expected or any(label['sequence']!=index or label['total']!=expected for index,label in enumerate(labels,1)):
        raise ValueError('Tag count does not match invoice Total Items; printing blocked. Existing garment IDs retained for review.')


def labels_for_bill(db,bill_id):
    """Number garments within each saved invoice line, before any reprint filtering."""
    return [dict(row) for row in db.execute('''SELECT *,
        ROW_NUMBER() OVER (PARTITION BY item_id ORDER BY sequence) AS item_sequence,
        COUNT(*) OVER (PARTITION BY item_id) AS item_total
        FROM tag_labels WHERE bill_id=? ORDER BY sequence''',(bill_id,))]


def queue(db,bill_id,key,profile,label_id=None):
    checked(db,bill_id)
    old=db.execute('SELECT * FROM tag_jobs WHERE request_key=?',(key,)).fetchone()
    if old:
        if old['bill_id']!=bill_id or (label_id and json.loads(old['label_ids'])!=[label_id]):
            raise ValueError('Print request key already used for another selection')
        return old['id']
    labels=[label for label in labels_for_bill(db,bill_id) if not label_id or label['id']==label_id]
    if not labels:
        raise ValueError('No garment tags in this selection')
    payload=tspl(labels,profile)
    cur=db.execute('''INSERT INTO tag_jobs(bill_id,request_key,label_ids,profile,payload,digest,state)
        VALUES (?,?,?,?,?,?,'pending')''',(bill_id,key,json.dumps([r['id'] for r in labels]),json.dumps(profile.dict()),payload,hashlib.sha256(payload).hexdigest()))
    return cur.lastrowid


def profile_for(app):
    return Profile(**app.config.get('TAG_PROFILE',{}))


def authenticate_agent(app):
    expected=app.config.get('TAG_AGENT_TOKEN_HASH','')
    token=request.headers.get('Authorization','').removeprefix('Bearer ')
    if not app.config.get('TAGS_ENABLED') or not expected or not hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(),expected):
        return jsonify(error='Invalid agent credentials'),401
    if request.content_length and request.content_length>4096:
        return jsonify(error='Agent request too large'),413
    if not isinstance(request.get_json(silent=True),dict):
        return jsonify(error='Expected a JSON object'),400
    if request.headers.get('Origin') or request.headers.get('Sec-Fetch-Site'):
        return jsonify(error='Agent endpoints do not accept browser requests'),403
    return None


def claim(db,agent,key):
    db.execute('BEGIN IMMEDIATE')
    job=db.execute('SELECT * FROM tag_jobs WHERE claim_key=?',(key,)).fetchone()
    if job:
        if job['agent']!=agent:
            raise ValueError('Claim belongs to another agent')
        return job
    # One outstanding claim per store avoids silently orphaning an interrupted agent.
    if db.execute("SELECT 1 FROM tag_jobs WHERE agent=? AND state IN ('claimed','authorized')",(agent,)).fetchone():
        raise ValueError('An earlier claim needs recovery before another job')
    for job in db.execute("SELECT * FROM tag_jobs WHERE state='pending' ORDER BY id").fetchall():
        try:
            checked(db,job['bill_id'])
        except ValueError as exc:
            db.execute("UPDATE tag_jobs SET state='cancelled',error=? WHERE id=?",(str(exc),job['id'])); continue
        token=secrets.token_hex(32)
        db.execute("UPDATE tag_jobs SET state='claimed',agent=?,claim_key=?,claim_token=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",(agent,key,token,job['id']))
        return db.execute('SELECT * FROM tag_jobs WHERE id=?',(job['id'],)).fetchone()
    return None


def register(app,path):
    @app.cli.command('tags-init')
    def tags_init():
        """Explicitly add tag tables to the configured database; back it up first."""
        initialize(path()); print('Tag tables initialized. Existing bills not backfilled.')

    @app.cli.command('tags-reconcile')
    def tags_reconcile():
        """Recover missing batches on saved invoices; existing identities are immutable."""
        with database(path()) as db:
            db.execute('BEGIN IMMEDIATE')
            ids=[r[0] for r in db.execute('SELECT id FROM bills WHERE void=0 AND id NOT IN (SELECT bill_id FROM tag_batches)')]
            for bill_id in ids:
                prepare(db,bill_id,profile_for(app))
        print(f'Prepared {len(ids)} missing invoice batches')

    @app.route('/tags/<int:bill_id>',methods=['GET','POST'])
    def tag_preview(bill_id):
        if not app.config.get('TAGS_ENABLED'): abort(404)
        warning=None
        with database(path()) as db:
            if not db.execute('SELECT 1 FROM bills WHERE id=?',(bill_id,)).fetchone(): abort(404)
            if request.method=='POST':
                try:
                    db.execute('BEGIN IMMEDIATE')
                    error=prepare(db,bill_id,profile_for(app))
                    if error: raise ValueError(error)
                    if request.form.get('action')!='prepare':
                        key=request.form.get('request_key','')
                        if not 16<=len(key)<=100: raise ValueError('Invalid print request key; reload invoice')
                        pending=db.execute("SELECT id FROM tag_jobs WHERE bill_id=? AND state IN ('pending','claimed','authorized')",(bill_id,)).fetchone()
                        if request.form.get('action')!='print' or not pending:
                            queue(db,bill_id,key,profile_for(app),request.form.get('label_id') or None)
                except ValueError as exc:
                    return str(exc),409
                return redirect(url_for('tag_preview',bill_id=bill_id,return_to=request.args.get('return_to')))
            try: checked(db,bill_id)
            except ValueError as exc: warning=str(exc)
            total_items=db.execute('SELECT COALESCE(SUM(items),0) FROM bill_items WHERE bill_id=?',(bill_id,)).fetchone()[0]
            labels=labels_for_bill(db,bill_id)
            jobs=db.execute('SELECT id,state,error,created_at FROM tag_jobs WHERE bill_id=? ORDER BY id DESC',(bill_id,)).fetchall()
        return render_template('tags.html',bill_id=bill_id,labels=labels,jobs=jobs,warning=warning,total_items=total_items,profile=profile_for(app),new_key=lambda:uuid.uuid4().hex)

    @app.get('/tags/<int:bill_id>/a4.pdf')
    def tag_paper_pdf(bill_id):
        if not app.config.get('TAGS_ENABLED'): abort(404)
        with database(path()) as db:
            try: checked(db,bill_id)
            except ValueError as exc: return str(exc),409
            labels=labels_for_bill(db,bill_id)
            if not labels: return 'No tags on this invoice',400
            payload=a4_pdf(labels,profile_for(app))
        return send_file(BytesIO(payload),mimetype='application/pdf',
                         download_name=f'invoice-{bill_id}-tags-A4.pdf')

    @app.get('/tags/label/<identifier>.png')
    def tag_image(identifier):
        if not app.config.get('TAGS_ENABLED'): abort(404)
        with database(path()) as db:
            label=db.execute('SELECT * FROM tag_labels WHERE id=?',(identifier,)).fetchone()
            if not label: abort(404)
            label=next(row for row in labels_for_bill(db,label['bill_id']) if row['id']==identifier)
            return send_file(BytesIO(png(label,profile_for(app))),mimetype='image/png')

    @app.get('/tags/job/<int:job_id>.tspl')
    def tag_download(job_id):
        if not app.config.get('TAGS_ENABLED'): abort(404)
        with database(path()) as db:
            job=db.execute('SELECT * FROM tag_jobs WHERE id=?',(job_id,)).fetchone()
            if not job: abort(404)
            try: checked(db,job['bill_id'])
            except ValueError as exc: return str(exc),409
            return send_file(BytesIO(job['payload']),mimetype='application/octet-stream',as_attachment=True,download_name=f'tags-{job_id}.tspl')

    @app.post('/api/tag-agent/claim')
    def tag_agent_claim():
        data=request.get_json(silent=True) or {}; key=data.get('claim_key')
        if not isinstance(key,str) or not 16<=len(key)<=100: return jsonify(error='Invalid claim key'),400
        with database(path()) as db:
            try: job=claim(db,app.config.get('TAG_AGENT_ID','hyderabad'),key)
            except ValueError as exc: return jsonify(error=str(exc)),409
            if not job: return '',204
            import base64
            return jsonify(id=job['id'],state=job['state'],token=job['claim_token'],digest=job['digest'],
                           profile=json.loads(job['profile']),payload=base64.b64encode(job['payload']).decode())

    @app.post('/api/tag-agent/<int:job_id>/authorize')
    def tag_agent_authorize(job_id):
        data=request.get_json(silent=True) or {}
        with database(path()) as db:
            db.execute('BEGIN IMMEDIATE')
            job=owned(db,job_id,data,app)
            if job['state'] not in ('claimed','authorized'): return jsonify(error='Job is no longer sendable'),409
            try: checked(db,job['bill_id'])
            except ValueError as exc:
                db.execute("UPDATE tag_jobs SET state='cancelled',error=? WHERE id=?",(str(exc),job_id))
                return jsonify(error=str(exc)),409
            db.execute("UPDATE tag_jobs SET state='authorized',updated_at=CURRENT_TIMESTAMP WHERE id=?",(job_id,))
        return jsonify(ok=True)

    @app.post('/api/tag-agent/<int:job_id>/result')
    def tag_agent_result(job_id):
        data=request.get_json(silent=True) or {}; state=data.get('state')
        if state not in ('mock_completed','submitted','failed','uncertain'): return jsonify(error='Invalid state'),400
        with database(path()) as db:
            db.execute('BEGIN IMMEDIATE'); job=owned(db,job_id,data,app)
            if job['state']==state: return jsonify(ok=True)
            if job['state'] not in ('claimed','authorized'): return jsonify(error='Conflicting final result'),409
            if state in ('mock_completed','submitted') and job['state']!='authorized': return jsonify(error='Job not authorized'),409
            db.execute('UPDATE tag_jobs SET state=?,error=?,updated_at=CURRENT_TIMESTAMP WHERE id=?',(state,str(data.get('error',''))[:500],job_id))
        return jsonify(ok=True)

    @app.post('/tags/job/<int:job_id>/uncertain')
    def tag_mark_uncertain(job_id):
        if not app.config.get('TAGS_ENABLED'): abort(404)
        with database(path()) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE tag_jobs SET state='uncertain',error='Staff recovered interrupted agent; inspect physical output before reprint' WHERE id=? AND state IN ('claimed','authorized')",(job_id,))
            job=db.execute('SELECT bill_id FROM tag_jobs WHERE id=?',(job_id,)).fetchone()
            if not job: abort(404)
        return redirect(url_for('tag_preview',bill_id=job[0]))


def owned(db,job_id,data,app):
    job=db.execute('SELECT * FROM tag_jobs WHERE id=?',(job_id,)).fetchone()
    if not job or job['agent']!=app.config.get('TAG_AGENT_ID','hyderabad') or not hmac.compare_digest(job['claim_token'] or '',str(data.get('token',''))):
        abort(403)
    return job
