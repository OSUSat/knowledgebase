// OSUSat knowledge base: copy links, search, filters, 3D viewer, diagrams.
{
    const body = document.body;
    const ROOT = body.dataset.root || "";
    const FILE_LINKS = body.dataset.fileLinks === "true";
    const $ = (s, el = document) => el.querySelector(s);
    const $$ = (s, el = document) => [...el.querySelectorAll(s)];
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

    // Site-root-relative url -> link from this page.
    const rel = (u) => {
        if (/^[a-z]+:/i.test(u)) return u;
        let [p, h] = u.split("#");
        if (FILE_LINKS && (p === "" || p.endsWith("/"))) p += "index.html";
        return (ROOT + p || "./") + (h ? "#" + h : "");
    };

    // ------------------------------------------------------------ toast
    const toastEl = $(".toast");
    let toastTimer;
    const toast = (msg) => {
        if (!toastEl) return;
        toastEl.textContent = msg;
        toastEl.classList.add("show");
        clearTimeout(toastTimer);
        toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2200);
    };

    // ------------------------------------------------------------ deep links
    const reveal = (id) => {
        const el = id && document.getElementById(id);
        if (!el) return;
        // a filtered-out item or a closed <details> must become visible first
        if (el.hidden || el.closest("[hidden]")) {
            const box = el.closest("[data-filter]");
            if (box) box.dispatchEvent(new CustomEvent("kb:reset"));
        }
        for (
            let d = el.closest("details");
            d;
            d = d.parentElement?.closest("details")
        )
            d.open = true;
        el.scrollIntoView({ block: "start" });
        el.classList.remove("flash");
        void el.offsetWidth;
        el.classList.add("flash");
    };

    const copyText = async (text) => {
        try {
            await navigator.clipboard.writeText(text);
            return true;
        } catch {
            try {
                const ta = Object.assign(document.createElement("textarea"), {
                    value: text,
                });
                ta.style.cssText = "position:fixed;opacity:0";
                document.body.append(ta);
                ta.select();
                const ok = document.execCommand("copy");
                ta.remove();
                return ok;
            } catch {
                return false;
            }
        }
    };

    document.addEventListener("click", async (e) => {
        const a = e.target.closest("a.cp");
        if (!a) return;
        e.preventDefault();
        const id = decodeURIComponent(a.getAttribute("href").slice(1));
        const url = new URL("#" + encodeURIComponent(id), location.href).href;
        try {
            history.replaceState(null, "", "#" + id);
        } catch {}
        reveal(id);
        toast((await copyText(url)) ? "Link copied" : url);
    });
    window.addEventListener("hashchange", () =>
        reveal(decodeURIComponent(location.hash.slice(1))),
    );
    if (location.hash)
        requestAnimationFrame(() =>
            reveal(decodeURIComponent(location.hash.slice(1))),
        );

    // ------------------------------------------------------------ search
    let index = null;
    let loading = null;
    const loadIndex = () =>
        (loading ||= fetch(ROOT + "search-index.json")
            .then((r) => r.json())
            .then((d) => {
                index = d.map((x) => ({
                    ...x,
                    _t: x.t.toLowerCase(),
                    _x: (x.x || "").toLowerCase(),
                    _b: (x.b || "").toLowerCase(),
                    _k: (x.k || "").toLowerCase(),
                }));
                return index;
            })
            .catch(() => (index = [])));

    const KIND_WEIGHT = {
        Subsystem: 6,
        Board: 5,
        Document: 5,
        Datasheet: 4,
        Part: 3,
        Page: 6,
        Person: 5,
    };
    const search = (q, limit = 40) => {
        const words = q.toLowerCase().split(/\s+/).filter(Boolean);
        if (!words.length || !index) return [];
        const out = [];
        for (const e of index) {
            let score = 0;
            let ok = true;
            for (const w of words) {
                let s = 0;
                const ti = e._t.indexOf(w);
                if (ti === 0) s = 12;
                else if (ti > 0) s = /[\s\-_/(·:]/.test(e._t[ti - 1]) ? 9 : 5;
                else if (e._x.includes(w)) s = 3;
                else if (e._k.includes(w)) s = 2;
                else if (e._b.includes(w)) s = 1;
                if (!s) {
                    ok = false;
                    break;
                }
                score += s;
            }
            if (!ok) continue;
            if (e._t === q.toLowerCase()) score += 20;
            score += (KIND_WEIGHT[e.k] || 0) / 2 - (e.u.includes("#") ? 1 : 0);
            out.push([score, e]);
        }
        out.sort((a, b) => b[0] - a[0]);
        return out.slice(0, limit).map((x) => x[1]);
    };
    const mark = (text, q) => {
        let h = esc(text);
        for (const w of q.split(/\s+/).filter((w) => w.length > 1)) {
            h = h.replace(
                new RegExp(
                    `(${w.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`,
                    "ig",
                ),
                "<mark>$1</mark>",
            );
        }
        return h;
    };
    const snippet = (e, q) => {
        if (e.x) return e.x;
        if (!e.b) return "";
        const w = q
            .toLowerCase()
            .split(/\s+/)
            .find((w) => e._b.includes(w));
        if (!w) return e.b.slice(0, 120);
        const i = e._b.indexOf(w);
        return (i > 40 ? "…" : "") + e.b.slice(Math.max(0, i - 40), i + 100);
    };
    const resultHTML = (e, q) =>
        `<a href="${esc(rel(e.u))}"><span class="k">${esc(e.k)}${e.p ? " · " + esc(e.p) : ""}</span><b>${mark(e.t, q)}</b>` +
        `<span class="x">${mark(snippet(e, q), q)}</span></a>`;

    for (const form of $$("form.search")) {
        const input = $("input", form);
        const box = $(".results", form);
        let sel = -1;
        const render = async () => {
            const q = input.value.trim();
            if (!q) {
                box.classList.remove("open");
                return;
            }
            await loadIndex();
            const hits = search(q, 12);
            sel = -1;
            box.innerHTML = hits.length
                ? hits.map((e) => resultHTML(e, q)).join("") +
                  `<a href="${esc(rel("search/"))}#${encodeURIComponent("q-" + q)}"><b>See all results for “${esc(q)}”</b></a>`
                : `<div class="none">Nothing found for “${esc(q)}”. Try fewer or different words.</div>`;
            box.classList.add("open");
        };
        input.addEventListener("focus", loadIndex, { once: true });
        input.addEventListener("input", render);
        input.addEventListener("keydown", (e) => {
            const links = $$("a", box);
            if (e.key === "ArrowDown" || e.key === "ArrowUp") {
                e.preventDefault();
                if (!box.classList.contains("open")) {
                    if (input.value.trim()) render();
                    return;
                }
                if (!links.length) return;
                sel =
                    (sel + (e.key === "ArrowDown" ? 1 : -1) + links.length) %
                    links.length;
                links.forEach((l, i) => l.classList.toggle("sel", i === sel));
                links[sel]?.scrollIntoView({ block: "nearest" });
            } else if (e.key === "Escape") {
                box.classList.remove("open");
            }
        });
        form.addEventListener("submit", (e) => {
            e.preventDefault();
            const links = $$("a", box);
            const target = links[sel >= 0 ? sel : 0];
            if (target) location.href = target.href;
        });
        document.addEventListener("click", (e) => {
            if (!form.contains(e.target)) box.classList.remove("open");
        });
    }

    // full results page: search/#q-words
    const page = $("#search-page");
    if (page) {
        const input = $("input", page);
        const out = $("#search-results", page);
        const run = async () => {
            const q = input.value.trim();
            await loadIndex();
            if (!q) {
                out.innerHTML = "";
                return;
            }
            const hits = search(q, 200);
            const groups = {};
            for (const h of hits) (groups[h.k] ||= []).push(h);
            out.innerHTML = hits.length
                ? `<p class="count">${hits.length}${hits.length === 200 ? "+" : ""} results</p>` +
                  Object.entries(groups)
                      .map(
                          ([k, list]) =>
                              `<h2>${esc(k)}</h2><ul class="list">` +
                              list
                                  .map(
                                      (e) =>
                                          `<li class="hit"><div class="t"><a href="${esc(rel(e.u))}">${mark(e.t, q)}</a></div>${e.p ? `<div class="meta">${esc(e.p)}</div>` : ""}<p>${mark(snippet(e, q), q)}</p></li>`,
                                  )
                                  .join("") +
                              "</ul>",
                      )
                      .join("")
                : `<p class="empty">Nothing found for “${esc(q)}”.</p>`;
        };
        const fromHash = () => {
            const h = decodeURIComponent(location.hash.slice(1));
            if (h.startsWith("q-")) {
                input.value = h.slice(2);
                run();
            }
        };
        input.addEventListener("input", () => {
            run();
            try {
                history.replaceState(
                    null,
                    "",
                    "#q-" + encodeURIComponent(input.value.trim()),
                );
            } catch {}
        });
        // ↑/↓ from the box moves through the results, Enter opens the one picked.
        let sel = -1;
        const pick = (links, i) => {
            sel = i;
            links.forEach((l, j) =>
                l.closest(".hit").classList.toggle("sel", j === i),
            );
            if (i < 0) {
                input.focus();
                return;
            }
            links[i].focus({ preventScroll: true });
            links[i].closest(".hit").scrollIntoView({ block: "nearest" });
        };
        page.addEventListener("keydown", (e) => {
            if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
            const links = $$(".hit .t a", out);
            if (!links.length) return;
            e.preventDefault();
            const cur = links.indexOf(document.activeElement);
            const at =
                cur >= 0 ? cur : document.activeElement === input ? -1 : sel;
            pick(
                links,
                Math.max(
                    -1,
                    Math.min(
                        links.length - 1,
                        at + (e.key === "ArrowDown" ? 1 : -1),
                    ),
                ),
            );
        });
        input.addEventListener("keydown", (e) => {
            if (e.key !== "Enter") return;
            const first = $(".hit .t a", out);
            if (first) location.href = first.href;
        });
        out.addEventListener("focusout", () =>
            requestAnimationFrame(() => {
                if (!out.contains(document.activeElement))
                    $$(".hit.sel", out).forEach((h) =>
                        h.classList.remove("sel"),
                    );
            }),
        );
        input.addEventListener("input", () => {
            sel = -1;
        });
        window.addEventListener("hashchange", fromHash);
        fromHash();
        input.focus();
    }

    // ------------------------------------------------------------ filter lists
    for (const box of $$("[data-filter]")) {
        const items = $$("[data-item]", box);
        const q = $("[data-q]", box);
        const count = $("[data-count]", box);
        const toggles = $$("input[data-toggle]", box);
        const groups = {};
        for (const chip of $$(".chip[data-f]", box))
            (groups[chip.dataset.f] ||= []).push(chip);
        const text = new Map(
            items.map((el) => [
                el,
                (el.dataset.text || el.textContent).toLowerCase(),
            ]),
        );
        const apply = () => {
            const words = (q?.value || "")
                .toLowerCase()
                .split(/\s+/)
                .filter(Boolean);
            const active = Object.fromEntries(
                Object.entries(groups).map(([f, chips]) => [
                    f,
                    chips.find(
                        (c) =>
                            c.getAttribute("aria-pressed") === "true" &&
                            c.dataset.v,
                    )?.dataset.v,
                ]),
            );
            let n = 0;
            for (const el of items) {
                let show = words.every((w) => text.get(el).includes(w));
                for (const [f, v] of Object.entries(active)) {
                    const have = " " + (el.dataset[f] || "") + " ";
                    // "all" marks things that apply everywhere (program-wide standards)
                    if (v && show)
                        show =
                            have.includes(" " + v + " ") ||
                            have.includes(" all ");
                }
                for (const t of toggles) {
                    if (
                        show &&
                        !t.checked &&
                        el.dataset[t.dataset.toggle] === "1"
                    )
                        show = false;
                }
                el.hidden = !show;
                if (show) n++;
            }
            for (const sec of $$("[data-group]", box))
                sec.hidden = !$$("[data-item]", sec).some((el) => !el.hidden);
            if (count) count.textContent = `${n} of ${items.length}`;
            const none = $("[data-none]", box);
            if (none) none.hidden = n > 0;
        };
        for (const [, chips] of Object.entries(groups)) {
            for (const chip of chips) {
                chip.addEventListener("click", () => {
                    for (const c of chips)
                        c.setAttribute("aria-pressed", String(c === chip));
                    apply();
                });
            }
        }
        q?.addEventListener("input", apply);
        toggles.forEach((t) => t.addEventListener("change", apply));
        box.addEventListener("kb:reset", () => {
            if (q) q.value = "";
            for (const chips of Object.values(groups))
                chips.forEach((c, i) =>
                    c.setAttribute("aria-pressed", String(i === 0)),
                );
            toggles.forEach((t) => (t.checked = true));
            apply();
        });
        apply();
    }

    // ------------------------------------------------------------ BOM prices (loaded when the BOM is near)
    // Unit prices come from jlcsearch (a community mirror of the JLCPCB/LCSC
    // parts library), the one source that answers browsers directly.
    // Loading fees follow JLCPCB Economic PCBA: basic and preferred extended
    // parts load free, every other extended part costs a fee once per order.
    // Check https://jlcpcb.com/help/article/pcb-assembly-price if this changes.
    const EXTENDED_FEE = 3;
    const TIER = {
        basic: "Basic",
        preferred: "Preferred ext.",
        extended: "Extended",
    };
    for (const box of $$("[data-bom]")) {
        const totalEl = $("[data-bom-total]", box);
        const rows = $$("tr[data-lcsc]", box);
        if (!totalEl || !rows.length) continue;
        const usd = (n, min = 2) =>
            "$" +
            n.toLocaleString("en-US", {
                minimumFractionDigits: min,
                maximumFractionDigits: n < 0.1 ? 4 : n < 10 ? 3 : 2,
            });
        const CACHE = "kb-lcsc-part:";
        const DAY = 864e5;
        const price = async (pn) => {
            try {
                const hit = JSON.parse(
                    localStorage.getItem(CACHE + pn) || "null",
                );
                if (hit && Date.now() - hit.t < DAY) return hit.v;
            } catch {}
            const r = await fetch(
                `https://jlcsearch.tscircuit.com/api/search?q=${encodeURIComponent(pn)}&limit=1`,
            );
            if (!r.ok) throw new Error(r.status);
            const c = (await r.json()).components?.[0];
            const v =
                c && "C" + c.lcsc === pn && typeof c.price === "number"
                    ? {
                          p: c.price,
                          tier: c.is_basic
                              ? "basic"
                              : c.is_preferred
                                ? "preferred"
                                : "extended",
                      }
                    : null;
            try {
                localStorage.setItem(
                    CACHE + pn,
                    JSON.stringify({ t: Date.now(), v }),
                );
            } catch {}
            return v;
        };
        const load = async () => {
            totalEl.innerHTML = `<span class="muted small">Loading LCSC prices… 0 of ${rows.length}</span>`;
            let total = 0,
                priced = 0,
                done = 0;
            const missing = [];
            const extended = new Set();
            const queue = [...rows];
            const worker = async () => {
                for (let tr; (tr = queue.shift());) {
                    const pn = tr.dataset.lcsc;
                    const qty = Number(tr.dataset.qty) || 0;
                    const unit = $("[data-unit]", tr),
                        line = $("[data-line]", tr);
                    let v = null;
                    try {
                        v = await price(pn);
                    } catch {}
                    if (v == null) {
                        missing.push(pn);
                        unit.innerHTML =
                            '<span class="muted" title="No price found for ' +
                            esc(pn) +
                            '">—</span>';
                    } else {
                        const { p, tier } = v;
                        unit.innerHTML = `${usd(p)}<br><span class="tier ${tier}">${TIER[tier]}</span>`;
                        line.textContent = usd(p * qty);
                        if (tr.hasAttribute("data-dnp"))
                            line.classList.add("muted");
                        else {
                            total += p * qty;
                            priced++;
                            if (tier === "extended") extended.add(pn);
                        }
                    }
                    totalEl.innerHTML = `<span class="muted small">Loading LCSC prices… ${++done} of ${rows.length}</span>`;
                }
            };
            await Promise.all(Array.from({ length: 6 }, worker));
            const all = $$("tr[data-item]", box).filter(
                (tr) => !tr.hasAttribute("data-dnp"),
            ).length;
            const fees = extended.size * EXTENDED_FEE;
            totalEl.innerHTML =
                `<b>Estimated parts cost per board: ${usd(total)}</b><br>` +
                `<b>Extended part loading fees: ${usd(fees)}</b> <span class="muted small">(${extended.size} extended part${extended.size === 1 ? "" : "s"} × ${usd(EXTENDED_FEE)})</span><br>` +
                `<b>Estimated total: ${usd(total + fees)}</b><br><span class="muted small">` +
                `${priced} of ${all} could be priced. ` +
                (all > priced
                    ? "Parts without LCSC PN are not counted. "
                    : "") +
                (missing.length
                    ? `No price for ${missing.map(esc).join(", ")}. `
                    : "") +
                "DNP parts are not included in the totals. </span>";
        };
        if (!("IntersectionObserver" in window)) {
            load();
            continue;
        }
        const io = new IntersectionObserver(
            (es) => {
                if (es.some((e) => e.isIntersecting)) {
                    io.disconnect();
                    load();
                }
            },
            { rootMargin: "400px 0px" },
        );
        io.observe(box);
    }

    // ------------------------------------------------------------ 3D viewer (loaded on demand)
    let mvLoading = null;
    const loadModelViewer = () =>
        (mvLoading ||= new Promise((res, rej) => {
            const s = document.createElement("script");
            s.type = "module";
            s.src = ROOT + "assets/vendor/model-viewer.min.js";
            s.onload = res;
            s.onerror = rej;
            document.head.append(s);
        }));
    document.addEventListener("click", async (e) => {
        const btn = e.target.closest("[data-load-model]");
        if (!btn) return;
        const holder = btn.closest(".viewer");
        btn.disabled = true;
        btn.textContent = "Loading 3D model…";
        try {
            await loadModelViewer();
            const mv = document.createElement("model-viewer");
            mv.setAttribute("src", btn.dataset.loadModel);
            mv.setAttribute("camera-controls", "");
            mv.setAttribute("touch-action", "pan-y");
            mv.setAttribute("shadow-intensity", "0.6");
            mv.setAttribute("exposure", "1.05");
            mv.setAttribute("environment-image", "neutral");
            mv.setAttribute(
                "camera-orbit",
                btn.dataset.orbit || "-30deg 55deg auto",
            );
            mv.setAttribute("alt", btn.dataset.alt || "3D model");
            mv.addEventListener("progress", (ev) => {
                btn.textContent = `Loading 3D model… ${Math.round(ev.detail.totalProgress * 100)}%`;
            });
            mv.addEventListener("error", () => {
                holder.innerHTML =
                    '<p class="start">The 3D model could not be shown in this browser.</p>';
            });
            mv.addEventListener(
                "load",
                () => holder.querySelector(".start")?.remove(),
                { once: true },
            );
            holder.append(mv);
        } catch {
            btn.textContent = "3D viewer unavailable";
        }
    });

    // ------------------------------------------------------------ gallery arrows
    for (const nav of $$(".gallery-nav")) {
        const g = document.getElementById(nav.dataset.for);
        const step = (dir) =>
            g.scrollBy({ left: dir * g.clientWidth * 0.8, behavior: "smooth" });
        $$("button", nav).forEach((b) =>
            b.addEventListener("click", () => step(Number(b.dataset.dir))),
        );
        g.addEventListener("keydown", (e) => {
            if (e.key === "ArrowRight") step(1);
            if (e.key === "ArrowLeft") step(-1);
        });
    }

    // long tables of contents start closed on phones
    if (innerWidth < 1000) $$("details.toc").forEach((d) => (d.open = false));

    // ------------------------------------------------------------ mermaid diagrams
    if ($("pre.mermaid")) {
        const s = document.createElement("script");
        s.src = ROOT + "assets/vendor/mermaid.min.js";
        s.onload = () => {
            const dark =
                (matchMedia("(prefers-color-scheme: dark)").matches &&
                    document.documentElement.dataset.theme !== "light") ||
                document.documentElement.dataset.theme === "dark";
            window.mermaid.initialize({
                startOnLoad: false,
                theme: dark ? "dark" : "neutral",
                securityLevel: "strict",
            });
            window.mermaid.run({ querySelector: "pre.mermaid" });
        };
        document.head.append(s);
    }
}

// ------------------------------------------------------------ subsystem map: line tooltips
{
    const wrap = document.querySelector(".map-wrap");
    const tip = wrap && wrap.querySelector(".map-tip");
    if (tip) {
        const fine = matchMedia("(hover: hover)").matches;
        let pinned = null;
        const line = (tag, cls, text) => {
            const el = document.createElement(tag);
            if (cls) el.className = cls;
            el.textContent = text;
            return el;
        };
        const show = (a, x, y) => {
            const has = a.dataset.has === "1";
            tip.replaceChildren(
                line("b", "", a.dataset.a),
                line("div", "", a.dataset.what),
                line(
                    "div",
                    "i",
                    has
                        ? "ICD: " + a.dataset.icd
                        : "No ICD yet — work across this boundary needs one",
                ),
                line(
                    "div",
                    "go",
                    has
                        ? fine
                            ? "Click to open the ICD"
                            : "Tap again to open the ICD"
                        : fine
                          ? "Click to see it in the list"
                          : "Tap again to see it in the list",
                ),
            );
            tip.hidden = false;
            const r = wrap.getBoundingClientRect();
            let left = x - r.left + 14,
                top = y - r.top + 14;
            left = Math.min(left, r.width - tip.offsetWidth - 4);
            if (top + tip.offsetHeight > r.height)
                top = y - r.top - tip.offsetHeight - 14;
            tip.style.left = Math.max(4, left) + "px";
            tip.style.top = Math.max(4, top) + "px";
        };
        const hide = () => {
            tip.hidden = true;
        };
        for (const a of wrap.querySelectorAll(".graph a.link")) {
            a.addEventListener("mousemove", (e) =>
                show(a, e.clientX, e.clientY),
            );
            a.addEventListener("mouseleave", hide);
            a.addEventListener("focus", () => {
                const b = a.getBoundingClientRect();
                show(a, b.left + b.width / 2, b.top + b.height / 2);
            });
            a.addEventListener("blur", hide);
            a.addEventListener("click", (e) => {
                if (!fine && pinned !== a) {
                    e.preventDefault();
                    pinned?.classList.remove("on");
                    pinned = a;
                    a.classList.add("on");
                    show(a, e.clientX, e.clientY);
                    return;
                }
                if (a.getAttribute("href").startsWith("#"))
                    document.getElementById("interfaces").open = true;
            });
        }
        document.addEventListener("click", (e) => {
            if (pinned && !e.target.closest(".graph a.link")) {
                pinned.classList.remove("on");
                pinned = null;
                hide();
            }
        });
    }
}
