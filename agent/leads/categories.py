"""The fixed list of business categories a lead search can ask for, with their OpenStreetMap tags.

A request can only search these: the model picks ids from this list, and anything else is reported as
ignored. Kinds of people (rather than businesses) are not on the list, on purpose.
Each category matches an element when ALL tags of ANY one of its selectors match.
"""

from dataclasses import dataclass

Tags = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Category:
    id: str
    label: str
    selectors: tuple[Tags, ...]

    def matches(self, tags: dict) -> bool:
        return any(all(tags.get(k) == v for k, v in selector) for selector in self.selectors)


def _c(id_: str, label: str, *selectors: str) -> Category:
    """selectors: "key=value" or "key=value+key2=value2" (all must match)."""
    parsed = tuple(tuple(tuple(part.split("=", 1)) for part in s.split("+")) for s in selectors)
    return Category(id_, label, parsed)


CATEGORIES: tuple[Category, ...] = (
    _c("barber", "hairdresser/barber", "shop=hairdresser"),
    _c("beauty", "beauty salon", "shop=beauty", "shop=cosmetics"),
    _c("nails", "nail salon", "shop=beauty+beauty=nails"),
    _c("massage", "massage", "shop=massage"),
    _c("tattoo", "tattoo and piercing", "shop=tattoo", "shop=piercing"),
    _c("bakery", "bakery/pastry", "shop=bakery", "shop=pastry", "shop=confectionery", "craft=confectionery"),
    _c("cafe", "cafe", "amenity=cafe"),
    _c("restaurant", "restaurant", "amenity=restaurant"),
    _c("fast_food", "fast food/takeaway", "amenity=fast_food"),
    _c("bar", "bar/pub", "amenity=bar", "amenity=pub"),
    _c("ice_cream", "ice cream", "amenity=ice_cream", "shop=ice_cream"),
    _c("butcher", "butcher", "shop=butcher"),
    _c("greengrocer", "greengrocer", "shop=greengrocer"),
    _c("deli", "deli/specialty food", "shop=deli", "shop=cheese", "shop=spices", "shop=tea", "shop=coffee"),
    _c("convenience", "convenience store", "shop=convenience"),
    _c("florist", "florist", "shop=florist"),
    _c("clothes", "clothing/boutique", "shop=clothes", "shop=boutique"),
    _c("shoes", "shoes", "shop=shoes"),
    _c("tailor", "tailor/alterations", "shop=tailor", "craft=tailor", "craft=dressmaker"),
    _c("shoe_repair", "shoe repair/key cutting", "shop=shoe_repair", "craft=shoemaker", "craft=key_cutter"),
    _c("laundry", "laundry/dry cleaning", "shop=laundry", "shop=dry_cleaning"),
    _c("jewelry", "jewelry", "shop=jewelry"),
    _c("gift", "gift shop", "shop=gift"),
    _c("books", "bookshop", "shop=books"),
    _c("furniture", "furniture", "shop=furniture"),
    _c("hardware", "hardware/DIY", "shop=hardware", "shop=doityourself"),
    _c("pet", "pet shop/grooming", "shop=pet", "shop=pet_grooming"),
    _c("vet", "veterinary", "amenity=veterinary"),
    _c("optician", "optician", "shop=optician"),
    _c("phone_repair", "phone/electronics repair", "shop=mobile_phone", "craft=electronics_repair"),
    _c("bicycle", "bicycle shop", "shop=bicycle"),
    _c("car_repair", "car repair", "shop=car_repair", "shop=tyres"),
    _c("car_wash", "car wash", "amenity=car_wash"),
    _c("locksmith", "locksmith", "shop=locksmith", "craft=locksmith"),
    _c("photographer", "photographer", "craft=photographer", "shop=photo"),
    _c("electrician", "electrician", "craft=electrician"),
    _c("plumber", "plumber", "craft=plumber"),
    _c("carpenter", "carpenter", "craft=carpenter"),
    _c("painter", "painter/decorator", "craft=painter"),
    _c("fitness", "gym/fitness studio", "leisure=fitness_centre", "leisure=sports_centre+sport=yoga"),
    _c("dentist", "dentist", "amenity=dentist"),
    _c("doctor", "doctor/clinic", "amenity=doctors", "amenity=clinic"),
    _c("physio", "physiotherapist", "healthcare=physiotherapist"),
    _c("driving_school", "driving school", "amenity=driving_school"),
    _c("estate_agent", "estate agent", "office=estate_agent"),
    _c("accountant", "accountant", "office=accountant", "office=tax_advisor"),
    _c("lawyer", "lawyer", "office=lawyer"),
    _c("insurance", "insurance agent", "office=insurance"),
    _c("travel_agent", "travel agent", "shop=travel_agency"),
)
BY_ID = {c.id: c for c in CATEGORIES}


def menu() -> str:
    """The list as the model sees it: `id: label`, one per line."""
    return "\n".join(f"{c.id}: {c.label}" for c in CATEGORIES)


def first_match(categories: list[Category], tags: dict) -> Category | None:
    return next((c for c in categories if c.matches(tags)), None)
