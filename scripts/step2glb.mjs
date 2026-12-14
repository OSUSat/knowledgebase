// Convert a STEP file to a binary glTF (GLB) so the site can show it in 3D.
// Usage: node scripts/step2glb.mjs input.step output.glb
import { readFile } from "node:fs/promises";
import occtimportjs from "occt-import-js";
import { Document, NodeIO } from "@gltf-transform/core";

const [input, output] = process.argv.slice(2);
if (!input || !output) {
    console.error("usage: step2glb.mjs input.step output.glb");
    process.exit(2);
}

const occt = await occtimportjs();
const result = occt.ReadStepFile(new Uint8Array(await readFile(input)), {
    linearUnit: "millimeter",
    linearDeflectionType: "bounding_box_ratio",
    linearDeflection: 0.002,
    angularDeflection: 0.5,
});

if (!result.success || !result.meshes.length) {
    console.error("could not read STEP geometry");
    process.exit(1);
}

const doc = new Document();
const buffer = doc.createBuffer();
const scene = doc.createScene("model");
// STEP is Z-up in millimetres; glTF is Y-up in metres.
const root = doc
    .createNode("root")
    .setScale([0.001, 0.001, 0.001])
    .setRotation([-Math.SQRT1_2, 0, 0, Math.SQRT1_2]);
scene.addChild(root);

const materials = new Map();
const material = (rgb) => {
    const c = rgb || [0.72, 0.74, 0.77];
    const key = c.map((v) => v.toFixed(3)).join(",");

    if (!materials.has(key)) {
        materials.set(
            key,
            doc
                .createMaterial(key)
                .setBaseColorFactor([...c, 1])
                .setMetallicFactor(0.1)
                .setRoughnessFactor(0.6),
        );
    }

    return materials.get(key);
};

for (const m of result.meshes) {
    const pos = doc
        .createAccessor()
        .setType("VEC3")
        .setArray(new Float32Array(m.attributes.position.array))
        .setBuffer(buffer);

    const nrm = m.attributes.normal
        ? doc
              .createAccessor()
              .setType("VEC3")
              .setArray(new Float32Array(m.attributes.normal.array))
              .setBuffer(buffer)
        : null;
    const idxAll = m.index.array;
    const mesh = doc.createMesh(m.name || "part");
    // one primitive per face colour, so multi-colour parts keep their colours
    const faces =
        m.brep_faces && m.brep_faces.length
            ? m.brep_faces
            : [{ first: 0, last: idxAll.length / 3 - 1, color: null }];

    const byColor = new Map();

    for (const f of faces) {
        const c = f.color || m.color || null;
        const key = c ? c.join(",") : "none";

        if (!byColor.has(key)) byColor.set(key, { color: c, tris: [] });

        const g = byColor.get(key);
        for (let t = f.first; t <= f.last; t++)
            g.tris.push(idxAll[t * 3], idxAll[t * 3 + 1], idxAll[t * 3 + 2]);
    }

    for (const { color, tris } of byColor.values()) {
        const idx = doc
            .createAccessor()
            .setType("SCALAR")
            .setArray(new Uint32Array(tris))
            .setBuffer(buffer);

        const prim = doc
            .createPrimitive()
            .setAttribute("POSITION", pos)
            .setIndices(idx)
            .setMaterial(material(color));

        if (nrm) prim.setAttribute("NORMAL", nrm);

        mesh.addPrimitive(prim);
    }

    root.addChild(doc.createNode(m.name || "part").setMesh(mesh));
}

await new NodeIO().write(output, doc);
console.log(`wrote ${output} (${result.meshes.length} meshes)`);
