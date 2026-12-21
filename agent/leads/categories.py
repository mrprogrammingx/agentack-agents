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
    synonyms: tuple[str, ...] = ()  # other words people use for it: shown to the model and by the categories route

    def matches(self, tags: dict) -> bool:
        return any(all(tags.get(k) == v for k, v in selector) for selector in self.selectors)


def _c(id_: str, label: str, *selectors: str, also: str = "") -> Category:
    """selectors: "key=value" or "key=value+key2=value2" (all must match)."""
    parsed = tuple(tuple(tuple(part.split("=", 1)) for part in s.split("+")) for s in selectors)
    return Category(id_, label, parsed, tuple(w.strip() for w in also.split(",") if w.strip()))


CATEGORIES: tuple[Category, ...] = (
    _c("barber", "hairdresser/barber", "shop=hairdresser", also="barbershop, hairdresser, hair salon"),
    _c("beauty", "beauty salon", "shop=beauty", "shop=cosmetics", also="beautician, salon, spa"),
    _c("nails", "nail salon", "shop=beauty+beauty=nails", also="nail bar, manicure"),
    _c("massage", "massage", "shop=massage"),
    _c("tattoo", "tattoo and piercing", "shop=tattoo", "shop=piercing"),
    _c("bakery", "bakery/pastry", "shop=bakery", "shop=pastry", "shop=confectionery", "craft=confectionery", also="baker, home bakery, cake shop, patisserie"),
    _c("cafe", "cafe", "amenity=cafe", also="coffee shop"),
    _c("restaurant", "restaurant", "amenity=restaurant", also="diner, eatery, bistro"),
    _c("fast_food", "fast food/takeaway", "amenity=fast_food", also="takeout"),
    _c("bar", "bar/pub", "amenity=bar", "amenity=pub"),
    _c("ice_cream", "ice cream", "amenity=ice_cream", "shop=ice_cream"),
    _c("butcher", "butcher", "shop=butcher"),
    _c("greengrocer", "greengrocer", "shop=greengrocer"),
    _c("deli", "deli/specialty food", "shop=deli", "shop=cheese", "shop=spices", "shop=tea", "shop=coffee"),
    _c("convenience", "convenience store", "shop=convenience"),
    _c("florist", "florist", "shop=florist", also="flower shop"),
    _c("clothes", "clothing/boutique", "shop=clothes", "shop=boutique", also="clothing store, fashion shop, apparel"),
    _c("shoes", "shoes", "shop=shoes"),
    _c("tailor", "tailor/alterations", "shop=tailor", "craft=tailor", "craft=dressmaker"),
    _c("shoe_repair", "shoe repair/key cutting", "shop=shoe_repair", "craft=shoemaker", "craft=key_cutter"),
    _c("laundry", "laundry/dry cleaning", "shop=laundry", "shop=dry_cleaning"),
    _c("jewelry", "jewelry", "shop=jewelry"),
    _c("gift", "gift shop", "shop=gift"),
    _c("books", "bookshop", "shop=books"),
    _c("furniture", "furniture", "shop=furniture"),
    _c("hardware", "hardware/DIY", "shop=hardware", "shop=doityourself"),
    _c("pet", "pet shop/grooming", "shop=pet", "shop=pet_grooming", also="dog groomer"),
    _c("vet", "veterinary", "amenity=veterinary", also="vet clinic, animal hospital"),
    _c("optician", "optician", "shop=optician"),
    _c("phone_repair", "phone/electronics repair", "shop=mobile_phone", "craft=electronics_repair"),
    _c("bicycle", "bicycle shop", "shop=bicycle"),
    _c("car_repair", "car repair", "shop=car_repair", "shop=tyres", also="mechanic, auto repair, garage, tyre shop"),
    _c("car_wash", "car wash", "amenity=car_wash"),
    _c("locksmith", "locksmith", "shop=locksmith", "craft=locksmith"),
    _c("photographer", "photographer", "craft=photographer", "shop=photo"),
    _c("electrician", "electrician", "craft=electrician", also="electrical contractor"),
    _c("plumber", "plumber", "craft=plumber", also="plumbing"),
    _c("carpenter", "carpenter", "craft=carpenter", "craft=joiner", also="joiner, cabinet maker"),
    _c("painter", "painter/decorator", "craft=painter", also="painting contractor"),
    _c("fitness", "gym/fitness studio", "leisure=fitness_centre", "leisure=sports_centre+sport=yoga", also="gym, fitness club, yoga studio, pilates"),
    _c("dentist", "dentist", "amenity=dentist", also="dental clinic"),
    _c("doctor", "doctor/clinic", "amenity=doctors", "amenity=clinic"),
    _c("physio", "physiotherapist", "healthcare=physiotherapist"),
    _c("driving_school", "driving school", "amenity=driving_school"),
    _c("estate_agent", "estate agent", "office=estate_agent", also="realtor, real estate agency"),
    _c("accountant", "accountant", "office=accountant", "office=tax_advisor", also="accountancy, bookkeeper, tax preparer, CPA"),
    _c("lawyer", "lawyer", "office=lawyer", also="attorney, solicitor, law firm"),
    _c("insurance", "insurance agent", "office=insurance"),
    _c("travel_agent", "travel agent", "shop=travel_agency"),
    _c("roofer", "roofer", "craft=roofer", also="roofing contractor, roof repair"),
    _c("hvac", "heating and air conditioning", "craft=hvac", also="HVAC, AC repair, heating engineer"),
    _c("cleaning", "cleaning service", "craft=cleaning", "office=cleaning", also="cleaners, house cleaning, janitorial"),
    _c("gardener", "gardener/landscaper", "craft=gardener", "craft=landscaper", also="landscaping, lawn care"),
    _c("garden_centre", "garden centre", "shop=garden_centre", also="plant nursery"),
    _c("handyman", "handyman", "craft=handyman", also="odd jobs, home repairs"),
    _c("glazier", "glazier", "craft=glaziery", "craft=window_construction", also="glass repair, windows"),
    _c("upholsterer", "upholsterer", "craft=upholsterer", also="upholstery"),
    _c("caterer", "caterer", "craft=caterer", also="catering"),
    _c("mover", "moving company", "office=moving_company", also="movers, removals"),
    _c("printer", "print/copy shop", "shop=copyshop", "craft=printer", also="printing"),
    _c("childcare", "childcare/kindergarten", "amenity=childcare", "amenity=kindergarten", also="daycare, nursery school"),
    _c("chiropractor", "chiropractor", "healthcare=chiropractor"),
    _c("therapist", "psychotherapist", "healthcare=psychotherapist", also="therapist, psychologist, counsellor"),
    _c("funeral", "funeral director", "shop=funeral_directors", also="funeral home, undertaker"),
    _c("dance_school", "dance school", "amenity=dancing_school", "leisure=dance", also="dance studio"),
    _c("music_school", "music school", "amenity=music_school", also="music lessons"),
    _c("hotel", "hotel/guest house", "tourism=hotel", "tourism=guest_house", also="B&B, bed and breakfast, inn"),
    _c("supermarket", "grocery/supermarket", "shop=supermarket", "shop=grocery", also="grocer, food store"),
    _c("alcohol", "wine and liquor shop", "shop=alcohol", "shop=wine", also="liquor store, off licence, bottle shop"),
    _c("brewery", "brewery/winery/distillery", "craft=brewery", "craft=winery", "craft=distillery", "microbrewery=yes"),
    _c("secondhand", "second-hand/antiques", "shop=second_hand", "shop=antiques", "shop=charity", also="thrift store, vintage"),
    _c("sports", "sports shop", "shop=sports", also="sporting goods"),
    _c("toys", "toy shop", "shop=toys"),
    _c("art", "art shop/gallery", "shop=art", "tourism=gallery", also="art gallery"),
    _c("music_shop", "music shop", "shop=musical_instrument", also="instrument shop"),
    _c("computer", "computer shop/repair", "shop=computer", also="PC repair, laptop repair"),
    _c("it_services", "IT services", "office=it", also="software company, web agency, tech support"),
    _c("marketing", "marketing/advertising agency", "office=advertising_agency", also="ad agency, marketing"),
    _c("architect", "architect", "office=architect", also="architecture firm"),
    _c("car_dealer", "car or motorcycle dealer", "shop=car", "shop=motorcycle", also="car sales, dealership"),
    _c("vape", "tobacco/vape shop", "shop=tobacco", "shop=e-cigarette", also="smoke shop"),
)
BY_ID = {c.id: c for c in CATEGORIES}


def menu() -> str:
    """The list as the model sees it: `id: label (also: ...)`, one per line."""
    return "\n".join(
        f"{c.id}: {c.label}" + (f" (also: {', '.join(c.synonyms)})" if c.synonyms else "") for c in CATEGORIES
    )


def first_match(categories: list[Category], tags: dict) -> Category | None:
    return next((c for c in categories if c.matches(tags)), None)
