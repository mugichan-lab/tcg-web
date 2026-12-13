"""
みんなの相場表を作るクラウドの自動ジョブ（GitHub Actions から2時間ごとに動く）。

  1. Supabase の窓口（market-job）から、みんなの在庫に出てくる商品の「探すのに必要な情報」をもらう
  2. アプリと同じ相場取得の部品（pricing.py など）をクラウドから読み込んで、相場を取る
  3. 結果を「みんなの相場表」（tcg_market）に入れる → アプリは開いたときにそれを読むだけ

本人確認は GitHub が発行する署名つきの身分証（OIDC）で行うので、秘密の鍵はどこにも置いていない。
このページの記録（ログ）は誰でも見られるので、商品名などは出さず、件数だけを出す。
"""
import json
import os
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone

SUPABASE_URL = "https://oywznddjjehwzfckljsy.supabase.co"
PUBLIC_KEY = "sb_publishable_unGk5t2hIKKnnFkd4Okp7w_6MghP4py"  # アプリにも入っている公開用の鍵
APP_FILES = ["db.py", "sync.py", "scrapers.py", "pricing.py", "ai.py", "onepi.py", "boxhikaku.py", "market.py"]
FRESH_MINUTES = 100  # これより新しい相場は取り直さない
MAX_ITEMS = int(os.environ.get("MAX_ITEMS", "400"))


def http(method, url, body=None, headers=None, timeout=60):
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json",
                                                                        **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def github_token():
    url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=tcg-market"
    res = http("GET", url, headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]})
    return res["value"]


def market_api(op, body=None):
    return http("POST" if body is not None else "GET", f"{SUPABASE_URL}/functions/v1/market-job?op={op}", body,
                headers={"Authorization": "Bearer " + github_token()}, timeout=120)


def load_app_code(folder):
    names = ",".join(APP_FILES)
    rows = http("GET", f"{SUPABASE_URL}/rest/v1/tcg_app_files?select=name,content&name=in.({names})",
                headers={"apikey": PUBLIC_KEY})
    for r in rows:
        with open(os.path.join(folder, r["name"]), "w", encoding="utf-8") as f:
            f.write(r["content"])
    missing = set(APP_FILES) - {r["name"] for r in rows}
    if missing:
        raise SystemExit(f"部品が足りません: {sorted(missing)}")
    sys.path.insert(0, folder)


def main():
    t0 = time.time()
    work = tempfile.mkdtemp()
    load_app_code(work)
    os.chdir(work)
    import db  # noqa: E402
    import market  # noqa: E402
    import pricing  # noqa: E402

    got = market_api("items")
    specs = {}
    for it in got["items"]:
        specs.setdefault(market.spec_key(it), market.spec_of(it))
    now = datetime.now(timezone.utc)
    todo = []
    for key, spec in specs.items():
        last = got["market"].get(key)
        if last:
            t = datetime.fromisoformat(last.replace("Z", "+00:00"))
            if now - t < timedelta(minutes=FRESH_MINUTES):
                continue
        todo.append((key, spec))
    todo.sort(key=lambda ks: got["market"].get(ks[0]) or "")  # いちばん古いものから
    todo = todo[:MAX_ITEMS]
    print(f"在庫 {len(got['items'])}件 → 商品 {len(specs)}種類、今回取るもの {len(todo)}種類")
    if not todo:
        return

    db.init_db()
    db.save_settings({"ai_for_prices": False})
    counts = {"warn": 0, "saved": 0, "empty": 0}

    def quiet(msg):  # ログは誰でも見られるので、商品名は出さない
        if "⚠" in msg or "💥" in msg:
            counts["warn"] += 1

    BATCH = 15  # 15種類ごとに相場表へ入れる（途中で止まっても、そこまでの分は残る）
    for b in range(0, len(todo), BATCH):
        ids = {}
        for key, spec in todo[b:b + BATCH]:
            fields = {k: spec.get(k, "") for k in market.SPEC_FIELDS}
            fields.update(status="保有中", quantity=1, purchase_price=spec.get("buy") or 0,
                          memo="段ボール" if spec.get("memo_boxed") else "")
            ids[db.add_item(**fields)] = (key, spec)
        pricing.PriceFetcher(db.get_settings(), log=quiet).run([db.get_item(i) for i in ids])
        rows = []
        for i, (key, spec) in ids.items():
            it = db.get_item(i) or {}
            per = {name: it.get(pcol) for name, (pcol, _) in db.SOURCE_COLS.items()}
            urls = {name: it.get(ucol) or "" for name, (_, ucol) in db.SOURCE_COLS.items() if it.get(ucol)}
            src = it.get("market_source") or ""
            fixed = src.startswith("ワンピカ相場チャート") and it.get("market_price")
            if not fixed and not any(per.values()):
                counts["empty"] += 1
                continue  # 何も取れなかった商品は、前の相場を残す（一時的に取れなかっただけかもしれないので）
            rows.append({"key": key, "spec": spec, "per_source": per, "urls": urls,
                         "kaitori_note": it.get("kaitori_note") or "",
                         "fixed_price": int(it["market_price"]) if fixed else None,
                         "fixed_note": src if fixed else None})
        if rows:
            counts["saved"] += (market_api("put", {"rows": rows}) or {}).get("saved", 0)
        print(f"  {min(b + BATCH, len(todo))}/{len(todo)}種類 済み（相場表へ {counts['saved']}・"
              f"取れず {counts['empty']}）・{int(time.time() - t0)}秒", flush=True)
    print(f"完了：相場を入れた商品 {counts['saved']}/{len(todo)}種類・注意 {counts['warn']}件・{int(time.time() - t0)}秒")


if __name__ == "__main__":
    main()
