"""Read-only, filterable business analysis using saved invoice values."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP
import re
from billing_math import money, totals

CHANNELS=('All','Online','Walk-in','Other / missing')
VIEWS=('overview','sales','services','customers','operations')

@dataclass(frozen=True)
class Selection:
    start: date
    end: date
    compare: str='previous'
    compare_start: date=None
    compare_end: date=None
    channel: str='All'
    service: str='All'
    segment: str='All'
    payment: str='All'
    delivery: str='All'
    basis: str='invoice'
    group: str='day'
    metric: str='sales'
    view: str='overview'
    membership: str='include'
    retention_days: str='15'

    @classmethod
    def parse(cls,args,today):
        def day(key,default=None):
            value=args.get(key)
            if not value:return default
            try:return date.fromisoformat(value)
            except (ValueError,TypeError):raise ValueError('Choose a valid '+key.replace('_',' ')+' date.')
        start,end=day('start',today-timedelta(days=14)),day('end',today)
        if start<date(2000,1,1) or start>end or end>today or (end-start).days>365:
            raise ValueError('Choose a range of 1–366 days ending today or earlier.')
        settings={}
        choices={'compare':('previous','year','custom','none'),'channel':CHANNELS,'segment':('All','New','Repeat'),
                 'payment':('All','Paid','Pending'),'delivery':('All','Delivered','Not Delivered'),
                 'basis':('invoice','delivery'),'group':('day','week','month'),
                 'metric':('sales','bills','items','average','due'),'view':VIEWS,'membership':('include','exclude'),'retention_days':('15','30','60')}
        for key,allowed in choices.items():
            value=args.get(key,getattr(cls,key))
            if value not in allowed:raise ValueError('Invalid '+key+' selection.')
            settings[key]=value
        service=args.get('service','All')
        if not isinstance(service,str) or len(service)>300:raise ValueError('Invalid service selection.')
        a=b=None
        if settings['compare']=='previous':
            b=start-timedelta(days=1);a=b-(end-start)
        elif settings['compare']=='year':
            def previous_year(d):
                try:return d.replace(year=d.year-1)
                except ValueError:return d.replace(year=d.year-1,day=28)
            a,b=previous_year(start),previous_year(end)
        elif settings['compare']=='custom':
            a,b=day('compare_start'),day('compare_end')
            if not a or not b or a>b or b>=start or (b-a).days>365:
                raise ValueError('Choose a comparison range of 1–366 days before the selected period.')
        return cls(start,end,compare_start=a,compare_end=b,service=service,**settings)

    def params(self):
        return {key:(value.isoformat() if isinstance(value,date) else value) for key,value in self.__dict__.items() if value is not None}


def canonical(line):
    return line['canonical_name'] or re.sub(r' \([0-9]+(?:\.[0-9]+)? KG\)$','',line['service_name'] or '',flags=re.I) or 'Unspecified service'


def load(conn,today):
    rows=[dict(r) for r in conn.execute('''SELECT b.*,s.payment_status,s.delivery_status,
      c.name AS customer_name FROM bills b JOIN customers c ON c.id=b.customer_id
      LEFT JOIN bill_status s ON s.bill_id=b.id WHERE IFNULL(b.void,0)=0''')]
    lines=defaultdict(list)
    for row in conn.execute('''SELECT i.*,s.name AS canonical_name,
      EXISTS(SELECT 1 FROM subscription_products sp WHERE sp.service_id=i.service_id AND sp.is_active=1) AS membership
      FROM bill_items i LEFT JOIN services s ON s.id=i.service_id ORDER BY i.id'''):
        line=dict(row);line['service']=canonical(line);lines[line['bill_id']].append(line)
    debits={r['bill_id']:r['amount'] for r in conn.execute("SELECT bill_id,SUM(amount) AS amount FROM subscription_ledger WHERE txn_type='DEBIT' GROUP BY bill_id")}
    first={};invalid_dates=0
    for row in rows:
        try:row['invoice_day']=date.fromisoformat(str(row['date'])[:10])
        except (ValueError,TypeError):row['invoice_day']=None;invalid_dates+=1
        try:row['delivery_day']=date.fromisoformat(str(row['delivery_date'])[:10])
        except (ValueError,TypeError):row['delivery_day']=None
        if row['invoice_day'] and row['invoice_day']<=today:
            cid=row['customer_id'];first[cid]=min(first.get(cid,today),row['invoice_day'])
        row['channel']=row['order_type'] if row['order_type'] in CHANNELS[1:3] else CHANNELS[3]
        row['payment']='Paid' if row['payment_status']=='Paid' else 'Pending'
        row['delivery']='Delivered' if row['delivery_status']=='Delivered' else 'Not Delivered'
        row['lines']=lines[row['id']];row['wallet_debit']=debits.get(row['id'],0)
    return rows,first,invalid_dates


def analyze(conn,today,selection):
    raw,first,invalid_dates=load(conn,today)
    services=sorted({line['service'] for row in raw for line in row['lines']},key=str.casefold)
    if selection.service!='All' and selection.service not in services:raise ValueError('Selected service no longer exists. Choose another service.')
    def period(start,end):
        selected=[];invalid_amounts=0;missing_basis=0
        for row in raw:
            # Future invoice dates must not establish history or actual sales.
            if row['invoice_day'] is None or row['invoice_day']>today:continue
            if selection.channel!='All' and row['channel']!=selection.channel:continue
            if selection.payment!='All' and row['payment']!=selection.payment:continue
            if selection.delivery!='All' and row['delivery']!=selection.delivery:continue
            day=row[selection.basis+'_day']
            if day is None:missing_basis+=1;continue
            if not start<=day<=end:continue
            new=start<=first[row['customer_id']]<=end
            segment='New' if new else 'Repeat'
            if selection.segment!='All' and segment!=selection.segment:continue
            chosen=[line for line in row['lines'] if (selection.service=='All' or line['service']==selection.service) and
                    (selection.membership=='include' or not line['membership'])]
            if not chosen:continue
            result={**row,'day':day,'segment':segment,'selected_lines':chosen,'sales':None,'due':None,'allocations':[]}
            result['items']=sum(line['items'] for line in chosen if isinstance(line['items'],(int,float)) and line['items']>=0)
            try:
                computed=totals({**row,'advance_paid':0},row['lines'],row['wallet_debit'],row['payment']=='Paid')
                sale=money(computed['total_before_wallet'])
                actual=totals(row,row['lines'],row['wallet_debit'],row['payment']=='Paid')
                subtotal=sum((money(line['total']) for line in row['lines']),Decimal(0))
                remaining=sale;allocations=[]
                for index,line in enumerate(row['lines']):
                    value=remaining if index==len(row['lines'])-1 else (sale*money(line['total'])/subtotal).quantize(Decimal('.01'),rounding=ROUND_HALF_UP) if subtotal else Decimal(0)
                    value=min(remaining,value);remaining-=value
                    if line in chosen:allocations.append((line['service'],value))
                result['allocations']=allocations;result['sales']=sum((value for _,value in allocations),Decimal(0))
                # Due is always whole-invoice, never a fictitious service payment allocation.
                result['due']=money(actual['amount_due'])
            except (ValueError,ArithmeticError):invalid_amounts+=1
            selected.append(result)
        valid=[row for row in selected if row['sales'] is not None]
        sale=sum((row['sales'] for row in valid),Decimal(0))
        customers={row['customer_id'] for row in selected}
        return dict(start=start,end=end,rows=selected,count=len(selected),sales=sale,valid_count=len(valid),
          average=sale/len(valid) if valid else None,items=sum(row['items'] for row in selected),customers=len(customers),
          due=sum((row['due'] for row in valid),Decimal(0)),unpaid=sum(row['due']>0 for row in valid),
          undelivered=sum(row['delivery']=='Not Delivered' for row in selected),invalid_amounts=invalid_amounts,missing_basis=missing_basis,
          new_customers=len({row['customer_id'] for row in selected if row['segment']=='New'}),
          repeat_customers=len({row['customer_id'] for row in selected if row['segment']=='Repeat'}))
    current=period(selection.start,selection.end)
    previous=period(selection.compare_start,selection.compare_end) if selection.compare_start else None
    days=(selection.end-selection.start).days+1
    def bucket(day):
        if selection.group=='month':return day.replace(day=1)
        if selection.group=='week':return day-timedelta(days=day.weekday())
        return day
    buckets={}
    for i in range(days):
        day=selection.start+timedelta(days=i);key=bucket(day)
        if key not in buckets:buckets[key]={'start':day,'end':day,'rows':[]}
        buckets[key]['end']=day
    for row in current['rows']:buckets[bucket(row['day'])]['rows'].append(row)
    trend=[]
    for key,value in buckets.items():
        rows=value.pop('rows');valid=[r for r in rows if r['sales'] is not None]
        sale=sum((r['sales'] for r in valid),Decimal(0))
        metrics=dict(sales=sale,bills=len(rows),items=sum(r['items'] for r in rows),average=sale/len(valid) if valid else Decimal(0),due=sum((r['due'] for r in valid),Decimal(0)))
        trend.append(dict(**value,label=key.isoformat(),**metrics,value=metrics[selection.metric]))
    maximum=max([float(r['value']) for r in trend]+[1])
    for row in trend:row['height']=float(row['value'])/maximum*100
    breakdowns={}
    for name,key in [('channels','channel'),('segments','segment'),('payment','payment'),('delivery','delivery')]:
        groups=defaultdict(list)
        for row in current['rows']:groups[row[key]].append(row)
        breakdowns[name]=[dict(name=label,count=len(rows),customers=len({r['customer_id'] for r in rows}),sales=sum((r['sales'] for r in rows if r['sales'] is not None),Decimal(0))) for label,rows in sorted(groups.items())]
    service_values=defaultdict(lambda:dict(sales=Decimal(0),bills=set(),items=0))
    for row in current['rows']:
        for line in row['selected_lines']:
            group=service_values[line['service']];group['bills'].add(row['id']);group['items']+=line['items'] or 0
        for service,value in row['allocations']:service_values[service]['sales']+=value
    previous_services=defaultdict(lambda:Decimal(0))
    if previous:
        for row in previous['rows']:
            for name,value in row['allocations']:previous_services[name]+=value
    for name in previous_services:
        if name not in service_values:service_values[name]  # Include services that disappeared from the selected period.
    service_rows=[dict(name=name,sales=value['sales'],count=len(value['bills']),items=value['items'],previous_sales=previous_services[name]) for name,value in service_values.items()]
    service_rows.sort(key=lambda r:(-r['sales'],r['name']))
    weekdays=[]
    for i,name in enumerate(('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday')):
        occurrences=sum((selection.start+timedelta(days=n)).weekday()==i for n in range(days))
        rows=[r for r in current['rows'] if r['day'].weekday()==i]
        weekdays.append(dict(name=name,count=len(rows),days=occurrences,average=len(rows)/occurrences if occurrences else None,
                             sales=sum((r['sales'] for r in rows if r['sales'] is not None),Decimal(0))))
    observations=[]
    if previous and previous['sales']:
        change=(current['sales']-previous['sales'])/previous['sales']*100
        observations.append(f'Selected sales are {abs(change):.1f}% {"higher" if change>=0 else "lower"} than the comparison period.')
    elif previous:observations.append('No comparison sales baseline; a percentage growth rate would be misleading.')
    if service_rows:observations.append(f'Top service by selected sales: {service_rows[0]["name"]}.')
    if current['unpaid']:observations.append(f'{current["unpaid"]} matching invoices still have money due.')
    if current['undelivered']:observations.append(f'{current["undelivered"]} matching invoices are not marked delivered.')
    warnings=[]
    invalid=current['invalid_amounts']+(previous['invalid_amounts'] if previous else 0)
    if invalid:warnings.append(f'Sales data incomplete: {invalid} selected invoices have invalid amounts. Monetary totals exclude them; bill and customer counts still include them.')
    if invalid_dates:warnings.append(f'{invalid_dates} non-cancelled invoices have invalid bill dates and are excluded.')
    if selection.basis=='delivery' and current['missing_basis']:warnings.append(f'{current["missing_basis"]} invoices in the matching channel/status scope have no valid delivery date and cannot be date-filtered.')
    if selection.service!='All' or selection.membership=='exclude':warnings.append('Sales show the selected lines’ proportional share of invoice discounts and express charges. Amount due is the whole outstanding amount on matching invoices, not a service-level debt.')
    if previous and (previous['end']-previous['start']).days!=days-1:warnings.append('Comparison has a different number of days. Compare sales per day as well as totals.')
    current['per_day']=current['sales']/days
    if previous:previous['per_day']=previous['sales']/((previous['end']-previous['start']).days+1)
    window=int(selection.retention_days)
    histories=defaultdict(list)
    for row in sorted(raw,key=lambda r:(r['invoice_day'] or today,str(r['date']),r['id'])):
        if row['invoice_day'] and row['invoice_day']<=today:histories[row['customer_id']].append(row)
    def retention(period):
        eligible={row['customer_id'] for row in period['rows'] if period['start']<=first[row['customer_id']]<=period['end'] and first[row['customer_id']]+timedelta(days=window)<=today}
        returned=sum(len(histories[cid])>1 and histories[cid][1]['invoice_day']<=first[cid]+timedelta(days=window) for cid in eligible)
        return dict(total=len(eligible),returned=returned,rate=returned/len(eligible)*100 if eligible else None)
    return dict(retention=retention(current),retention_previous=retention(previous) if previous else None,current=current,previous=previous,trend=trend,maximum=maximum,breakdowns=breakdowns,services=service_rows,
                weekdays=weekdays,observations=observations,warnings=warnings,service_options=services,selection=selection)
