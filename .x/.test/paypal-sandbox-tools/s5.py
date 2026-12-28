import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
n,cap,rid=json.load(open(".x/.tmp/sandbox/dash.txt")); o=show(n)
print("events",list(OrderEvent.objects.filter(order=o).order_by("pk").values_list("type","data") if hasattr(OrderEvent,"data") else OrderEvent.objects.filter(order=o).values_list("type",flat=True)))
check("5b refund made outside the portal: one row, flagged",o.payments.filter(paypal_refund_id=rid).count()==1 and o.needs_review,n)
dup=[c for c in Payment.objects.exclude(paypal_capture_id=None).filter(kind="payment").values_list("paypal_capture_id",flat=True)]
check("6a no capture is recorded twice",len(dup)==len(set(dup)),len(dup))
ev=PayPalWebhookEvent.objects.get(resource_id="8LT68954DJ4599546"); c0=Payment.objects.count()
r=call("POST",f"/v1/notifications/webhooks-events/{ev.event_id}/resend",{}); print("resend",r.get("ERR") or r.get("id"))
time.sleep(25); webhooks.process_due_events(); ev.refresh_from_db()
import subprocess
hits=[l for l in open(".x/.tmp/sandbox/server8010.log",encoding="utf-8",errors="replace") if "POST /payments/paypal/webhook/" in l][-3:]; print("".join(hits))
check("6b resent webhook changes nothing","ERR" not in r and Payment.objects.count()==c0 and PayPalWebhookEvent.objects.filter(event_id=ev.event_id).count()==1,(ev.status,ev.tries))
n=open(".x/.tmp/sandbox/closed.txt").read(); print({k:x for k,x in reconcile.run_reconcile().items() if x}); o=show(n)
check("3 browser closed after approval: reconcile captures",o.status=="confirmed" and o.payments.count()==1,n)
