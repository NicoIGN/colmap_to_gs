function readEntryFile(entry) {
  return new Promise((resolve, reject) => {
    entry.file((file) => {
      const relativePath = entry.fullPath.replace(/^\/+/, "");
      resolve({
        name: file.name,
        size: file.size,
        type: file.type,
        lastModified: file.lastModified,
        webkitRelativePath: relativePath,
        blob: file,
        arrayBuffer: () => file.arrayBuffer(),
        text: () => file.text(),
      });
    }, reject);
  });
}

function readDirectoryEntries(reader) {
  return new Promise((resolve, reject) => {
    reader.readEntries(resolve, reject);
  });
}

async function walkEntry(entry) {
  if (entry.isFile) return [await readEntryFile(entry)];
  if (!entry.isDirectory) return [];

  const reader = entry.createReader();
  const files = [];
  while (true) {
    const entries = await readDirectoryEntries(reader);
    if (!entries.length) return files;
    for (const child of entries) files.push(...await walkEntry(child));
  }
}

export async function collectDroppedFiles(items, fileList) {
  const droppedItems = [];
  const directoryFiles = [];
  let hasDirectory = false;
  for (const item of Array.from(items ?? [])) {
    if (item.kind !== "file") continue;
    const entry = item.webkitGetAsEntry?.();
    if (entry) {
      if (entry.isDirectory) {
        hasDirectory = true;
        directoryFiles.push(...await walkEntry(entry));
      } else {
        const file = item.getAsFile?.();
        if (file) droppedItems.push(file);
      }
    }
  }
  if (hasDirectory) return { files: directoryFiles, hasDirectory };
  const files = Array.from(fileList ?? []);
  return {
    files: files.length ? files : droppedItems,
    hasDirectory: false,
  };
}

export function hasColmapModel(files) {
  const groups = new Map();
  for (const file of files) {
    const path = (file.webkitRelativePath || file.name).replace(/\\/g, "/");
    const separator = path.lastIndexOf("/");
    const directory = separator < 0 ? "" : path.slice(0, separator);
    const name = separator < 0 ? path : path.slice(separator + 1);
    let names = groups.get(directory);
    if (!names) groups.set(directory, names = new Set());
    if (["cameras.bin", "images.bin", "points3D.bin"].includes(name)) names.add(name);
  }
  return Array.from(groups.values()).some(
    (names) => names.has("cameras.bin") && names.has("images.bin") && names.has("points3D.bin")
  );
}

export function directoryImportType(files, sceneFiles) {
  if (sceneFiles.some((file) => /\.(splat|ksplat|sog)$/i.test(file.name))) return "scenes";
  // Un PLY peut être un nuage COLMAP plutôt qu'une scène de splats.
  if (hasColmapModel(files)) return "colmap";
  return sceneFiles.length ? "scenes" : null;
}

export function findSceneGeorefFile(scene, files) {
  const path = (scene.webkitRelativePath || scene.name).replace(/\\/g, "/");
  const separator = path.lastIndexOf("/");
  let directory = separator < 0 ? "" : path.slice(0, separator);
  const base = scene.name.replace(/\.[^.]+$/, "").toLowerCase();
  const siblings = files.filter((file) => {
    const relative = (file.webkitRelativePath || file.name).replace(/\\/g, "/");
    const lastSlash = relative.lastIndexOf("/");
    return (lastSlash < 0 ? "" : relative.slice(0, lastSlash)) === directory;
  });
  for (const name of [`${base}.metadata.json`, `${base}.georef.json`, "metadata.json",
    "gauge.txt", "georef_stats.json"]) {
    const match = siblings.find((file) => file.name.toLowerCase() === name);
    if (match) return match;
  }
  while (directory) {
    const lastSlash = directory.lastIndexOf("/");
    directory = lastSlash < 0 ? "" : directory.slice(0, lastSlash);
    const metadataPath = directory ? `${directory}/metadata.json` : "metadata.json";
    const match = files.find((file) => {
      const relative = (file.webkitRelativePath || file.name).replace(/\\/g, "/");
      return relative === metadataPath;
    });
    if (match) return match;
  }
  return null;
}
