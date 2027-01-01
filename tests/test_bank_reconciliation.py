"""Bank receipt matching and payment application use only synthetic temporary databases."""
import io
import unittest
import time
import concurrent.futures
from datetime import datetime
from unittest.mock import patch
from openpyxl import Workbook
import test_regressions as fixtures
import bank_reconciliation as recon


def statement(rows,header=None):
    book=Workbook(); sheet=book.active
    sheet.append(header or ['Date','Remarks','Debit','Credit'])
    for row in rows: sheet.append(row)
    out=io.BytesIO();book.save(out);return out.getvalue()


def payment(amount=500,payer='Synthetic Customer',reference='123456789001',day='31/12/2026'):
    return [day,'UPI/'+reference+'/CR/'+payer+'/HDF/UPI',None,amount]


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.BillingRegressionTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.client=self.f.client

    def bill(self,amount=500,name='Synthetic Customer',paid=False,day='2026-12-29',**kw):
        bid=self.f.bill(paid=paid,**{'rate[]':[str(amount)]},**kw)
        self.f.sql('UPDATE bills SET date=? WHERE id=?',(day+' 10:00:00',bid))
        self.f.sql('UPDATE customers SET name=? WHERE id=1',(name,))
        return bid

    def analyze(self,rows=None,**fields):
        return self.f.post('/api/bank-reconciliation/analyze',data={'statement':(io.BytesIO(statement(rows or [payment()])),'bank.xlsx'),**fields})

    def candidate(self,rows=None):
        response=self.analyze(rows);self.assertEqual(response.status_code,200,response.data)
        return response.json['transactions'][0]['candidates'][0]

    def apply(self,token,reason=''):
        return self.f.post('/api/bank-reconciliation/apply',json={'token':token,'reason':reason})

    def test_bill_first_includes_unmatched_and_excludes_paid_old_void_and_zero(self):
        matched=self.bill();unmatched=self.bill(700)
        self.bill(paid=True);self.bill(day='2026-09-30');self.bill(0)
        void=self.bill();self.f.sql('UPDATE bills SET void=1 WHERE id=?',(void,))
        body=self.analyze([payment(payer='Unrelated Account')]).json
        entries={e['bill']['id']:e for e in body['outstanding_bills']}
        self.assertEqual(set(entries),{matched,unmatched})
        self.assertEqual(len(entries[matched]['matches']),1)
        self.assertEqual(entries[unmatched]['matches'],[])
        self.assertEqual(body['summary']['outstanding_bills'],2)
        self.assertEqual(body['summary']['matched_bills'],1)

    def test_bill_first_keeps_alternative_payments_sorted_by_confidence(self):
        bid=self.bill()
        body=self.analyze([payment(payer='Unrelated'),payment(reference='second')]).json
        entry=body['outstanding_bills'][0]
        self.assertEqual(entry['bill']['id'],bid)
        options=[body['transactions'][m['transaction_index']]['candidates'][m['candidate_index']] for m in entry['matches']]
        self.assertEqual([c['score'] for c in options],[98,45])
        self.assertEqual(self.apply(options[0]['token']).status_code,200)
        self.assertEqual(self.analyze().json['outstanding_bills'],[])

    def test_bill_first_has_all_bills_even_beyond_twenty_receipt_suggestions(self):
        ids={self.bill(500) for _ in range(22)}
        body=self.analyze([payment(payer='Unrelated')]).json
        self.assertEqual({e['bill']['id'] for e in body['outstanding_bills']},ids)
        self.assertTrue(all(e['matches'] for e in body['outstanding_bills']))
        self.assertEqual(body['summary']['matched_bills'],22)

    def test_bill_first_empty_statement_period_keeps_outstanding_bills(self):
        bid=self.bill()
        body=self.analyze(start='2026-01-01',end='2026-01-02').json
        self.assertEqual(body['transactions'],[])
        self.assertEqual(body['outstanding_bills'][0]['bill']['id'],bid)
        self.assertEqual(body['outstanding_bills'][0]['matches'],[])

    def test_bill_first_grouped_payment_references_both_bills(self):
        ids={self.bill(200),self.bill(300)}
        body=self.analyze().json
        for entry in body['outstanding_bills']:
            groups=[body['transactions'][m['transaction_index']]['candidates'][m['candidate_index']] for m in entry['matches']]
            self.assertTrue(any({b['id'] for b in c['bills']}==ids for c in groups))

    def test_staff_auth_csrf_and_cross_origin(self):
        guest=fixtures.application.app.test_client()
        self.assertEqual(guest.get('/bank-reconciliation').status_code,302)
        for path in ('analyze','apply'):
            url='/api/bank-reconciliation/'+path
            self.assertEqual(guest.post(url).status_code,401)
            self.assertEqual(self.client.post(url).status_code,403)
            self.assertEqual(self.client.post(url,headers={'X-CSRF-Token':'test-csrf','Origin':'https://other.example'}).status_code,403)
        page=self.client.get('/bank-reconciliation')
        self.assertEqual(page.status_code,200);self.assertIn(b'csrf-token',page.data)

    def test_whole_statement_dates_and_debit_exclusion(self):
        rows=[payment(day='31/12/2026'),payment(reference='2',day='30/12/2026'),payment(reference='3',day='29/12/2026'),['31/12/2026','Rent',1200,None]]
        body=self.analyze(rows).json
        self.assertEqual(body['summary']['credits'],3)
        self.assertEqual(body['summary']['total_paise'],150000)
        self.assertEqual(body['summary']['excluded_debits'],1)
        self.assertEqual(body['summary']['start'],'2026-12-29')
        self.assertEqual(body['summary']['end'],'2026-12-31')
        self.assertEqual(body['summary']['earliest'],'2026-12-29')

    def test_custom_dates_and_empty_period(self):
        response=self.analyze([payment(day='29/12/2026')],start='2026-12-29',end='2026-12-29')
        self.assertEqual(response.json['summary']['credits'],1)
        self.assertEqual(self.analyze(start='2026-01-01',end='2026-01-02').json['summary']['credits'],0)
        self.assertEqual(self.analyze(start='2026-01-01').status_code,400)
        self.assertEqual(self.analyze(start='2026-12-31',end='2026-12-30').status_code,400)

    def test_real_excel_dates_and_preamble_headers(self):
        raw=statement([['Bank export'],['Transaction Date','Narration','Debit Amount','Credit Amount'],[datetime(2026,12,31),'UPI/42/CR/Test/HDF/UPI',None,100]],header=['Statement'])
        tx,summary=recon.parse_statement(raw,'bank.xlsx')
        self.assertEqual(tx[0]['payer'],'Test');self.assertEqual(summary['total_paise'],10000)

    def test_bad_formats_missing_headers_and_invalid_dates_are_errors(self):
        for raw,name in [(b'bad','bank.xls'),(b'bad','bank.xlsx'),(b'bad','bank.csv'),(statement([['bad','x',None,500]]),'bank.xlsx'),(statement([],header=['Unknown']),'bank.xlsx')]:
            with self.subTest(name=name):
                with self.assertRaises(recon.StatementError):recon.parse_statement(raw,name)

    def test_ambiguous_or_invalid_amounts_are_rejected(self):
        for row in [['31/12/2026','x',1,500],payment(-5),payment('not money'),payment('NaN')]:
            self.assertEqual(self.analyze([row]).status_code,400)

    def test_duplicate_receipts_and_distinct_equal_payments(self):
        response=self.analyze([payment(),payment(),payment(reference='other')])
        self.assertEqual(response.json['summary']['credits'],2)
        self.assertEqual(response.json['summary']['duplicate_rows'],1)

    def test_match_is_read_only_and_exact_name_amount_wins(self):
        bid=self.bill()
        before=[tuple(row) for row in self.f.sql('SELECT * FROM bill_status')]
        c=self.candidate()
        self.assertEqual(c['bills'][0]['id'],bid);self.assertEqual(c['score'],98)
        self.assertEqual(c['bills'][0]['bill_paise'],50000)
        self.assertEqual(before,[tuple(row) for row in self.f.sql('SELECT * FROM bill_status')])
        self.assertEqual(self.f.sql("SELECT name FROM sqlite_master WHERE name LIKE 'bank_reconciliation_%'"),[])

    def test_amount_only_has_lower_confidence_and_requires_note(self):
        self.bill(name='Different Name')
        c=self.candidate();self.assertLess(c['score'],60);self.assertTrue(c['requires_reason'])
        self.assertEqual(self.apply(c['token']).status_code,400)
        self.assertEqual(self.apply(c['token'],'Confirmed payer with customer').status_code,200)

    def test_conflicting_reference_amount_rejected(self):
        self.assertEqual(self.analyze([payment(),payment(600)]).status_code,400)

    def test_competing_staff_cannot_apply_one_receipt_twice(self):
        self.bill();token=self.candidate()['token']
        def apply_once(_):
            client=self.f.staff_client()
            return self.f.post('/api/bank-reconciliation/apply',client=client,json={'token':token}).status_code
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            statuses=list(pool.map(apply_once,range(2)))
        self.assertEqual(sorted(statuses),[200,409])
        self.assertEqual(self.f.sql('SELECT count(*) FROM bank_reconciliation_receipts')[0][0],1)

    def test_names_substring_spelling_and_no_short_initial_matches(self):
        self.assertEqual(recon.name_strength('SHABNAM SULTAN','Shabnam Ahmed'),2)
        self.assertGreater(recon.name_strength('D SIDDARTH','Sidharth'),0)
        self.assertGreater(recon.name_strength('SRI PUJITHA M','Poojitha'),0)
        self.assertEqual(recon.name_strength('PATIBANDLA RA','Rajesh'),0)

    def test_financials_include_discount_wallet_surcharge_advance(self):
        self.f.wallet(200)
        bid=self.bill(discountType='%',discountValue='10',expressService='on',surchargeType='%',surchargeValue='20',advancePaid='50')
        c=self.candidate([payment(300)])
        b=c['bills'][0]
        self.assertEqual((b['id'],b['bill_paise'],b['due_paise']),(bid,35000,30000))

    def test_paid_cancelled_and_future_bills_are_completely_excluded(self):
        paid=self.bill(paid=True)
        cancelled=self.bill();self.f.sql('UPDATE bills SET void=1 WHERE id=?',(cancelled,))
        future=self.bill(day='2027-01-01')
        options=self.analyze().json['transactions'][0]['candidates']
        self.assertEqual(options,[])

    def test_combined_customer_bills_exact_match_and_atomic_apply(self):
        a=self.bill(200);b=self.bill(300)
        c=self.candidate();self.assertEqual({v['id'] for v in c['bills']},{a,b})
        self.assertEqual(self.apply(c['token']).status_code,200)
        self.assertTrue(all(row[0]=='Paid' for row in self.f.sql('SELECT payment_status FROM bill_status')))
        self.assertEqual(len(self.f.sql('SELECT * FROM bank_reconciliation_allocations')),2)

    def test_small_shortfall_and_partial_require_explicit_review(self):
        self.bill(501)
        c=self.candidate();self.assertEqual(c['difference_paise'],-100)
        self.assertEqual(self.apply(c['token']).status_code,400)
        result=self.apply(c['token'],'Store approved one rupee rounding')
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.f.sql('SELECT reason FROM bank_reconciliation_receipts')[0][0],'Store approved one rupee rounding')

    def test_stale_changed_bill_paid_elsewhere_or_void_rejected(self):
        for change in ("UPDATE bills SET advance_paid=10 WHERE id=?","UPDATE bill_status SET payment_status='Paid' WHERE bill_id=?","UPDATE bills SET void=1 WHERE id=?"):
            with self.subTest(change=change):
                bid=self.bill();options=self.analyze([payment(reference=str(bid))]).json['transactions'][0]['candidates'];c=next(c for c in options if [b['id'] for b in c['bills']]==[bid])
                self.f.sql(change,(bid,))
                self.assertEqual(self.apply(c['token']).status_code,409)
                self.f.sql("UPDATE bill_status SET payment_status='Paid' WHERE bill_id=?",(bid,))

    def test_duplicate_apply_different_candidate_and_reupload_blocked(self):
        a=self.bill();b=self.bill()
        options=self.analyze().json['transactions'][0]['candidates']
        # Single candidates exist alongside a possible partial option.
        singles=[c for c in options if len(c['bills'])==1]
        self.assertEqual(self.apply(singles[0]['token']).status_code,200)
        self.assertEqual(self.apply(singles[0]['token']).status_code,409)
        self.assertEqual(self.apply(singles[1]['token']).status_code,409)
        response=self.analyze().json
        self.assertEqual(response['transactions'],[])
        self.assertEqual(response['summary']['excluded_applied'],1)
        self.assertEqual(self.f.sql("SELECT count(*) FROM bill_status WHERE payment_status='Paid'")[0][0],1)

    def test_signature_tampering_and_expiry(self):
        self.bill();token=self.candidate()['token']
        self.assertEqual(self.apply(token+'tampered').status_code,400)
        with patch('itsdangerous.timed.TimestampSigner.get_timestamp',return_value=int(time.time())+7200):self.assertEqual(self.apply(token).status_code,400)

    def test_wallet_topup_credit_still_idempotent(self):
        bid=self.bill(1000,service='Prepaid Plan')
        token=self.candidate([payment(1000)])['token']
        self.assertEqual(self.apply(token).status_code,200)
        self.assertEqual(self.f.sql('SELECT current_balance FROM customer_subscriptions')[0][0],1200)
        self.assertEqual(self.apply(token).status_code,409)
        self.assertEqual(self.f.sql("SELECT count(*) FROM subscription_ledger WHERE txn_type='CREDIT'")[0][0],1)

    def test_atomic_rollback_if_wallet_credit_fails(self):
        self.bill(1000,service='Prepaid Plan');token=self.candidate([payment(1000)])['token']
        self.f.sql("CREATE TRIGGER fail_credit BEFORE INSERT ON subscription_ledger WHEN NEW.txn_type='CREDIT' BEGIN SELECT RAISE(ABORT,'synthetic wallet failure'); END")
        self.assertEqual(self.apply(token).status_code,400)
        self.assertEqual(self.f.sql('SELECT * FROM bank_reconciliation_receipts'),[])
        self.assertEqual(self.f.sql('SELECT * FROM bank_reconciliation_allocations'),[])
        self.assertEqual(self.f.sql('SELECT payment_status FROM bill_status')[0][0],'Pending')

    def test_statement_date_autofill_never_reads_or_changes_database(self):
        rows=[payment(day='01/12/2026'),payment(reference='other',day='31/12/2026')]
        with patch.object(recon,'load_bills',side_effect=AssertionError('Date inspection must not query bills')):
            response=self.analyze(rows,mode='dates')
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.json['dates_only'])
        self.assertEqual(response.json['summary']['earliest'],'2026-12-01')
        self.assertEqual(response.json['summary']['latest'],'2026-12-31')
        self.assertNotIn('transactions',response.json)
        self.assertEqual(self.f.sql("SELECT name FROM sqlite_master WHERE name LIKE 'bank_reconciliation_%'"),[])

    def test_date_inspection_can_handle_a_period_that_needs_narrowing(self):
        rows=[payment(reference=str(i)) for i in range(501)]
        self.assertEqual(self.analyze(rows,mode='dates').status_code,200)
        self.assertEqual(self.analyze(rows).status_code,400)

    def test_paid_bill_is_not_part_of_combined_match(self):
        self.bill(300);self.bill(200,paid=True)
        self.assertEqual(self.analyze([payment(500)]).json['transactions'][0]['candidates'],[])

    def test_only_pending_bills_are_loaded_for_matching_but_apply_can_recheck_paid(self):
        pending=self.bill();paid=self.bill(paid=True)
        with fixtures.application.app.test_request_context('/'):
            conn=fixtures.application.get_db_connection()
            try:
                self.assertEqual([b['id'] for b in recon.load_bills(conn,pending_only=True)],[pending])
                self.assertEqual({b['id'] for b in recon.load_bills(conn)},{pending,paid})
            finally:conn.close()

    def test_matching_includes_october_first_but_excludes_september_30(self):
        old=self.bill(day='2026-09-30');boundary=self.bill(day='2026-10-01')
        options=self.analyze([payment(day='02/10/2026')]).json['transactions'][0]['candidates']
        self.assertEqual([b['id'] for c in options for b in c['bills']],[boundary])
        self.assertNotIn(old,[b['id'] for c in options for b in c['bills']])
        self.assertEqual(options[0]['score'],98)

    def test_old_exact_name_and_amount_are_not_suggested(self):
        self.bill(day='2026-09-30')
        self.assertEqual(self.analyze().json['transactions'][0]['candidates'],[])

    def test_combined_matching_cannot_include_a_pre_cutoff_bill(self):
        self.bill(300,day='2026-09-30');self.bill(200,day='2026-10-01')
        self.assertEqual(self.analyze([payment(day='02/10/2026')]).json['transactions'][0]['candidates'],[])

    def test_previously_issued_old_bill_token_is_rejected_after_cutoff(self):
        self.bill(day='2026-09-30')
        with patch.object(recon,'MATCHING_BILL_CUTOFF','1900-01-01'):
            token=self.candidate()['token']
        response=self.apply(token)
        self.assertEqual(response.status_code,409)
        self.assertIn('cutoff',response.json['message'])
        self.assertEqual(self.f.sql('SELECT payment_status FROM bill_status')[0][0],'Pending')

    def test_confidence_boundaries_and_payload(self):
        for score,expected in [(0,'low'),(69,'low'),(70,'medium'),(85,'medium'),(86,'high'),(98,'high')]:
            self.assertEqual(recon.confidence_level(score),expected)
        self.bill();c=self.candidate()
        self.assertEqual(c['confidence_level'],'high')
        partial=self.candidate([payment(400)])
        self.assertEqual(partial['score'],70);self.assertEqual(partial['confidence_level'],'medium')

    def test_optional_delivery_on_payment_is_explicit_and_audited(self):
        bid=self.bill();token=self.candidate()['token']
        response=self.f.post('/api/bank-reconciliation/apply',json={'token':token,'mark_delivered':True})
        self.assertEqual(response.status_code,200)
        self.assertEqual(tuple(self.f.sql('SELECT payment_status,delivery_status FROM bill_status WHERE bill_id=?',(bid,))[0]),('Paid','Delivered'))
        self.assertIn('Also marked Delivered',self.f.sql('SELECT reason FROM bank_reconciliation_receipts')[0][0])
        self.assertEqual(self.analyze().json['transactions'],[])

    def test_payment_without_delivery_confirmation_keeps_delivery_status(self):
        bid=self.bill();self.assertEqual(self.apply(self.candidate()['token']).status_code,200)
        self.assertEqual(tuple(self.f.sql('SELECT payment_status,delivery_status FROM bill_status WHERE bill_id=?',(bid,))[0]),('Paid','Not Delivered'))

    def test_delivery_flag_rejects_string_values_and_does_not_pay(self):
        self.bill();token=self.candidate()['token']
        response=self.f.post('/api/bank-reconciliation/apply',json={'token':token,'mark_delivered':'false'})
        self.assertEqual(response.status_code,400)
        self.assertEqual(self.f.sql('SELECT payment_status FROM bill_status')[0][0],'Pending')

    def test_delivery_uses_existing_action_and_keeps_payment_pending(self):
        bid=self.bill()
        self.assertEqual(self.f.post('/api/mark-delivered',json={'bill_id':bid}).status_code,200)
        row=self.f.sql('SELECT payment_status,delivery_status FROM bill_status')[0]
        self.assertEqual(tuple(row),('Pending','Delivered'))


if __name__=='__main__':unittest.main()
