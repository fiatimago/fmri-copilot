// markdown.js — markdown a HTML para las guías (sin dependencias).
// Cubre lo que usan las guías: títulos, párrafos, listas (anidadas y con bloques adentro), código en bloque y en
// línea, tablas, citas, líneas horizontales, imágenes, enlaces, negrita y cursiva. El HTML del texto se escapa.
(function (root) {
  "use strict";

  const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  const indentOf = (line) => line.match(/^ */)[0].length;
  const blank = (line) => !line || !line.trim();
  const dedent = (line, n) => line.slice(Math.min(n, indentOf(line)));

  const RE = {
    fence: /^( *)(`{3,}|~{3,})\s*([\w+-]*).*$/,
    heading: /^ {0,3}(#{1,6})\s+(.*?)(?:\s+#+)?\s*$/,
    hr: /^ {0,3}([-*_])(?:\s*\1){2,}\s*$/,
    quote: /^ {0,3}> ?/,
    item: /^( {0,3})([-*+]|\d{1,9}[.)])(\s+|$)/,
    tableSep: /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/,
  };

  // ------------------------------------------------------------------ en línea
  function inline(text) {
    const keep = [];
    const put = (html) => `\u0001${keep.push(html) - 1}\u0001`;
    // Primero el código en línea: adentro no hay escapes ni formato.
    let s = text
      .replace(/(`+)([\s\S]*?[^`])\1(?!`)/g, (_, __, code) => put(`<code>${esc(code.replace(/^ (.*) $/, "$1"))}</code>`))
      .replace(/\\([\\`*_{}[\]()#+\-.!|>~])/g, (_, c) => put(esc(c)));
    s = s
      .replace(/!\[([^\]]*)\]\(\s*<?([^)\s>]+)>?(?:\s+"([^"]*)")?\s*\)/g,
        (_, alt, src, title) => put(`<img src="${esc(src)}" alt="${esc(alt)}"${title ? ` title="${esc(title)}"` : ""}>`))
      .replace(/\[([^\]]+)\]\(\s*<?([^)\s>]+)>?(?:\s+"([^"]*)")?\s*\)/g,
        (_, label, href, title) => put(`<a href="${esc(href)}"${title ? ` title="${esc(title)}"` : ""}>${inline(label)}</a>`))
      .replace(/<(https?:\/\/[^\s>]+)>/g, (_, url) => put(`<a href="${esc(url)}">${esc(url)}</a>`))
      .replace(/(^|[\s(])(https?:\/\/[^\s<]*[^\s<.,;:!?)'"])/g, (_, pre, url) => pre + put(`<a href="${esc(url)}">${esc(url)}</a>`));
    s = esc(s)
      .replace(/(\*\*|__)(?=\S)([\s\S]*?\S)\1/g, "<strong>$2</strong>")
      .replace(/\*(?=[^\s*])([^*]*?[^\s*])\*/g, "<em>$1</em>")
      .replace(/\*([^\s*])\*/g, "<em>$1</em>")
      .replace(/(^|[^\w])_(?=[^\s_])([^_]*?[^\s_])_(?!\w)/g, "$1<em>$2</em>")
      .replace(/ {2,}\n/g, "<br>\n");
    while (s.includes("\u0001")) s = s.replace(/\u0001(\d+)\u0001/g, (_, n) => keep[n]);
    return s;
  }

  // ------------------------------------------------------------------ tablas
  function cells(line) {
    const out = [];
    let cur = "";
    let code = false;
    const t = line.trim().replace(/^\|/, "").replace(/\|$/, "");
    for (let i = 0; i < t.length; i++) {
      const c = t[i];
      if (c === "\\" && t[i + 1] === "|") { cur += "|"; i++; continue; }
      if (c === "`") code = !code;
      if (c === "|" && !code) { out.push(cur.trim()); cur = ""; continue; }
      cur += c;
    }
    out.push(cur.trim());
    return out;
  }

  function table(head, sep, rows) {
    const align = cells(sep).map((c) => (/^:-+:$/.test(c) ? "center" : /^-+:$/.test(c) ? "right" : /^:-+$/.test(c) ? "left" : ""));
    const td = (tag, c, i) => `<${tag}${align[i] ? ` align="${align[i]}"` : ""}>${inline(c || "")}</${tag}>`;
    const h = cells(head);
    const body = rows.map((r) => {
      const cs = cells(r);
      return `<tr>${h.map((_, i) => td("td", cs[i], i)).join("")}</tr>`;
    });
    return `<table><thead><tr>${h.map((c, i) => td("th", c, i)).join("")}</tr></thead>` +
      (body.length ? `<tbody>${body.join("")}</tbody>` : "") + "</table>";
  }

  // ------------------------------------------------------------------ bloques
  const startsBlock = (line) =>
    RE.fence.test(line) || RE.heading.test(line) || RE.hr.test(line) || RE.quote.test(line) || RE.item.test(line);

  function list(lines, i) {
    const first = lines[i].match(RE.item);
    const ordered = /\d/.test(first[2]);
    const bullet = first[2].slice(-1);
    const items = [];
    let loose = false;
    while (i < lines.length) {
      const m = lines[i].match(RE.item);
      if (!m || /\d/.test(m[2]) !== ordered || m[2].slice(-1) !== bullet) break;
      const w = m[1].length + m[2].length + Math.min(m[3].length || 1, 4);
      const body = [lines[i].slice(Math.min(w, lines[i].length))];
      i++;
      let fenced = RE.fence.test(body[0]);
      while (i < lines.length) {
        const line = lines[i];
        if (blank(line)) { body.push(""); i++; continue; }
        if (indentOf(line) >= w) {
          const d = dedent(line, w);
          if (RE.fence.test(d)) fenced = !fenced;
          body.push(d);
          i++;
          continue;
        }
        if (fenced) { body.push(line.trim() ? line.trimStart() : ""); i++; continue; }
        // Continuación perezosa: una línea sin sangría que sigue al párrafo del ítem.
        const prev = body[body.length - 1];
        if (!blank(prev) && !startsBlock(line) && !RE.fence.test(prev) && !/^\s*\|/.test(line)) {
          body.push(line.trim());
          i++;
          continue;
        }
        break;
      }
      // Las líneas en blanco del final no son parte del ítem, pero si después sigue otro ítem la lista es "suelta".
      let trailing = 0;
      while (body.length && blank(body[body.length - 1])) { body.pop(); trailing++; }
      if (looseItem(body)) loose = true;
      items.push(body);
      if (trailing) {
        const next = lines[i] && lines[i].match(RE.item);
        if (next && /\d/.test(next[2]) === ordered && next[2].slice(-1) === bullet) loose = true;
        else { i -= trailing; break; }
        // las líneas en blanco ya se consumieron; sigue el próximo ítem
      }
    }
    const tag = ordered ? "ol" : "ul";
    const start = ordered && parseInt(first[2], 10) !== 1 ? ` start="${parseInt(first[2], 10)}"` : "";
    const html = items.map((b) => `<li>${blocks(b, !loose).trim()}</li>`).join("\n");
    return { html: `<${tag}${start}>\n${html}\n</${tag}>`, i };
  }

  // Un ítem es "suelto" si tiene una línea en blanco entre dos de sus bloques directos; los blancos dentro de un
  // bloque de código o entre los ítems de una lista anidada no cuentan.
  function looseItem(body) {
    let fence = false;
    let inList = false;
    let sawBlank = false;
    for (const l of body) {
      if (fence) {
        if (RE.fence.test(l)) fence = false;
        continue;
      }
      if (blank(l)) { sawBlank = true; continue; }
      const top = indentOf(l) === 0;
      const isItem = RE.item.test(l);
      if (sawBlank && top && !(inList && isItem)) return true;
      if (top) inList = isItem || (inList && !sawBlank);
      sawBlank = false;
      if (RE.fence.test(l)) fence = true;
    }
    return false;
  }

  function blocks(lines, tight = false) {
    const out = [];
    let i = 0;
    while (i < lines.length) {
      const line = lines[i];
      if (blank(line)) { i++; continue; }
      let m;
      if ((m = line.match(RE.fence))) {
        const ind = m[1].length;
        const mark = m[2];
        const code = [];
        i++;
        while (i < lines.length && !new RegExp(`^ {0,3}${mark[0]}{${mark.length},}\\s*$`).test(lines[i])) {
          code.push(dedent(lines[i], ind));
          i++;
        }
        i++;
        const lang = m[3] ? ` class="language-${esc(m[3])}"` : "";
        out.push(`<pre><code${lang}>${esc(code.join("\n"))}${code.length ? "\n" : ""}</code></pre>`);
        continue;
      }
      if ((m = line.match(RE.heading))) {
        const n = m[1].length;
        out.push(`<h${n}>${inline(m[2])}</h${n}>`);
        i++;
        continue;
      }
      if (RE.hr.test(line)) {
        out.push("<hr>");
        i++;
        continue;
      }
      if (RE.quote.test(line)) {
        const q = [];
        while (i < lines.length && !blank(lines[i]) && (RE.quote.test(lines[i]) || !startsBlock(lines[i]))) {
          q.push(lines[i].replace(RE.quote, ""));
          i++;
        }
        out.push(`<blockquote>\n${blocks(q)}\n</blockquote>`);
        continue;
      }
      if (RE.item.test(line)) {
        const r = list(lines, i);
        out.push(r.html);
        i = r.i;
        continue;
      }
      if (line.includes("|") && i + 1 < lines.length && RE.tableSep.test(lines[i + 1]) && lines[i + 1].includes("-")) {
        const rows = [];
        let j = i + 2;
        while (j < lines.length && !blank(lines[j]) && lines[j].includes("|")) rows.push(lines[j++]);
        out.push(table(line, lines[i + 1], rows));
        i = j;
        continue;
      }
      const para = [];
      while (i < lines.length && !blank(lines[i]) && (para.length === 0 || !startsBlock(lines[i]))) {
        para.push(lines[i].trimStart());
        i++;
      }
      const html = inline(para.join("\n").replace(/\s+$/, ""));
      out.push(tight ? html : `<p>${html}</p>`);
    }
    // En un ítem compacto el texto va pegado al bloque que le sigue (lista anidada o código), como en marked.
    return tight ? out.reduce((acc, b) => acc + (acc && !b.startsWith("<") ? "\n" : "") + b, "") : out.join("\n");
  }

  const Markdown = { parse: (md) => blocks(String(md).replace(/\r\n?/g, "\n").replace(/\t/g, "    ").split("\n")) + "\n", inline };
  if (typeof module !== "undefined" && module.exports) module.exports = Markdown;
  else root.Markdown = Markdown;
})(typeof window !== "undefined" ? window : globalThis);
