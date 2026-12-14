# OSUSat Knowledge Base

A static website generated from the [osusat/cubesat](https://github.com/osusat/cubesat) repository.

Artifacts:

- **Subsystems:** a page for each subsystem with delegates, open work, boards, documents, datasheets, parts, firmware, CAD and interfaces, and a graph that shows how the subsystems connect.
- **Standards registry:** catalogs every Markdown document with filters for type, subsystem and status.
- **Hardware:** sorts every KiCad project with 3D renders, an interactive 3D model, schematic sheets, a schematic PDF, and a BOM.
- **Datasheets:** catalogs PDFs in the repo, sorted by datasheets, guides, specs and research.
- **Parts catalog:** all BOMs merged, with each part linked to its datasheet
- **CAD:** STEP files converted to web 3D models.
- **Find work:** GitHub issues and PRs sorted into subsystems.
- **Search:** search over pages, document sections, boards, schematic sheets, datasheets, parts, issues and people, etc.
- `g/api/subsystems.json` for programmatic access.

## How it works

```
cubesat repo ──► prebuild (Python) ──► site/_data/kb/*.json + generated/ ──► Eleventy ──► _site/ ──► GitHub Pages
                 walks & interprets       data           renders, SVGs,       templates
                 the repo, runs           for pages      models, thumbs
                 kicad-cli etc.
```

1. **`prebuild/`**: the build step. It walks the repo and tries to understand what it finds:
   - `subsystems.py` reads `governance/subsystems.yml`
   - `docs.py` reads document headers or tries to infer them
   - `kicad.py` uses `kicad-cli` to create renders, GLB models, schematic SVGs and PDFs, and BOMs, and reads board size and layer count from the `.kicad_pcb`.
   - `pdfs.py` reads PDF metadata and first-page text (Poppler) for names, descriptions, manufacturers, part families and thumbnails.
   - `parts.py` merges BOMs and matches parts to datasheets by prefix (`TPS22810` ↔ `TPS22810DRV`), base part number (`MP28167-A` ↔ `MP28167GQ-A`), families (`RFM95/96/97/98` ↔ `RFM96W`), or the schematic's datasheet URL.
   - `cad.py` converts STEP files with OpenCascade (`scripts/step2glb.mjs`), and finds firmware projects.
   - `github.py` fetches open issues
   - `graph.py` creates out the subsystem map

2. **`site/`**: Eleventy templates. Pages are generated from the JSON and Markdown is rendered.

## Running it

You need Python 3.10+ with PyYAML, Node 20+, `kicad-cli` (KiCad 8+), `poppler-utils`, ImageMagick, and `rsvg-convert`.

```sh
npm install
python3 -m prebuild --source ../cubesat    # could take a while the first time
npx eleventy --serve                       # http://localhost:8080
```

Options: `--fast` (low-quality renders), `--offline` (no GitHub issues), `--pdfs link` (link PDFs to GitHub instead of hosting them), and `KB_LINKS=file npx eleventy` (URLs end in `index.html`).

Helpers for the RFC rollout:

```sh
python3 -m prebuild headers            # print a suggested header for documents that don't have one
python3 -m prebuild headers --write    # insert them into the cubesat checkout
python3 -m prebuild codeowners --write # write .github/CODEOWNERS from subsystems.yml
```

## Deploying

`.github/workflows/deploy.yml` checks out `osusat/cubesat`, installs tools, builds, and publishes to GitHub Pages. It runs every 6 hours or when cubesat sends a `repository_dispatch` of type `cubesat-updated`.

## Maintaining


| To get… | Do this in the cubesat repo |
| --- | --- |
| A document filed correctly | Add the RFC 2 header (`title`, `type`, `subsystems`, `status`, `authors`, `updated`) |
| A datasheet linked to boards | Put it in `<subsystem>/<version>/documentation/datasheets/` and name it after the part number |
| An issue on a subsystem page | Label it `subsystem: eps`, or start the title with `[EPS]` |
| A line on the subsystem graph | Add `interfaces:` (with `icd:`) to the subsystem in `subsystems.yml` |
| CAD on the site | Commit STEP files (under `structures/` for mechanical parts) |
