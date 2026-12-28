import sys,re,traceback; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
from urllib.parse import urlsplit
def run(f):
    print("==",f.__name__,flush=True)
    try: f()
    except Exception as e: traceback.print_exc(limit=-4); check(f.__name__+" crashed",False,repr(e)[:300])
def closed_tab():
    n=open(".x/.tmp/sandbox/closed.txt").read(); show(n); print("  reconcile",{k:x for k,x in reconcile.run_reconcile().items() if x}); o=show(n)
    check("3 browser closed after approval: reconcile captures",o.status=="confirmed" and o.payments.count()==1,n)
def hooks():
    before=Payment.objects.count(); print("  processed",webhooks.process_due_events())
    for e in PayPalWebhookEvent.objects.order_by("pk"): print("   ",e.event_type,e.status,e.tries,e.error_text,e.resource_id)
    check("6a webhook events of recorded captures write no second row",Payment.objects.count()==before,PayPalWebhookEvent.objects.count())
with B() as b:
    ow=b.login(owner.email)
    def money(n):
        ow.goto(BASE+f"/portal/payments/orders/{n}/")
        if "reauth" in ow.url: 
            ow.fill("input[name=password]",PW)
            with ow.expect_navigation(): ow.locator("form:has(input[name=password]) button[type=submit]").first.click()
        assert "/payments/orders/" in ow.url,ow.url
    def refund_form(n,amount,reason=None):
        money(n); f=ow.locator("form:has(input[name=action][value=refund])").first
        print("   options",f.locator("select[name=reason] option").all_inner_texts())
        f.locator("input[name=amount]").fill(amount)
        if reason: f.locator("select[name=reason]").select_option(reason)
        with ow.expect_navigation(): f.locator("button[type=submit]").click()
        print("   page:",[x.strip() for x in ow.locator(".p-toast, .p-msg, [role=status], .toast").all_inner_texts()][:3])
    def portal_refund():
        p,_=online("A"); n=p.order.number; pg,url,_u=customer_page(b,p); pg.goto(url); pay(pg)
        o=Order.objects.get(number=n); lifecycle.start_cancel(o,actor=owner,reason="sandbox test"); refund_form(n,"10,00"); o=show(n)
        ra=RefundAttempt.objects.filter(order=o).last(); print("   ",ra.status,ra.error_text)
        r=call("GET","/v2/payments/refunds/"+(ra.paypal_refund_id or "x")); print("   PayPal refund:",json.dumps({k:r.get(k) for k in("status","amount","custom_id","note_to_payer","links","ERR")}))
        check("5a partial portal refund",balance(o).paid==D("15.00") and ra.status=="completed",n)
        check("A7 refund echoes custom_id",r.get("custom_id")==str(ra.request_id),r.get("custom_id"))
        cap=o.payments.get(kind="payment").paypal_capture_id
        rid=str(uuid.uuid4()); body={"amount":{"value":"5.00","currency_code":"EUR"}}
        r1=call("POST",f"/v2/payments/captures/{cap}/refund",body,rid); r2=call("POST",f"/v2/payments/captures/{cap}/refund",body,rid)
        check("A8 same request id gives the same refund",r1.get("id") and r1.get("id")==r2.get("id"),(r1.get("id"),r2.get("id"),r1.get("ERR"),r2.get("ERR")))
        r3=call("POST",f"/v2/payments/captures/{cap}/refund",{"amount":{"value":"99.00","currency_code":"EUR"}}); print("   over-refund:",r3)
        open(".x/.tmp/sandbox/dash.txt","w").write(json.dumps([n,cap,r1.get("id")]))
        json.dump(r,open(".x/.tmp/sandbox/refund.json","w"))
    def counter_refund():
        n=Order.objects.filter(channel="store",payment_option="A",status="delivered",payments__method="paypal",payments__kind="payment").order_by("-pk").first().number
        s0=stock(); lines=None; money(n); f=ow.locator("form:has(input[name=action][value=refund])")
        print("   refund forms",f.count(), ow.locator(".pm-s-refund").inner_text()[:400]); print("  ",n)
    def collect():
        p,_=online("C","pickup",cust=True); n=p.order.number; o=lifecycle.confirm_c(p.order,actor=owner); lifecycle.ready(o,actor=owner)
        st=b.login(staff.email,390); st.goto(BASE+f"/portal/payments/orders/{n}/collect/"); st.locator("form button",has_text="Show QR").click(); expect(st.locator("#pay-qr svg")).to_be_visible()
        l=urlsplit(st.locator(".pm-link").text_content().strip()); link=BASE+l.path+"?"+l.query
        pg=b.ctx(390,locale="it-IT").new_page(); r=pg.goto(link); assert r.status==200,r.status
        pid,msg,rs=pay(pg); t=time.time(); expect(st.locator(".pm-paid")).to_be_visible(timeout=15000); dt=round(time.time()-t,1); o=show(n)
        pg3=b.ctx().new_page(); r3=pg3.goto(link)
        check("8 QR balance at pickup, staff screen turns Paid",balance(o).balance==0 and o.payments.count()==1 and r3.status==404,f"{n} {dt}s {msg} again={r3.status}")
    for f in (closed_tab,portal_refund,counter_refund,collect,hooks): run(f)
