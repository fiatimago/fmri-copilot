const test = require("node:test");
const assert = require("node:assert");
const Markdown = require("../docs/js/markdown.js");

const md = (s) => Markdown.parse(s).trim();

test("títulos, párrafos y formato en línea", () => {
  assert.strictEqual(md("# Hola"), "<h1>Hola</h1>");
  assert.strictEqual(md("**negrita**, *cursiva* y `código <x>`"),
    "<p><strong>negrita</strong>, <em>cursiva</em> y <code>código &lt;x&gt;</code></p>");
  assert.strictEqual(md("fmri_confounds_extract y T2\\*"), "<p>fmri_confounds_extract y T2*</p>");
  assert.strictEqual(md("`C:\\` y `/mnt/c/`"), "<p><code>C:\\</code> y <code>/mnt/c/</code></p>");
  assert.strictEqual(md("<script>alert(1)</script>"), "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>");
});

test("enlaces e imágenes", () => {
  assert.strictEqual(md("[guía](guias.html#x) ![fig](img/a.png)"),
    '<p><a href="guias.html#x">guía</a> <img src="img/a.png" alt="fig"></p>');
  assert.strictEqual(md("ver https://fsl.fmrib.ox.ac.uk."),
    '<p>ver <a href="https://fsl.fmrib.ox.ac.uk">https://fsl.fmrib.ox.ac.uk</a>.</p>');
});

test("código en bloque, también dentro de una lista", () => {
  assert.strictEqual(md("```bash\necho $FSLDIR\n```"), '<pre><code class="language-bash">echo $FSLDIR\n</code></pre>');
  assert.strictEqual(md("1. Ejecuta:\n   ```\n   ls\n   ```\n   Listo."),
    '<ol>\n<li>Ejecuta:<pre><code>ls\n</code></pre>\nListo.</li>\n</ol>');
});

test("listas compactas, sueltas y anidadas", () => {
  assert.strictEqual(md("- a\n- b"), "<ul>\n<li>a</li>\n<li>b</li>\n</ul>");
  assert.strictEqual(md("- a\n\n- b"), "<ul>\n<li><p>a</p></li>\n<li><p>b</p></li>\n</ul>");
  assert.strictEqual(md("3. x\n4. y"), '<ol start="3">\n<li>x</li>\n<li>y</li>\n</ol>');
  // los blancos de la lista anidada no vuelven suelta a la de afuera
  assert.strictEqual(md("1. uno\n2. dos:\n   - a\n\n   - b"),
    "<ol>\n<li>uno</li>\n<li>dos:<ul>\n<li><p>a</p></li>\n<li><p>b</p></li>\n</ul></li>\n</ol>");
});

test("tablas y citas", () => {
  assert.strictEqual(md("| A | B |\n|:--|--:|\n| `a\\|b` | **2** |"),
    '<table><thead><tr><th align="left">A</th><th align="right">B</th></tr></thead>' +
    '<tbody><tr><td align="left"><code>a|b</code></td><td align="right"><strong>2</strong></td></tr></tbody></table>');
  assert.strictEqual(md("> **Ojo**\n>\n> - uno"), "<blockquote>\n<p><strong>Ojo</strong></p>\n<ul>\n<li>uno</li>\n</ul>\n</blockquote>");
  assert.strictEqual(md("---"), "<hr>");
});
