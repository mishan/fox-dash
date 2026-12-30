"""Made-up data, for the README's picture and for trying out drawings."""

from datetime import date, time

from fox_dash.snapshot import Co2, Forecast, Snapshot, Tile

UPDATED = time(7, 45)
SNAPSHOT = Snapshot(
    title="Fox Den",
    today=date(2026, 12, 29),
    inside=70,
    humidity=41,
    co2=Co2(650),
    history=(69, 69.6, 70.8, 71.6, 71.9, 72, 71.9, 71.5, 70.2, 68, 66.6, 66, 66.1, 67, 68.6, 69.7),
    outside=46,
    weather="rain",
    weather_text="Rain until 3 PM",
    forecast=(
        Forecast("Noon", "rain", 49),
        Forecast("4 PM", "cloud", 51),
        Forecast("8 PM", "moon", 44),
    ),
    tiles=(
        Tile("Lamp", "On, 60%", "lamp", on=True),
        Tile("Fairy lights", "On", "string", on=True),
        Tile("Fan", "Off", "fan"),
        Tile("Blinds", "Open", "blinds"),
        Tile("Window", "Closed", "window"),
    ),
    battery_quarters=3,
)
