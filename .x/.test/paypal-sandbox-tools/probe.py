import json,uuid
from integrations.paypal.client import HttpPayPalClient
c=HttpPayPalClient(); assert c.mode=="sandbox"
def call(m,p,b=None):
    try: return c._call(m,p,body=json.dumps(b).encode() if b is not None else None,request_id=str(uuid.uuid4()) if m=="POST" else None)
    except Exception as e: return {"ERR":str(e)}
o=call("POST","/v2/checkout/orders",{"intent":"CAPTURE","purchase_units":[{"amount":{"currency_code":"EUR","value":"1.00"}}]})
print(o.get("id"),o.get("status"),o.get("ERR"))
r=call("POST",f"/v2/checkout/orders/{o['id']}/confirm-payment-source",{"payment_source":{"card":{"number":"4111111111111111","expiry":"2030-12","security_code":"123","name":"Test Sandbox","billing_address":{"address_line_1":"Via Test 1","admin_area_2":"Firenze","postal_code":"50100","country_code":"IT"}}}})
print(json.dumps(r)[:900])
if "ERR" not in r:
    print(json.dumps(call("POST",f"/v2/checkout/orders/{o['id']}/capture",{}))[:1800])
