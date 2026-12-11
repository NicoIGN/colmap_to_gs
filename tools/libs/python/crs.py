"""Normalisation des codes CRS : `2154`, `epsg:2154` ou `EPSG:2154` donnent `EPSG:2154`."""

import re


def normalize_crs(value):
    text = str(value).strip().upper()
    if text.startswith("EPSG:"):
        text = text[len("EPSG:"):]
    if not re.fullmatch(r"[1-9][0-9]*", text):
        raise ValueError(f"CRS invalide : {value!r} (attendu EPSG:2154)")
    return f"EPSG:{int(text)}"


def epsg_code(value):
    return int(normalize_crs(value)[len("EPSG:"):])
