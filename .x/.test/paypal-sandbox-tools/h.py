"""Sandbox harness: real pages + our real paypal.js + real PayPal sandbox. Only the popup login is
replaced: the order is approved with PayPal's public test card through the sandbox API."""
import os, sys, json, uuid, time, itertools
sys.path.insert(0, os.getcwd())
os.environ["DJANGO_SETTINGS_MODULE"]="config.settings.dev"
os.environ["DJANGO_ALLOW_ASYNC_UNSAFE"]="true"
os.environ["EMAIL_HOST"]=""
import django; django.setup()
import logging; logging.disable(logging.INFO)
from decimal import Decimal as D
from django.conf import settings
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import override
from apps.accounts import services as acc
from apps.accounts.models import User, Role
from apps.catalogue.models import Category
from apps.catalogue.services import products
from apps.orders.models import Order, Payment, OrderEvent
from apps.orders.selectors import balance
from apps.orders.services import lifecycle
from apps.orders.tests import svc
from apps.payments.models import PaymentAttempt, RefundAttempt, PayPalWebhookEvent
from apps.payments.services import reconcile, webhooks, sweep, refunds
from apps.stock.models import VariantStock
from integrations.paypal.client import HttpPayPalClient
from playwright.sync_api import sync_playwright, expect
assert settings.PAYPAL_MODE=="sandbox"
BASE="http://localhost:8010"
svc._n=itertools.count(int(uuid.uuid4().int%10**9))
api=HttpPayPalClient(); assert api.mode=="sandbox"
PW="Pp-"+uuid.uuid4().hex
def user(email,maker,**k):
    u=User.objects.filter(email=email).first()
    if u is None: u=maker(email,PW,language="en",**k)
    u.set_password(PW); u.is_active=True; u.save(); return u
owner=user("pp-sandbox-owner@example.test",acc.create_owner,full_name="PP Sandbox Owner",force=True)
staff=user("pp-sandbox-staff@example.test",acc.create_staff,full_name="PP Sandbox Staff")
NAME="PP Sandbox Vaso"
from apps.catalogue.models import Variant
v=Variant.objects.filter(product__name_it=NAME).first()
if v is None:
    v=products.create_product(actor=owner,category=Category.objects.order_by("id").first(),name_it=NAME,price=D("25.00")).variants.get()
    svc.stock_up(owner,v,300)
def call(m,p,b=None,rid=None):
    try: return api._call(m,p,body=json.dumps(b).encode() if b is not None else None,request_id=(rid or str(uuid.uuid4())) if m=="POST" else None)
    except Exception as e: return {"ERR":str(e)}
def approve(pid,name="Test Sandbox",number="4111111111111111",**card):
    return call("POST",f"/v2/checkout/orders/{pid}/confirm-payment-source",{"payment_source":{"card":{"number":number,"expiry":"2030-12","security_code":"123","name":name,"billing_address":{"address_line_1":"Via Test 1","admin_area_2":"Firenze","postal_code":"50100","country_code":"IT"},**card}}})
def patch(route):
    r=route.fetch(); t=r.text(); assert t.count(".Buttons({")==1
    route.fulfill(response=r,body=t.replace(".Buttons({",".Buttons(window.__cfg = {"))
class B:
    def __enter__(s):
        s.p=sync_playwright().start(); s.b=s.p.chromium.launch(); return s
    def __exit__(s,*a): s.b.close(); s.p.stop()
    def ctx(s,w=390,**k):
        c=s.b.new_context(viewport={"width":w,"height":844},**k); c.set_default_timeout(45000); c.route("**/storefront/js/paypal.js*",patch); return c
    def login(s,email,w=1280):
        pg=s.ctx(w).new_page(); pg.goto(BASE+"/accounts/login/"); pg.fill("input[name=login]",email); pg.fill("input[name=password]",PW)
        with pg.expect_navigation(): pg.locator("form button[type=submit]").first.click()
        assert "/login" not in pg.url,pg.url; return pg
def until(pg,js,arg=None,secs=60):
    for _ in range(secs*4):
        if pg.evaluate(js,arg): return
        pg.wait_for_timeout(250)
    raise AssertionError("waited too long: "+js+" | status="+(pg.locator("[data-pp-status]").inner_text() if pg.locator("[data-pp-status]").count() else "none"))
def ready(pg):
    until(pg,"()=>!!window.__cfg"); pg.locator("[data-pp-buttons] iframe").first.wait_for(state="attached")
def create(pg): return pg.evaluate("()=>window.__cfg.createOrder()")
def onapprove(pg,pid):
    pg.evaluate("(id)=>{window.__rs=0; window.__cfg.onApprove({orderID:id},{restart(){window.__rs=1}})}",pid)
    w=pg.locator("[data-paypal]").get_attribute("data-msg-verifying")
    until(pg,"(w)=>{const e=document.querySelector('[data-pp-status]');return !!e&&!!e.textContent&&e.textContent!==w}",w)
    return pg.locator("[data-pp-status]").inner_text(), pg.evaluate("window.__rs")
def pay(pg,**card):
    ready(pg); pid=create(pg); a=approve(pid,**card)
    if "ERR" in a: print("   approve:",a["ERR"][:200])
    msg,rs=onapprove(pg,pid); return pid,msg,rs
def show(n):
    o=Order.objects.get(number=n); b=balance(o)
    print(f"   {n} status={o.status} total={o.total} paid={b.paid} balance={b.balance} review={o.needs_review}")
    for p in o.payments.order_by("pk"): print("    row",p.kind,p.method,p.amount,"fee",p.paypal_fee,"net",p.paypal_net,p.paypal_capture_id or p.paypal_refund_id)
    print("    attempts",[(a.seq,a.purpose,str(a.amount),a.status,a.status_reason,a.last_paypal_status) for a in o.payment_attempts.all()] if hasattr(o,"payment_attempts") else [(a.seq,a.purpose,str(a.amount),a.status,a.status_reason) for a in PaymentAttempt.objects.filter(order=o)])
    return o
def check(name,ok,info=""):
    line=("PASS " if ok else "FAIL ")+name+(" | "+str(info) if info!="" else ""); print(line,flush=True)
    open(".x/.tmp/sandbox/results.txt","a",encoding="utf-8").write(time.strftime("%H:%M ")+line+"\n")
def stock(): s=VariantStock.objects.get(variant=v); return s.on_hand,s.reserved
def online(option="A",delivery="pickup",qty=1,cust=False):
    from apps.core.models import RateBucket
    u=svc.make_customer(verified=True) if cust else None
    k=uuid.uuid4().hex
    p=svc.place((v,qty),option=option,delivery=delivery,user=u,ip="ip-"+k,session="s-"+k,email=f"pp-{k[:8]}@example.test")
    return p,u
def customer_page(b,placed,w=390):
    n=placed.order.number; pg=b.ctx(w,locale="it-IT").new_page()
    with override("it"): o=reverse("storefront:order",args=[n]); pay_=reverse("storefront:order_pay",args=[n])
    r=pg.goto(BASE+o+"?t="+placed.raw_token); assert r.status==200,r.status
    with override("it"): done=reverse("storefront:checkout_done",args=[n])
    return pg,BASE+done,BASE+pay_
