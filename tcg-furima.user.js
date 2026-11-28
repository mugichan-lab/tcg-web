// ==UserScript==
// @name         トレカ収支マネージャー：フリマ出品の貼り付け
// @namespace    https://mugichan-lab.github.io/tcg-web/
// @version      1.0
// @description  トレカ収支マネージャーの「まとめてコピー」で写した、タイトル・説明文・値段を、メルカリ／Yahoo!フリマの出品ページにまとめて貼り付けます（出品ボタンはご自身で押します）
// @match        https://jp.mercari.com/sell*
// @match        https://paypayfleamarket.yahoo.co.jp/sell*
// @grant        none
// @run-at       document-idle
// @downloadURL  https://mugichan-lab.github.io/tcg-web/tcg-furima.user.js
// @updateURL    https://mugichan-lab.github.io/tcg-web/tcg-furima.user.js
// ==/UserScript==

(function () {
  "use strict";
  const PREFIX = "TCGFILL1:";

  // React などの画面でも、入力したことが伝わるように値を入れる
  function setValue(el, value) {
    const proto = el.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value").set;
    el.focus();
    setter.call(el, value);
    el.dispatchEvent(new Event("input", { bubbles: true }));
    el.dispatchEvent(new Event("change", { bubbles: true }));
    el.blur();
  }

  function visible(el) {
    return el && el.offsetParent !== null && !el.disabled && !el.readOnly;
  }

  // 見出し（「商品名」など）の近くにある入力欄を探す
  function findByLabel(words, tags) {
    const fields = [...document.querySelectorAll(tags)].filter(visible);
    for (const el of fields) {
      const hint = [el.name, el.id, el.placeholder, el.getAttribute("aria-label"),
        el.getAttribute("data-testid")].join(" ");
      if (words.some((w) => hint.includes(w))) return el;
    }
    // <label for> や、すぐ上にある見出しの文字で探す
    for (const el of fields) {
      let node = el;
      for (let i = 0; i < 5 && node; i++) {
        node = node.parentElement;
        if (!node) break;
        const label = node.querySelector("label, h2, h3, p, span, div");
        const text = (label && label.textContent) || "";
        if (words.some((w) => text.includes(w)) && node.textContent.length < 400) return el;
      }
    }
    return null;
  }

  function fieldsFor() {
    return {
      title: findByLabel(["name", "title", "商品名", "タイトル"], "input[type=text], input:not([type])"),
      desc: findByLabel(["description", "商品の説明", "説明"], "textarea"),
      price: findByLabel(["price", "販売価格", "価格"], "input[type=tel], input[type=number], input[type=text], input:not([type])"),
    };
  }

  async function readPayload() {
    let text = "";
    try {
      text = await navigator.clipboard.readText();
    } catch (e) {
      text = "";
    }
    if (!text.startsWith(PREFIX)) {
      text = window.prompt("トレカ収支マネージャーで「まとめてコピー」を押してから、ここに貼り付けてください（Ctrl+V / ⌘+V）", "") || "";
    }
    if (!text.startsWith(PREFIX)) return null;
    try {
      return JSON.parse(text.slice(PREFIX.length));
    } catch (e) {
      return null;
    }
  }

  async function fill() {
    const data = await readPayload();
    if (!data) {
      toast("貼り付ける内容が見つかりませんでした。先にアプリで「まとめてコピー」を押してください。", true);
      return;
    }
    const f = fieldsFor();
    const done = [];
    if (f.title && data.title) { setValue(f.title, data.title); done.push("タイトル"); }
    if (f.desc && data.description) { setValue(f.desc, data.description); done.push("説明文"); }
    if (f.price && data.price) { setValue(f.price, String(data.price)); done.push("値段"); }
    const miss = ["タイトル", "説明文", "値段"].filter((x) => !done.includes(x));
    toast(done.length
      ? `✅ ${done.join("・")}を貼り付けました。` + (miss.length ? `（${miss.join("・")}は欄が見つからなかったので手で貼ってください）` : "") +
        " 写真・状態・配送方法を選んで、「出品する」はご自身で押してください。"
      : "入力欄が見つかりませんでした。ページを下までスクロールしてから、もう一度押してください。", !done.length);
  }

  function toast(msg, warn) {
    const t = document.createElement("div");
    t.textContent = msg;
    Object.assign(t.style, {
      position: "fixed", left: "50%", bottom: "90px", transform: "translateX(-50%)", zIndex: 2147483647,
      background: warn ? "#7a2e2e" : "#2b1d5c", color: "#fff", padding: "12px 16px", borderRadius: "12px",
      maxWidth: "520px", fontSize: "14px", lineHeight: "1.6", boxShadow: "0 6px 24px rgba(0,0,0,.35)",
    });
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 7000);
  }

  function addButton() {
    if (document.getElementById("tcg-fill-btn")) return;
    const b = document.createElement("button");
    b.id = "tcg-fill-btn";
    b.type = "button";
    b.textContent = "📋 トレカ収支から貼り付け";
    Object.assign(b.style, {
      position: "fixed", left: "20px", bottom: "20px", zIndex: 2147483647, padding: "12px 18px",
      border: "none", borderRadius: "999px", color: "#fff", fontSize: "15px", fontWeight: "700", cursor: "pointer",
      background: "linear-gradient(90deg,#e2448f,#7b4dff)", boxShadow: "0 6px 20px rgba(123,77,255,.45)",
    });
    b.addEventListener("click", fill);
    document.body.appendChild(b);
  }

  addButton();
  // ページの中身が後から切り替わっても、ボタンが消えないように
  new MutationObserver(addButton).observe(document.body, { childList: true });
})();
