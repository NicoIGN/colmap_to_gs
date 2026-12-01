// Lecture d'un GeoJSON : points, lignes et surfaces → points et polylignes, comme pour le GeoPackage.

// RFC 7946 : sans membre "crs", les coordonnées sont en WGS84.
const DEFAULT_EPSG = 4326;

// Code EPSG du membre "crs" : "urn:ogc:def:crs:EPSG::2154", "EPSG:2154" ou "https://www.opengis.net/def/crs/EPSG/0/2154".
function epsgOf(geojson) {
  const name = geojson.crs?.properties?.name ?? "";
  const match = /EPSG(?::{1,2}|\/\d+\/)(\d+)\s*$/i.exec(name);
  return match ? Number(match[1]) : DEFAULT_EPSG;
}

// Ajoute à `out` les polylignes (tableaux plats x, y, z) et à `points` les points (x, y, z à plat).
function collectGeometry(geometry, out, points) {
  if (!geometry) return;
  const { type, coordinates } = geometry;
  const line = (positions) => {
    const flat = [];
    for (const [x, y, z = 0] of positions) flat.push(x, y, z);
    if (flat.length >= 6) out.push(flat);
  };
  if (type === "Point") {
    const [x, y, z = 0] = coordinates;
    points.push(x, y, z);
  } else if (type === "MultiPoint") {
    for (const [x, y, z = 0] of coordinates) points.push(x, y, z);
  } else if (type === "LineString") {
    line(coordinates);
  } else if (type === "MultiLineString" || type === "Polygon") {
    for (const part of coordinates) line(part);
  } else if (type === "MultiPolygon") {
    for (const polygon of coordinates) for (const ring of polygon) line(ring);
  } else if (type === "GeometryCollection") {
    for (const part of geometry.geometries) collectGeometry(part, out, points);
  }
}

// Tables équivalentes à celles du GeoPackage : une seule couche nommée d'après le fichier.
// pointAttributes[i] : propriétés de l'entité qui a fourni le point i (tableau parallèle à points).
export function readGeojsonLayers(text, name) {
  const geojson = JSON.parse(text);
  const epsg = epsgOf(geojson);
  // Repère ENU local (positions_to_geojson --crs ENU / --gauge) : coordonnées en mètres autour de l'origine du géoréférencement.
  const enu = geojson.crs?.properties?.name === "local_ENU";
  const polylines = [];
  const points = [];
  const pointAttributes = [];
  const collect = (feature) => {
    const before = points.length / 3;
    collectGeometry(feature.geometry, polylines, points);
    const properties = feature.properties ?? {};
    for (let i = before; i < points.length / 3; i++) pointAttributes.push(properties);
  };
  if (geojson.type === "FeatureCollection") {
    for (const feature of geojson.features ?? []) collect(feature);
  } else if (geojson.type === "Feature") {
    collect(geojson);
  } else {
    collect({ geometry: geojson });
  }
  return [{ name, epsg: enu ? null : epsg, enu, polylines, points, pointAttributes }];
}
