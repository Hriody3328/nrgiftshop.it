import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
with B() as b:
    p,_=online("A"); n=p.order.number; print(n)
    pg,url,_u=customer_page(b,p); r=pg.goto(url); print("pay page",r.status)
    pid,msg,rs=pay(pg); print(pid,repr(msg),rs); pg.screenshot(path=".x/.tmp/sandbox/shots/s1.png",full_page=True)
    o=show(n); check("1 online full payment confirms the order",o.status=="confirmed" and balance(o).balance==0 and o.payments.count()==1,n)
