import sys; sys.path.insert(0,".x/.tmp/sandbox")
from h import *
HIT="""()=>{const c=[...document.querySelectorAll('button')].filter(e=>/^(Rifiuta|Accetta|Reject|Accept)$/.test(e.innerText.trim())&&e.offsetParent);const bar=c[0].closest('[class*=cookie],[id*=cookie]')||c[0].parentElement.parentElement;const r=bar.getBoundingClientRect();let bad=0,n=0;for(let y=r.top+6;y<Math.min(r.bottom,innerHeight)-6;y+=8)for(let x=r.left+8;x<r.right-8;x+=12){n++;const e=document.elementFromPoint(x,y);if(!bar.contains(e))bad++}return [n,bad]}"""
with B() as b:
    p,_=online("A")
    for w in (360,390,768,1280):
        pg,url,_u=customer_page(b,p,w); pg.goto(url); ready(pg); pg.wait_for_timeout(4000)
        worst=0
        for y in range(0,1400,60):
            pg.evaluate("(y)=>scrollTo(0,y)",y); n,bad=pg.evaluate(HIT); worst=max(worst,bad)
        pg.locator("[data-paypal]").scroll_into_view_if_needed(); pg.screenshot(path=f".x/.tmp/sandbox/shots/cookie-{w}.png")
        check(f"14 cookie notice is never covered by PayPal at {w}px",worst==0,(n,worst))
        pg.get_by_role("button",name="Accetta").first.click(); pg.wait_for_timeout(500)
        f=pg.locator("[data-pp-buttons] iframe").first
        with pg.context.expect_page(timeout=30000) as pop: f.element_handle().content_frame().locator("[data-funding-source=paypal]").first.click()
        w2=pop.value; w2.wait_for_load_state(); check(f"15 PayPal button opens PayPal at {w}px","sandbox.paypal.com" in w2.url,w2.url.split("?")[0])
        pg.context.close()
