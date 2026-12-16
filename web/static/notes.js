/* Release notes as something a person can actually read.

   Car ANNOUNCE-1. `release.json` carries one English markdown block (`notes`)
   and an OPTIONAL Chinese one (`notes_zh`). The console and this machine's
   window both show them; both are plain pages served by the same loopback
   origin, so this ONE file is the whole renderer they share.

   Why a renderer at all: the banner used to print `notes.slice(0, 90)`, which
   is the first line of a markdown document -- "## The button was working, and
   the page could not see" -- a headline chopped mid-word, with no way to read
   the rest. So notes become blocks here (heading / paragraph / list item) and
   each surface draws them as text nodes. No markdown library, no innerHTML:
   every character arrives through textContent, so a release manifest can never
   inject markup into the console.

   Why the language pick is HERE and not in each surface: the rule "a Chinese
   reader is never handed English silently" has to hold in two places at once.
   `pick()` returns the text AND whether it is English standing in for a
   missing translation, so neither surface can forget to say so.

   Loaded as a plain script (UMD-ish) by web/static/index.html and by the
   window's page; node requires it directly for tests. */
(function (root) {
  "use strict";

  // A release manifest is somebody else's file: one bound on both axes, so a
  // pathological payload cannot turn a banner into a megabyte of DOM.
  var MAX_CHARS = 20000;
  var MAX_BLOCKS = 120;

  var HEADING_RE = /^(#{1,6})\s+(.*)$/;
  var BULLET_RE = /^[-*+]\s+(.*)$/;
  var RULE_RE = /^([-*_])\1{2,}$/;

  /* Inline markdown -> plain text. Only the four shapes a release note is
     actually written in: bold, italic, inline code, and links (which keep
     their address in parentheses, because a text surface cannot follow one). */
  function inline(raw) {
    var s = String(raw === null || raw === undefined ? "" : raw);
    s = s.replace(/!\[([^\]]*)\]\(([^)\s]+)[^)]*\)/g, "$1");
    s = s.replace(/\[([^\]]+)\]\(([^)\s]+)[^)]*\)/g, "$1 ($2)");
    s = s.replace(/`([^`]*)`/g, "$1");
    s = s.replace(/(\*\*|__)([\s\S]*?)\1/g, "$2");
    s = s.replace(/(^|[\s(])([*_])([^*_\n]+)\2/g, "$1$3");
    s = s.replace(/\s+/g, " ");
    return s.replace(/^\s+|\s+$/g, "");
  }

  /* Markdown -> [{kind: "h"|"p"|"li", level?, text}]. A numbered list item
     stays a paragraph on purpose: the number is part of its sentence, and a
     bullet in front of "2." would read as two counters. */
  function toBlocks(md) {
    var out = [];
    var text = typeof md === "string" ? md.slice(0, MAX_CHARS) : "";
    if (!text) return out;
    var para = [];
    function flush() {
      var s = inline(para.join(" "));
      para = [];
      if (s) out.push({ kind: "p", text: s });
    }
    var lines = text.split(/\r?\n/);
    for (var i = 0; i < lines.length; i++) {
      if (out.length >= MAX_BLOCKS) break;
      var line = lines[i].replace(/\s+$/, "");
      var body = line.replace(/^\s+/, "");
      if (!body) { flush(); continue; }
      if (RULE_RE.test(body)) { flush(); continue; }
      var h = HEADING_RE.exec(body);
      if (h) {
        flush();
        out.push({ kind: "h", level: h[1].length, text: inline(h[2]) });
        continue;
      }
      var li = BULLET_RE.exec(body);
      if (li) {
        flush();
        var item = inline(li[1]);
        if (item) out.push({ kind: "li", text: item });
        continue;
      }
      para.push(body);
    }
    flush();
    return out.slice(0, MAX_BLOCKS);
  }

  function isZh(lang) {
    return /^zh\b/i.test(String(lang === null || lang === undefined ? "" : lang));
  }

  function textOf(value) {
    return typeof value === "string" ? value.slice(0, MAX_CHARS) : "";
  }

  /* {text, englishOnly} for one release document in one language.

     zh asks for Chinese: `notes_zh` when it exists and is not blank, else the
     English text WITH `englishOnly: true`. The caller must say so out loud --
     that is the whole point of returning the flag instead of deciding here,
     because only the surface knows the sentence the person reads. */
  function pick(doc, lang) {
    var d = doc && typeof doc === "object" ? doc : {};
    var en = textOf(d.notes);
    var zh = textOf(d.notes_zh);
    if (isZh(lang) && zh.replace(/\s+/g, "")) {
      return { text: zh, englishOnly: false };
    }
    return { text: en, englishOnly: isZh(lang) && !!en.replace(/\s+/g, "") };
  }

  /* The one line a banner can carry: the first block, cut at a word. */
  function headline(md, max) {
    var blocks = toBlocks(md);
    if (!blocks.length) return "";
    var line = blocks[0].text;
    var cap = typeof max === "number" && max > 20 ? max : 90;
    if (line.length <= cap) return line;
    var cut = line.slice(0, cap);
    var space = cut.lastIndexOf(" ");
    return (space > cap * 0.6 ? cut.slice(0, space) : cut).replace(/[,;:.\s]+$/, "") + "…";
  }

  var api = {
    toBlocks: toBlocks,
    pick: pick,
    headline: headline,
    inline: inline,
    MAX_CHARS: MAX_CHARS,
    MAX_BLOCKS: MAX_BLOCKS,
  };

  root.AidogNotes = api;
  if (typeof module === "object" && module && module.exports) {
    module.exports = api;
  }
})(typeof window !== "undefined" ? window : globalThis);
