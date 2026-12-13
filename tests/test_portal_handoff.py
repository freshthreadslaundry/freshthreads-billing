"""Handoff requires the existing staff session and CSRF, with a fixed destination."""
import os
import re
from unittest.mock import patch
import unittest
import test_regressions as fixture
application=fixture.application

class PortalHandoffTests(unittest.TestCase):
    setUp=fixture.BillingRegressionTests.setUp
    staff_client=fixture.BillingRegressionTests.staff_client
    def test_requires_staff_csrf_and_config(self):
        path='/customers/1/portal'
        self.assertEqual(application.app.test_client().post(path).status_code,302)
        self.assertEqual(self.client.post(path).status_code,403)
        with patch.dict(os.environ,{'FT_PORTAL_ORIGIN':'','FT_PORTAL_HANDOFF_SECRET':'','FT_PORTAL_HANDOFF_SECRET_FILE':''}):
            self.assertEqual(self.client.post(path,headers={'X-CSRF-Token':'test-csrf'}).status_code,503)
    def test_signed_customer_scope_and_button(self):
        with patch.dict(os.environ,{'FT_PORTAL_ORIGIN':'http://localhost:8085','FT_PORTAL_HANDOFF_SECRET':'synthetic-secret-'*4}):
            response=self.client.post('/customers/1/portal',headers={'X-CSRF-Token':'test-csrf'})
            self.assertEqual(response.status_code,200)
            text=response.get_data(as_text=True)
            self.assertIn('action="http://localhost:8085/staff-handoff"',text)
            self.assertRegex(text,r'name="ticket" value="[^" ]+"')
            self.assertNotIn('name="csrf_token"',text)
            self.assertIn('View customer portal',self.client.get('/customers').get_data(as_text=True))
            self.assertEqual(self.client.post('/customers/99999/portal',headers={'X-CSRF-Token':'test-csrf'}).status_code,404)
    def test_redirect_config_is_validated(self):
        from portal_handoff import settings
        for origin in ['javascript:alert(1)','http://external.example','https://example.com/path','https://user:pass@example.com','https://example.com?redirect=x']:
            with patch.dict(os.environ,{'FT_PORTAL_ORIGIN':origin,'FT_PORTAL_HANDOFF_SECRET':'x'*40}):
                self.assertIsNone(settings({}))
