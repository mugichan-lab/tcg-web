"""クラウド（GitHubのサーバー）から相場サイトを開けるか試す。"""
import json, time
from playwright.sync_api import sync_playwright

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/131.0.0.0 Safari/537.36")
SITES = [
    ("スニダン", "https://snkrdunk.com/search?keywords=30th%20CELEBRATION", 'a[href*="/apparels/"]'),
    ("スニダン商品", "https://snkrdunk.com/apparels/881421", "body"),
    ("Yahoo!フリマ", "https://paypayfleamarket.yahoo.co.jp/search/30th%20CELEBRATION%20BOX?sold=1&sort=openTime&order=desc", 'a[href*="/item/"]'),
    ("ポケカチャート", "https://pokeca-chart.com/box/", 'a[href^="/box/"] h3'),
    ("pokeso", "https://pokeso.jp/products/4521329462424", 'text=買取率'),
    ("BOX買取比較", "https://pokeca-box-hikaku.com/onepiece", "body"),
    ("ワンピカ相場", "https://mugichan-lab.github.io/onepi-chart/data/pub/index.json", "body"),
]
out = []
with sync_playwright() as p:
    b = p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled"])
    ctx = b.new_context(user_agent=UA, locale="ja-JP")
    for name, url, sel in SITES:
        page = ctx.new_page()
        r = {"site": name, "url": url}
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=40000)
            r["status"] = resp.status if resp else None
            try:
                page.wait_for_selector(sel, timeout=20000)
                r["found"] = True
            except Exception:
                r["found"] = False
            r["title"] = page.title()[:80]
            txt = page.inner_text("body")[:300].replace("\n", " ")
            r["text"] = txt
            if "/item/" in sel or "/apparels/" in sel:
                r["links"] = page.eval_on_selector_all(sel, "e => e.length")
        except Exception as e:
            r["error"] = str(e)[:200]
        out.append(r)
        page.close()
        time.sleep(2)
    b.close()
json.dump(out, open("probe/result.json", "w"), ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1))
