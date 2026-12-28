import json,re
from pathlib import Path
from django.conf import settings
from integrations.paypal.client import HttpPayPalClient
c=HttpPayPalClient(); assert c.mode=="sandbox"
base=re.findall(r"https://[a-z0-9-]+\.trycloudflare\.com",Path(".x/.tmp/sandbox/tunnel.log").read_text())[-1]
url=base+"/payments/paypal/webhook/"
d=c._send("PATCH","/v1/notifications/webhooks/"+settings.PAYPAL_WEBHOOK_ID,headers={"Authorization":"Bearer "+c._token(),"Content-Type":"application/json"},data=json.dumps([{"op":"replace","path":"/url","value":url}]),timeout=(5,20))
print("url now",d.get("url"))
from datetime import timedelta
from django.utils import timezone
ev=c._call("GET","/v1/notifications/webhooks-events?page_size=5")
print("recent events",[(e["event_type"],e["id"]) for e in ev.get("events",[])])
