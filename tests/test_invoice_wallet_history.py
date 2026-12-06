import unittest
import test_regressions as fixture
app=fixture.application

class InvoiceWalletHistoryTests(unittest.TestCase):
    staff_client=fixture.BillingRegressionTests.staff_client
    post=fixture.BillingRegressionTests.post
    sql=fixture.BillingRegressionTests.sql
    bill=fixture.BillingRegressionTests.bill
    setUp=fixture.BillingRegressionTests.setUp
    def context(self,bid):
        with app.app.test_request_context('/'):
            return app.invoice_context(bill_id=bid,make_qr=False)

    def test_balance_after_bill_is_stable_after_later_spending_and_topups(self):
        self.bill(service='Prepaid Plan',paid=True) # 1200 credited
        first=self.bill(**{'rate[]':['875']})
        self.assertEqual(self.context(first)['wallet_balance'],325)
        self.bill(service='Prepaid Plan',paid=True)
        second=self.bill(**{'rate[]':['1500']})
        self.assertEqual(self.context(second)['wallet_balance'],25)
        self.assertEqual(self.context(first)['wallet_balance'],325)
        token=self.sql('SELECT token FROM bills WHERE id=?',(first,))[0][0]
        self.assertEqual(self.client.get('/api/bill-info/'+token).get_json()['wallet_balance'],325)
        html=self.client.get(f'/bill/{first}').get_data(as_text=True)
        self.assertIn('Wallet Balance After This Bill',html)
        self.assertIn('325.00',html)

    def test_cancellation_does_not_rewrite_original_invoice_balance(self):
        self.bill(service='Prepaid Plan',paid=True)
        bid=self.bill(**{'rate[]':['875']})
        self.post('/api/cancel-bill',json={'bill_id':bid})
        self.assertEqual(self.context(bid)['wallet_balance'],325)
        self.assertEqual(self.sql('SELECT current_balance FROM customer_subscriptions')[0][0],1200)
        self.assertEqual(self.context(bid)['amount_due'],0)

    def test_earlier_reversals_and_adjustments_and_tied_timestamps(self):
        self.bill(service='Prepaid Plan',paid=True)
        old=self.bill(**{'rate[]':['100']})
        self.post('/api/cancel-bill',json={'bill_id':old})
        self.sql("INSERT INTO subscription_ledger(customer_id,txn_type,amount,notes) VALUES (1,'ADJUST',50,'Test deduction')")
        self.sql('UPDATE customer_subscriptions SET current_balance=current_balance-50')
        bid=self.bill(**{'rate[]':['200']})
        self.sql("UPDATE subscription_ledger SET created_at='2026-01-01 00:00:00'")
        self.assertEqual(self.context(bid)['wallet_balance'],950)

    def test_missing_history_does_not_present_current_balance_as_historical(self):
        self.sql('INSERT INTO customer_subscriptions(customer_id,current_balance,is_active) VALUES(1,600,1)')
        bid=self.bill()
        self.assertIsNone(self.context(bid)['wallet_balance'])
        self.assertIn(b'History unavailable',self.client.get(f'/bill/{bid}').data)

    def test_repeated_cancellation_refunds_once_and_future_bill_uses_restored_funds(self):
        self.bill(service='Prepaid Plan',paid=True)
        original=self.bill(**{'rate[]':['875']})
        for _ in range(2):
            self.assertEqual(self.post('/api/cancel-bill',json={'bill_id':original}).status_code,200)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM subscription_ledger WHERE bill_id=? AND txn_type='REVERSAL'",(original,))[0][0],1)
        later=self.bill(**{'rate[]':['200']})
        self.assertEqual(self.context(original)['wallet_balance'],325)
        self.assertEqual(self.context(later)['wallet_balance'],1000)
        self.assertEqual(self.sql('SELECT current_balance FROM customer_subscriptions')[0][0],1000)
        self.assertTrue(self.context(original)['bill']['is_cancelled'])

    def test_membership_cancellation_adjustment_affects_future_not_old_invoices(self):
        membership=self.bill(service='Prepaid Plan',paid=True)
        original=self.bill(**{'rate[]':['1000']})
        self.bill(service='Prepaid Plan',paid=True)
        self.assertEqual(self.post('/api/cancel-bill',json={'bill_id':membership}).status_code,200)
        self.assertEqual(self.context(original)['wallet_balance'],200)
        later=self.bill(**{'rate[]':['100']})
        self.assertEqual(self.context(later)['wallet_balance'],100)
        self.assertEqual(self.sql('SELECT current_balance FROM customer_subscriptions')[0][0],100)
        self.assertEqual(self.context(original)['wallet_balance'],200)

    def test_insufficient_funds_block_membership_cancellation_without_changes(self):
        membership=self.bill(service='Prepaid Plan',paid=True)
        original=self.bill(**{'rate[]':['875']})
        before=[tuple(r) for r in self.sql('SELECT * FROM subscription_ledger')]
        response=self.post('/api/cancel-bill',json={'bill_id':membership})
        self.assertEqual(response.status_code,409)
        self.assertEqual(before,[tuple(r) for r in self.sql('SELECT * FROM subscription_ledger')])
        self.assertEqual(self.context(original)['wallet_balance'],325)
        self.assertEqual(self.sql('SELECT current_balance FROM customer_subscriptions')[0][0],325)

    def test_allowed_discount_amendment_preserves_original_wallet_transaction(self):
        self.bill(service='Prepaid Plan',paid=True)
        earlier=self.bill(**{'rate[]':['1000']})
        amended=self.bill() # Wallet uses remaining 200; 300 remains due.
        self.bill(service='Prepaid Plan',paid=True) # Current balance now 1200.
        ledger=[tuple(r) for r in self.sql('SELECT * FROM subscription_ledger')]
        response=self.post(f'/bill/edit/{amended}',data={'discountType':'Rs','discountValue':'25'})
        self.assertEqual(response.status_code,302)
        context=self.context(amended)
        self.assertEqual((context['wallet_used'],context['wallet_balance'],context['amount_due']),(200,0,275))
        self.assertEqual(self.context(earlier)['wallet_balance'],200)
        self.assertEqual(self.sql('SELECT current_balance FROM customer_subscriptions')[0][0],1200)
        self.assertEqual(ledger,[tuple(r) for r in self.sql('SELECT * FROM subscription_ledger')])
        self.assertEqual(self.sql('SELECT balance_amount FROM bills WHERE id=?',(amended,))[0][0],275)

    def test_invalid_or_paid_or_cancelled_amendments_preserve_wallet_history(self):
        self.bill(service='Prepaid Plan',paid=True)
        bid=self.bill(**{'rate[]':['875']})
        for data,expected in (({'discountType':'Rs','discountValue':'100'},400),
                              ({'discountType':'%','discountValue':'101'},400)):
            ledger=[tuple(r) for r in self.sql('SELECT * FROM subscription_ledger')]
            self.assertEqual(self.post(f'/bill/edit/{bid}',data=data).status_code,expected)
            self.assertEqual(ledger,[tuple(r) for r in self.sql('SELECT * FROM subscription_ledger')])
            self.assertEqual(self.context(bid)['wallet_balance'],325)
        self.post('/api/mark-paid',json={'bill_id':bid})
        self.assertEqual(self.post(f'/bill/edit/{bid}',data={'discountType':'Rs','discountValue':'0'}).status_code,409)
        self.post('/api/cancel-bill',json={'bill_id':bid})
        self.assertEqual(self.post(f'/bill/edit/{bid}',data={'discountType':'Rs','discountValue':'0'}).status_code,409)
        self.assertEqual(self.context(bid)['wallet_balance'],325)
