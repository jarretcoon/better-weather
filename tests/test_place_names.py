"""The names people use for a place and its country (2026-12-23): Chino asked for "Kiev, Ukraine" and got a Russian
village of one person, "Cuzco, Peru" was a hamlet 800 km from Cusco, and "Istanbul, Turkey" claimed "No exact match"."""
import pytest
from better_weather.core import places
from better_weather.core.places import PlaceError

COUNTRIES = {"UA": "Ukraine", "RU": "Russia", "IN": "India", "PH": "Philippines", "TR": "Türkiye", "HK": "Hong Kong",
             "AU": "Australia", "US": "United States", "PR": "Puerto Rico", "GE": "Georgia", "FR": "France",
             "IT": "Italy", "MZ": "Mozambique", "PT": "Portugal"}


def _town(name, admin1, cc, population=1000):
    return {"name": name, "admin1": admin1, "country_code": cc, "country": COUNTRIES[cc], "latitude": 10.0,
            "longitude": 20.0, "feature_code": "PPL", "timezone": "UTC", "population": population}


WORLD = {
    "kiev": [_town("Kiev", "Perm Krai", "RU", 1)],
    "kyiv": [_town("Kyiv", "Kyiv City", "UA", 2_952_301)],
    "goa": [_town("Goa", "Bicol Region", "PH", 60_000), _town("Goa", "Rajasthan", "IN")],
    "panjim": [_town("Panjim", "Goa", "IN", 114_000)],
    "madras": [_town("Madras", "Oregon", "US", 7_000)],
    "chennai": [_town("Chennai", "Tamil Nadu", "IN", 4_300_000)],
    "los angeles": [_town("Los Angeles", "California", "US", 3_900_000)],
    "istanbul": [_town("Istanbul", None, "TR", 14_800_000)],
    "hong kong": [_town("Hong Kong", None, "HK", 7_500_000)],
    "sydney": [_town("Sydney", "New South Wales", "AU", 4_600_000), _town("Sydney", "Florida", "US")],
    "san juan": [_town("San Juan", "San Juan", "PR", 418_000)],
    "tbilisi": [_town("Tbilisi", "Tbilisi", "GE", 1_049_000)],
    "atlanta": [_town("Atlanta", "Georgia", "US", 463_000)],
    "paris": [_town("Paris", "Île-de-France Region", "FR", 2_100_000), _town("Paris", "Texas", "US", 25_000)],
}
WORLD["roma"] = [_town("Roma", "Lombardy", "IT", None)]
WORLD["lisboa"] = [_town("Lisboa", "Sofala", "MZ", None)]
WORLD["orta"] = [_town("Orta", "Piedmont", "IT", 900)]
LOCAL = {"roma": [{**_town("Roma", "Lazio", "IT", 2_318_895), "id": 1}],
         "lisboa": [{**_town("Lisboa", "Distrito de Lisboa", "PT", 517_802), "id": 2}],
         "orta": [{**_town("Orta Nova", "Puglia", "IT", 17_000), "id": 3}]}
ENGLISH = {1: _town("Rome", "Lazio", "IT", 2_318_895), 2: _town("Lisbon", "Lisbon", "PT", 517_802)}


@pytest.fixture(autouse=True)
def _world(monkeypatch):
    def geocode(name, count=10, language="en"):
        return (WORLD if language == "en" else LOCAL).get(name.lower(), [])

    monkeypatch.setattr(places.openmeteo, "geocode", geocode)
    monkeypatch.setattr(places.openmeteo, "geocoded", ENGLISH.get)


@pytest.mark.parametrize(("typed", "name"), [
    ("Kiev, Ukraine", "Kyiv, Kyiv City, UA"), ("kiev ukraine", "Kyiv, Kyiv City, UA"),
    ("Kiev, Russia", "Kiev, Perm Krai, RU"),
    ("Goa, India", "Panjim, Goa, IN"), ("Goa, Philippines", "Goa, Bicol Region, PH"),
    ("Madras, India", "Chennai, Tamil Nadu, IN"), ("Madras, OR", "Madras, OR"), ("Madras", "Madras, OR"),
    ("LA, CA", "Los Angeles, CA"),
    ("Istanbul, Turkey", "Istanbul, TR"), ("Istanbul, Türkiye", "Istanbul, TR"),
    ("Hong Kong, China", "Hong Kong, HK"),
    ("Sydney, NSW", "Sydney, New South Wales, AU"),
    ("San Juan, Puerto Rico, USA", "San Juan, PR"), ("Atlanta, Georgia, U.S.A.", "Atlanta, GA"),
    ("Tbilisi, Georgia", "Tbilisi, GE"), ("Atlanta, Georgia", "Atlanta, GA"),
    ("Roma, Italy", "Rome, Lazio, IT"), ("roma, italia", "Rome, Lazio, IT"), ("Lisboa, Portugal", "Lisbon, PT"),
    ("Orta, Italy", "Orta, Piedmont, IT"),   # a real small town keeps its place
    ("París, Francia", "Paris, Île-de-France Region, FR"),
])
def test_a_place_with_its_country_is_that_place(typed, name, monkeypatch):
    if typed.startswith("París"):
        monkeypatch.setitem(WORLD, "parís", WORLD["paris"])
    place = places.resolve(typed)
    assert place.name == name
    assert not (place.note or "").startswith("No exact match")


def test_a_town_the_state_does_not_have_is_still_not_found():
    with pytest.raises(PlaceError, match="Couldn't find 'Paris' in Georgia"):
        places.resolve("Paris, Georgia")
