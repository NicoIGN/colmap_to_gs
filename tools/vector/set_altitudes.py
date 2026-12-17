
#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Correction des altitudes avec le MNT de l'IGN en ligne.

Z = altitude du terrain IGN + delta_z

Entrées :
  - GeoJSON ou GPKG
  - delta_z en mètres

Aucun MNT local nécessaire.

Exemples :
python altitude_ign.py trajet.geojson 2
python altitude_ign.py trajet.gpkg 2 -o trajet_2m.gpkg
python altitude_ign.py trajet.gpkg 2 --layer itineraire
"""

import argparse
import requests
import geopandas as gpd
import numpy as np

from pathlib import Path
from pyproj import Transformer
from shapely.geometry import mapping, shape


API_URL = (
    "https://data.geopf.fr/altimetrie/1.0/"
    "calcul/alti/rest/elevation.json"
)

RESOURCE = "ign_rge_alti_wld"
BATCH_SIZE = 50


def get_coordinates(obj):
    """Extrait récursivement les coordonnées d'une géométrie."""

    if isinstance(obj, (list, tuple)):
        if (
            len(obj) >= 2
            and isinstance(obj[0], (int, float, np.number))
            and isinstance(obj[1], (int, float, np.number))
        ):
            yield float(obj[0]), float(obj[1])
        else:
            for item in obj:
                yield from get_coordinates(item)


def get_geometry_coordinates(geom):
    """Gère également les GeometryCollection."""

    if geom is None:
        return

    if "coordinates" in geom:
        yield from get_coordinates(geom["coordinates"])

    elif "geometries" in geom:
        for child in geom["geometries"]:
            yield from get_geometry_coordinates(child)


def query_ign(coordinates):
    """Interroge l'API IGN par lots de coordonnées."""

    elevations = []

    for start in range(0, len(coordinates), BATCH_SIZE):

        batch = coordinates[start:start + BATCH_SIZE]

        lons = "|".join(f"{p[0]:.9f}" for p in batch)
        lats = "|".join(f"{p[1]:.9f}" for p in batch)

        params = {
            "lon": lons,
            "lat": lats,
            "resource": RESOURCE,
            "delimiter": "|"
        }

        response = requests.get(
            API_URL,
            params=params,
            timeout=60
        )

        response.raise_for_status()

        data = response.json()

        if "elevations" not in data:
            raise RuntimeError(
                f"Réponse IGN inattendue : {data}"
            )

        batch_results = data["elevations"]

        if len(batch_results) != len(batch):
            raise RuntimeError(
                "Le nombre d'altitudes retournées par IGN "
                "ne correspond pas au nombre de points demandés."
            )

        for result in batch_results:

            z = result.get("z")

            if z is None or not np.isfinite(float(z)):
                raise RuntimeError(
                    "Altitude IGN indisponible pour un sommet."
                )

            elevations.append(float(z))

        print(
            f"  IGN : {min(start + len(batch), len(coordinates))}"
            f" / {len(coordinates)} sommets interrogés"
        )

    return elevations


def replace_geometry(geom, z_iterator):
    """Reconstruit une géométrie avec les nouvelles altitudes."""

    def replace_coords(obj):

        if isinstance(obj, (list, tuple)):

            if (
                len(obj) >= 2
                and isinstance(obj[0], (int, float, np.number))
                and isinstance(obj[1], (int, float, np.number))
            ):
                return (
                    obj[0],
                    obj[1],
                    next(z_iterator)
                )

            return [
                replace_coords(item)
                for item in obj
            ]

        return obj

    result = dict(geom)

    if "coordinates" in result:
        result["coordinates"] = replace_coords(
            result["coordinates"]
        )

    elif "geometries" in result:
        result["geometries"] = [
            replace_geometry(child, z_iterator)
            for child in result["geometries"]
        ]

    return result


def correct_altitudes(gdf, delta_z):

    if gdf.crs is None:
        raise ValueError(
            "Le fichier d'entrée ne possède pas de CRS."
        )

    # Transformation temporaire vers WGS84
    transformer = Transformer.from_crs(
        gdf.crs,
        "EPSG:4326",
        always_xy=True
    )

    geometries = []
    all_coordinates = []

    print("Extraction des sommets...")

    for geom in gdf.geometry:

        if geom is None or geom.is_empty:
            geometries.append(None)
            continue

        geom_mapping = mapping(geom)
        geometries.append(geom_mapping)

        all_coordinates.extend(
            get_geometry_coordinates(geom_mapping)
        )

    if not all_coordinates:
        raise ValueError("Aucun sommet à traiter.")

    print(f"Nombre de sommets : {len(all_coordinates)}")

    # Transformation des coordonnées vers WGS84
    print("Transformation des coordonnées...")

    lonlat = [
        transformer.transform(x, y)
        for x, y in all_coordinates
    ]

    # Interrogation du service IGN
    print("Interrogation du MNT IGN...")

    ground_elevations = query_ign(lonlat)

    # Ajout de la hauteur souhaitée
    new_elevations = [
        z + delta_z
        for z in ground_elevations
    ]

    # Reconstruction des géométries
    print("Reconstruction des géométries...")

    z_iterator = iter(new_elevations)
    new_geometries = []

    for geom in geometries:

        if geom is None:
            new_geometries.append(None)
        else:
            new_geom = replace_geometry(
                geom,
                z_iterator
            )

            new_geometries.append(
                shape(new_geom)
            )

    gdf = gdf.copy()
    gdf.geometry = gpd.GeoSeries(
        new_geometries,
        index=gdf.index,
        crs=gdf.crs
    )

    return gdf


def main():

    parser = argparse.ArgumentParser(
        description="Altitude = MNT IGN + delta_z"
    )

    parser.add_argument(
        "input",
        help="Fichier GeoJSON ou GPKG"
    )

    parser.add_argument(
        "delta_z",
        type=float,
        help="Hauteur au-dessus du terrain en mètres"
    )

    parser.add_argument(
        "-o", "--output",
        help="Fichier de sortie"
    )

    parser.add_argument(
        "--layer",
        help="Couche à traiter dans le GPKG"
    )

    args = parser.parse_args()

    input_path = Path(args.input)

    if not input_path.exists():
        parser.error("Fichier d'entrée introuvable.")

    output_path = (
        Path(args.output)
        if args.output
        else input_path.with_name(
            input_path.stem + "_corrige" + input_path.suffix
        )
    )

    if input_path.resolve() == output_path.resolve():
        parser.error(
            "Le fichier de sortie doit être différent de l'entrée."
        )

    if output_path.suffix.lower() not in (
        ".geojson", ".json", ".gpkg"
    ):
        parser.error(
            "Format de sortie : GeoJSON ou GPKG."
        )

    print("Lecture du fichier...")

    gdf = gpd.read_file(
        input_path,
        layer=args.layer
    )

    print(f"CRS : {gdf.crs}")
    print(f"Entités : {len(gdf)}")
    print(f"Delta Z : {args.delta_z} m")

    corrected = correct_altitudes(
        gdf,
        args.delta_z
    )

    print("Export du résultat...")

    if output_path.suffix.lower() == ".gpkg":

        corrected.to_file(
            output_path,
            driver="GPKG",
            layer=args.layer or output_path.stem
        )

    else:

        corrected.to_file(
            output_path,
            driver="GeoJSON"
        )

    print("--------------------------------")
    print("TRAITEMENT TERMINE")
    print(f"Fichier : {output_path}")
    print("--------------------------------")


if __name__ == "__main__":
    main()
