"""Lead finder: small businesses with no website, from OpenStreetMap, as a CSV (docs/API.md, "Lead searches").

v1 has one source, OpenStreetMap (Nominatim to find the place, Overpass for the businesses). The model
only turns the request into parameters (agent/leads/understand.py); every row comes from OpenStreetMap.
Operator-only: the routes answer 404 to everyone else (agent/service.py).
"""
