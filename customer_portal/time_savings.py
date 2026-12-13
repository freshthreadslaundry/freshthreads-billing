"""Versioned estimates of active household effort, not machine-cycle duration."""
import re
from decimal import Decimal, InvalidOperation

POLICY = (
    ('steamIron', 'Steam ironing', 'items', Decimal('3')),
    ('washFold', 'Wash & fold', 'kg', Decimal('6')),
    ('washIron', 'Wash & iron', 'kg', Decimal('15')),
    ('shoeCare', 'Shoe cleaning', 'service units', Decimal('15')),
)

def category(item):
    service = re.sub(r'\s+', ' ', str(item.get('service', '')).lower()).strip()
    kg = str(item.get('unit', '')).lower() == 'kg'
    washing = bool(re.search(r'\bwash(?:ing)?\b', service))
    ironing = bool(re.search(r'\biron(?:ing)?\b', service))
    if re.search(r'\bshoes?\b', service) and not kg: return 'shoeCare'
    if washing:
        if not kg: return None
        if ironing: return 'washIron'
        if re.search(r'\bfold(?:ing)?\b', service): return 'washFold'
        return None
    if not kg and re.search(r'\bsteam\s+iron(?:ing)?\b', service): return 'steamIron'
    return None

def calculate_time_saved(invoices):
    quantities = {key: Decimal(0) for key, *_ in POLICY}
    invoice_count = 0
    booked = set()
    completed = set()
    for invoice in invoices:
        if invoice.get('cancelled'): continue
        for item in invoice.get('items', []):
            key = category(item)
            name = str(item.get('service', '')).lower()
            if not key and re.search(r'dry\s*clean', name): key = 'dryCare'
            if not key and re.search(r'bed\s*sheet|bedsheet|curtain|duvet|blanket|quilt|home linen', name): key = 'homeCare'
            if key:
                booked.add(key)
                if invoice.get('deliveryStatus') == 'Delivered': completed.add(key)
        counted = False
        for item in invoice.get('items', []):
            key = category(item)
            if key is None: continue
            try: quantity = Decimal(str(item.get('quantity')))
            except (InvalidOperation, ValueError): continue
            if not quantity.is_finite() or quantity <= 0: continue
            # Item-based ironing needs a whole garment count; weight remains fractional.
            if key == 'steamIron' and quantity != quantity.to_integral_value(): continue
            quantities[key] += quantity
            counted = True
        if counted: invoice_count += 1
    services = [dict(key=key, label=label, unit=unit, quantity=float(quantities[key]),
                     minutesPerUnit=float(rate), minutes=float(quantities[key] * rate))
                for key, label, unit, rate in POLICY]
    return dict(policyVersion='active-effort-v2', period='All time', invoiceCount=invoice_count,
                bookedServices=sorted(booked), completedServices=sorted(completed),
                totalMinutes=sum(service['minutes'] for service in services), services=services)
