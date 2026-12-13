"""Customer DTOs use billing calculations and read-only live SQLite connections."""
import sqlite3, re, os, importlib.util
from pathlib import Path
from decimal import Decimal, ROUND_HALF_UP
from .time_savings import calculate_time_saved

def normalize_phone(value):
    digits = re.sub(r'\D', '', str(value or ''))
    if len(digits) == 12 and digits.startswith('91'): digits = digits[2:]
    if len(digits) == 11 and digits.startswith('0'): digits = digits[1:]
    return digits if len(digits) == 10 else None

def paise(value):
    return int((Decimal(str(value)) * 100).quantize(Decimal('1'), rounding=ROUND_HALF_UP))

class Store:
    def __init__(self, db, math_path):
        self.db = Path(db).resolve(strict=True)
        spec = importlib.util.spec_from_file_location('snapshot_billing_math', math_path)
        self.math = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.math)
        self.profiles = self.db.parent / 'profile-overrides.sqlite3'
        with sqlite3.connect(self.profiles) as conn:
            conn.execute('CREATE TABLE IF NOT EXISTS profiles (customer_id INTEGER PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, address TEXT NOT NULL)')
        os.chmod(self.profiles, 0o600)
    def profile(self, customer):
        with sqlite3.connect(self.profiles) as conn:
            override = conn.execute('SELECT name,email,address FROM profiles WHERE customer_id=?', (customer['id'],)).fetchone()
        return dict(name=override[0] if override else customer['name'], phone=customer['phone'],
                    email=override[1] if override else customer['email_address'] or '',
                    address=override[2] if override else customer['address'] or '')
    def update_profile(self, cid, data):
        if not isinstance(data, dict) or set(data) != {'name', 'email', 'address'}:
            raise ValueError('Only name, email and address can be updated.')
        if any(not isinstance(v, str) for v in data.values()): raise ValueError('Profile fields must be text.')
        name, email, address = (data[k].strip() for k in ('name','email','address'))
        if not name or len(name) > 120: raise ValueError('Enter a name between 1 and 120 characters.')
        if len(email) > 254 or (email and not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email)):
            raise ValueError('Enter a valid email address or leave it blank.')
        if len(address) > 1000: raise ValueError('Address must be 1,000 characters or fewer.')
        if any(ord(ch) < 32 and ch not in '\n\r\t' for ch in name+email+address): raise ValueError('Remove unsupported characters.')
        conn = self.connect()
        try: customer = conn.execute('SELECT id,name,phone,email_address,address FROM customers WHERE id=?', (cid,)).fetchone()
        finally: conn.close()
        if not customer: raise ValueError('Customer not found.')
        with sqlite3.connect(self.profiles) as conn:
            conn.execute('INSERT INTO profiles VALUES (?,?,?,?) ON CONFLICT(customer_id) DO UPDATE SET name=excluded.name,email=excluded.email,address=excluded.address', (cid,name,email,address))
        return self.profile(customer)
    def connect(self):
        conn = sqlite3.connect(self.db.as_uri() + '?mode=ro', uri=True)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA query_only=ON')
        return conn
    def customer(self, phone):
        conn = self.connect()
        try:
            matches = [dict(r) for r in conn.execute('SELECT id,name,phone FROM customers') if normalize_phone(r['phone']) == phone]
            if len(matches) > 1: raise ValueError('Multiple customer records use this number. Please ask the team to review them.')
            return matches[0] if matches else None
        finally: conn.close()
    def account(self, cid):
        conn = self.connect()
        try:
            customer = conn.execute('SELECT id,name,phone,email_address,address FROM customers WHERE id=?', (cid,)).fetchone()
            if not customer: raise ValueError('Customer no longer exists in this snapshot.')
            invoices = []
            review_invoices = []
            bills = conn.execute('''SELECT b.*,s.payment_status,s.delivery_status FROM bills b
                LEFT JOIN bill_status s ON s.bill_id=b.id WHERE b.customer_id=? ORDER BY b.date DESC,b.id DESC''', (cid,)).fetchall()
            for row in bills:
                bill = dict(row)
                items = [dict(i) for i in conn.execute('SELECT * FROM bill_items WHERE bill_id=? ORDER BY id', (bill['id'],))]
                wallet = conn.execute("SELECT COALESCE(SUM(amount),0) FROM subscription_ledger WHERE bill_id=? AND txn_type='DEBIT'", (bill['id'],)).fetchone()[0]
                paid = bill['payment_status'] == 'Paid'
                try:
                    amounts = self.math.totals(bill, items, wallet, paid)
                except ValueError:
                    review_invoices.append(dict(number=f"Bill #{bill['id']}", date=(bill['date'] or '')[:10], reason='Historical amounts need review in the billing system.'))
                    continue
                def amount(key): return paise(amounts[key])
                invoices.append(dict(
                    id=str(bill['id']), number=f"Bill #{bill['id']}", date=(bill['date'] or '')[:10],
                    deliveryDate=(bill['delivery_date'] or '')[:10], cancelled=bool(bill['void']),
                    paymentStatus=bill['payment_status'] or 'Pending', deliveryStatus=bill['delivery_status'] or 'Not Delivered',
                    items=[dict(service=i['service_name'], description='', quantity=i['qty'], unit='kg' if re.search(r'\bkg\b|kilogram', i['service_name'], re.I) else 'item(s)',
                                rate=paise(i['rate']),total=paise(i['total'])) for i in items],
                    subtotal=amount('subtotal'),discount=amount('discount_amount'),expressCharge=amount('surcharge_amount'),
                    invoiceTotal=amount('total_before_wallet'),walletUsed=amount('wallet_used'),advancePaid=amount('advance_paid'),
                    otherPayments=0, settledBalance=amount('balance_amount') if paid and not bill['void'] else 0,
                    amountDue=amount('amount_due')))
            wallet = conn.execute('SELECT current_balance FROM customer_subscriptions WHERE customer_id=?', (cid,)).fetchone()
            return dict(customer=self.profile(customer),walletCredit=paise(wallet[0]) if wallet else 0,
                        invoices=invoices,timeSaved=calculate_time_saved(invoices),reviewInvoices=review_invoices,localTest=True,snapshotDate=self.db.stat().st_mtime)
        finally: conn.close()

class ReadOnlyStore(Store):
    def __init__(self, db, math_path):
        self.db=Path(db).resolve(strict=True)
        spec=importlib.util.spec_from_file_location('portal_billing_math',math_path)
        self.math=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.math)
    def profile(self,customer):
        return dict(name=customer['name'],phone=customer['phone'],email=customer['email_address'] or '',address=customer['address'] or '')
    def update_profile(self,*args,**kwargs):
        raise PermissionError('Staff review is read-only.')
