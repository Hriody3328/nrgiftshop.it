import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
from urllib.parse import urlsplit
n,pid,s0=json.load(open(".x/.tmp/sandbox/expiry.txt")); o=show(n)
wait=(o.expires_at-timezone.now()).total_seconds(); print("seconds left",round(wait),"stock",stock())
if wait>0: time.sleep(min(wait+5,520))
o.refresh_from_db(); assert o.expires_at<timezone.now(),"not over yet"
reserved=stock()[1]
with B() as b:
    c=b.ctx(390,storage_state=".x/.tmp/sandbox/phone_state.json",locale="it-IT"); pg=c.new_page()
    st=b.login(staff.email,390); st.goto(BASE+f"/portal/counter-sale/paypal/{n}/"); print("till:",st.locator("#cp-status").inner_text()[:150].replace("\n"," / "))
    with override("it"): u=reverse("storefront:order_pay",args=[n])
    r=pg.goto(BASE+u); print("phone page",r.status,pg.locator("main").inner_text()[:200].replace("\n"," / "),"buttons",pg.locator("[data-paypal]").count())
    a=approve(pid)
    tok=[x["value"] for x in c.cookies() if x["name"]=="csrftoken"]
    rr=c.request.post(BASE+f"/payments/paypal/attempts/{pid}/capture/",data="{}",headers={"Content-Type":"application/json","X-CSRFToken":tok[0] if tok else "","Referer":BASE+"/"})
    print("late capture",rr.status,rr.text()[:100])
    import subprocess
    print(subprocess.run([sys.executable,"manage.py","shop_tick"],capture_output=True,text=True,env={**os.environ}).stdout[-900:])
    o=show(n); po=call("GET","/v2/checkout/orders/"+pid)["status"]
    st.wait_for_timeout(4000); st.reload(); print("till after:",st.locator("#cp-status").inner_text()[:150].replace("\n"," / "))
    check("11i 15 min over: phone refused, stock free, no money",o.status=="expired" and o.payments.count()==0 and rr.status>=400 and po!="COMPLETED" and pg.locator("[data-paypal]").count()==0,f"{n} paypal={po} reserved {reserved}->{stock()[1]}")
