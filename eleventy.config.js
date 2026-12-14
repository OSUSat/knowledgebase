// Static site generator step.
// Input: site/ templates + site/_data/kb/*.json which is created by the prebuild step.
// Output: _site/, a static site for GitHub Pages.
import fs from "node:fs";
import path from "node:path";
import markdownIt from "markdown-it";
import markdownItAnchor from "markdown-it-anchor";
import markdownItFootnote from "markdown-it-footnote";

// KB_LINKS=file makes every link end in index.html
const FILE_LINKS = process.env.KB_LINKS === "file";

const readJSON = (name) => {
    const p = path.join("site/_data/kb", `${name}.json`);

    return fs.existsSync(p) ? JSON.parse(fs.readFileSync(p, "utf8")) : null;
};

const pathmap = readJSON("pathmap") || {};
const build = readJSON("build") || {};
const repoBlob = (p) =>
    `https://github.com/${build.repo}/blob/${build.branch}/${encodeURI(p)}`;

export const slugify = (s) =>
    String(s)
        .toLowerCase()
        .normalize("NFKD")
        .replace(/[̀-ͯ]/g, "")
        .replace(/&/g, " and ")
        .replace(/<[^>]+>/g, "")
        .replace(/[^a-z0-9]+/g, "-")
        .replace(/^-+|-+$/g, "") || "section";

const esc = (s) =>
    String(s ?? "").replace(
        /[&<>"']/g,
        (c) =>
            ({
                "&": "&amp;",
                "<": "&lt;",
                ">": "&gt;",
                '"': "&quot;",
                "'": "&#39;",
            })[c],
    );

// ---------------------------------------------------------------- links
// Every page knows the relative path back to the site root. Links are
// relative so the site works under any base path (e.g. /knowledgebase/ on Pages).
function relUrl(url, root) {
    if (url == null) return "";

    url = String(url);

    if (/^[a-z]+:|^\/\//i.test(url) || url.startsWith("#")) return url;

    const [p, hash] = url.split("#");
    let out = p;

    if (FILE_LINKS && (out === "" || out.endsWith("/"))) out += "index.html";

    const base = (root || "") + out || "./";

    return base + (hash !== undefined ? "#" + hash : "");
}

function rootFor(pageUrl) {
    const depth = String(pageUrl || "/")
        .split("/")
        .filter(Boolean).length;

    return "../".repeat(depth);
}

// ---------------------------------------------------------------- markdown
const LINK_ICON =
    '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M10 13a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1"/><path d="M14 11a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1"/></svg>';

function makeMarkdown() {
    const md = markdownIt({ html: true, linkify: true, typographer: false });

    md.use(markdownItFootnote);
    md.use(markdownItAnchor, {
        slugify,
        level: [1, 2, 3, 4, 5],
        permalink: markdownItAnchor.permalink.linkAfterHeader({
            style: "visually-hidden",
            assistiveText: (title) => `Copy link to “${title}”`,
            visuallyHiddenClass: "sr",
            class: "cp",
            symbol: LINK_ICON,
            wrapper: ['<div class="h-wrap">', "</div>"],
        }),
    });

    // demote headings when a document uses # for sections
    md.core.ruler.after("block", "kb_demote", (state) => {
        if (!state.env?.demote) return;

        for (const t of state.tokens) {
            if (t.type === "heading_open" || t.type === "heading_close") {
                t.tag = "h" + Math.min(6, Number(t.tag.slice(1)) + 1);
            }
        }
    });

    // - [ ] task lists
    md.core.ruler.after("inline", "kb_tasks", (state) => {
        const toks = state.tokens;

        for (let i = 2; i < toks.length; i++) {
            const t = toks[i];

            if (
                t.type !== "inline" ||
                toks[i - 1].type !== "paragraph_open" ||
                toks[i - 2].type !== "list_item_open"
            )
                continue;

            const m = /^\[([ xX])\]\s*/.exec(t.content);

            if (!m) continue;

            const first = t.children[0];

            if (!first || first.type !== "text") continue;

            first.content = first.content.replace(/^\[([ xX])\]\s*/, "");

            const box = new state.Token("html_inline", "", 0);
            const done = m[1] !== " ";

            box.content = `<span class="task${done ? " done" : ""}" role="img" aria-label="${done ? "done" : "to do"}"></span>`;

            t.children.unshift(box);
            toks[i - 2].attrJoin("class", "task-item");
        }
    });

    // rewrite repo-relative links to where those files live on the site
    const rewrite = (href, env) => {
        if (!href || /^[a-z]+:|^\/\//i.test(href) || href.startsWith("#"))
            return href;

        const [raw, hash] = href.split("#");

        let p = raw;
        try {
            p = decodeURI(raw);
        } catch {}

        p = p.startsWith("/")
            ? p.slice(1)
            : path.posix.normalize(
                  path.posix.join(path.posix.dirname(env.doc.path), p),
              );
        p = p.replace(/\/$/, "");

        const target = pathmap[p];
        if (target) {
            if (/^https?:/.test(target))
                return target + (hash ? "#" + hash : "");

            const [tp, th] = target.split("#");

            return relUrl(
                tp + (hash || th ? "#" + (hash ? slugify(hash) : th) : ""),
                env.root,
            );
        }

        return repoBlob(p) + (hash ? "#" + hash : "");
    };

    md.core.ruler.after("inline", "kb_links", (state) => {
        if (!state.env?.doc) return;

        const walk = (tokens) => {
            for (const t of tokens) {
                if (t.type === "link_open") {
                    const href = t.attrGet("href");
                    const out = rewrite(href, state.env);

                    t.attrSet("href", out);

                    if (/^https?:/.test(out)) t.attrSet("rel", "noopener");
                } else if (t.type === "image") {
                    t.attrSet("src", rewrite(t.attrGet("src"), state.env));
                    t.attrSet("loading", "lazy");
                }

                if (t.children) walk(t.children);
            }
        };

        walk(state.tokens);
    });

    const fence = md.renderer.rules.fence;

    md.renderer.rules.fence = (tokens, idx, opts, env, self) => {
        const t = tokens[idx];

        if (t.info.trim() === "mermaid")
            return `<pre class="mermaid">${esc(t.content)}</pre>\n`;

        return fence(tokens, idx, opts, env, self);
    };

    md.renderer.rules.table_open = () =>
        '<div class="scroll table-wrap"><table>\n';
    md.renderer.rules.table_close = () => "</table></div>\n";

    return md;
}

const md = makeMarkdown();
const docCache = new Map();

function renderDoc(doc, root) {
    const key = doc.path + "|" + root;

    if (docCache.has(key)) return docCache.get(key);

    const html = md.render(doc.body, { doc, root, demote: doc.demote });
    const toc = [];
    const re = /<h([23]) id="([^"]+)"[^>]*>([\s\S]*?)<\/h\1>/g;

    let m;

    while ((m = re.exec(html))) {
        toc.push({
            level: Number(m[1]),
            id: m[2],
            text: m[3]
                .replace(/<[^>]+>/g, "")
                .replace(/&amp;/g, "&")
                .trim(),
        });
    }

    const out = { html, toc };
    docCache.set(key, out);

    return out;
}

// plain-text sections of a document, for search indexing
function docSections(doc) {
    const { html } = renderDoc(doc, "");
    const parts = html.split(/(?=<h[2-4] id=")/);
    const sections = [];

    for (const part of parts) {
        const h = /^<h[2-4] id="([^"]+)"[^>]*>([\s\S]*?)<\/h[2-4]>/.exec(part);

        const text = part
            .replace(/<span class="sr">[\s\S]*?<\/span>/g, "")
            .replace(/<svg[\s\S]*?<\/svg>/g, "")
            .replace(/<[^>]+>/g, " ")
            .replace(/&[a-z#0-9]+;/g, " ")
            .replace(/\s+/g, " ")
            .trim();

        sections.push({
            id: h ? h[1] : null,
            title: h ? h[2].replace(/<[^>]+>/g, "").trim() : null,
            text,
        });
    }

    return sections;
}

export default function (eleventyConfig) {
    eleventyConfig.setLibrary("md", md);

    eleventyConfig.addPassthroughCopy({ "site/assets": "assets" });
    eleventyConfig.addPassthroughCopy({ generated: "g" });
    eleventyConfig.addPassthroughCopy({
        "node_modules/@google/model-viewer/dist/model-viewer.min.js":
            "assets/vendor/model-viewer.min.js",
        "node_modules/mermaid/dist/mermaid.min.js":
            "assets/vendor/mermaid.min.js",
    });

    for (const w of [400, 600, 800]) {
        eleventyConfig.addPassthroughCopy({
            [`node_modules/@fontsource/libre-franklin/files/libre-franklin-latin-${w}-normal.woff2`]: `assets/fonts/libre-franklin-${w}.woff2`,
        });
    }

    eleventyConfig.addGlobalData("fileLinks", FILE_LINKS);
    eleventyConfig.addGlobalData("codeowners", () => {
        const p = "generated/api/CODEOWNERS";
        return fs.existsSync(p) ? fs.readFileSync(p, "utf8") : "";
    });

    eleventyConfig.addGlobalData("eleventyComputed", {
        root: (data) => rootFor(data.page?.url),
    });

    eleventyConfig.addFilter("rel", function (url, root) {
        return relUrl(url, root ?? this.ctx?.root ?? rootFor(this.page?.url));
    });

    eleventyConfig.addFilter("renderDoc", (doc, root) => renderDoc(doc, root));
    eleventyConfig.addFilter("docSections", (doc) => docSections(doc));
    eleventyConfig.addFilter("slug", slugify);
    eleventyConfig.addFilter("json", (v) => JSON.stringify(v));
    eleventyConfig.addFilter("where", (arr, key, val) =>
        (arr || []).filter((x) =>
            val === undefined ? x[key] : x[key] === val,
        ),
    );

    eleventyConfig.addFilter("whereIn", (arr, key, val) =>
        (arr || []).filter((x) => (x[key] || []).includes(val)),
    );

    eleventyConfig.addFilter("notIn", (arr, key, val) =>
        (arr || []).filter((x) => !(x[key] || []).includes(val)),
    );

    eleventyConfig.addFilter("byIds", (ids, arr) =>
        (ids || [])
            .map((id) => (arr || []).find((x) => x.id === id))
            .filter(Boolean),
    );

    eleventyConfig.addFilter("find", (arr, key, val) =>
        (arr || []).find((x) => x[key] === val),
    );

    eleventyConfig.addFilter("edgesFor", (edges, k) =>
        (edges || []).filter((e) => e.a === k || e.b === k),
    );

    // [[value, label, count], ...] for filter chips. `labels` is an object or a
    // list of records with key/short (subsystems); its order is kept.
    eleventyConfig.addFilter("facet", (items, field, labels) => {
        const counts = new Map();
        for (const it of items || []) {
            const v = it[field];

            for (const x of Array.isArray(v) ? v : [v])
                if (x != null && x !== "")
                    counts.set(x, (counts.get(x) || 0) + 1);
        }

        let order;
        if (Array.isArray(labels)) order = labels.map((s) => [s.key, s.short]);
        else if (labels) order = Object.entries(labels);
        else order = [...counts.keys()].sort().map((k) => [k, k]);

        return order
            .filter(([k]) => counts.has(k))
            .map(([k, l]) => [k, l, counts.get(k)]);
    });

    eleventyConfig.addFilter("boardDatasheets", (sheets, slug) =>
        (sheets || []).filter((d) => d.used_on.some((u) => u.slug === slug)),
    );

    eleventyConfig.addFilter("webOnlyParts", (bom) =>
        (bom || []).filter(
            (r) => !r.datasheets?.length && /^https?:/.test(r.datasheet || ""),
        ),
    );

    eleventyConfig.addFilter("pluck", (arr, key) =>
        (arr || []).map((x) => x[key]),
    );

    eleventyConfig.addFilter("uniq", (arr) => [...new Set(arr || [])]);
    eleventyConfig.addFilter("take", (arr, n) => (arr || []).slice(0, n));
    eleventyConfig.addFilter("sortBy", (arr, key, desc) =>
        [...(arr || [])].sort(
            (a, b) =>
                (String(a[key] ?? "") < String(b[key] ?? "") ? -1 : 1) *
                (desc ? -1 : 1),
        ),
    );

    eleventyConfig.addFilter("sum", (arr, key) =>
        (arr || []).reduce((s, x) => s + (Number(key ? x[key] : x) || 0), 0),
    );

    eleventyConfig.addFilter(
        "plural",
        (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`,
    );

    eleventyConfig.addFilter("niceDate", (d) => {
        if (!d) return "";

        const dt = new Date(String(d).slice(0, 10) + "T12:00:00Z");

        return isNaN(dt)
            ? d
            : dt.toLocaleDateString("en-US", {
                  year: "numeric",
                  month: "short",
                  day: "numeric",
                  timeZone: "UTC",
              });
    });

    eleventyConfig.addFilter("refs", (refs, max = 12) => {
        refs = refs || [];

        return refs.length > max
            ? refs.slice(0, max).join(", ") + ` +${refs.length - max}`
            : refs.join(", ");
    });

    eleventyConfig.addFilter(
        "initials",
        (s) =>
            String(s || "?")
                .replace(/[^A-Za-z0-9 _-]/g, "")
                .split(/[\s_-]+/)
                .filter(Boolean)
                .slice(0, 2)
                .map((w) => w[0].toUpperCase())
                .join("") || "?",
    );

    return {
        dir: {
            input: "site",
            output: "_site",
            includes: "_includes",
            data: "_data",
        },
        templateFormats: ["njk", "11ty.js", "md"],
        htmlTemplateEngine: "njk",
    };
}
