"""Read text-based bank PDF transaction tables without guessing monetary columns."""
import re
from decimal import Decimal
from io import BytesIO
from datetime import datetime

MAX_PDF_PAGES = 50
MAX_CONTENT_BYTES = 32 * 1024 * 1024
MAX_TEXT_CHARS = 1000000
MAX_TRANSACTIONS = 9999
DATE_START = re.compile(r'^\s*(\d{1,2}-[A-Za-z]{3}-(?:\d{4}|\d{2}))(?=\s)')
VALUE_DATE = re.compile(r'^\(\d{1,2}-[A-Za-z]{3}-(?:\d{4}|\d{2})\)$')
MONEY = r'[\d,]+\.\d{2}'
AMOUNT_LINE = re.compile(
    r'(?P<reference>\S+)\s{2,}(?P<kind>[A-Za-z][A-Za-z /-]*?)\s{2,}'
    r'(?P<debit>-|' + MONEY + r')\s{2,}(?P<credit>-|' + MONEY + r')\s{2,}'
    r'(?P<balance>-?' + MONEY + r')\s*$'
)
TOTAL_LINE = re.compile(r'^\s{12,}(' + MONEY + r')\s{2,}(' + MONEY + r')\s*$')
PAGE_NUMBER = re.compile(r'^Page\s+\d+\s+of\s+\d+$', re.I)


class PdfStatementError(ValueError):
    pass


def _paise(text):
    return 0 if text == '-' else int(Decimal(text.replace(',', '')) * 100)


def _iso_date(text, page):
    for fmt in ('%d-%b-%y', '%d-%b-%Y'):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    raise PdfStatementError('Could not read a transaction date on PDF page %s.' % page)


def _join_remarks(parts):
    result = ''
    for part in parts:
        separator = '' if not result or result.endswith(('/', '-')) or part.startswith('/') else ' '
        result += separator + part
    return re.sub(r'\s*/\s*', '/', result)


def _read_block(block, number):
    page, first = block[0]
    amounts = [(p, line, match) for p, line in block if (match := AMOUNT_LINE.search(line))]
    if len(amounts) != 1:
        raise PdfStatementError('Could not identify one debit/credit amount for PDF page %s, transaction %s. No amounts were guessed.' % (page, number))
    _, _, columns = amounts[0]
    first_text = re.match(r'^\s*\S+\s+(\S.*)', first)
    if not first_text:
        raise PdfStatementError('Missing transaction details on PDF page %s.' % page)
    start, end = first_text.start(1), columns.start('reference')
    if end <= start:
        raise PdfStatementError('Unsupported transaction columns on PDF page %s.' % page)
    parts = []
    for _, line in block:
        if PAGE_NUMBER.fullmatch(line.strip()) or ('Particulars' in line and 'Debit' in line):
            continue
        prefix = line[:start].strip()
        if line == first or not prefix or VALUE_DATE.fullmatch(prefix):
            text = line[start:end].strip()
            if text:
                parts.append(text)
    remarks = _join_remarks(parts)
    if not remarks:
        raise PdfStatementError('Missing narration on PDF page %s.' % page)
    debit, credit = _paise(columns['debit']), _paise(columns['credit'])
    if (debit > 0) == (credit > 0):
        raise PdfStatementError('Ambiguous debit/credit values on PDF page %s, transaction %s.' % (page, number))
    direction = re.search(r'^UPI/[^/]+/(CR|DR)(?:/|$)', remarks, re.I)
    if direction and ((direction[1].upper() == 'CR') != (credit > 0)):
        raise PdfStatementError('The UPI direction disagrees with the amount columns on PDF page %s.' % page)
    return dict(date=_iso_date(DATE_START.match(first)[1], page), remarks=remarks,
                reference=columns['reference'], debit_paise=debit, credit_paise=credit,
                balance_paise=_paise(columns['balance']), page=page, row=number)


def _verify_balances(records):
    if len(records) < 2:
        return False
    descending = all(a['balance_paise'] - b['balance_paise'] == a['credit_paise'] - a['debit_paise'] for a, b in zip(records, records[1:]))
    ascending = all(b['balance_paise'] - a['balance_paise'] == b['credit_paise'] - b['debit_paise'] for a, b in zip(records, records[1:]))
    if not descending and not ascending:
        raise PdfStatementError('The PDF running balances do not reconcile with its transaction rows. Check the statement; no amounts were guessed.')
    return True


def _complete_statement(records, pages, totals):
    balances_verified = _verify_balances(records)
    credit_total = sum(r['credit_paise'] for r in records)
    debit_total = sum(r['debit_paise'] for r in records)
    warnings = []
    controls = dict(source_format='PDF', pdf_pages=pages, pdf_transactions=len(records),
                    pdf_rows_credit_total_paise=credit_total, pdf_rows_debit_total_paise=debit_total,
                    pdf_balances_verified=balances_verified)
    if len(totals) > 1:
        raise PdfStatementError('Found multiple summary totals in the PDF. Please upload one complete account statement.')
    if totals:
        printed_debit, printed_credit = totals[0]
        controls.update(pdf_footer_debit_total_paise=printed_debit, pdf_footer_credit_total_paise=printed_credit)
        for name, calculated, printed in [('credit', credit_total, printed_credit), ('debit', debit_total, printed_debit)]:
            difference = abs(calculated - printed)
            if difference > len(records) or (difference and not balances_verified):
                raise PdfStatementError('The PDF %s total does not reconcile with the extracted transaction rows. Check the statement before comparing.' % name)
            if difference:
                warnings.append('PDF notice: the printed %s total is ₹%.2f, but the transaction rows sum to ₹%.2f (₹%.2f difference). Running balances reconcile; matching uses the printed transaction amounts.' % (name, printed/100, calculated/100, difference/100))
    controls['warnings'] = warnings
    rows = [['Date', 'Remarks', 'Debit', 'Credit', 'Reference', 'PDF page', 'PDF row']]
    rows.extend([[r['date'], r['remarks'], '%.2f' % (r['debit_paise']/100) if r['debit_paise'] else '',
                  '%.2f' % (r['credit_paise']/100) if r['credit_paise'] else '', r['reference'], r['page'], r['row']] for r in records])
    return rows, controls


WEB_DATE = re.compile(r'^\d{2}/\d{2}/\d{4}$')
WEB_TEXT_ROW = re.compile(r'^\s*\d{2}/\d{2}/\d{4}\s+\d{2}/\d{2}/\d{4}(?=\s)')
WEB_TOTAL = re.compile(r'\bTotal:\s*(' + MONEY + r')\s+(' + MONEY + r')\s*$')


def _read_web_statement(data, reader):
    # Use the visible table cells: this format leaves unused debit/credit cells
    # blank and can vertically centre the date below the first narration line.
    import pdfplumber
    records, totals = [], []
    total_content, total_text = 0, 0
    header_seen = False
    with pdfplumber.open(BytesIO(data), password='') as document:
        for page_number, page in enumerate(document.pages, 1):
            contents = reader.pages[page_number-1].get_contents()
            total_content += len(contents.get_data()) if contents else 0
            if total_content > MAX_CONTENT_BYTES:
                raise PdfStatementError('This PDF expands beyond the supported size. Upload a smaller statement.')
            text = page.extract_text() or ''
            total_text += len(text)
            if not text.strip() or total_text > MAX_TEXT_CHARS or len(page.edges) > 20000:
                raise PdfStatementError('PDF page %s is unreadable or exceeds supported complexity.' % page_number)
            for line in text.splitlines():
                match = WEB_TOTAL.search(line)
                if match:
                    totals.append((_paise(match[1]), _paise(match[2])))
            page_records = 0
            for table in page.extract_tables():
                for raw in table:
                    cells = [str(value or '').strip() for value in raw]
                    headings = [re.sub(r'[^a-z]', '', value.lower()) for value in cells]
                    if headings == ['date', 'valuedate', 'chq', 'remarks', 'cod', 'debit', 'credit', 'balance']:
                        header_seen = True
                        continue
                    if not cells or not WEB_DATE.fullmatch(cells[0]):
                        # Invalid/missing dates in an otherwise monetary table must not disappear.
                        if len(cells) == 8 and cells[4] and any(re.fullmatch(MONEY, value) for value in cells[5:]):
                            raise PdfStatementError('A transaction on PDF page %s has no readable date.' % page_number)
                        continue
                    if not header_seen or len(cells) != 8 or not WEB_DATE.fullmatch(cells[1]):
                        raise PdfStatementError('Could not read all transaction columns on PDF page %s.' % page_number)
                    try:
                        day = datetime.strptime(cells[0], '%d/%m/%Y').date().isoformat()
                        datetime.strptime(cells[1], '%d/%m/%Y')
                    except ValueError:
                        raise PdfStatementError('Invalid date on PDF page %s.' % page_number)
                    debit_text, credit_text, balance_text = cells[5:]
                    if any(value and value != '-' and not re.fullmatch(MONEY, value) for value in (debit_text, credit_text)) or not re.fullmatch('-?'+MONEY, balance_text):
                        raise PdfStatementError('Unclear monetary cells on PDF page %s. No amounts were guessed.' % page_number)
                    debit, credit = _paise(debit_text or '-'), _paise(credit_text or '-')
                    if (debit > 0) == (credit > 0) or not cells[3] or not cells[4]:
                        raise PdfStatementError('Ambiguous transaction on PDF page %s.' % page_number)
                    remarks = _join_remarks(cells[3].splitlines())
                    direction = re.search(r'^UPI/[^/]+/(CR|DR)(?:/|$)', remarks, re.I)
                    if direction and ((direction[1].upper() == 'CR') != (credit > 0)):
                        raise PdfStatementError('The UPI direction disagrees with the amount columns on PDF page %s.' % page_number)
                    records.append(dict(date=day, remarks=remarks, reference=cells[2], debit_paise=debit,
                                        credit_paise=credit, balance_paise=_paise(balance_text),
                                        page=page_number, row=len(records)+1))
                    page_records += 1
                    if len(records) > MAX_TRANSACTIONS:
                        raise PdfStatementError('PDF exceeds the supported transaction count.')
            text_rows = sum(bool(WEB_TEXT_ROW.match(line)) for line in text.splitlines())
            if text_rows != page_records or (not page_records and not any(WEB_TOTAL.search(line) for line in text.splitlines())):
                raise PdfStatementError('Could not read every transaction table on PDF page %s. Partially scanned or unsupported layouts cannot be compared reliably.' % page_number)
            page.close()
    if not records or not header_seen:
        raise PdfStatementError('Could not find a supported web bank statement table.')
    return _complete_statement(records, len(reader.pages), totals)


def read_pdf_statement(data):
    from pypdf import PdfReader
    try:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted and not reader.decrypt(''):
            raise PdfStatementError('Password-protected PDFs are not supported. Please use a bank export that opens without a password.')
        pages = len(reader.pages)
        if not pages or pages > MAX_PDF_PAGES:
            raise PdfStatementError('Upload a bank PDF with 1 to 50 pages.')
        first_text = reader.pages[0].extract_text(extraction_mode='layout') or ''
        if any(all(label in line for label in ('Value Date', 'Remarks', 'COD', 'Debit', 'Credit', 'Balance')) for line in first_text.splitlines()):
            return _read_web_statement(data, reader)
        records, block, totals = [], [], []
        total_content, total_text = 0, 0
        found_headers = False
        for page_number, page in enumerate(reader.pages, 1):
            contents = page.get_contents()
            total_content += len(contents.get_data()) if contents else 0
            if total_content > MAX_CONTENT_BYTES:
                raise PdfStatementError('This PDF expands beyond the supported size. Upload a smaller statement.')
            text = page.extract_text(extraction_mode='layout') or ''
            total_text += len(text)
            if total_text > MAX_TEXT_CHARS:
                raise PdfStatementError('This PDF contains too much text. Upload a smaller statement.')
            if not text.strip():
                raise PdfStatementError('PDF page %s has no selectable text. Scanned/image-only statements are not supported.' % page_number)
            lines = text.splitlines()
            if not any(DATE_START.match(line) or AMOUNT_LINE.search(line) or TOTAL_LINE.fullmatch(line) for line in lines):
                raise PdfStatementError('PDF page %s has no readable transaction rows or summary totals. Partially scanned or unsupported layouts cannot be compared reliably.' % page_number)
            for line in lines:
                if 'Particulars' in line and 'Debit' in line and 'Credit' in line and 'Balance' in line:
                    found_headers = True
                    continue
                total = TOTAL_LINE.fullmatch(line)
                if total:
                    totals.append((_paise(total[1]), _paise(total[2])))
                    continue
                if DATE_START.match(line):
                    if block:
                        records.append(_read_block(block, len(records)+1))
                    block = []
                    if len(records) >= MAX_TRANSACTIONS:
                        raise PdfStatementError('PDF exceeds the supported transaction count.')
                if block or DATE_START.match(line):
                    block.append((page_number, line))
                elif AMOUNT_LINE.search(line):
                    raise PdfStatementError('A transaction amount on PDF page %s has no readable date.' % page_number)
        if block:
            records.append(_read_block(block, len(records)+1))
        if not found_headers or not records:
            raise PdfStatementError('Could not find a supported bank PDF transaction table. Expected Date, Particulars, Reference, Type, Debit, Credit and Balance columns.')
        return _complete_statement(records, pages, totals)
    except PdfStatementError:
        raise
    except Exception:
        raise PdfStatementError('Could not read this bank PDF. Upload the original text-based statement from the bank.')
