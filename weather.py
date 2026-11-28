"""Weather from Open-Meteo (https://open-meteo.com). Free, and needs no API key.

The location is found from the internet connection (GeoJS, with ipwho.is as a spare),
or chosen by city name in Settings.
Open-Meteo's free service is for non-commercial use; its data is licensed CC BY 4.0.
"""
import datetime
import threading
import time
from typing import NamedTuple

import requests

URL = "https://api.open-meteo.com/v1/forecast"
SEARCH_URL = "https://geocoding-api.open-meteo.com/v1/search"
# Free services that tell roughly where an internet connection is. No key needed.
LOCATE_URLS = ("https://get.geojs.io/v1/ip/geo.json",
               "https://ipwho.is/?fields=success,city,region,country,latitude,longitude")
CACHE_SECONDS = 600


class Place(NamedTuple):
    name: str
    latitude: float
    longitude: float
    area: str = ""  # region and country, for messages

# WMO weather codes: description and picture
CODES = {
    0: ("clear", "☀️"), 1: ("mostly clear", "\U0001F324️"),
    2: ("partly cloudy", "⛅"), 3: ("overcast", "☁️"),
    45: ("foggy", "\U0001F32B️"), 48: ("freezing fog", "\U0001F32B️"),
    51: ("light drizzle", "\U0001F326️"), 53: ("drizzle", "\U0001F326️"),
    55: ("heavy drizzle", "\U0001F327️"), 56: ("freezing drizzle", "\U0001F327️"),
    57: ("freezing drizzle", "\U0001F327️"), 61: ("light rain", "\U0001F326️"),
    63: ("rain", "\U0001F327️"), 65: ("heavy rain", "\U0001F327️"),
    66: ("freezing rain", "\U0001F327️"), 67: ("freezing rain", "\U0001F327️"),
    71: ("light snow", "\U0001F328️"), 73: ("snow", "\U0001F328️"),
    75: ("heavy snow", "❄️"), 77: ("snow grains", "\U0001F328️"),
    80: ("light showers", "\U0001F326️"), 81: ("showers", "\U0001F327️"),
    82: ("violent showers", "⛈️"), 85: ("snow showers", "\U0001F328️"),
    86: ("heavy snow showers", "❄️"), 95: ("thunderstorms", "⛈️"),
    96: ("thunderstorms with hail", "⛈️"),
    99: ("thunderstorms with hail", "⛈️"),
}
COMPASS = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")


class WeatherError(Exception):
    pass


def describe(code):
    return CODES.get(code, ("unsettled", "\U0001F321️"))


def _number(value):
    return None if value is None else round(value)


def parse(reply: dict, place: str) -> dict:
    """Turn Open-Meteo's reply into what the app shows."""
    try:
        now, daily = reply["current"], reply["daily"]
        text, icon = describe(now["weather_code"])
        if not now.get("is_day", 1) and now["weather_code"] <= 1:
            icon = "\U0001F319"
        days = []
        for i, date in enumerate(daily["time"]):
            day_text, day_icon = describe(daily["weather_code"][i])
            days.append({
                "date": date, "text": day_text, "icon": day_icon,
                "high": _number(daily["temperature_2m_max"][i]),
                "low": _number(daily["temperature_2m_min"][i]),
                "rain": _number(daily["precipitation_probability_max"][i]),
                "uv": _number(daily["uv_index_max"][i]),
                "sunrise": str(daily["sunrise"][i])[-5:],
                "sunset": str(daily["sunset"][i])[-5:],
            })
        if not days:
            raise KeyError("daily")
        return {
            "place": place, "days": days,
            "now": {
                "temp": _number(now["temperature_2m"]),
                "feels": _number(now["apparent_temperature"]),
                "humidity": _number(now["relative_humidity_2m"]),
                "wind": _number(now["wind_speed_10m"]),
                "direction": COMPASS[round(now["wind_direction_10m"] / 45) % 8],
                "text": text, "icon": icon, "time": str(now["time"])[-5:],
            },
        }
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise WeatherError("The weather service sent an unexpected reply.") from error


def summary(data: dict) -> str:
    """A short sentence or two that sounds right when read aloud."""
    now, today = data["now"], data["days"][0]
    rain = "" if today["rain"] is None else f", with a {today['rain']} percent chance of rain"
    return (f"In {data['place']} it is {now['temp']} degrees and {now['text']}, feeling like "
            f"{now['feels']}. Today's high is {today['high']} and the low is "
            f"{today['low']}{rain}.")


def report(data: dict) -> str:
    """Full details for the AI model."""
    now = data["now"]
    lines = [summary(data),
             f"Humidity {now['humidity']}%, wind {now['wind']} km/h {now['direction']}."]
    for day in data["days"]:
        name = datetime.date.fromisoformat(day["date"]).strftime("%A")
        lines.append(f"{name} {day['date']}: {day['text']}, {day['low']} to {day['high']} C, "
                     f"rain {day['rain']}%, UV {day['uv']}")
    return "\n".join(lines)


def _place(name, latitude, longitude, *area) -> Place:
    """A checked Place, or ValueError/TypeError if a service sent nonsense."""
    latitude, longitude = round(float(latitude), 4), round(float(longitude), 4)
    name = str(name or "").strip()[:80]
    if not name or not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
        raise ValueError("incomplete location")
    return Place(name, latitude, longitude, ", ".join(str(a) for a in area if a)[:120])


class Weather:
    def __init__(self, url=URL, search_url=SEARCH_URL, locate_urls=LOCATE_URLS):
        self.url, self.search_url, self.locate_urls = url, search_url, locate_urls
        self.http = requests.Session()
        self._cache = {}  # location -> (fetched at, data)
        self._lock = threading.Lock()

    def locate(self) -> Place:
        """Roughly where this computer is, judged from its internet address."""
        for url in self.locate_urls:
            try:
                response = self.http.get(url, timeout=(5, 8))
                response.raise_for_status()
                reply = response.json()
                return _place(reply.get("city") or reply.get("region"), reply["latitude"],
                              reply["longitude"], reply.get("region"), reply.get("country"))
            except (requests.RequestException, ValueError, TypeError, KeyError,
                    AttributeError):
                continue
        raise WeatherError("I could not work out your location. Type your city in "
                           "Settings, under Weather.")

    def search(self, text) -> Place:
        """A city by name. "Perth, Scotland" picks the matching one."""
        name, _, wanted = str(text).partition(",")
        name, wanted = name.strip(), wanted.strip().lower()
        if not name:
            raise WeatherError("Say which city.")
        try:
            response = self.http.get(self.search_url, timeout=(6, 12), params={
                "name": name, "count": 20 if wanted else 1, "language": "en",
                "format": "json"})
            response.raise_for_status()
            for found in response.json().get("results") or []:
                area = (found.get("admin1"), found.get("country"))
                known = " ".join(str(a) for a in (*area, found.get("country_code"))).lower()
                if wanted in known:
                    return _place(found["name"], found["latitude"], found["longitude"], *area)
        except (requests.RequestException, ValueError, TypeError, KeyError,
                AttributeError) as error:
            raise WeatherError("I could not reach the city search service.") from error
        raise WeatherError(f"I could not find a place called {str(text).strip()}.")

    def get(self, config, force=False) -> dict:
        """The forecast for the location saved in Settings."""
        return self.forecast(Place(config.weather_name, config.weather_lat,
                                   config.weather_lon), force)

    def forecast(self, place: Place, force=False) -> dict:
        where = place[:3]
        with self._lock:
            cached = self._cache.get(where)
            if not force and cached and time.monotonic() - cached[0] < CACHE_SECONDS:
                return cached[1]
            try:
                response = self.http.get(self.url, timeout=(6, 15), params={
                    "latitude": place.latitude, "longitude": place.longitude,
                    "current": "temperature_2m,relative_humidity_2m,apparent_temperature,"
                               "is_day,weather_code,wind_speed_10m,wind_direction_10m",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                             "precipitation_probability_max,uv_index_max,sunrise,sunset",
                    "timezone": "auto", "forecast_days": 7})
                response.raise_for_status()
                reply = response.json()
            except (requests.RequestException, ValueError) as error:
                raise WeatherError("I could not reach the weather service.") from error
            data = parse(reply, place.name)
            self._cache[where] = (time.monotonic(), data)
            return data
