"""Production staff review: no public/customer authentication or business writes."""
from contextlib import closing
import hashlib
import hmac
import os
from pathlib import Path
import secrets
import sqlite3
import time
from flask import Blueprint, abort, current_app, jsonify, make_response, redirect, request, send_from_directory, session
from .data import ReadOnlyStore, normalize_phone
from .handoff import verify, HandoffError

portal=Blueprint('customer_portal',__name__,url_prefix='/customer-portal')
COOKIE='ft_portal_staff_session'
PUBLIC_FILES={'account.html','portal.css','portal.js','portal-api.js','engagement.js','base.css','fresh-pop.css','assets/favicon.svg'}

def enabled():return current_app.config.get('PORTAL_STAFF_ENABLED',False)
def secret():
    configured=os.environ.get('FT_PORTAL_HANDOFF_SECRET','')
    if configured:return configured
    key=current_app.config['SECRET_KEY']
    if isinstance(key,str):key=key.encode()
    return hmac.new(key,b'freshthreads-staff-portal-handoff-v1',hashlib.sha256).hexdigest()
def binding():
    return hashlib.sha256(str(session.get('csrf_token','')).encode()).hexdigest()
def state_dir():
    directory=Path(current_app.config.get('PORTAL_STATE_DIR') or Path(current_app.instance_path)/'customer-portal')
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    os.chmod(directory,0o700)
    return directory
def state():
    path=state_dir()/'sessions.sqlite3'
    fd=os.open(path,os.O_WRONLY|os.O_CREAT,0o600);os.close(fd)
    conn=sqlite3.connect(path)
    conn.row_factory=sqlite3.Row
    conn.execute('CREATE TABLE IF NOT EXISTS portal_sessions (token_hash TEXT PRIMARY KEY,customer_id INTEGER NOT NULL,actor TEXT NOT NULL,binding TEXT NOT NULL,expires INTEGER NOT NULL)')
    return conn
def staff_session():
    token=request.cookies.get(COOKIE,'')
    if not token:return None
    with closing(state()) as conn:
        row=conn.execute('SELECT * FROM portal_sessions WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),)).fetchone()
    if not row or row['expires']<=int(time.time()) or row['actor']!=str(session.get('user','')) or not secrets.compare_digest(row['binding'],binding()):return None
    return row

def store():
    return ReadOnlyStore(current_app.config['PORTAL_DB_PATH'],current_app.config['PORTAL_MATH_PATH'])

@portal.before_request
def staff_only():
    if not enabled():abort(404)
    if 'user' not in session:abort(401)
    if request.endpoint not in {'customer_portal.accept_handoff','customer_portal.config'} and not staff_session():
        if '/api/' in request.path:return jsonify(message='Staff preview expired. Open this customer again from billing.'),401
        return '<p>Staff preview expired. <a href="/customers">Return to staff customers</a> and open the customer portal again.</p>',403

@portal.after_request
def security(response):
    response.headers['Cache-Control']='no-store'
    response.headers['X-Robots-Tag']='noindex, nofollow, noarchive'
    response.headers['Referrer-Policy']='no-referrer'
    response.headers['Content-Security-Policy']="frame-ancestors 'none'; form-action 'self'"
    return response

@portal.post('/staff-handoff')
def accept_handoff():
    if set(request.form)-{'ticket','csrf_token'}:abort(400)
    if len(request.form.getlist('ticket'))!=1:abort(400)
    try:
        data=verify(request.form['ticket'],secret(),state_dir()/'handoffs.sqlite3')
        if data.get('actor')!=str(session['user']) or not secrets.compare_digest(str(data.get('staffSession','')),binding()):
            raise HandoffError('The staff login changed. Open the customer again from billing.')
        # Permanent customer ID is authoritative. Check phone against the same live record.
        conn=store().connect()
        try:row=conn.execute('SELECT id,phone FROM customers WHERE id=?',(data['customerId'],)).fetchone()
        finally:conn.close()
        if not row or normalize_phone(row['phone'])!=normalize_phone(data['phone']):
            raise HandoffError('The customer record changed. Open the customer again from billing.')
    except (HandoffError,ValueError,KeyError):
        return '<p>Staff link is invalid, expired or already used. <a href="/customers">Return to customers</a> and open it again.</p>',401
    token=secrets.token_urlsafe(32);now=int(time.time())
    with closing(state()) as conn,conn:
        conn.execute('DELETE FROM portal_sessions WHERE expires<=?',(now,))
        old=request.cookies.get(COOKIE)
        if old:conn.execute('DELETE FROM portal_sessions WHERE token_hash=?',(hashlib.sha256(old.encode()).hexdigest(),))
        conn.execute('INSERT INTO portal_sessions VALUES (?,?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),data['customerId'],str(session['user']),binding(),now+1800))
    response=redirect('/customer-portal/account.html',code=303)
    # This production adapter is served through the existing HTTPS billing domain.
    response.set_cookie(COOKIE,token,max_age=1800,secure=True,httponly=True,samesite='Strict',path='/customer-portal')
    return response

@portal.get('/api/customer/v1/config')
def config():return jsonify(localTest=False,otpConfigured=False,staffReviewOnly=True)

@portal.get('/api/customer/v1/account')
def account():
    active=staff_session()
    try:payload=store().account(active['customer_id'])
    except (ValueError,sqlite3.Error):return jsonify(message='Invoice details could not be loaded. Please contact the store team.'),422
    payload.update(localTest=False,impersonating=True,staffReturnUrl='/customers',staffReviewOnly=True)
    payload.pop('snapshotDate',None)
    return jsonify(payload)

@portal.post('/api/customer/v1/auth/logout')
def logout():
    token=request.cookies.get(COOKIE,'')
    with closing(state()) as conn,conn:
        conn.execute('DELETE FROM portal_sessions WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),))
    response=jsonify(ok=True)
    response.delete_cookie(COOKIE,path='/customer-portal',secure=True,httponly=True,samesite='Strict')
    return response

@portal.route('/api/customer/v1/profile',methods=['PATCH','POST'])
def profile():return jsonify(message='Manager review is read-only.'),403

@portal.get('/<path:filename>')
def asset(filename):
    if filename not in PUBLIC_FILES:abort(404)
    return send_from_directory(Path(__file__).parent/'web',filename)

def register(app,db_path):
    app.config.setdefault('PORTAL_STAFF_ENABLED',os.environ.get('FT_PORTAL_STAFF_ENABLED')=='1')
    app.config.setdefault('PORTAL_DB_PATH',db_path)
    app.config.setdefault('PORTAL_MATH_PATH',str(Path(app.root_path)/'billing_math.py'))
    app.register_blueprint(portal)
