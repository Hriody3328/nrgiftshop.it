import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
r=call("GET","/v1/notifications/webhooks-events?page_size=20")
print(r.get("ERR",""))
for e in r.get("events",[]): print(e["create_time"],e["event_type"],e["id"],[(t["status"],t.get("http_status")) for t in e.get("transmissions",[])],e["resource"].get("id"))
print("db",[(e.event_type,e.status,e.tries,e.error_text) for e in PayPalWebhookEvent.objects.all()])
