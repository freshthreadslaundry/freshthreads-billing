import unittest
import test_regressions as fixture
app=fixture.application

class InvoiceNavigationTests(unittest.TestCase):
    staff_client=fixture.BillingRegressionTests.staff_client
    post=fixture.BillingRegressionTests.post
    sql=fixture.BillingRegressionTests.sql
    bill=fixture.BillingRegressionTests.bill
    setUp=fixture.BillingRegressionTests.setUp

    def test_home_and_new_bill_without_back_from_billing(self):
        bid=self.bill()
        response=self.client.get(f'/bill/{bid}',headers={'Referer':'http://localhost/billing'})
        self.assertEqual(response.status_code,200)
        html=response.get_data(as_text=True)
        self.assertNotIn('id="invoiceBack"',html)
        self.assertIn('id="invoiceHome" href="/"',html)
        self.assertIn('id="invoiceNewBill" href="/billing"',html)
        self.assertIn('invoice-navigation',html)

    def test_back_retains_history_page_and_survives_reload(self):
        bid=self.bill();url=f'/bill/{bid}?return_to=/customers/1/bills?page=2'
        html=self.client.get(url).get_data(as_text=True)
        self.assertIn('id="invoiceBack" href="/customers/1/bills?page=2"',html)
        self.assertIn('id="invoiceBack"',self.client.get(url,headers={'Referer':'http://localhost'+url}).get_data(as_text=True))
        history=self.client.get('/customers/1/bills').get_data(as_text=True)
        self.assertIn('return_to=',history)

    def test_reports_referrer_canonicalizes_and_untrusted_return_is_rejected(self):
        bid=self.bill()
        response=self.client.get(f'/bill/{bid}',headers={'Referer':'http://localhost/reports?section=outstanding'})
        self.assertEqual(response.status_code,302)
        self.assertIn('return_to=',response.location)
        html=self.client.get(response.location).get_data(as_text=True)
        self.assertIn('id="invoiceBack" href="/reports?section=outstanding"',html)
        for target in ('//evil.example','https://evil.example','/billing','/logout','/bill/1','/api/customers','/static/request_security.js'):
            response=self.client.get(f'/bill/{bid}',query_string={'return_to':target})
            self.assertEqual(response.status_code,200)
            self.assertNotIn(b'id="invoiceBack"',response.data)
