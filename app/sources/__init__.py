from . import cems, datex, flood_extent, glofas, meteoalarm

ALL = [datex, meteoalarm, cems, glofas, flood_extent]
SLUG = {"datex": datex, "meteoalarm": meteoalarm, "cems": cems, "glofas": glofas, "flood_extent": flood_extent}
