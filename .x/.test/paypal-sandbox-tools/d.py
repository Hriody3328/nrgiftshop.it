import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
with B() as b:
    p,_=online("A"); n=p.order.number
    print(p.order.status,p.order.expires_at,timezone.now())
    pg,url=customer_page(b,p); print(pg.locator("main").inner_text()[:700]); pg.goto(url); print("----",pg.url,pg.locator("main").inner_text()[:500])
