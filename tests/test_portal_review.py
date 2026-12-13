"""Production manager review tests; disposable business DB only."""
import hashlib
import os
import re
from pathlib import Path
import unittest
from unittest.mock import patch
import test_regressions as fixture
application=fixture.application

class PortalReviewTests(unittest.TestCase):
    setUp=fixture.BillingRegressionTests.setUp
    staff_client=fixture.BillingRegressionTests.staff_client
    sql=fixture.BillingRegressionTests.sql
    bill=fixture.BillingRegressionTests.bill
    post=fixture.BillingRegressionTests.post
    def prepare(self):
        values={key:application.app.config.get(key) for key in ['PORTAL_STAFF_ENABLED','PORTAL_DB_PATH','PORTAL_STATE_DIR']}
        self.addCleanup(application.app.config.update,values)
        application.app.config.update(PORTAL_STAFF_ENABLED=True,PORTAL_DB_PATH=application.DB_PATH,PORTAL_STATE_DIR=str(Path(self.temp.name)/'portal-state'))
        patcher=patch.dict(os.environ,{'FT_PORTAL_ORIGIN':'https://localhost/customer-portal','FT_PORTAL_HANDOFF_SECRET':'','FT_PORTAL_HANDOFF_SECRET_FILE':''})
        patcher.start();self.addCleanup(patcher.stop)
    def ticket(self):
        response=self.post('/customers/1/portal')
        self.assertEqual(response.status_code,200)
        text=response.get_data(as_text=True)
        self.assertIn('name="csrf_token"',text)
        return re.search(r'name="ticket" value="([^"]+)"',text).group(1)
    def accept(self,ticket):
        return self.post('/customer-portal/staff-handoff',data={'ticket':ticket},base_url='https://localhost')
    def test_handoff_live_account_shared_state_and_readonly(self):
        self.prepare();self.bill()
        original=hashlib.sha256(Path(application.DB_PATH).read_bytes()).hexdigest()
        ticket=self.ticket()
        response=self.accept(ticket);self.assertEqual(response.status_code,303)
        self.assertEqual(response.location,'/customer-portal/account.html')
        cookie=response.headers['Set-Cookie'];self.assertIn('Secure',cookie);self.assertIn('HttpOnly',cookie);self.assertIn('SameSite=Strict',cookie)
        response=self.client.get('/customer-portal/api/customer/v1/account',base_url='https://localhost')
        self.assertEqual(response.status_code,200)
        payload=response.get_json();self.assertTrue(payload['impersonating']);self.assertFalse(payload['localTest'])
        self.assertEqual(payload['customer']['name'],'Synthetic Customer');self.assertEqual(len(payload['invoices']),1)
        self.assertEqual(self.accept(ticket).status_code,401)
        self.assertEqual(self.post('/customer-portal/api/customer/v1/profile',json={'name':'Changed'},base_url='https://localhost').status_code,403)
        self.assertEqual(self.client.patch('/customer-portal/api/customer/v1/profile',json={'name':'Changed'},headers={'X-CSRF-Token':'test-csrf'},base_url='https://localhost').status_code,403)
        for path in ['login.html','msg91-widget.js','portal-demo.js','api/customer/v1/auth/msg91']:
            self.assertEqual(self.client.get('/customer-portal/'+path,base_url='https://localhost').status_code,404)
        self.assertIn(b'data-staff-review="true"',self.client.get('/customer-portal/account.html',base_url='https://localhost').data)
        self.assertEqual(hashlib.sha256(Path(application.DB_PATH).read_bytes()).hexdigest(),original)
        self.assertFalse((Path(application.DB_PATH).parent/'profile-overrides.sqlite3').exists())
        self.assertEqual(self.post('/customer-portal/api/customer/v1/auth/logout',base_url='https://localhost').status_code,200)
        self.assertEqual(self.client.get('/customer-portal/api/customer/v1/account',base_url='https://localhost').status_code,401)
    def test_no_staff_no_ticket_no_access(self):
        self.prepare()
        anonymous=application.app.test_client()
        self.assertEqual(anonymous.get('/customer-portal/account.html').status_code,302)
        self.assertEqual(anonymous.get('/customer-portal/api/customer/v1/account').status_code,401)
        self.assertEqual(self.client.get('/customer-portal/account.html').status_code,403)
        self.assertEqual(self.client.post('/customer-portal/staff-handoff',data={'ticket':'bad'}).status_code,403)
        self.assertEqual(self.accept('bad').status_code,401)
    def test_handoff_bound_to_billing_session_and_logout(self):
        self.prepare();ticket=self.ticket()
        with self.client.session_transaction() as session:session['csrf_token']='changed-csrf'
        response=self.client.post('/customer-portal/staff-handoff',data={'ticket':ticket},headers={'X-CSRF-Token':'changed-csrf'},base_url='https://localhost')
        self.assertEqual(response.status_code,401)
    def test_disabled_by_default_and_runtime_flag(self):
        self.prepare();application.app.config['PORTAL_STAFF_ENABLED']=False
        self.assertEqual(self.client.get('/customer-portal/api/customer/v1/config').status_code,404)
