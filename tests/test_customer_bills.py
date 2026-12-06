import unittest
import test_regressions as fixture
application=fixture.application

class CustomerBillTests(unittest.TestCase):
    staff_client=fixture.BillingRegressionTests.staff_client
    post=fixture.BillingRegressionTests.post
    sql=fixture.BillingRegressionTests.sql
    bill=fixture.BillingRegressionTests.bill
    setUp=fixture.BillingRegressionTests.setUp

    def test_all_history_scoped_to_customer_and_preserves_statuses(self):
        a=self.bill(); b=self.bill(paid=True); c=self.bill()
        self.sql("UPDATE bills SET date='2020-01-01',void=1 WHERE id=?",(c,))
        self.sql("INSERT INTO customers(id,name,phone) VALUES (2,'Other Customer','8000000000')")
        other=self.bill(customerPhone='8000000000',customerName='Other Customer')
        response=self.client.get('/customers/1/bills')
        self.assertEqual(response.status_code,200)
        text=response.get_data(as_text=True)
        for bid in (a,b,c): self.assertIn(f'Bill #{bid}<',text)
        self.assertNotIn(f'Bill #{other}<',text)
        self.assertIn('Cancelled',text);self.assertIn('Paid',text);self.assertIn('2020-01-01',text)
        self.assertIn('₹500.00',text)
        self.assertIn('View all bills',self.client.get('/customers').get_data(as_text=True))

    def test_empty_unknown_auth_and_invalid_amounts(self):
        self.assertEqual(application.app.test_client().get('/customers/1/bills').status_code,302)
        self.assertEqual(self.client.get('/customers/99999/bills').status_code,404)
        self.assertIn(b'No bills yet',self.client.get('/customers/1/bills').data)
        bid=self.bill();self.sql('UPDATE bill_items SET total=-1 WHERE bill_id=?',(bid,))
        self.assertIn(b'Amounts need review',self.client.get('/customers/1/bills').data)

    def test_pagination_and_read_only(self):
        for _ in range(51):self.bill()
        before=[tuple(r) for r in self.sql('SELECT * FROM bills')]
        first=self.client.get('/customers/1/bills').get_data(as_text=True)
        second=self.client.get('/customers/1/bills?page=2').get_data(as_text=True)
        self.assertEqual(first.count('Open invoice'),50)
        self.assertEqual(second.count('Open invoice'),1)
        self.assertIn('Bill #1<',second)
        self.assertEqual(self.client.get('/customers/1/bills?page=bad').status_code,200)
        self.assertEqual(before,[tuple(r) for r in self.sql('SELECT * FROM bills')])
