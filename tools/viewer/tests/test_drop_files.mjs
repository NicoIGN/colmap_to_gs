import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../html/viewer/drop-files.js", import.meta.url), "utf8");
const { collectDroppedFiles, directoryImportType, findSceneGeorefFile, hasColmapModel } = await import(
  `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`
);

function fileEntry(path, text = path) {
  const name = path.split("/").at(-1);
  return {
    isFile: true,
    isDirectory: false,
    name,
    fullPath: `/${path}`,
    webkitRelativePath: path,
    file(resolve) {
      resolve({ name, size: text.length, type: "", lastModified: 1,
        text: async () => text,
        arrayBuffer: async () => new TextEncoder().encode(text).buffer });
    },
  };
}

function directoryEntry(path, children) {
  let read = false;
  return {
    isFile: false,
    isDirectory: true,
    name: path.split("/").at(-1),
    fullPath: `/${path}`,
    createReader() {
      return { readEntries(resolve) {
        resolve(read ? [] : (read = true, children));
      } };
    },
  };
}

function item(entry) {
  return { kind: "file", webkitGetAsEntry: () => entry };
}

test("recursive directory drop locates a nested COLMAP triplet", async () => {
  const nested = directoryEntry("blocks/block_002", [
    fileEntry("blocks/block_002/cameras.bin"),
    fileEntry("blocks/block_002/images.bin"),
    fileEntry("blocks/block_002/points3D.bin"),
    fileEntry("blocks/block_002/readme.txt"),
  ]);
  const result = await collectDroppedFiles([item(directoryEntry("blocks", [nested]))], []);
  assert.equal(result.hasDirectory, true);
  assert.equal(result.files.length, 4);
  assert.ok(hasColmapModel(result.files));
  assert.deepEqual(result.files.map((file) => file.webkitRelativePath).sort(), [
    "blocks/block_002/cameras.bin", "blocks/block_002/images.bin",
    "blocks/block_002/points3D.bin", "blocks/block_002/readme.txt",
  ]);
});

test("incomplete or split COLMAP triplets are not mistaken for a model", async () => {
  const files = [fileEntry("model/cameras.bin"), fileEntry("other/images.bin"),
    fileEntry("model/points3D.bin")];
  assert.equal(hasColmapModel(files), false);
  const noPoints = [fileEntry("model/cameras.bin"), fileEntry("model/images.bin")];
  assert.equal(hasColmapModel(noPoints), false);
});

test("grid splats take priority over intermediate COLMAP models in a dropped directory", async () => {
  const folder = directoryEntry("grid", [
    fileEntry("grid/tile_000_000.splat"),
    fileEntry("grid/tile_000_000.metadata.json"),
    fileEntry("grid/tile_000_001.SPLAT"),
    fileEntry("grid/tile_000_001.metadata.json"),
    directoryEntry("grid/work/tile_000_000/run/sfm/0", [
      fileEntry("grid/work/tile_000_000/run/sfm/0/cameras.bin"),
      fileEntry("grid/work/tile_000_000/run/sfm/0/images.bin"),
      fileEntry("grid/work/tile_000_000/run/sfm/0/points3D.bin"),
    ]),
  ]);
  const { files } = await collectDroppedFiles([item(folder)], []);
  const scenes = files.filter((file) => /\.splat$/i.test(file.name));
  assert.ok(hasColmapModel(files));
  assert.equal(directoryImportType(files, scenes), "scenes");
  assert.equal(scenes.length, 2);
  for (const scene of scenes) {
    assert.equal(findSceneGeorefFile(scene, files).name, `${scene.name.replace(/\.splat$/i, "")}.metadata.json`);
  }
});

test("COLMAP directories with point-cloud PLY exports still choose COLMAP", () => {
  const files = [fileEntry("model/cameras.bin"), fileEntry("model/images.bin"),
    fileEntry("model/points3D.bin"), fileEntry("model/points3D.ply")];
  assert.equal(directoryImportType(files, [files[3]]), "colmap");
});

test("scene-only directories choose scenes, and unsupported directories choose no importer", () => {
  for (const extension of ["ply", "sog", "ksplat", "splat"]) {
    const scene = fileEntry(`scene/model.${extension}`);
    assert.equal(directoryImportType([scene], [scene]), "scenes");
  }
  assert.equal(directoryImportType([fileEntry("empty/readme.txt")], []), null);
});

test("single files fall back to the dropped FileList", async () => {
  const dropped = new Blob(["splat"]);
  Object.defineProperty(dropped, "name", { value: "scene.splat" });
  const result = await collectDroppedFiles([], [dropped]);
  assert.deepEqual(result, { files: [dropped], hasDirectory: false });
  assert.ok(result.files[0] instanceof Blob);
  assert.equal(hasColmapModel(result.files), false);
});

test("single-file drag keeps the native File instead of an entry wrapper", async () => {
  const dropped = new Blob(["splat"]);
  Object.defineProperty(dropped, "name", { value: "scene.splat" });
  const result = await collectDroppedFiles([
    {
      kind: "file",
      webkitGetAsEntry: () => fileEntry("scene.splat"),
      getAsFile: () => dropped,
    },
  ], []);
  assert.deepEqual(result.files, [dropped]);
  assert.ok(result.files[0] instanceof Blob);
});

test("directory reader errors are surfaced", async () => {
  const broken = {
    isFile: false,
    isDirectory: true,
    fullPath: "/broken",
    createReader: () => ({ readEntries(_resolve, reject) { reject(new Error("denied")); } }),
  };
  await assert.rejects(collectDroppedFiles([item(broken)], []), /denied/);
});

test("a shared metadata.json georeferences every splat in a dropped folder", async () => {
  const metadata = '{"output_reference":{"type":"local_ENU"}}';
  const folder = directoryEntry("splats", [
    fileEntry("splats/metadata.json", metadata),
    fileEntry("splats/a.splat"),
    directoryEntry("splats/nested", [fileEntry("splats/nested/b.splat")]),
    fileEntry("splats/readme.txt"),
  ]);
  const { files } = await collectDroppedFiles([item(folder)], []);
  const scenes = files.filter((file) => file.name.endsWith(".splat"));
  assert.equal(scenes.length, 2);
  for (const scene of scenes) {
    const sidecar = findSceneGeorefFile(scene, files);
    assert.equal(sidecar.webkitRelativePath, "splats/metadata.json");
    assert.equal(await sidecar.text(), metadata);
    assert.ok(scene.blob);
    assert.equal(new TextDecoder().decode(await scene.arrayBuffer()), scene.webkitRelativePath);
  }
});

test("scene metadata and the nearest folder metadata override inherited metadata", async () => {
  const entries = [
    fileEntry("root/metadata.json"),
    fileEntry("root/nested/metadata.json"),
    fileEntry("root/nested/a.splat"),
    fileEntry("root/nested/a.metadata.json"),
    fileEntry("root/nested/b.splat"),
    fileEntry("root/other/a.splat"),
  ];
  const { files } = await collectDroppedFiles([item(directoryEntry("root", entries))], []);
  const byPath = (path) => files.find((file) => file.webkitRelativePath === path);
  assert.equal(findSceneGeorefFile(byPath("root/nested/a.splat"), files), byPath("root/nested/a.metadata.json"));
  assert.equal(findSceneGeorefFile(byPath("root/nested/b.splat"), files), byPath("root/nested/metadata.json"));
  assert.equal(findSceneGeorefFile(byPath("root/other/a.splat"), files), byPath("root/metadata.json"));
});

test("sidecars with the same basename in unrelated folders are not applied", () => {
  const scene = { name: "a.splat", webkitRelativePath: "one/a.splat" };
  const files = [scene, { name: "a.metadata.json", webkitRelativePath: "two/a.metadata.json" }];
  assert.equal(findSceneGeorefFile(scene, files), null);
});

test("native scene files still match their own georeferencing sidecars", () => {
  const scene = { name: "Scene.splat" };
  const metadata = { name: "SCENE.metadata.json" };
  assert.equal(findSceneGeorefFile(scene, [scene, metadata]), metadata);
});
