import sys,re,traceback; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
from apps.orders.services import returns, returns_receive
from apps.payments.services.return_refunds import refund_return, ReturnRefundInput
def run(f):
    print("==",f.__name__,flush=True)
    try: f()
    except Exception as e: traceback.print_exc(limit=-4); check(f.__name__+" crashed",False,repr(e)[:300])
with B() as b:
    ow=b.login(owner.email)
    def counter_return():
        o=Order.objects.get(number="NR-2026-000057"); s0=stock(); line=o.lines.get()
        ret,_=returns.create_return(actor=owner,entry_key=uuid.uuid4(),order_id=o.pk,lines=[returns.LineAsk(line.pk,1)],reason="other",note="sandbox test")
        if ret.status!="approved": ret=returns.approve_return(ret.pk,actor=owner,expected_status=ret.status)
        rl=ret.lines.get(); ret=returns_receive.receive_return(ret.pk,actor=owner,counts={rl.pk:(1,0)})
        pay_=o.payments.get(kind="payment")
        out=refund_return(ret.pk,actor=owner,data=ReturnRefundInput(total=D("25.00"),shipping=False,allocations={pay_.pk:D("25.00")},expected_paid=balance(o).paid,expected_goods_value=ret.goods_value,form_key=uuid.uuid4()))
        print("  ",out); o=show(o.number); print("   stock",s0,stock())
        check("11h counter sale returned and refunded by PayPal",out.completed==1 and balance(o).paid==0 and stock()[0]==s0[0]+1,f"{o.number} {o.status}")
    def classify():
        n=json.load(open(".x/.tmp/sandbox/dash.txt"))[0]
        ow.goto(BASE+f"/portal/payments/orders/{n}/")
        if "reauth" in ow.url:
            ow.fill("input[name=password]",PW)
            with ow.expect_navigation(): ow.locator("form:has(input[name=password]) button[type=submit]").first.click()
        f=ow.locator("form:has(input[name=action][value=classify])"); assert f.count()==1
        f.locator("input[name=reason]").fill("sandbox dashboard refund")
        with ow.expect_navigation(): f.locator("button[type=submit]").click()
        o=Order.objects.get(number=n); b1=balance(o); left=ow.locator("form:has(input[name=action][value=classify])").count()
        check("5c classify adds the credit once",left==0 and b1.balance==0 and b1.paid==D("10.00"),f"{n} balance {b1.balance} paid {b1.paid}")
        # the rest, through the portal
        f=ow.locator("form:has(input[name=action][value=refund])").first; f.locator("input[name=amount]").fill("10,00"); 
        with ow.expect_navigation(): f.locator("button[type=submit]").click()
        o=show(n); check("5d the rest refunded in the portal",balance(o).paid==0,f"{n} {o.status}")
        f=ow.locator("form:has(input[name=action][value=clear])")
        if f.count():
            f.locator("input[name=reason]").fill("sandbox checked")
            with ow.expect_navigation(): f.locator("button[type=submit]").click()
        o.refresh_from_db(); print("   status",o.status,"review",o.needs_review)
    def counter_decline():
        till=b.login(staff.email,390); till.goto(BASE+"/portal/counter-sale/")
        oc=till.locator("input[name=other_customer]")
        if oc.count(): oc.check(force=True)
        till.locator("input[type=search][name=q]").first.fill(NAME); till.locator("#find-results .sa-chip",has_text=NAME).first.click()
        expect(till.locator("#ticket .sa-line",has_text=NAME)).to_be_visible(); till.locator(".sa-method label:has(input[value=paypal])").click(); till.locator("button.sa-complete").click()
        expect(till.locator(".sa-pp-qr svg")).to_be_visible(timeout=30000); n=re.search(r"NR-\d{4}-\d+",till.url).group(0)
        from urllib.parse import urlsplit
        l=urlsplit(till.locator(".sa-pp-link p").text_content().strip()); pg=b.ctx(390,locale="it-IT").new_page(); pg.goto(BASE+l.path+"?"+l.query)
        pid,a,rs=pay(pg,name="CCREJECT-REFUSED"); pg.wait_for_timeout(4000); print("   till says:",till.locator("#cp-status").inner_text()[:200].replace("\n"," / "))
        pid,msg,rs=pay(pg); expect(till.locator(".sa-pp-paid")).to_be_visible(timeout=30000); o=show(n)
        check("11g decline on the phone, then paid with the same QR",o.status=="delivered" and o.payments.count()==1,f"{n} {a} -> {msg}")
    for f in (counter_return,classify,counter_decline): run(f)
print("== disputes (simulated by PayPal)")
c0=Payment.objects.count()
for t in ("CUSTOMER.DISPUTE.CREATED","CUSTOMER.DISPUTE.RESOLVED","PAYMENT.CAPTURE.REVERSED","PAYMENT.CAPTURE.DENIED","PAYMENT.CAPTURE.PENDING"):
    r=call("POST","/v1/notifications/simulate-event",{"webhook_id":settings.PAYPAL_WEBHOOK_ID,"event_type":t}); print(t,r.get("ERR") or json.dumps(r.get("resource"))[:700])
time.sleep(30); print("processed",webhooks.process_due_events())
for e in PayPalWebhookEvent.objects.order_by("-pk")[:9]: print("  ",e.event_type,e.status,e.tries,e.error_text,e.resource_id)
check("9a simulated dispute/reversal events of unknown money write no row",Payment.objects.count()==c0)
