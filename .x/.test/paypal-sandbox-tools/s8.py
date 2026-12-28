import sys,re,traceback; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
def run(f):
    print("==",f.__name__,flush=True)
    try: f()
    except Exception as e: traceback.print_exc(limit=-4); check(f.__name__+" crashed",False,repr(e)[:300])
with B() as b:
    def double():
        p,_=online("A"); n=p.order.number; pg,url,_u=customer_page(b,p); pg.goto(url); ready(pg); pid=create(pg); approve(pid)
        r=pg.evaluate("""async(id)=>{const d=document.querySelector('[data-paypal]').dataset;const f=()=>fetch(d.captureUrl.replace('__id__',id),{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':d.csrf},body:'{}'}).then(async r=>[r.status,(await r.text()).slice(0,90)]);return Promise.all([f(),f(),f()])}""",pid)
        print("  ",r); time.sleep(3); o=show(n); cs=call("GET","/v2/checkout/orders/"+pid)["purchase_units"][0]["payments"]["captures"]
        check("12a three captures at once: money taken and booked once",len(cs)==1 and o.payments.count()==1 and o.status=="confirmed",n)
    def two_tabs():
        p,_=online("A"); n=p.order.number; pg,url,_u=customer_page(b,p); pg.goto(url); ready(pg); p1=create(pg)
        pg2=pg.context.new_page(); pg2.goto(url); ready(pg2); p2=create(pg2); print("  ",p1,p2)
        approve(p1); approve(p2) if p2!=p1 else None
        m1=onapprove(pg,p1); m2=onapprove(pg2,p2) if pg2.locator("[data-paypal]").count() else None; print("  ",m1,m2); o=show(n)
        check("12b two tabs: paid once only",o.payments.count()==1 and balance(o).paid==D("25.00"),n)
    def english():
        p,_=online("A"); pg,url,_u=customer_page(b,p); en=url
        with override("en"): en=BASE+reverse("storefront:checkout_done",args=[p.order.number])
        pg.goto(en); ready(pg); pid,msg,rs=pay(pg); check("1b English page pays (en-US locale accepted)",Order.objects.get(pk=p.order.pk).status=="confirmed",msg)
    def buttons():
        p,_=online("A")
        for w in (360,768,1280):
            pg,url,_u=customer_page(b,p,w); errs=[]; pg.on("console",lambda m:errs.append(m.text[:160]) if m.type=="error" else None); pg.goto(url); ready(pg); pg.wait_for_timeout(5000)
            ov=pg.evaluate("document.documentElement.scrollWidth-innerWidth"); print("  ",w,"overflow",ov,"errors",errs[:4]); pg.locator("[data-paypal]").screenshot(path=f".x/.tmp/sandbox/shots/buttons-{w}.png")
            check(f"13 real PayPal buttons at {w}px",ov<=0 and not errs,errs[:2]); 
            # one session token link each time
            pg.context.close()
    for f in (double,two_tabs,english,buttons): run(f)
from apps.core.models import *
import apps.core.models as cm
M=[m for m in django.apps.apps.get_models() if "outbox" in m.__name__.lower()]
for m in M:
    print(m.__name__,[f.name for f in m._meta.fields])
    for r in m.objects.order_by("-pk")[:400]:
        t=str(getattr(r,"subject",""))
        if "NR-2026-000049" in t or "NR-2026-000050" in t or "NR-2026-000054" in t or "NR-2026-000060" in t: print("  mail:",t)
