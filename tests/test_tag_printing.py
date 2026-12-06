import base64
import concurrent.futures
import hashlib
from io import BytesIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import uuid
from PIL import Image
import test_regressions as fixture
import tag_printing as tags
from tag_render import Profile,render,tspl
from tag_agent import Journal,MockPrinter,HardwarePrinter,Client,run_once
app=fixture.application

class TagTests(unittest.TestCase):
    staff_client=fixture.BillingRegressionTests.staff_client
    post=fixture.BillingRegressionTests.post
    sql=fixture.BillingRegressionTests.sql
    bill=fixture.BillingRegressionTests.bill
    def setUp(self):
        fixture.BillingRegressionTests.setUp(self)
        for key,value in {'TAGS_ENABLED':True,'TAG_AGENT_TOKEN_HASH':hashlib.sha256(b'test-agent-key').hexdigest(),'TAG_PROFILE':{}}.items():
            old=app.app.config.get(key)
            self.addCleanup(app.app.config.update,**{key:old})
            app.app.config[key]=value
        tags.initialize(app.DB_PATH)
    def rows(self,bid):
        return self.sql('SELECT * FROM tag_labels WHERE bill_id=? ORDER BY sequence',(bid,))
    def agent(self,path,body=None):
        return app.app.test_client().post('/api/tag-agent/'+path,json=body or {},headers={'Authorization':'Bearer test-agent-key'})
    def claim(self,key=None):
        response=self.agent('claim',{'claim_key':key or uuid.uuid4().hex})
        self.assertEqual(response.status_code,200,response.data)
        return response.get_json()
    def test_all_lines_match_invoice_total_items(self):
        bid=self.bill(**{'service[]':['Wash KG','Shirt Dry Clean','Prepaid Plan'],'qty[]':['2.5','3','1'],'rate[]':['100','90','1000'],'pieces[]':['7','','']})
        rows=self.rows(bid)
        self.assertEqual(len(rows),11)
        self.assertEqual([r['sequence'] for r in rows],list(range(1,12)))
        self.assertEqual({r['total'] for r in rows},{11})
        self.assertEqual(len({r['id'] for r in rows}),11)
        self.assertEqual(len(self.sql('SELECT * FROM tag_jobs')),1)
        expected=self.sql('SELECT SUM(items) FROM bill_items WHERE bill_id=?',(bid,))[0][0]
        self.assertEqual(len(rows),expected)
        self.assertIn(f'Total Items: {expected}'.encode(),self.client.get(f'/bill/{bid}').data)
        self.assertEqual(len(self.rows(self.bill(service='Prepaid Plan'))),1)
    def test_incomplete_existing_label_set_is_blocked_without_changing_ids(self):
        bid=self.bill(); original=[r['id'] for r in self.rows(bid)]
        self.sql('DELETE FROM tag_labels WHERE id=?',(original[-1],))
        response=self.post(f'/tags/{bid}',data={'request_key':uuid.uuid4().hex,'action':'reprint'})
        self.assertEqual(response.status_code,409)
        self.assertIn(b'Total Items',response.data)
        self.assertEqual([r['id'] for r in self.rows(bid)],original[:-1])

    def test_invoice_ui_preview_reprints_and_double_post_idempotency(self):
        bid=self.bill(); ids=[r['id'] for r in self.rows(bid)]
        invoice=self.client.get(f'/bill/{bid}')
        self.assertIn(b'Preview Tags',invoice.data);self.assertIn(b'Print Tags',invoice.data)
        self.assertEqual(self.client.get(f'/tags/{bid}').status_code,200)
        image=self.client.get(f'/tags/label/{ids[0]}.png')
        self.assertEqual(Image.open(BytesIO(image.data)).size,(296,240))
        data={'request_key':uuid.uuid4().hex,'label_id':ids[1],'action':'reprint'}
        for _ in range(2):self.assertEqual(self.post(f'/tags/{bid}',data=data).status_code,302)
        jobs=self.sql('SELECT * FROM tag_jobs ORDER BY id')
        self.assertEqual(len(jobs),2);self.assertEqual(json.loads(jobs[-1]['label_ids']),[ids[1]])
        for _ in range(2):self.post(f'/tags/{bid}',data={'request_key':uuid.uuid4().hex,'action':'print'})
        self.assertEqual(len(self.sql('SELECT * FROM tag_jobs')),2)
        self.post(f'/tags/{bid}',data={'request_key':uuid.uuid4().hex,'action':'reprint'})
        self.assertEqual([r['id'] for r in self.rows(bid)],ids)
        payload=self.client.get(f'/tags/job/{jobs[0]["id"]}.tspl').data
        self.assertEqual(hashlib.sha256(payload).hexdigest(),jobs[0]['digest'])
    def test_stored_items_are_authoritative_and_spool_failure_preserves_invoice(self):
        bid=self.bill(**{'pieces[]':['']})
        self.assertEqual(len(self.rows(bid)),1)
        fractional=self.bill(service='Shirt',**{'qty[]':['1.5']})
        self.assertEqual(len(self.rows(fractional)),self.sql('SELECT SUM(items) FROM bill_items WHERE bill_id=?',(fractional,))[0][0])
        with patch.object(tags,'prepare',side_effect=RuntimeError('spool unavailable')):
            other=self.bill()
        self.assertEqual(self.rows(other),[])
        with tags.database(app.DB_PATH) as db:tags.prepare(db,other,Profile())
        self.assertEqual(len(self.rows(other)),3)
    def test_financial_edits_leave_ids_but_garment_edits_block_and_cancel_before_send(self):
        bid=self.bill(); ids=[r['id'] for r in self.rows(bid)]
        self.sql('UPDATE bills SET discount_value=10 WHERE id=?',(bid,))
        with tags.database(app.DB_PATH) as db: tags.checked(db,bid)
        self.sql('UPDATE bill_items SET items=9 WHERE bill_id=?',(bid,))
        self.assertEqual(self.post(f'/tags/{bid}',data={'request_key':uuid.uuid4().hex}).status_code,409)
        self.assertEqual([r['id'] for r in self.rows(bid)],ids)
        other=self.bill(); job=self.claim()
        self.assertEqual(job['state'],'claimed')
        self.sql('UPDATE bills SET void=1 WHERE id=?',(other,))
        self.assertEqual(self.agent(f'{job["id"]}/authorize',{'token':job['token']}).status_code,409)
        self.assertEqual(self.sql('SELECT state FROM tag_jobs WHERE id=?',(job['id'],))[0][0],'cancelled')
    def test_atomic_generation_and_claims_with_concurrent_workers(self):
        bid=self.bill()
        def prepare(_):
            with tags.database(app.DB_PATH) as db:
                db.execute('BEGIN IMMEDIATE'); tags.prepare(db,bid,Profile())
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(prepare,range(4)))
        self.assertEqual(len(self.sql('SELECT * FROM tag_jobs')),1)
        key=uuid.uuid4().hex
        first=self.claim(key); again=self.claim(key)
        self.assertEqual((first['id'],first['token']),(again['id'],again['token']))
        self.assertEqual(self.agent('claim',{'claim_key':uuid.uuid4().hex}).status_code,409)
    def test_agent_auth_csrf_scope_and_terminal_ack_replay(self):
        bid=self.bill()
        self.assertEqual(app.app.test_client().post('/api/tag-agent/claim',json={}).status_code,401)
        self.assertEqual(app.app.test_client().get(f'/tags/{bid}').status_code,302)
        self.assertEqual(self.client.post(f'/tags/{bid}').status_code,403)
        self.assertEqual(self.post(f'/tags/{bid}',data={}).status_code,409)
        response=app.app.test_client().post('/api/tag-agent/claim',json={'claim_key':uuid.uuid4().hex},headers={'Authorization':'Bearer test-agent-key','Origin':'https://example.com'})
        self.assertEqual(response.status_code,403)
        job=self.claim()
        self.assertEqual(self.agent(f'{job["id"]}/authorize',{'token':'wrong'}).status_code,403)
        self.assertEqual(self.agent(f'{job["id"]}/result',{'token':job['token'],'state':'submitted'}).status_code,409)
        self.assertEqual(self.agent(f'{job["id"]}/authorize',{'token':job['token']}).status_code,200)
        for _ in range(2):self.assertEqual(self.agent(f'{job["id"]}/result',{'token':job['token'],'state':'mock_completed'}).status_code,200)
        self.assertEqual(self.agent(f'{job["id"]}/result',{'token':job['token'],'state':'failed'}).status_code,409)
    def test_agent_journal_lost_ack_does_not_resend(self):
        self.bill(); owner=self
        class TestClient:
            lose=True
            def post(self,path,body):
                response=owner.agent(path,body)
                if response.status_code==204:return None
                if response.status_code>=400:raise RuntimeError(response.data)
                if path.endswith('/result') and self.lose:
                    self.lose=False;raise OSError('lost acknowledgement')
                return response.get_json()
        client=TestClient()
        with tempfile.TemporaryDirectory() as tmp:
            journal=Journal(str(Path(tmp)/'journal.db'));self.addCleanup(journal.close)
            printer=MockPrinter(Path(tmp)/'output')
            with self.assertRaises(OSError):run_once(client,journal,printer)
            self.assertEqual(journal.get()['phase'],'result')
            with patch.object(printer,'send',side_effect=AssertionError('must not resend')):
                self.assertTrue(run_once(client,journal,printer))
            self.assertIsNone(journal.get());self.assertEqual(len(list((Path(tmp)/'output').iterdir())),1)
    def test_agent_restart_in_send_marks_uncertain_and_offline_preflight_fails(self):
        self.bill(); job=self.claim();self.agent(f'{job["id"]}/authorize',{'token':job['token']});owner=self
        class TestClient:
            def post(self,path,body):
                response=owner.agent(path,body)
                if response.status_code==204:return None
                if response.status_code>=400:raise RuntimeError(response.data)
                return response.get_json()
        with tempfile.TemporaryDirectory() as tmp:
            journal=Journal(str(Path(tmp)/'journal.db'));self.addCleanup(journal.close)
            journal.put({'phase':'sending','job':job,'claim_key':uuid.uuid4().hex})
            printer=MockPrinter(Path(tmp)/'output')
            run_once(TestClient(),journal,printer)
            self.assertEqual(self.sql('SELECT state FROM tag_jobs')[0][0],'uncertain')
            self.bill()
            run_once(TestClient(),journal,HardwarePrinter('tcp','192.168.1.10'))
            self.assertEqual(self.sql('SELECT state FROM tag_jobs ORDER BY id DESC')[0][0],'failed')
    def test_render_tspl_shared_bitmap_and_profile_validation(self):
        bid=self.bill()
        with tags.database(app.DB_PATH) as db: label=tags.labels_for_bill(db,bid)[0]
        profile=Profile(cutter=True)
        image=render(label,profile); output=tspl([label],profile)
        self.assertIn(b'SIZE 37 mm,30 mm',output)
        self.assertIn(b'SET RIBBON ON',output);self.assertIn(b'SET CUTTER 1',output)
        self.assertIn(b'GAP 0 mm,0 mm',output);self.assertEqual(output.count(b'PRINT 1,1'),1)
        bitmap=output.split(b'BITMAP 0,0,37,240,0,',1)[1][:-len(b'\r\nPRINT 1,1\r\n')]
        self.assertEqual(bitmap,bytes(x^255 for x in image.tobytes()))
        for kwargs in ({'width_mm':2},{'density':16},{'dpi':600},{'cutter':'false'},{'speed':float('nan')}):
            with self.assertRaises(ValueError):Profile(**kwargs)
        for server in ('http://example.com','https://user:secret@example.com','https://example.com/path'):
            with self.assertRaises(ValueError):Client(server,'token')

    def test_normal_printer_pdf_is_a4_actual_size_and_does_not_change_jobs(self):
        from pypdf import PdfReader
        from reportlab.lib.pagesizes import A4
        bid=self.bill(**{'pieces[]':['33']})
        before=[tuple(row) for row in self.sql('SELECT * FROM tag_jobs')]
        response=self.client.get(f'/tags/{bid}/a4.pdf')
        self.assertEqual(response.status_code,200)
        self.assertEqual(response.mimetype,'application/pdf')
        pdf=PdfReader(BytesIO(response.data))
        self.assertEqual(len(pdf.pages),2)
        page=pdf.pages[0]
        self.assertAlmostEqual(float(page.mediabox.width),A4[0],places=3)
        self.assertAlmostEqual(float(page.mediabox.height),A4[1],places=3)
        self.assertIn('100% / Actual size',page.extract_text())
        self.assertIn('Tags 1-32 of 33',page.extract_text())
        from pypdf.generic import ContentStream
        matrices=[operands for operands,op in ContentStream(page.get_contents(),pdf).operations if op==b'cm']
        self.assertTrue(any(abs(float(m[0])-37*72/25.4)<.001 and abs(float(m[3])-30*72/25.4)<.001 for m in matrices))
        self.assertEqual([tuple(row) for row in self.sql('SELECT * FROM tag_jobs')],before)
        self.assertEqual(app.app.test_client().get(f'/tags/{bid}/a4.pdf').status_code,302)
        self.sql('UPDATE bills SET void=1 WHERE id=?',(bid,))
        self.assertEqual(self.client.get(f'/tags/{bid}/a4.pdf').status_code,409)

    def test_item_counts_reset_per_invoice_line_and_survive_single_reprints(self):
        bid=self.bill(**{'service[]':['Shirt Dry Clean','Trouser Iron'],'qty[]':['3','2'],'rate[]':['90','40'],'pieces[]':['','']})
        with tags.database(app.DB_PATH) as db:
            labels=tags.labels_for_bill(db,bid)
        self.assertEqual([(r['sequence'],r['total'],r['item_sequence'],r['item_total']) for r in labels],
                         [(1,5,1,3),(2,5,2,3),(3,5,3,3),(4,5,1,2),(5,5,2,2)])
        chosen=labels[4]
        with patch.object(tags,'tspl',wraps=tspl) as renderer:
            self.post(f'/tags/{bid}',data={'request_key':uuid.uuid4().hex,'label_id':chosen['id'],'action':'reprint'})
            printed=renderer.call_args.args[0]
        self.assertEqual(len(printed),1)
        self.assertEqual((printed[0]['id'],printed[0]['sequence'],printed[0]['item_sequence'],printed[0]['item_total']),
                         (chosen['id'],5,2,2))
