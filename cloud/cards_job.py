"""
カード一覧（tcg_cards）を作るクラウドの自動ジョブ（GitHub Actions から週1回動く）。

スニダンの「弾ごとのまとめ」（BOXと、その弾に入っている全カード）を順番に読んで、
ポケカとワンピースのカード名・弾・番号・レアリティ・スニダンの商品番号を一覧にする。
アプリはこの一覧を使って「カード名を打つ → 候補から選ぶ」登録と、番号の打ち間違いのチェックをする。

  - 1回目（一覧が空のとき）は全部読む（30分ほど）
  - 2回目からは、新しく増えたまとめの分（＋最近の分）だけ読む
  - 環境変数 FULL=1 で全部読み直す

このページの記録（ログ）は誰でも見られるので、件数だけを出す。画像は保存しない（写真はスニダンの写真の場所＝URLだけを入れる。写真そのものは保存しない）。
"""
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request

SUPABASE_URL = "https://oywznddjjehwzfckljsy.supabase.co"
SNKR = "https://snkrdunk.com"
FIRST_GROUP = 1
MIN_LAST_GROUP = 4600       # 少なくともここまでは見る（まとめの番号はとびとびなので）
STOP_AFTER_MISSING = 200    # 見つかった一番大きい番号のあと、これだけ続けて無ければ終わり
RECENT_GROUPS = 400         # 2回目からは、前回の最大の番号のこれだけ手前から読み直す（追加カード用）
CHUNK = 40                  # 1回にブラウザで読むまとめの数


def http(method, url, body=None, headers=None, timeout=120):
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


def api(op, body=None):
    return http("POST" if body is not None else "GET", f"{SUPABASE_URL}/functions/v1/market-job?op={op}", body,
                headers={"Authorization": "Bearer " + github_token()})


# ---------------- 名前の読み取り ----------------
_FOREIGN = re.compile(r"英語版|中国語|簡体字|繁体字|韓国語|韓国版|中国版|海外版|英語|English", re.I)
_SINGLE = re.compile(r"^(?P<head>.*?)\s*\[(?P<br>[^\]]+)\]\s*(?:【[^】]*】)?\s*[\(（](?P<set>.*)[\)）]\s*$")
_OP_CODE = re.compile(r"^(?:OP|EB|ST|PRB|P)\d*-\d+", re.I)
_YGO = re.compile(r"^(YGO-|ygo-)", re.I)


def genre_of(product_number, name):
    pn = product_number or ""
    if pn.startswith("pkmn-tcg"):
        return "ポケモン"
    if pn.startswith("OPC-") or _OP_CODE.match(pn) or name.startswith("ワンピースカードゲーム"):
        return "ワンピース"
    if _YGO.match(pn) or name.startswith("遊戯王"):
        return "遊戯王"
    return None


def to_kata(s):
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in s)


def search_text(s):
    s = to_kata(unicodedata.normalize("NFKC", s)).lower()
    return re.sub(r"[\s・\-‐_/()（）\[\]【】「」『』:：]", "", s)


def parse(apparel_id, product_number, full, group_id, image_url=""):
    """スニダンの表示名 → 一覧の1行（使わないものは None）"""
    full = (full or "").strip()
    g = genre_of(product_number, full)
    if not g or not full or _FOREIGN.search(full):
        return None
    m = _SINGLE.match(full)
    img = image_url if str(image_url).startswith("https://cdn.snkrdunk.com/") else ""
    row = {"id": int(apparel_id), "genre": g, "full_name": full, "group_id": int(group_id), "image_url": img}
    if m:
        head = m.group("head").strip()
        parts = head.split(None, 1)
        name = parts[0]
        rarity = parts[1].strip() if len(parts) > 1 else ""
        rarity = re.sub(r"\s*:\s*", ": ", rarity).strip()
        br = m.group("br").strip()
        if g == "ポケモン":
            bp = br.split()
            set_code, number = (bp[0], bp[-1]) if len(bp) >= 2 else ("", br)
        else:
            number = br
            set_code = number.split("-")[0] if "-" in number else ""
        st = m.group("set")
        sm = re.search(r"[「『]([^」』]+)[」』]", st)
        set_name = sm.group(1) if sm else re.sub(r"^(ブースターパック|拡張パック|強化拡張パック)\s*", "", st).strip()
        row.update(kind="シングル", name=name, rarity=rarity, set_code=set_code, number=number, set_name=set_name)
        row["search"] = search_text(" ".join([name, rarity, set_code, number, set_name]))
        return row
    if re.search(r"ボックス|BOX|Box", full) and not re.search(r"パック$|カートン|ケース", full):
        sm = re.search(r"[「『]([^」』]+)[」』]", full)
        row.update(kind="BOX", name=full, rarity="", set_code="", number="", set_name=sm.group(1) if sm else "")
        row["search"] = search_text(full)
        return row
    return None


# ---------------- スニダンを読む ----------------
_JS = r"""
async ([ids, perPage, conc]) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  // ポケカ・ワンピースのまとめかどうか（最初のページで判断し、違えば中身は読まない）
  const ours = a => /^pkmn-tcg|^OPC-|^(OP|EB|ST|PRB|P)\d*-\d+|^ygo-/i.test(a.productNumber || "") ||
                    /^(ワンピースカードゲーム|ポケモンカードゲーム|遊戯王)/.test(a.localizedName || "");
  const out = [];
  const one = async g => {
    let page = 1, got = 0, status = 0;
    while (true) {
      let x;
      try { x = await fetch(`/v1/apparel-groups/${g}?page=${page}&perPage=${perPage}`); }
      catch (e) { status = -1; break; }
      status = x.status;
      if (status !== 200) break;
      const j = await x.json();
      const list = j.apparels || [];
      if (page === 1 && !list.some(ours)) break;
      for (const a of list) out.push([g, a.id, a.productNumber || "", a.localizedName || a.name || "", (a.primaryMedia && a.primaryMedia.imageUrl) || ""]);
      got += list.length;
      await sleep(100);
      if (!list.length || got >= (j.apparelsCount || 0)) break;
      page++;
    }
    out.push([g, status === 200 ? "ok" : String(status)]);
  };
  for (let i = 0; i < ids.length; i += conc) {
    await Promise.all(ids.slice(i, i + conc).map(one));
    await sleep(150);
  }
  return out;
}
"""


# まとめに入っていないカード（古い遊戯王など）を、名前で検索して足す
_JS_SEARCH = r"""
async (queries) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const out = [], seen = new Set();
  for (const q of queries) {
    try {
      const h = await (await fetch('/search?keywords=' + encodeURIComponent(q))).text();
      const ids = [...new Set([...h.matchAll(/apparels\/(\d+)/g)].map(m => m[1]))].slice(0, 8);
      for (const id of ids) {
        if (seen.has(id)) continue; seen.add(id);
        const x = await fetch('/v1/apparels/' + id); if (x.status !== 200) continue;
        const a = await x.json();
        out.push([0, a.id, a.productNumber || "", a.localizedName || a.name || "", (a.primaryMedia && a.primaryMedia.imageUrl) || ""]);
        await sleep(120);
      }
    } catch (e) {}
    await sleep(250);
  }
  return out;
}
"""


# BOX：みんなが登録しているBOXのうち一覧に無いもの（スターターセットなど）を名前で探して足す
_JS_SEARCH_BOX = r"""
async (queries) => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const out = [];
  for (const q of queries) {
    try {
      const h = await (await fetch('/search?keywords=' + encodeURIComponent(q))).text();
      const ids = [...new Set([...h.matchAll(/apparels\/(\d+)/g)].map(m => m[1]))].slice(0, 10);
      for (const id of ids) {
        const x = await fetch('/v1/apparels/' + id); if (x.status !== 200) continue;
        const a = await x.json();
        out.push([q, a.id, a.productNumber || "", a.localizedName || a.name || "", (a.primaryMedia && a.primaryMedia.imageUrl) || ""]);
        await sleep(120);
      }
    } catch (e) {}
    await sleep(250);
  }
  return out;
}
"""

_BOX_ALIAS = [("30周年", "30th"), ("セレブレーション", "celebration"), ("ヒロインズ", "heroines"), ("エディション", "edition"),
              ("ボリューム", "vol"), ("スペシャル", "special"), ("デッキ", "deck"), ("セット", "set")]
_BOX_PREFIX = re.compile(r"^(ポケモンカードゲーム|ワンピースカードゲーム|遊戯王OCG\s*デュエルモンスターズ|遊戯王OCG|遊戯王)\s*")


def box_key(s):
    t = to_kata(unicodedata.normalize("NFKC", str(s or ""))).lower()
    for a, b in _BOX_ALIAS:
        t = t.replace(a, b)
    return re.sub(r"[\s・\-‐－_/()（）\[\]【】「」『』:：,，.!！☆★&＆]", "", t)


def box_queries(name):
    """BOXを探す言葉：そのままの名前と、決まり文句を外して短くしたもの"""
    short = _BOX_PREFIX.sub("", name)
    short = re.sub(r"ヴァイスシュヴァルツブラウ|ヴァイスシュヴァルツ|ブースターパック|拡張パック|BOX|Box|ボックス|【[^】]*】", " ", short)
    short = " ".join(short.split())
    words = short.split()
    out = [name]
    for q in (short, words[-1] if words else "", " ".join(words[:3]), words[0] if words else ""):
        if len(q) >= 4 and q not in out:
            out.append(q)
    return out[:4]


def pick_box(query, genre, results):
    """名前で探した結果から、そのBOXらしい1件を選んで一覧の行にする（無ければ None）"""
    import difflib
    qk = box_key(query)
    best, best_row = 0.0, None
    for _q, aid, pn, name, img in results:
        name = (name or "").strip()
        if not name or _SINGLE.match(name) or _FOREIGN.search(name) or re.search(r"カートン|ケース|\d+パックセット", name):
            continue
        g = genre_of(pn, name) or ("ポケモン" if name.startswith("ポケモンカード") else None)
        if genre == "その他":
            if g:
                continue
            g = "その他"
        elif g != genre:
            continue
        fk = box_key(name)
        score = difflib.SequenceMatcher(None, qk, fk).ratio()
        if len(qk) >= 5 and qk in fk:
            score = max(score, 0.9)
        if score > best:
            sm = re.search(r"[「『]([^」』]+)[」』]", name)
            set_name = sm.group(1) if sm else re.sub(r"\s*(BOX|Box|ボックス)\s*$", "", _BOX_PREFIX.sub("", name)).strip()
            img = img if str(img).startswith("https://cdn.snkrdunk.com/") else ""
            best, best_row = score, {"id": int(aid), "genre": g, "kind": "BOX", "name": name, "rarity": "", "set_code": "",
                                     "number": "", "full_name": name, "set_name": set_name, "group_id": 0, "image_url": img,
                                     "search": search_text(name)}
    return best_row if best >= 0.5 else None


def main():
    from playwright.sync_api import sync_playwright
    t0 = time.time()
    meta = api("cards_meta")
    full = os.environ.get("FULL") == "1" or not meta.get("count")
    start = FIRST_GROUP if full else max(FIRST_GROUP, int(meta.get("max_group") or 0) - RECENT_GROUPS)
    last_found = int(meta.get("max_group") or 0)
    print(f"一覧の今の件数: {meta.get('count')}  読み始め: {start}  ({'全部' if full else '差分'})")
    rows, seen, n_groups, sent = {}, set(), 0, 0

    def flush(force=False):
        nonlocal rows, sent
        if rows and (force or len(rows) >= 3000):
            batch = list(rows.values())
            for i in range(0, len(batch), 1500):
                res = api("cards_put", {"rows": batch[i:i + 1500]})
                sent += res.get("saved", 0)
            rows = {}

    with sync_playwright() as p:
        b = p.chromium.launch()
        page = b.new_page(locale="ja-JP")
        page.goto(SNKR + "/", wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)
        g = start
        while True:
            end_limit = max(MIN_LAST_GROUP, last_found + STOP_AFTER_MISSING)
            if g > end_limit:
                break
            ids = list(range(g, min(g + CHUNK, end_limit + 1)))
            try:
                res = page.evaluate(_JS, [ids, 100, 4])
            except Exception as e:  # ページが落ちたら開き直して続ける
                print(f"  読み直し（{type(e).__name__}）")
                page = b.new_page(locale="ja-JP")
                page.goto(SNKR + "/", wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2000)
                continue
            for r in res:
                if len(r) == 2:  # [まとめ番号, "ok" または状態]
                    if r[1] == "ok":
                        n_groups += 1
                        last_found = max(last_found, r[0])
                    continue
                gid, aid, pn, name, img = r
                if aid in seen:
                    continue
                row = parse(aid, pn, name, gid, img)
                if row:
                    seen.add(aid)
                    rows[aid] = row
            flush()
            g = ids[-1] + 1
            if (g - start) % 400 < CHUNK:
                print(f"  …{g} まで（まとめ {n_groups}件・カード {len(seen)}件・{int(time.time() - t0)}秒）")
        # みんなが登録しているシングルのうち、一覧に無いものを名前で探して足す
        try:
            missing = api("cards_missing").get("missing") or []
        except Exception:
            missing = []
        if missing:
            qs = []   # 「名前＋番号」と、番号の打ち間違いに備えて「名前だけ」でも探す
            for m in missing:
                for q in (f"{m.get('name', '')} {m.get('number', '')}".strip(), str(m.get("name") or "").strip()):
                    if q and q not in qs:
                        qs.append(q)
            qs = qs[:300]
            found = 0
            for k in range(0, len(qs), 20):
                try:
                    res = page.evaluate(_JS_SEARCH, qs[k:k + 20])
                except Exception:
                    continue
                for gid, aid, pn, name, img in res:
                    if aid in seen:
                        continue
                    row = parse(aid, pn, name, gid, img)
                    if row and row["kind"] == "シングル":
                        seen.add(aid)
                        rows[aid] = row
                        found += 1
            print(f"一覧に無かったカード {len(missing)}件を名前で探して、{found}枚を足しました")
        try:
            bmiss = api("boxes_missing").get("missing") or []
        except Exception:
            bmiss = []
        if bmiss:
            found = 0
            for k in range(0, len(bmiss), 10):
                part = bmiss[k:k + 10]
                try:
                    res = page.evaluate(_JS_SEARCH_BOX, [q for m in part for q in box_queries(m["name"])])
                except Exception:
                    continue
                for m in part:
                    qs = box_queries(m["name"])
                    row = pick_box(m["name"], m.get("genre") or "ポケモン", [r for r in res if r[0] in qs])
                    if row and row["id"] not in rows:
                        rows[row["id"]] = row
                        found += 1
            print(f"一覧に無かったBOX {len(bmiss)}件を名前で探して、{found}件を足しました")
        b.close()
    flush(force=True)
    print(f"完了: まとめ {n_groups}件を読み、カード {len(seen)}件を一覧に入れました（{int(time.time() - t0)}秒）")
    if not sent and full:
        sys.exit("1件も入りませんでした")


if __name__ == "__main__":
    main()
