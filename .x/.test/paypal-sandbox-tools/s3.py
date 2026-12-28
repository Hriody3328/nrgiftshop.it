import sys,re,traceback; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
from urllib.parse import urlsplit
def run(f):
    print("==",f.__name__,flush=True)
    try: f()
    except Exception as e: traceback.print_exc(limit=-4); check(f.__name__+" crashed",False,repr(e)[:200])
T=30000
with B() as b:
    till=b.login(staff.email,390)
    def sell():
        s0=stock(); till.goto(BASE+"/portal/counter-sale/")
        oc=till.locator("input[name=other_customer]")
        if oc.count(): oc.check(force=True)
        if not till.locator("#ticket .sa-line",has_text=NAME).count():
            till.locator("input[type=search][name=q]").first.fill(NAME); till.locator("#find-results .sa-chip",has_text=NAME).first.click()
        expect(till.locator("#ticket .sa-line",has_text=NAME)).to_be_visible()
        till.locator(".sa-method label:has(input[value=paypal])").click(); till.locator("button.sa-complete").click()
        expect(till.locator(".sa-pp-qr svg")).to_be_visible(timeout=T)
        n=re.search(r"NR-\d{4}-\d+",till.url).group(0); l=urlsplit(till.locator(".sa-pp-link p").text_content().strip())
        s1=stock(); assert s1==(s0[0],s0[1]+1),(s0,s1); print("  sale",n,"stock",s0,"->",s1)
        return n,BASE+l.path+"?"+l.query,s0
    def phone(link):
        pg=b.ctx(390,locale="it-IT",is_mobile=True,has_touch=True).new_page(); r=pg.goto(link); return pg,r.status
    paid={}
    def counter_paid():
        n,link,s0=sell(); pg,st=phone(link); txt=pg.locator("main").inner_text()
        check("11a phone page shows only logo, number, amount",st==200 and n in txt and "25.00" in txt and NAME not in pg.content() and "p=" not in pg.url)
        t0=time.time(); pid,msg,rs=pay(pg); expect(till.locator(".sa-pp-paid")).to_be_visible(timeout=T)
        o=show(n); paid["n"]=n; till.screenshot(path=".x/.tmp/sandbox/shots/till-paid.png")
        check("11b paid counter sale completes on the till",o.status=="delivered" and o.payments.count()==1 and stock()==(s0[0]-1,s0[1]),f"{n} {msg}")
        pg2,st2=phone(link); check("11c old QR is dead after payment",st2==404,st2)
    def counter_cancel():
        n,link,s0=sell(); pg,_=phone(link); ready(pg); pid=create(pg)
        till.locator("#cp-actions summary",has_text="Cancel sale").click(); till.locator("#cp-actions button",has_text="Yes, cancel the sale").click()
        expect(till.locator("#cp-status")).to_contain_text("Sale cancelled",timeout=T)
        approve(pid); msg,rs=onapprove(pg,pid); o=show(n); po=call("GET","/v2/checkout/orders/"+pid)
        check("11d cancel while the phone is paying: no money taken",o.status=="cancelled" and o.payments.count()==0 and stock()==s0 and po["status"]!="COMPLETED",f"{n} {msg} paypal={po['status']}")
    def counter_switch():
        n,link,s0=sell(); pg,_=phone(link); ready(pg); pid=create(pg)
        till.locator("#cp-actions summary",has_text="Pay another way").click(); till.locator("#cp-actions label",has_text="Cash").click(); till.locator("#cp-actions button",has_text="Complete sale").click()
        expect(till.locator(".sa-done-num")).to_have_text(n,timeout=T)
        approve(pid); msg,rs=onapprove(pg,pid); o=show(n); po=call("GET","/v2/checkout/orders/"+pid)
        check("11e switch to cash: the phone cannot pay too",o.status=="delivered" and [p.method for p in o.payments.all()]==["cash"] and po["status"]!="COMPLETED",f"{n} {msg}")
    def counter_check_button():
        n,link,s0=sell(); pg,_=phone(link); ready(pg); pid=create(pg); approve(pid); pg.context.close()
        till.locator("#cp-actions button, button",has_text="Check payment").first.click()
        expect(till.locator(".sa-pp-paid")).to_be_visible(timeout=60000); o=show(n)
        check("11f phone died after approval: Check payment captures",o.status=="delivered" and o.payments.count()==1,n)
    def counter_decline():
        n,link,s0=sell(); pg,_=phone(link); pid,msg,rs=pay(pg,name="CCREJECT-REFUSED"); a=msg
        pid,msg,rs=pay(pg); expect(till.locator(".sa-pp-paid")).to_be_visible(timeout=T); o=show(n)
        check("11g decline on the phone, then paid with the same QR",o.status=="delivered" and o.payments.count()==1,f"{n} {a} -> {msg}")
    def counter_expire():
        n,link,s0=sell(); pg,_=phone(link); ready(pg); pid=create(pg)
        open(".x/.tmp/sandbox/expiry.txt","w").write(json.dumps([n,pid,s0])); print("  left to expire for real:",n)
        pg.context.storage_state(path=".x/.tmp/sandbox/phone_state.json")
    for f in (counter_paid,counter_cancel,counter_switch,counter_check_button,counter_decline,counter_expire): run(f)
