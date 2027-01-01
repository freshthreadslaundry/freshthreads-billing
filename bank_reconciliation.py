"""Staff bank reconciliation. Analysis is read-only; confirmed applications are audited."""
import hashlib
import itertools
import json
import re
import sqlite3
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from difflib import SequenceMatcher
from io import BytesIO
from zipfile import ZipFile

from flask import current_app, jsonify, render_template, request, session
from itsdangerous import BadSignature, URLSafeTimedSerializer

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 10000
MAX_CREDITS = 500
MATCHING_BILL_CUTOFF = "2026-10-01"
SCHEMA = """
CREATE TABLE IF NOT EXISTS bank_reconciliation_receipts (
 receipt_key TEXT PRIMARY KEY, reference TEXT NOT NULL, payment_date TEXT NOT NULL,
 amount_paise INTEGER NOT NULL, payer TEXT NOT NULL, actor TEXT NOT NULL,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, reason TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS bank_reconciliation_allocations (
 receipt_key TEXT NOT NULL REFERENCES bank_reconciliation_receipts(receipt_key),
 bill_id INTEGER NOT NULL REFERENCES bills(id), due_paise INTEGER NOT NULL,
 PRIMARY KEY (receipt_key,bill_id)
);
"""


class StatementError(ValueError):
    pass


def paise(value):
    try:
        amount = Decimal(str(value or 0).replace(',', '').replace('₹', '').strip())
        if not amount.is_finite() or abs(amount) > Decimal('1000000000'):
            raise ValueError()
        return int((amount * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))
    except (ValueError, InvalidOperation, TypeError):
        raise StatementError('A transaction amount is not a valid number.')


def normalized(value):
    value = unicodedata.normalize('NFKD', str(value)).encode('ascii', 'ignore').decode()
    return re.sub('[^a-z]', '', value.lower())


def name_strength(payer, name):
    a, b = normalized(payer), normalized(name)
    if not a or not b:
        return 0
    if min(len(a), len(b)) >= 4 and (a in b or b in a):
        return 3
    # Compare complete name tokens and truncated token prefixes, not arbitrary inside-word strings.
    aa = [normalized(t) for t in str(payer).split() if len(normalized(t)) >= 4]
    bb = [normalized(t) for t in str(name).split() if len(normalized(t)) >= 4]
    if any(x == y or (min(len(x), len(y)) >= 5 and (x.startswith(y) or y.startswith(x))) for x in aa for y in bb):
        return 2
    if any(min(len(x), len(y)) >= 5 and SequenceMatcher(None, x, y).ratio() >= .8 for x in aa for y in bb):
        return 1
    return 0


def parsed_date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or '').strip()
    for fmt in ('%d/%m/%Y', '%d-%m-%Y', '%Y-%m-%d', '%d/%m/%Y %H:%M:%S', '%Y-%m-%d %H:%M:%S'):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    return None


def receipt_key(reference, day, amount, remarks):
    # UPI/transfer references identify a receipt across repeated and overlapping exports.
    identity = ['reference', reference.upper()] if reference else ['fallback', day, amount, re.sub(r'\s+', ' ', remarks).strip().upper()]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=True).encode()).hexdigest()


def worksheet_rows(data, filename):
    suffix = filename.lower().rsplit('.', 1)[-1]
    if suffix == 'xls':
        import xlrd
        try:
            book = xlrd.open_workbook(file_contents=data, on_demand=True)
            sheet = book.sheet_by_index(0)
            if sheet.nrows > MAX_ROWS or sheet.ncols > 100:
                raise StatementError('Statement exceeds 10,000 rows or 100 columns. Upload a smaller export.')
            rows = []
            for i in range(sheet.nrows):
                row = []
                for cell in sheet.row(i):
                    row.append(xlrd.xldate_as_datetime(cell.value, book.datemode) if cell.ctype == xlrd.XL_CELL_DATE else cell.value)
                rows.append(row)
            book.release_resources()
            return rows
        except StatementError:
            raise
        except Exception:
            raise StatementError('Could not read this .xls file. Upload an original bank Excel export.')
    if suffix != 'xlsx':
        raise StatementError('Upload a bank PDF, .xls or .xlsx statement.')
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > 30 * 1024 * 1024 or len(archive.infolist()) > 1000:
                raise StatementError('Excel file expands beyond the supported size. Upload a smaller export.')
        from openpyxl import load_workbook
        book = load_workbook(BytesIO(data), read_only=True, data_only=True, keep_links=False)
        sheet = book.worksheets[0]
        if sheet.max_row > MAX_ROWS or sheet.max_column > 100:
            book.close()
            raise StatementError('Statement exceeds 10,000 rows or 100 columns. Upload a smaller export.')
        rows = list(sheet.iter_rows(values_only=True))
        book.close()
        return rows
    except StatementError:
        raise
    except Exception:
        raise StatementError('Could not read this .xlsx file. Upload an original bank Excel export.')


def parse_statement(data, filename, start=None, end=None, dates_only=False):
    if filename.lower().endswith('.pdf'):
        from bank_statement_pdf import read_pdf_statement, PdfStatementError
        try:
            rows, source_controls = read_pdf_statement(data)
        except PdfStatementError as exc:
            raise StatementError(str(exc))
    else:
        rows, source_controls = worksheet_rows(data, filename), {'source_format': 'Excel', 'warnings': []}
    aliases = {
        'date': {'date', 'transactiondate', 'txndate', 'postingdate'},
        'remarks': {'remarks', 'narration', 'description', 'particulars', 'transactionremarks'},
        'credit': {'credit', 'creditamount', 'deposit', 'deposits', 'depositamount', 'cramount'},
        'debit': {'debit', 'debitamount', 'withdrawal', 'withdrawals', 'withdrawalamount', 'dramount'},
        'reference': {'reference', 'referenceno', 'referencenumber', 'utr', 'utrnumber', 'transactionid'},
        'pdf_page': {'pdfpage'}, 'pdf_row': {'pdfrow'},
    }
    header = None
    for index, row in enumerate(rows[:50]):
        fields = {key: next((i for i, value in enumerate(row) if normalized(value) in labels), None) for key, labels in aliases.items()}
        if all(fields[key] is not None for key in ('date', 'remarks', 'credit')):
            header = (index, fields)
            break
    if header is None:
        raise StatementError('Could not find Date, Remarks/Narration and Credit/Deposit columns in the first 50 rows.')
    index, fields = header
    transactions, invalid = [], []
    for number, row in enumerate(rows[index + 1:], index + 2):
        def value(key):
            i = fields.get(key)
            return row[i] if i is not None and i < len(row) else None
        source_page = value('pdf_page')
        source_row = value('pdf_row') or number
        location = 'PDF page %s, transaction %s' % (source_page, source_row) if source_page else 'Excel row %s' % number
        day = parsed_date(value('date'))
        credit_text = value('credit')
        debit_text = value('debit')
        if not day:
            # Footer summaries are skipped, but a malformed dated credit cannot disappear silently.
            if value('date') and credit_text not in (None, '', '-', '—'):
                invalid.append(number)
            continue
        try:
            credit = 0 if credit_text in (None, '', '-', '—') else paise(credit_text)
            debit = 0 if debit_text in (None, '', '-', '—') else paise(debit_text)
        except StatementError:
            raise StatementError('Invalid amount at %s. Correct the export before comparing.' % location)
        if credit < 0 or debit < 0 or (credit and debit):
            raise StatementError('Ambiguous credit/debit amounts at %s.' % location)
        remarks = str(value('remarks') or '').strip()[:2000]
        parts = remarks.split('/')
        upi = len(parts) >= 4 and parts[0].strip().upper() == 'UPI'
        payer = parts[3].strip() if upi else remarks
        reference = str(value('reference') or '').strip()
        if upi:
            reference = re.sub(r'\s+', '', parts[1])
        if reference.endswith('.0') and reference[:-2].isdigit():
            reference = reference[:-2]
        if not credit and not debit:
            continue
        transactions.append(dict(row=source_row, source_page=source_page, source_format=source_controls['source_format'],
                                 date=day.isoformat(), credit_paise=credit, debit_paise=debit,
                                 remarks=remarks, payer=payer, reference=reference[:200],
                                 key=receipt_key(reference, day.isoformat(), credit, remarks)))
    if invalid:
        raise StatementError('Could not read dates on transaction rows %s. Use DD/MM/YYYY or real Excel dates.' % ', '.join(map(str, invalid[:10])))
    if not transactions:
        raise StatementError('No dated transactions were found.')
    if bool(start) != bool(end):
        raise StatementError('Select both a start date and an end date, or leave both empty.')
    earliest = min(t['date'] for t in transactions)
    latest = max(t['date'] for t in transactions)
    first, last = parsed_date(start), parsed_date(end)
    if start and (first is None or last is None):
        raise StatementError('Choose valid start and end dates.')
    if not start:
        last = date.fromisoformat(latest)
        first = date.fromisoformat(earliest)
    if first > last:
        raise StatementError('Start date must be on or before end date.')
    selected = [t for t in transactions if first.isoformat() <= t['date'] <= last.isoformat()]
    credits = [t for t in selected if t['credit_paise'] > 0]
    if len(credits) > MAX_CREDITS and not dates_only:
        raise StatementError('Choose a shorter period with at most 500 incoming payments.')
    seen, duplicate_count = {}, 0
    unique = []
    for t in credits:
        if t['key'] in seen:
            if seen[t['key']] != (t['date'], t['credit_paise']):
                raise StatementError('The same transaction reference has conflicting dates or amounts. Check the bank export.')
            duplicate_count += 1
            continue
        seen[t['key']] = (t['date'], t['credit_paise'])
        unique.append(t)
    return unique, dict(start=first.isoformat(), end=last.isoformat(), earliest=earliest, latest=latest,
                        credits=len(unique), total_paise=sum(t['credit_paise'] for t in unique),
                        excluded_debits=sum(bool(t['debit_paise']) for t in selected), duplicate_rows=duplicate_count, **source_controls)


def load_bills(conn, pending_only=False):
    # All amounts in integer paise, retaining historical signed line totals.
    items = defaultdict(int)
    for row in conn.execute('SELECT bill_id,total FROM bill_items'):
        items[row['bill_id']] += paise(row['total'])
    wallets = defaultdict(int)
    for row in conn.execute("SELECT bill_id,txn_type,amount FROM subscription_ledger WHERE bill_id IS NOT NULL AND txn_type IN ('DEBIT','REVERSAL')"):
        wallets[row['bill_id']] += paise(row['amount']) * (1 if row['txn_type'] == 'DEBIT' else -1)
    result = []
    pending_filter = " AND COALESCE(s.payment_status,'Pending') != 'Paid'" if pending_only else ""
    for row in conn.execute("""SELECT b.*,c.name AS customer_name,s.payment_status,s.delivery_status
                               FROM bills b JOIN customers c ON c.id=b.customer_id
                               LEFT JOIN bill_status s ON s.bill_id=b.id WHERE COALESCE(b.void,0)=0""" + pending_filter):
        b = dict(row)
        subtotal = items[b['id']]
        discount = paise(Decimal(subtotal) / 100 * Decimal(str(b['discount_value'] or 0)) / 100) if b['discount_type'] == '%' else paise(b['discount_value'])
        surcharge = paise(b.get('surcharge_amount'))
        if not surcharge and b.get('express_service'):
            surcharge = paise(Decimal(subtotal) / 100 * Decimal(str(b.get('surcharge_value') or 0)) / 100) if b.get('surcharge_type') == '%' else paise(b.get('surcharge_value'))
        sale = max(0, subtotal - discount + surcharge)
        payable = sale - min(sale, max(0, wallets[b['id']]))
        outstanding = max(0, payable - paise(b['advance_paid']))
        bill_day = parsed_date(b['date'])
        result.append(dict(id=b['id'], customer_id=b['customer_id'], name=b['customer_name'],
                           date=bill_day.isoformat() if bill_day else '', payment_status=b['payment_status'] or 'Pending',
                           delivery_status=b['delivery_status'] or 'Not Delivered', bill_paise=payable,
                           balance_paise=outstanding, due_paise=0 if b['payment_status'] == 'Paid' else outstanding))
    return result


def signer():
    return URLSafeTimedSerializer(current_app.secret_key, salt='bank-reconciliation-v1')


def snapshot(b):
    return {key: b[key] for key in ('id', 'customer_id', 'name', 'date', 'bill_paise', 'balance_paise', 'payment_status')}


def proposal(transaction, bills):
    return signer().dumps(dict(receipt={key: transaction[key] for key in ('key', 'reference', 'date', 'credit_paise', 'payer')},
                               bills=[snapshot(b) for b in bills]))


def applied_receipts(conn):
    if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='bank_reconciliation_receipts'").fetchone():
        return {}
    records = {}
    for row in conn.execute('SELECT * FROM bank_reconciliation_receipts'):
        record = dict(row)
        record['bill_ids'] = [r[0] for r in conn.execute('SELECT bill_id FROM bank_reconciliation_allocations WHERE receipt_key=?', (row['receipt_key'],))]
        records[row['receipt_key']] = record
    return records


def confidence_level(score):
    return 'high' if score > 85 else 'medium' if score >= 70 else 'low'


def candidates(transaction, bills):
    amount = transaction['credit_paise']
    recent = (date.fromisoformat(transaction['date']) - timedelta(days=90)).isoformat()
    eligible = [b for b in bills if b['date'] and MATCHING_BILL_CUTOFF <= b['date'] <= transaction['date']
                and b['payment_status'] != 'Paid' and b['due_paise'] > 0]
    strengths = {name: name_strength(transaction['payer'], name) for name in {b['name'] for b in eligible}}
    output = []
    exact_pending = [b for b in eligible if b['due_paise'] == amount]

    def add(group, strength):
        target = sum(b['due_paise'] for b in group)
        diff = amount - target
        exact = diff == 0
        if exact:
            score = {0:45, 1:88, 2:95, 3:98}[strength]
        elif abs(diff) <= 200:
            score = {0:25, 1:80, 2:90, 3:94}[strength]
        else:
            score = {0:10, 1:40, 2:60, 3:70}[strength]
        if len(group) > 1:
            score -= 1
        if max(b['date'] for b in group) < recent:
            score -= 15
        if strength == 0 and exact:
            score = max(10, score - 5 * max(0, len(exact_pending)-1))
        reasons = [{0:'Amount evidence only; payer name differs',1:'Similar name spelling',
                    2:'Matching name token or truncated name',3:'Matching normalized name or substring'}[strength]]
        reasons.append('Exact combined amount' if exact and len(group)>1 else 'Exact amount' if exact
                       else 'Payment is ₹%.2f %s than bill balance' % (abs(diff)/100, 'more' if diff>0 else 'less'))
        if diff < -200:
            reasons.append('Possible partial payment; this does not settle the bill')
        if strength == 0 and exact and len(exact_pending)>1:
            reasons.append('%s pending bills share this amount' % len(exact_pending))
        score = max(0, score)
        output.append(dict(bills=group, score=score, confidence_level=confidence_level(score),
                           confidence_low=max(0,score-(8 if strength>=2 and exact else 20)),
                           confidence_high=min(99,score+(3 if strength>=2 and exact else 15)),
                           difference_paise=diff, target_paise=target, name_strength=strength,
                           kind='Pending match' if exact else 'Near match' if abs(diff)<=200 else 'Possible partial payment',
                           reasons=reasons, can_pay=True, token=proposal(transaction,group),
                           requires_reason=diff!=0 or strength<2))

    for b in eligible:
        strength = strengths[b['name']]
        diff = amount-b['due_paise']
        if diff==0 or (strength and (abs(diff)<=200 or (strength>=2 and amount<b['due_paise']))):
            add([b],strength)
    named = defaultdict(list)
    for b in eligible:
        if b['date']>=recent and strengths[b['name']]>=1:
            named[b['customer_id']].append(b)
    for group in named.values():
        # Keep grouping bounded to the twelve most recent pending bills per named customer.
        group = sorted(group,key=lambda b:(b['date'],b['id']),reverse=True)[:12]
        for n in range(2,min(4,len(group))+1):
            for selected in itertools.combinations(group,n):
                if sum(b['due_paise'] for b in selected)==amount:
                    add(list(selected),min(strengths[b['name']] for b in selected))
    output.sort(key=lambda candidate:(candidate['score'],max(b['date'] for b in candidate['bills'])),reverse=True)
    return output


def register(app, connection, credit_wallet):
    @app.get('/bank-reconciliation')
    def bank_reconciliation_page():
        return render_template('bank_reconciliation.html', matching_bill_cutoff=date.fromisoformat(MATCHING_BILL_CUTOFF).strftime('%d %b %Y'))

    @app.post('/api/bank-reconciliation/analyze')
    def bank_reconciliation_analyze():
        if request.content_length and request.content_length > MAX_BYTES + 128*1024:
            return jsonify(success=False,message='Upload a file smaller than 5 MB.'),413
        if request.content_length is None:
            return jsonify(success=False,message='Upload a file with a known size.'),411
        upload = request.files.get('statement')
        if not upload or not upload.filename:
            return jsonify(success=False,message='Choose an Excel bank statement.'),400
        data = upload.stream.read(MAX_BYTES+1)
        if len(data)>MAX_BYTES:
            return jsonify(success=False,message='Upload a file smaller than 5 MB.'),413
        try:
            dates_only = request.form.get('mode') == 'dates'
            transactions, summary = parse_statement(data,upload.filename,request.form.get('start'),request.form.get('end'),dates_only=dates_only)
            if dates_only:
                return jsonify(success=True,summary=summary,dates_only=True)
            conn = connection()
            bills = [b for b in load_bills(conn, pending_only=True)
                     if b['date'] >= MATCHING_BILL_CUTOFF and b['due_paise'] > 0]
            outstanding = {b['id']: dict(bill=b, matches=[]) for b in
                           sorted(bills, key=lambda b: (b['date'], b['id']), reverse=True)}
            applied = applied_receipts(conn)
            counts = defaultdict(int)
            summary['excluded_applied'] = sum(t['key'] in applied for t in transactions)
            transactions = [t for t in transactions if t['key'] not in applied]
            for ti, transaction in enumerate(transactions):
                options = candidates(transaction,bills)
                transaction['candidate_count'] = len(options)
                # Retain every supported suggestion so a bill is never hidden by a receipt-level limit.
                transaction['candidates'] = options
                for ci, candidate in enumerate(options):
                    for bill in candidate['bills']:
                        outstanding[bill['id']]['matches'].append(dict(transaction_index=ti, candidate_index=ci))
                transaction['status'] = options[0]['kind'] if options else 'Unmatched'
                counts[transaction['status']] += 1
            # Same-payer repeated payments stay separate; group totals are evidence, never allocations.
            groups = defaultdict(list)
            for t in transactions:
                groups[normalized(t['payer'])].append(t)
            for group in groups.values():
                if len(group)>1:
                    for t in group:
                        t['payer_group'] = dict(count=len(group),total_paise=sum(r['credit_paise'] for r in group))
            summary['statuses'] = counts
            summary['matched_receipts'] = sum(bool(t['candidates']) for t in transactions)
            for entry in outstanding.values():
                entry['matches'].sort(key=lambda m: transactions[m['transaction_index']]['candidates'][m['candidate_index']]['score'], reverse=True)
            summary['outstanding_bills'] = len(outstanding)
            summary['matched_bills'] = sum(bool(entry['matches']) for entry in outstanding.values())
            return jsonify(success=True,summary=summary,transactions=transactions,outstanding_bills=list(outstanding.values()))
        except StatementError as exc:
            return jsonify(success=False,message=str(exc)),400

    @app.post('/api/bank-reconciliation/apply')
    def bank_reconciliation_apply():
        body = request.get_json(silent=True) or {}
        if not isinstance(body, dict):
            return jsonify(success=False,message='Invalid payment request.'),400
        try:
            signed = signer().loads(body.get('token',''),max_age=3600)
        except (BadSignature,TypeError):
            return jsonify(success=False,message='This suggestion expired or is invalid. Compare the statement again.'),400
        mark_delivered = body.get('mark_delivered', False)
        if not isinstance(mark_delivered, bool):
            return jsonify(success=False,message='Delivery confirmation must be true or false.'),400
        receipt = signed['receipt']
        expected = signed['bills']
        reason = str(body.get('reason') or '').strip()[:500]
        conn = connection()
        # Schema initialization is confined to explicit payment application, not analysis.
        conn.executescript(SCHEMA)
        try:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute('SELECT 1 FROM bank_reconciliation_receipts WHERE receipt_key=?',(receipt['key'],)).fetchone():
                conn.rollback()
                return jsonify(success=False,message='This bank receipt was already applied. Compare again to see the linked bills.'),409
            current = {b['id']:b for b in load_bills(conn)}
            selected=[]
            for before in expected:
                b=current.get(before['id'])
                if not b or snapshot(b)!=before or b['payment_status']=='Paid' or b['due_paise']<=0 or b['date'] < MATCHING_BILL_CUTOFF:
                    conn.rollback()
                    return jsonify(success=False,message='A bill changed, was cancelled, is already paid, or falls before the matching cutoff. Compare again before applying.'),409
                selected.append(b)
            due=sum(b['due_paise'] for b in selected)
            weak=any(name_strength(receipt['payer'],b['name'])<2 for b in selected)
            if receipt['credit_paise']!=due or weak:
                if len(reason)<8:
                    conn.rollback()
                    return jsonify(success=False,message='Enter a review note explaining the amount or name difference (at least 8 characters).'),400
            conn.execute('INSERT INTO bank_reconciliation_receipts(receipt_key,reference,payment_date,amount_paise,payer,actor,reason) VALUES (?,?,?,?,?,?,?)',
                         (receipt['key'],receipt['reference'],receipt['date'],receipt['credit_paise'],receipt['payer'],str(session['user']),
                          reason + (' [Also marked Delivered]' if mark_delivered else '')))
            for b in selected:
                conn.execute('INSERT INTO bank_reconciliation_allocations(receipt_key,bill_id,due_paise) VALUES (?,?,?)',(receipt['key'],b['id'],b['due_paise']))
                conn.execute("INSERT INTO bill_status(bill_id,payment_status) VALUES (?,'Paid') ON CONFLICT(bill_id) DO UPDATE SET payment_status='Paid',updated_at=CURRENT_TIMESTAMP",(b['id'],))
                if mark_delivered:
                    conn.execute("UPDATE bill_status SET delivery_status='Delivered' WHERE bill_id=?", (b['id'],))
                credit_wallet(b['id'],conn,conn.cursor())
            conn.commit()
            return jsonify(success=True,message='Marked bill%s %s as %s.' % (
                's' if len(selected)>1 else '', ', '.join('#'+str(b['id']) for b in selected),
                'Paid and Delivered' if mark_delivered else 'Paid'))
        except Exception:
            conn.rollback()
            raise
