"""PDF parsing fixtures are synthetic; no real account statement is committed."""
import io
import unittest
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle
from reportlab.lib import colors
from bank_statement_pdf import read_pdf_statement, PdfStatementError
from bank_reconciliation import parse_statement
import test_regressions as fixtures
from test_bank_reconciliation import payment, statement

HEADER = f"{'Date(Value Date)':<16}{'Particulars':<44}{'Ref No.':<12}{'Type':<12}{'Debit(Rs)':>13}{'Credit(Rs)':>13}{'Balance(Rs)':>14}"


def row(day, remarks, debit='-', credit='-', balance='1,000.00', reference='S123'):
    return f"{day:<16}{remarks:<44}{reference:<12}{'Transfer':<12}{debit:>13}{credit:>13}{balance:>14}"


def continuation(day, text):
    return f"{'('+day+')':<16}{text}"


def total(debit, credit):
    return ' '*84+f'{debit:>13}{credit:>13}'


def pdf(pages):
    out=io.BytesIO();c=canvas.Canvas(out,pagesize=(595,842))
    for index,lines in enumerate(pages,1):
        c.setFont('Courier',7)
        y=790
        for line in lines:c.drawString(25,y,line);y-=12
        c.drawString(250,25,'Page %s of %s'%(index,len(pages)));c.showPage()
    c.save();return out.getvalue()


def one_credit(payer='Synthetic Customer',amount='500.00',reference='123456789001',day='31-Dec-26'):
    return pdf([[HEADER,row(day,'UPI/'+reference+'/CR/'+payer+'/HDF/UPI',credit=amount,balance='1,500.00'),total('0.00',amount)]])


def web_pdf(rows, debit_total='100.00', credit_total='500.00'):
    out=io.BytesIO();c=canvas.Canvas(out,pagesize=(595,842))
    headings=['Date','Value Date','CHQ','Remarks','COD','Debit','Credit','Balance']
    table=Table([headings,*rows],colWidths=[56,56,28,186,32,62,62,62])
    table.setStyle(TableStyle([('GRID',(0,0),(-1,-1),.5,colors.black),('FONTNAME',(0,0),(-1,-1),'Courier'),('FONTSIZE',(0,0),(-1,-1),7),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('ALIGN',(5,0),(-1,-1),'RIGHT')]))
    _,height=table.wrap(544,700);table.drawOn(c,25,790-height)
    c.setFont('Courier',7);c.drawString(300,760-height,'Total: '+debit_total+' '+credit_total)
    c.save();return out.getvalue()


class PdfParsingTests(unittest.TestCase):
    def test_wrapped_upi_name_and_direction_keep_exact_amounts(self):
        raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/CR/SHABNAM',credit='815.00',balance='2,000.00'),continuation('31-Dec-26','SULTAN/HDF/UPI'),row('30-Dec-26','UPI/123456789002/DR/Other Person/HDF/UPI',debit='100.00',balance='1,185.00'),total('100.00','815.00')]])
        tx,summary=parse_statement(raw,'bank.pdf')
        self.assertEqual(len(tx),1);self.assertEqual(tx[0]['payer'],'SHABNAM SULTAN')
        self.assertEqual(tx[0]['reference'],'123456789001');self.assertEqual(tx[0]['credit_paise'],81500)
        self.assertEqual((tx[0]['source_format'],tx[0]['source_page'],tx[0]['row']),('PDF',1,1))
        self.assertEqual(summary['excluded_debits'],1);self.assertTrue(summary['pdf_balances_verified'])
        self.assertEqual(summary['warnings'],[])

    def test_amount_on_continuation_line_is_not_dropped(self):
        head=f"{'06-Dec-26':<16}NEFT-IBKL-"
        tail=row('(06-Dec-26)','IOBAN82026120683724368-',debit='40,000.00',balance='60,000.00')
        raw=pdf([[HEADER,head,tail,' '*16+'VIJAYASHAR-Bill',row('05-Dec-26','UPI/123456789001/CR/Customer/HDF/UPI',credit='100.00',balance='1,00,000.00'),total('40,000.00','100.00')]])
        rows,controls=read_pdf_statement(raw)
        self.assertEqual(len(rows),3);self.assertEqual(rows[1][2],'40000.00')
        self.assertEqual(rows[1][1],'NEFT-IBKL-IOBAN82026120683724368-VIJAYASHAR-Bill')
        self.assertEqual(controls['pdf_transactions'],2)

    def test_continuation_can_cross_a_page_boundary(self):
        raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/CR/Synthetic',credit='500.00',balance='1,500.00')],[HEADER,continuation('31-Dec-26','Customer/HDF/UPI'),row('30-Dec-26','UPI/123456789002/CR/Other Person/HDF/UPI',credit='200.00',balance='1,000.00'),total('0.00','700.00')]])
        tx,summary=parse_statement(raw,'bank.PDF')
        self.assertEqual(tx[0]['payer'],'Synthetic Customer');self.assertEqual(tx[0]['source_page'],1)
        self.assertEqual(tx[1]['source_page'],2);self.assertEqual(summary['pdf_pages'],2)

    def test_slash_wrapped_narration_does_not_change_upi_reference_or_name(self):
        raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/CR',credit='500.00',balance='1,500.00'),continuation('31-Dec-26','/Synthetic Customer/HDF/UPI'),total('0.00','500.00')]])
        tx,_=parse_statement(raw,'bank.pdf')
        self.assertEqual(tx[0]['payer'],'Synthetic Customer');self.assertEqual(tx[0]['reference'],'123456789001')

    def test_bad_or_missing_amount_is_an_error_not_an_unmatched_receipt(self):
        for lines in [[HEADER,f"{'31-Dec-26':<16}UPI/123456789001/CR/Synthetic Customer"], [HEADER,row('31-Dec-26','UPI/123456789001/CR/Synthetic Customer',debit='500.00')]]:
            with self.assertRaises(PdfStatementError):read_pdf_statement(pdf([lines]))

    def test_upi_direction_must_agree_with_columns(self):
        raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/DR/Customer/HDF/UPI',credit='500.00')]])
        with self.assertRaisesRegex(PdfStatementError,'UPI direction'):read_pdf_statement(raw)

    def test_running_balances_detect_wrong_amount_or_missing_rows(self):
        raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/CR/Customer/HDF/UPI',credit='500.00',balance='1,500.00'),row('30-Dec-26','UPI/123456789002/CR/Other/HDF/UPI',credit='200.00',balance='999.00')]])
        with self.assertRaisesRegex(PdfStatementError,'running balances'):read_pdf_statement(raw)

    def test_small_footer_rounding_difference_is_visible_and_not_applied_to_rows(self):
        raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/CR/Customer/HDF/UPI',credit='500.00',balance='1,500.00'),row('30-Dec-26','UPI/123456789002/CR/Other/HDF/UPI',credit='200.00',balance='1,000.00'),total('0.00','700.02')]])
        tx,summary=parse_statement(raw,'bank.pdf')
        self.assertEqual(sum(t['credit_paise'] for t in tx),70000)
        self.assertEqual(summary['pdf_footer_credit_total_paise'],70002)
        self.assertEqual(len(summary['warnings']),1)
        self.assertIn('₹0.02 difference',summary['warnings'][0])

    def test_large_footer_mismatch_and_multiple_totals_rejected(self):
        for totals in [[total('0.00','800.00')],[total('0.00','700.00'),total('0.00','700.00')]]:
            raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/CR/Customer/HDF/UPI',credit='500.00',balance='1,500.00'),row('30-Dec-26','UPI/123456789002/CR/Other/HDF/UPI',credit='200.00',balance='1,000.00'),*totals]])
            with self.assertRaises(PdfStatementError):read_pdf_statement(raw)

    def test_invalid_unsupported_and_empty_pdfs_rejected(self):
        for raw in [b'not a PDF',pdf([['No bank table here']]),pdf([[]])]:
            with self.assertRaises(PdfStatementError):read_pdf_statement(raw)

    def test_partially_unreadable_statement_is_not_silently_truncated(self):
        raw=pdf([[HEADER,row('31-Dec-26','UPI/123456789001/CR/Customer/HDF/UPI',credit='500.00')],[HEADER]])
        with self.assertRaisesRegex(PdfStatementError,'PDF page 2'):read_pdf_statement(raw)

    def test_password_protected_and_overlong_pdfs_rejected(self):
        writer=PdfWriter();writer.append(PdfReader(io.BytesIO(one_credit())));writer.encrypt('synthetic-known-password')
        encrypted=io.BytesIO();writer.write(encrypted)
        with self.assertRaisesRegex(PdfStatementError,'Password-protected'):read_pdf_statement(encrypted.getvalue())
        with self.assertRaisesRegex(PdfStatementError,'1 to 50'):read_pdf_statement(pdf([[HEADER]]*51))

    def test_encrypted_pdf_that_opens_without_password_is_supported(self):
        writer=PdfWriter();writer.append(PdfReader(io.BytesIO(one_credit())))
        writer.encrypt(user_password='',owner_password='synthetic-owner-password')
        out=io.BytesIO();writer.write(out)
        tx,summary=parse_statement(out.getvalue(),'bank.pdf')
        self.assertEqual(tx[0]['credit_paise'],50000)
        self.assertEqual(summary['credits'],1)

    def test_web_pdf_blank_debit_credit_cells_and_wrapped_names(self):
        raw=web_pdf([
            ['31/12/2026','31/12/2026','','UPI/123456789001/CR/Synthetic\nCustomer/HDF/UPI','TRF','','500.00','1,500.00'],
            ['30/12/2026','30/12/2026','','UPI/123456789002/DR/Other\nPerson/HDF/UPI','TRF','100.00','','1,000.00']])
        tx,summary=parse_statement(raw,'web.pdf')
        self.assertEqual(len(tx),1);self.assertEqual(tx[0]['payer'],'Synthetic Customer')
        self.assertEqual(summary['excluded_debits'],1);self.assertTrue(summary['pdf_balances_verified'])
        self.assertEqual(summary['warnings'],[])

    def test_web_pdf_vertically_centred_date_keeps_neft_narration(self):
        raw=web_pdf([
            ['31/12/2026','31/12/2026','','UPI/123456789001/CR/Synthetic\nCustomer/HDF/UPI','TRF','','500.00','1,500.00'],
            ['30/12/2026','30/12/2026','','NEFT-IBKL-IOBAN8202612301234-\nOTHER PERSON-Bill','TRF','100.00','','1,000.00']])
        rows,summary=read_pdf_statement(raw)
        self.assertEqual(rows[1][1],'UPI/123456789001/CR/Synthetic Customer/HDF/UPI')
        self.assertEqual(rows[2][1],'NEFT-IBKL-IOBAN8202612301234-OTHER PERSON-Bill')
        self.assertEqual(summary['pdf_transactions'],2)

    def test_web_pdf_rejects_both_amounts_or_wrong_running_balance(self):
        for debit,credit,balance in [('10.00','500.00','1,500.00'),('','500.00','1,600.00')]:
            raw=web_pdf([
                ['31/12/2026','31/12/2026','','UPI/123456789001/CR/Synthetic\nCustomer/HDF/UPI','TRF',debit,credit,balance],
                ['30/12/2026','30/12/2026','','UPI/123456789002/DR/Other\nPerson/HDF/UPI','TRF','100.00','','1,000.00']])
            with self.assertRaises(PdfStatementError):read_pdf_statement(raw)

    def test_web_pdf_with_blank_password_encryption_has_same_receipt_key(self):
        raw=web_pdf([
            ['31/12/2026','31/12/2026','','UPI/123456789001/CR/Synthetic\nCustomer/HDF/UPI','TRF','','500.00','1,500.00'],
            ['30/12/2026','30/12/2026','','UPI/123456789002/DR/Other\nPerson/HDF/UPI','TRF','100.00','','1,000.00']])
        writer=PdfWriter();writer.append(PdfReader(io.BytesIO(raw)))
        writer.encrypt(user_password='',owner_password='synthetic-owner-password')
        out=io.BytesIO();writer.write(out)
        tx,_=parse_statement(out.getvalue(),'web.pdf')
        original,_=parse_statement(one_credit(),'bank.pdf')
        self.assertEqual(tx[0]['key'],original[0]['key'])

    def test_dates_and_custom_period_work_for_pdf(self):
        raw=pdf([[HEADER,row('01-Jan-27','UPI/123456789001/CR/Customer/HDF/UPI',credit='500.00',balance='1,500.00'),row('01-Dec-26','UPI/123456789002/CR/Other/HDF/UPI',credit='200.00',balance='1,000.00')]])
        _,s=parse_statement(raw,'bank.pdf',dates_only=True)
        self.assertEqual((s['earliest'],s['latest']),('2026-12-01','2027-01-01'))
        tx,s=parse_statement(raw,'bank.pdf',start='2027-01-01',end='2027-01-01')
        self.assertEqual(len(tx),1);self.assertEqual(s['total_paise'],50000)


class PdfApiTests(unittest.TestCase):
    def setUp(self):
        self.f=fixtures.BillingRegressionTests();self.f.setUp();self.addCleanup(self.f.doCleanups)
        self.bid=self.f.bill();self.f.sql("UPDATE bills SET date='2026-12-29 10:00:00' WHERE id=?",(self.bid,))

    def upload(self,raw,**fields):
        return self.f.post('/api/bank-reconciliation/analyze',data={'statement':(io.BytesIO(raw),'bank.pdf'),**fields})

    def test_pdf_can_populate_dates_and_match_pending_bill(self):
        response=self.upload(one_credit(),mode='dates');self.assertEqual(response.status_code,200,response.data)
        self.assertEqual(response.json['summary']['source_format'],'PDF');self.assertNotIn('transactions',response.json)
        response=self.upload(one_credit());self.assertEqual(response.status_code,200,response.data)
        c=response.json['transactions'][0]['candidates'][0]
        self.assertEqual(c['bills'][0]['id'],self.bid);self.assertEqual(c['score'],98)
        self.assertEqual(self.f.sql('SELECT payment_status FROM bill_status')[0][0],'Pending')

    def test_bad_pdf_is_a_clear_upload_error(self):
        response=self.upload(b'not a PDF');self.assertEqual(response.status_code,400)
        self.assertIn('PDF',response.json['message'])

    def test_same_upi_receipt_cannot_be_applied_from_excel_then_pdf(self):
        excel=self.f.post('/api/bank-reconciliation/analyze',data={'statement':(io.BytesIO(statement([payment()])),'bank.xlsx')})
        token=excel.json['transactions'][0]['candidates'][0]['token']
        self.assertEqual(self.f.post('/api/bank-reconciliation/apply',json={'token':token}).status_code,200)
        response=self.upload(one_credit())
        self.assertEqual(response.status_code,200,response.data)
        self.assertEqual(response.json['transactions'],[])
        self.assertEqual(response.json['summary']['excluded_applied'],1)
