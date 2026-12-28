import sys,traceback; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
def run(f):
    print("==",f.__name__,flush=True)
    try: f()
    except Exception as e: traceback.print_exc(limit=-4); check(f.__name__+" crashed",False,repr(e)[:200])
with B() as b:
    def deposit_then_balance():
        p,u=online("B",qty=2,cust=True); n=p.order.number
        pg=b.ctx(390,locale="it-IT").new_page()
        # log the customer in (the order belongs to the account)
        u.set_password(PW); u.save()
        pg.goto(BASE+"/accounts/login/"); pg.fill("input[name=login]",u.email); pg.fill("input[name=password]",PW)
        with pg.expect_navigation(): pg.locator("form:has(input[name=password]) button[type=submit]").first.click()
        with override("it"): d=reverse("storefront:checkout_done",args=[n]); bal=reverse("storefront:order_pay",args=[n])
        print(pg.goto(BASE+d).status)
        pid,msg,rs=pay(pg); print(repr(msg)); o=show(n)
        check("2a deposit: order stays New, partly paid",o.status=="new" and 0<balance(o).paid<o.total,f"{n} paid {balance(o).paid}")
        lifecycle.confirm_b(o,actor=owner); lifecycle.ready(o,actor=owner)
        print(pg.goto(BASE+bal).status); pid,msg,rs=pay(pg); print(repr(msg)); o=show(n)
        check("2b balance paid after staff confirm",balance(o).balance==0 and o.payments.count()==2,n)
    def decline_then_ok():
        p,_=online("A"); n=p.order.number; pg,url,_u=customer_page(b,p); pg.goto(url)
        pid,msg,rs=pay(pg,name="CCREJECT-REFUSED"); print(pid,repr(msg),"restart",rs); pg.screenshot(path=".x/.tmp/sandbox/shots/decline.png"); o=show(n)
        print("   paypal:",json.dumps(call("GET","/v2/checkout/orders/"+pid))[:900])
        check("4a decline: message + restart, no money row",o.payments.count()==0 and rs==1 and "rifiutat" in msg,msg)
        pid,msg,rs=pay(pg); print(repr(msg)); o=show(n)
        check("4b pays after the decline, one row",o.status=="confirmed" and o.payments.count()==1,n)
    def tamper():
        p,_=online("A"); n=p.order.number; pg,url,_u=customer_page(b,p); pg.goto(url); ready(pg)
        js="""async(b)=>{const d=document.querySelector('[data-paypal]').dataset;const r=await fetch(d.createUrl,{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':d.csrf},body:JSON.stringify(b)});return [r.status,(await r.text()).slice(0,80)]}"""
        r1=pg.evaluate(js,{"order_number":n,"purpose":"full","amount":"0.01"}); r2=pg.evaluate(js,{"order_number":n,"purpose":"balance"})
        pid=create(pg); amt=call("GET","/v2/checkout/orders/"+pid)["purchase_units"][0]["amount"]
        r3=pg.evaluate("""async(id)=>{const d=document.querySelector('[data-paypal]').dataset;const r=await fetch(d.captureUrl.replace('__id__',id),{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':d.csrf},body:'{}'});return [r.status,(await r.text()).slice(0,80)]}""",pid)
        o=show(n); check("7 tampering refused, server amount kept",r1[0]==400 and r2[0]==409 and amt["value"]=="25.00" and r3[0]>=400 and o.payments.count()==0,(r1,r2,r3,amt))
    for f in (deposit_then_balance,decline_then_ok,tamper): run(f)
    # closed browser: approved, never reported back
    p,_=online("A"); pg,url,_u=customer_page(b,p); pg.goto(url); ready(pg); pid=create(pg); approve(pid); pg.context.close()
    open(".x/.tmp/sandbox/closed.txt","w").write(p.order.number); print("closed tab order",p.order.number)
