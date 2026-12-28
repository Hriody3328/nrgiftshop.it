import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
from collections import Counter
from django.apps import apps
M=next(m for m in apps.get_models() if m.__name__=="NotificationOutbox")
for n in ("NR-2026-000049","NR-2026-000050","NR-2026-000054","NR-2026-000060","NR-2026-000057","NR-2026-000053"):
    print(n,dict(Counter((r.template,r.channel,r.status) for r in M.objects.order_by("-pk")[:600] if n in json.dumps(r.context,default=str))))
import requests
def mock(path,code,body=None):
    r=requests.post(api.base_url+path,headers={"Authorization":"Bearer "+api._token(),"Content-Type":"application/json","PayPal-Request-Id":str(uuid.uuid4()),"PayPal-Mock-Response":json.dumps({"mock_application_codes":code})},data=json.dumps(body or {}),timeout=30)
    from integrations.paypal.client import error_from_response
    j=r.json(); e=error_from_response(r.status_code,j) if r.status_code>=400 else None
    print(code,r.status_code,(j.get("details") or [{}])[0].get("issue"),"->",type(e).__name__)
    return type(e).__name__
o=call("POST","/v2/checkout/orders",{"intent":"CAPTURE","purchase_units":[{"amount":{"currency_code":"EUR","value":"1.00"}}]})["id"]; approve(o)
res={c:mock(f"/v2/checkout/orders/{o}/capture",c) for c in ("INSTRUMENT_DECLINED","TRANSACTION_REFUSED","PAYER_ACTION_REQUIRED","ORDER_NOT_APPROVED","ORDER_ALREADY_CAPTURED","INTERNAL_SERVER_ERROR")}
check("4c PayPal's own mock errors map to our answers",res["INSTRUMENT_DECLINED"]=="Declined" and res["ORDER_NOT_APPROVED"]=="NotApproved" and res["ORDER_ALREADY_CAPTURED"]=="AlreadyCaptured",res)
print("final state: double captures",Payment.objects.filter(kind="payment",method="paypal").count(),"flagged",list(Order.objects.filter(needs_review=True).values_list("number",flat=True)))
s=sweep.run_sweep(); print("sweep",s)
print(subprocess_out:=os.popen(".venv\\Scripts\\python manage.py paypal_check").read()[-120:])
User.objects.filter(email__in=[owner.email,staff.email]).update(is_active=False); print("test users off")
