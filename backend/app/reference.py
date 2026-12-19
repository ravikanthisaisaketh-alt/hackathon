"""Static reference data: districts, disease categories, tracked supplies.

IMPORTANT data caveats (surfaced in the UI too):
- Populations are APPROXIMATE: 2011-Census figures apportioned to the current 28 districts and scaled
  to the AP state total (49,577,103). The two newest districts (Polavaram, Markapuram) are rough
  estimates. Replace with official figures before any operational use.
- HQ coordinates are approximate and only used as weather anchor points / hospital placement.
"""
from dataclasses import dataclass

AP_TOTAL_POPULATION_2011 = 49_577_103
POPULATION_BASIS = "Approximate: 2011 Census apportioned to current 28 districts, scaled to state total. Not official."

REGIONS = ("Uttarandhra", "Coastal Andhra", "Rayalaseema")


@dataclass(frozen=True)
class DistrictRef:
    code: str
    name: str          # canonical; must match data/geo/ap_districts.geojson
    region: str
    hq: str
    lat: float
    lon: float
    pop_k: int         # approx population, thousands (pre-scaling)
    aliases: tuple[str, ...] = ()
    teaching: bool = False  # has a (sample) teaching hospital


DISTRICTS: tuple[DistrictRef, ...] = (
    DistrictRef("SKL", "Srikakulam", "Uttarandhra", "Srikakulam", 18.2949, 83.8938, 2700, teaching=True),
    DistrictRef("PVM", "Parvathipuram Manyam", "Uttarandhra", "Parvathipuram", 18.7833, 83.4250, 930, ("Manyam", "Parvathipuram")),
    DistrictRef("VZM", "Vizianagaram", "Uttarandhra", "Vizianagaram", 18.1067, 83.3956, 1930, teaching=True),
    DistrictRef("VSP", "Visakhapatnam", "Uttarandhra", "Visakhapatnam", 17.6868, 83.2185, 1960, ("Vizag", "Visakhapatanam"), teaching=True),
    DistrictRef("ASR", "Alluri Sitharama Raju", "Uttarandhra", "Paderu", 18.0833, 82.6667, 700, ("Alluri", "ASR District")),
    DistrictRef("ANK", "Anakapalli", "Uttarandhra", "Anakapalle", 17.6911, 83.0037, 1730, ("Anakapalle",)),
    DistrictRef("KKD", "Kakinada", "Coastal Andhra", "Kakinada", 16.9891, 82.2475, 2090, teaching=True),
    DistrictRef("EG", "East Godavari", "Coastal Andhra", "Rajamahendravaram", 17.0005, 81.8040, 1830, ("Rajahmundry", "E Godavari"), teaching=True),
    DistrictRef("KNS", "Dr. B.R. Ambedkar Konaseema", "Coastal Andhra", "Amalapuram", 16.5780, 82.0060, 1720, ("Konaseema", "BR Ambedkar Konaseema", "Ambedkar Konaseema")),
    DistrictRef("WG", "West Godavari", "Coastal Andhra", "Bhimavaram", 16.5449, 81.5212, 1780, ("W Godavari",)),
    DistrictRef("ELR", "Eluru", "Coastal Andhra", "Eluru", 16.7107, 81.0952, 1700, teaching=True),
    DistrictRef("PLV", "Polavaram", "Coastal Andhra", "Rampachodavaram", 17.4333, 81.7667, 550),
    DistrictRef("NTR", "NTR", "Coastal Andhra", "Vijayawada", 16.5062, 80.6480, 2220, ("NTR District", "Vijayawada"), teaching=True),
    DistrictRef("KRI", "Krishna", "Coastal Andhra", "Machilipatnam", 16.1875, 81.1389, 1740, ("Krishna District",), teaching=True),
    DistrictRef("PLN", "Palnadu", "Coastal Andhra", "Narasaraopet", 16.2350, 80.0490, 2040),
    DistrictRef("GNT", "Guntur", "Coastal Andhra", "Guntur", 16.3067, 80.4365, 2090, teaching=True),
    DistrictRef("BPT", "Bapatla", "Coastal Andhra", "Bapatla", 15.9044, 80.4672, 1590),
    DistrictRef("PKM", "Prakasam", "Coastal Andhra", "Ongole", 15.5057, 80.0499, 1500, ("Ongole",), teaching=True),
    DistrictRef("MKP", "Markapuram", "Coastal Andhra", "Markapuram", 15.7350, 79.2690, 950),
    DistrictRef("NLR", "Sri Potti Sriramulu Nellore", "Coastal Andhra", "Nellore", 14.4426, 79.9865, 2470, ("Nellore", "SPSR Nellore", "SPS Nellore")),
    DistrictRef("KNL", "Kurnool", "Rayalaseema", "Kurnool", 15.8281, 78.0373, 2270, teaching=True),
    DistrictRef("NDL", "Nandyal", "Rayalaseema", "Nandyal", 15.4786, 78.4836, 1780, teaching=True),
    DistrictRef("ATP", "Anantapur", "Rayalaseema", "Anantapur", 14.6819, 77.6006, 2240, ("Anantapuram", "Ananthapur"), teaching=True),
    DistrictRef("SSS", "Sri Sathya Sai", "Rayalaseema", "Puttaparthi", 14.1650, 77.8110, 1840, ("Sathya Sai", "SSS District")),
    DistrictRef("KDP", "YSR Kadapa", "Rayalaseema", "Kadapa", 14.4674, 78.8241, 2060, ("Kadapa", "Cuddapah", "YSR"), teaching=True),
    DistrictRef("ANM", "Annamayya", "Rayalaseema", "Rayachoti", 14.0570, 78.7500, 1700, ("Annamaiah",)),
    DistrictRef("TPT", "Tirupati", "Rayalaseema", "Tirupati", 13.6288, 79.4192, 2230, teaching=True),
    DistrictRef("CTR", "Chittoor", "Rayalaseema", "Chittoor", 13.2172, 79.1003, 1870),
)

# --- disease categories (spec: dengue/malaria/chikungunya/diarrheal/heat) -------------------------
DISEASES = (
    ("dengue", "Dengue", "vector_borne"),
    ("malaria", "Malaria", "vector_borne"),
    ("chikungunya", "Chikungunya", "vector_borne"),
    ("diarrheal", "Acute diarrhoeal disease", "waterborne"),
    ("heat_illness", "Heat illness / heatstroke", "heat"),
)
DISEASE_ALIASES = {
    "dengue": "dengue", "dengue fever": "dengue",
    "malaria": "malaria",
    "chikungunya": "chikungunya", "chik": "chikungunya",
    "diarrheal": "diarrheal", "diarrhoeal": "diarrheal", "diarrhea": "diarrheal", "diarrhoea": "diarrheal",
    "add": "diarrheal", "acute diarrhoeal disease": "diarrheal", "acute diarrheal disease": "diarrheal",
    "heat": "heat_illness", "heat_illness": "heat_illness", "heat illness": "heat_illness",
    "heatstroke": "heat_illness", "heat stroke": "heat_illness",
}
RISK_GROUPS = {"vector_borne": "Vector-borne", "waterborne": "Water-borne", "heat": "Heat"}

# --- tracked medicines / consumables --------------------------------------------------------------
@dataclass(frozen=True)
class SupplyItem:
    code: str
    name: str
    unit: str
    diseases: tuple[str, ...]   # which categories this supports
    typical_daily_use_per_100_beds: float  # used only by the SAMPLE generator
    aliases: tuple[str, ...] = ()


SUPPLY_ITEMS: dict[str, SupplyItem] = {i.code: i for i in (
    SupplyItem("ors", "ORS sachets", "sachets", ("diarrheal", "heat_illness"), 60, ("oral rehydration salts", "ors packets")),
    SupplyItem("iv_fluids", "IV fluids (RL/NS)", "bottles", ("diarrheal", "dengue", "heat_illness"), 45, ("iv fluid", "ringer lactate", "normal saline")),
    SupplyItem("paracetamol", "Paracetamol tablets", "strips", ("dengue", "chikungunya", "malaria"), 80, ("pcm",)),
    SupplyItem("act_antimalarial", "ACT antimalarial courses", "courses", ("malaria",), 6, ("act", "artemether", "antimalarial")),
    SupplyItem("dengue_test_kits", "Dengue NS1/IgM test kits", "kits", ("dengue",), 10, ("dengue kits", "ns1 kits")),
    SupplyItem("zinc", "Zinc tablets", "strips", ("diarrheal",), 25, ()),
    SupplyItem("heatstroke_kits", "Heatstroke cooling kits", "kits", ("heat_illness",), 2, ("cooling kits", "ice packs")),
)}
SUPPLY_ALIASES = {a: i.code for i in SUPPLY_ITEMS.values() for a in (i.code, i.name.lower(), *i.aliases)}

FACILITY_TYPES = {"TH": "Teaching hospital", "DH": "District hospital", "AH": "Area hospital", "CHC": "Community health centre"}
