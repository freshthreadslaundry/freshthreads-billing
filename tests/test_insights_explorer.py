import csv
from datetime import date
from decimal import Decimal
from io import StringIO
import unittest
from unittest.mock import patch
import test_regressions as fixture
from insights_explorer import Selection,analyze
app=fixture.application
TODAY=date(2026,12,7)

class InsightsExplorerTests(unittest.TestCase):
    staff_client=fixture.BillingRegressionTests.staff_client
    post=fixture.BillingRegressionTests.post
    sql=fixture.BillingRegressionTests.sql
    bill=fixture.BillingRegressionTests.bill
    setUp=fixture.BillingRegressionTests.setUp
    def add(self,day,**kwargs):
        bid=self.bill(**kwargs);self.sql('UPDATE bills SET date=? WHERE id=?',(day,bid));return bid
    def data(self,**kwargs):
        selection=Selection.parse({'start':'2026-11-01','end':'2026-11-30',**kwargs},TODAY)
        with app.app.test_request_context('/'):
            return analyze(app.get_db_connection(),TODAY,selection)

    def test_equal_length_comparison_and_week_month_zero_buckets(self):
        self.add('2026-11-01');self.add('2026-11-30');self.add('2026-10-31')
        d=self.data()
        self.assertEqual((d['current']['count'],d['previous']['count']),(2,1))
        self.assertEqual((d['previous']['start'],d['previous']['end']),(date(2026,10,2),date(2026,10,31)))
        self.assertEqual(len(d['trend']),30)
        self.assertEqual(d['trend'][1]['bills'],0)
        self.assertEqual(sum(r['bills'] for r in self.data(group='week')['trend']),2)
        self.assertEqual(len(self.data(group='month')['trend']),1)

    def test_service_allocation_membership_exclusion_and_whole_bill_due(self):
        self.add('2026-11-10',**{'service[]':['Shirt','Trousers'],'qty[]':['1','1'],'rate[]':['100','300'],'pieces[]':['','']},discountType='Rs',discountValue='40',expressService='on',surchargeValue='20')
        d=self.data(service='Shirt')
        self.assertEqual(d['current']['sales'],Decimal('95'))
        self.assertEqual(d['current']['due'],Decimal('380'))
        self.assertEqual(d['current']['count'],1)
        self.assertEqual(sum(r['sales'] for r in self.data()['services']),Decimal('380'))
        self.add('2026-11-15',service='Prepaid Plan')
        self.assertEqual(self.data(membership='exclude')['current']['count'],1)
        self.assertEqual(self.data()['current']['count'],2)

    def test_customer_history_ignores_service_and_channel_filters(self):
        self.add('2026-10-01',service='Old service',orderType='Online')
        self.add('2026-11-10',service='Shirt',orderType='Walk-in')
        d=self.data(service='Shirt',channel='Walk-in',segment='Repeat')
        self.assertEqual(d['current']['repeat_customers'],1)
        self.assertEqual(self.data(service='Shirt',segment='New')['current']['count'],0)

    def test_payment_delivery_basis_and_cancellation_filters(self):
        bid=self.add('2026-10-20',deliveryDate='2026-11-02',paid=True)
        self.sql("UPDATE bill_status SET delivery_status='Delivered' WHERE bill_id=?",(bid,))
        cancelled=self.add('2026-11-10');self.sql('UPDATE bills SET void=1 WHERE id=?',(cancelled,))
        self.assertEqual(self.data()['current']['count'],0)
        d=self.data(basis='delivery',payment='Paid',delivery='Delivered')
        self.assertEqual((d['current']['count'],d['current']['due']),(1,0))
        self.assertEqual(self.data(basis='delivery',payment='Pending')['current']['count'],0)

    def test_invalid_historical_values_keep_customer_classification(self):
        old=self.add('2026-10-01');self.sql('UPDATE bill_items SET total=-5 WHERE bill_id=?',(old,))
        current=self.add('2026-11-10');self.sql('UPDATE bill_items SET total=-10 WHERE bill_id=?',(current,))
        d=self.data(segment='Repeat')
        self.assertEqual((d['current']['count'],d['current']['sales'],d['current']['average']),(1,0,None))
        self.assertIn('Sales data incomplete',d['warnings'][0])

    def test_retention_requires_complete_window_and_checks_after_selected_range(self):
        self.add('2026-11-10');self.add('2026-11-20')
        d=self.data(start='2026-11-10',end='2026-11-10',retention_days='15')
        self.assertEqual((d['retention']['total'],d['retention']['returned']),(1,1))
        self.assertEqual(self.data(start='2026-11-10',end='2026-11-10',retention_days='60')['retention']['total'],0)

    def test_validation_and_comparison_modes(self):
        for options in ({'start':'wrong'},{'start':'2026-12-08','end':'2026-12-09'},
                        {'start':'2025-01-01','end':'2026-11-30'},{'channel':'bad'},
                        {'compare':'custom','compare_start':'2026-11-10','compare_end':'2026-11-12'}):
            with self.assertRaises(ValueError):Selection.parse({'start':'2026-11-01','end':'2026-11-30',**options},TODAY)
        self.assertIsNone(self.data(compare='none')['previous'])
        self.assertEqual(self.data(compare='year')['previous']['start'],date(2025,11,1))
        self.assertEqual(Selection.parse({'start':'2024-02-29','end':'2024-02-29','compare':'year'},TODAY).compare_start,date(2023,2,28))

    def test_drilldown_privacy_csv_safety_and_no_database_writes(self):
        self.add('2026-11-01',customerName='=HYPERLINK("bad")')
        second=self.add('2026-11-02')
        self.sql('UPDATE customers SET name=? WHERE id=1',('=HYPERLINK("bad")',))
        before=[tuple(r) for r in self.sql('SELECT * FROM bills')]
        args={'start':'2026-11-01','end':'2026-11-30','compare':'none'}
        overview=self.client.get('/insights',query_string=args)
        self.assertEqual(overview.status_code,200)
        self.assertNotIn(b'HYPERLINK',overview.data)
        drill={**args,'details':'1','drill_start':'2026-11-02','drill_end':'2026-11-02'}
        page=self.client.get('/insights',query_string=drill).get_data(as_text=True)
        self.assertIn(f'#{second}</a>',page)
        self.assertIn('return_to=',page)
        response=self.client.get('/insights',query_string={**drill,'export':'csv'})
        records=list(csv.reader(StringIO(response.get_data(as_text=True).lstrip('\ufeff'))))
        self.assertEqual(len(records),2)
        self.assertEqual(records[1][0],str(second))
        self.assertTrue(records[1][1].startswith("'="))
        self.assertEqual(before,[tuple(r) for r in self.sql('SELECT * FROM bills')])
        self.assertEqual(app.app.test_client().get('/insights?export=csv').status_code,302)
        self.assertEqual(self.client.get('/insights?start=invalid').status_code,400)
        self.assertEqual(self.client.get('/insights',query_string={**drill,'drill_end':'2026-12-02'}).status_code,400)

    def test_no_data_and_single_day_weekday_denominators(self):
        d=self.data(start='2026-11-01',end='2026-11-01')
        self.assertEqual(d['current']['count'],0)
        self.assertEqual(sum(r['days'] for r in d['weekdays']),1)
        self.assertEqual(sum(r['average'] is None for r in d['weekdays']),6)
        self.assertEqual(self.client.get('/insights?start=2026-11-01&end=2026-11-01').status_code,200)
