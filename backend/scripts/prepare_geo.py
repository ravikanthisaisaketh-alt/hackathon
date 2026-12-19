"""One-off: clean the upstream AP district boundary file into data/geo/ap_districts.geojson.

Upstream: Vardhan-Systems/vardhan-maps (MIT), src/data/generated/districts/high/andhra-pradesh.js
Usage: python scripts/prepare_geo.py <path/to/andhra-pradesh.js>
"""
import json
import sys
from pathlib import Path

from shapely.geometry import mapping, shape
from shapely.validation import explain_validity

# upstream name -> canonical name used throughout this project
RENAME = {
    "Krishna district": "Krishna",
    "Anantapuram": "Anantapur",
    "Konaseema": "Dr. B.R. Ambedkar Konaseema",
}

src = Path(sys.argv[1]).read_text()
gj = json.loads(src[src.index("{"):].rstrip().rstrip(";"))
out = Path(__file__).resolve().parent.parent / "data" / "geo" / "ap_districts.geojson"

feats = []
for f in gj["features"]:
    name = RENAME.get(f["properties"]["name"], f["properties"]["name"])
    g = shape(f["geometry"])
    if not g.is_valid:
        print("INVALID", name, explain_validity(g))
        g = g.buffer(0)
    # 4 dp (~11 m) keeps the file small without visible loss at state scale
    g = shape(json.loads(json.dumps(mapping(g))))
    feats.append({"type": "Feature", "properties": {"name": name}, "geometry": json.loads(
        json.dumps(mapping(g), separators=(",", ":")))})

def rnd(o):
    if isinstance(o, float):
        return round(o, 4)
    if isinstance(o, (list, tuple)):
        return [rnd(x) for x in o]
    return o

for f in feats:
    f["geometry"]["coordinates"] = rnd(f["geometry"]["coordinates"])
    g = shape(f["geometry"])
    if not g.is_valid:
        f["geometry"] = mapping(g.buffer(0))
        f["geometry"]["coordinates"] = rnd(f["geometry"]["coordinates"])

feats.sort(key=lambda f: f["properties"]["name"])
out.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, separators=(",", ":")))
print("wrote", out, out.stat().st_size // 1024, "KB,", len(feats), "districts")
