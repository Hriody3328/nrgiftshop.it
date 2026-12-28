import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
with B() as b:
    p,_=online("A")
    for w in (390,1280):
        pg,url,_u=customer_page(b,p,w); pg.goto(url); ready(pg); pg.wait_for_timeout(4000); pg.get_by_role("button",name="Accetta").first.click(); pg.wait_for_timeout(500)
        f=pg.locator("[data-pp-buttons] iframe").first
        with pg.context.expect_page(timeout=30000) as pop: f.element_handle().content_frame().locator("[data-funding-source=paypal]").first.click()
        w2=pop.value
        for _ in range(60):
            if "paypal.com" in w2.url and w2.locator("input[type=email], input[name=login_email]").count(): break
            pg.wait_for_timeout(500)
        t=w2.locator("body").inner_text()[:160].replace("\n"," / "); w2.screenshot(path=f".x/.tmp/sandbox/shots/popup-{w}.png")
        check(f"15 PayPal button opens the PayPal login at {w}px","sandbox.paypal.com" in w2.url and w2.locator("input[type=email], input[name=login_email]").count()>0,(w2.url.split("?")[0],t))
        w2.close(); pg.wait_for_timeout(2500); print("   after closing:",pg.locator("[data-pp-status]").inner_text()); pg.context.close()
User.objects.filter(email__in=[owner.email,staff.email]).update(is_active=False)
