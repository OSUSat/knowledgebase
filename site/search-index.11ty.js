// Builds search-index.json: one entry per page, document section, board,
// schematic sheet, datasheet, part, model, issue and person. Every entry links
// to the exact place it describes.
//   t title · k kind · p parent/context · x short description · b body text · u url
export default class {
  data() {
    return { permalink: "search-index.json", eleventyExcludeFromCollections: true };
  }

  render({ kb }) {
    const out = [];
    const add = (e) => out.push(Object.fromEntries(Object.entries(e).filter(([, v]) => v !== undefined && v !== null && v !== "")));
    const subName = Object.fromEntries(kb.subsystems.map((s) => [s.key, s.short]));
    const subs = (keys) => (keys || []).map((k) => subName[k]).filter(Boolean).join(", ");
    const cut = (s, n) => (s && s.length > n ? s.slice(0, n) : s);

    for (const [u, t, x] of [
      ["", "Home", "Start page"],
      ["subsystems/", "Subsystems", "Subsystem map, interfaces and who to talk to"],
      ["work/", "Find work", "Good first issues, design reviews, open issues"],
      ["standards/", "Standards & documents", "Registry of guidelines, checklists, templates, ICDs"],
      ["hardware/", "Hardware", "Every board: renders, schematics, BOM"],
      ["datasheets/", "Datasheets & references", "Datasheets, app notes, specs, research papers"],
      ["parts/", "Parts catalog", "Every component on every board"],
      ["cad/", "CAD", "3D models"],
      ["firmware/", "Firmware", "Firmware projects"],
      ["about/", "About this site", "How it's built, becoming a delegate, open hours, build health"],
      ["about/#become-a-delegate", "Become a delegate", "Open a pull request to subsystems.yml"],
      ["about/#open-hours", "Open hours", "Drop-in co-working with stewards"],
    ]) add({ t, k: "Page", x, u });

    for (const s of kb.subsystems) {
      add({ t: s.name, k: "Subsystem", p: s.short, x: s.description, u: s.url, b: (s.keywords || []).join(" ") });
      for (const d of s.delegates) {
        add({ t: d.github ? "@" + d.github : d.discord, k: "Person", x: `Delegate for ${s.name}${d.discord && d.github ? " · Discord " + d.discord : ""}`, u: s.url + "#delegates" });
      }
    }
    for (const e of kb.graph.edges) {
      add({ t: `${subName[e.a]} ↔ ${subName[e.b]}`, k: "Interface", x: (e.what || []).join("; ") || (e.icd ? e.icd.title : "No ICD yet"), u: "subsystems/#" + e.id });
    }

    for (const d of kb.docs) {
      const sections = this.docSections(d);
      add({ t: d.title, k: "Document", p: `${d.type_label}${d.subsystems.length ? " · " + subs(d.subsystems) : ""}`, x: d.summary, u: d.url, b: cut(sections[0]?.text, 1200) + " " + d.path + " " + d.authors.join(" ") });
      for (const s of sections.slice(1)) {
        if (!s.id || !s.title) continue;
        add({ t: s.title, k: "Section", p: d.title, u: `${d.url}#${s.id}`, b: cut(s.text.replace(s.title, "").trim(), 1500) });
      }
    }

    for (const b of kb.boards) {
      const dims = b.stats.width_mm ? `${b.stats.width_mm} × ${b.stats.height_mm} mm` : "";
      add({ t: b.title, k: "Board", p: subs(b.subsystems), x: [dims, b.stats.layers ? b.stats.layers + " layers" : "", b.dir].filter(Boolean).join(" · "), u: b.url, b: b.project + " " + b.kind });
      for (const s of b.schematics) add({ t: s.name, k: "Schematic sheet", p: b.title, u: `${b.url}#${s.id}`, b: s.path });
    }

    for (const d of kb.datasheets) {
      add({
        t: d.name, k: d.category_label, p: [d.manufacturer, subs(d.subsystems)].filter(Boolean).join(" · "), x: d.description, u: "datasheets/#" + d.id,
        b: [d.filename, ...d.parts, ...d.used_on.map((u) => u.title + " " + u.refs.join(" "))].join(" "),
      });
    }

    for (const p of kb.parts) {
      if (p.minor) continue; // thousands of 10k resistors help nobody; they're still on the parts page
      add({
        t: p.name, k: "Part", p: p.boards.map((b) => b.title).join(", "), x: p.description, u: "parts/#" + p.id,
        b: [p.mpn, p.manufacturer, ...p.footprints, ...p.boards.flatMap((b) => b.refs)].join(" "),
      });
    }

    for (const c of kb.cad) add({ t: c.name, k: "CAD model", p: c.kind === "component" ? "Component model" : "Mechanical part", u: "cad/#" + c.id, b: c.locations.map((l) => l.path).join(" ") });
    for (const f of kb.firmware) add({ t: f.title, k: "Firmware", x: f.path, u: "firmware/#" + f.id, b: f.modules.join(" ") });
    for (const i of kb.issues) {
      add({ t: `#${i.number} ${i.clean_title}`, k: i.is_pr ? "Pull request" : "Issue", p: subs(i.subsystems), x: i.labels.join(", "), u: "work/#issue-" + i.number, b: i.title });
    }
    return JSON.stringify(out);
  }
}
