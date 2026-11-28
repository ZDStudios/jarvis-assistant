"""Weather from Open-Meteo (https://open-meteo.com). Free, and needs no API key.

The location comes from Settings and defaults to Perth, Western Australia.
Open-Meteo's free service is for non-commercial use; its data is licensed CC BY 4.0.
"""
import datetime
import threading
import time

import requests

URL = "https://api.open-meteo.com/v1/forecast"
CACHE_SECONDS = 600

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


class Weather:
    def __init__(self, url=URL):
        self.url = url
        self.http = requests.Session()
        self._cache = None  # (location, fetched at, data)
        self._lock = threading.Lock()

    def get(self, config, force=False) -> dict:
        where = (config.weather_name, config.weather_lat, config.weather_lon)
        with self._lock:
            if not force and self._cache and self._cache[0] == where \
                    and time.monotonic() - self._cache[1] < CACHE_SECONDS:
                return self._cache[2]
            try:
                response = self.http.get(self.url, timeout=(6, 15), params={
                    "latitude": config.weather_lat, "longitude": config.weather_lon,
                    "current": "temperature_2m,relative_humidity_2m,apparent_temperature,"
                               "is_day,weather_code,wind_speed_10m,wind_direction_10m",
                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                             "precipitation_probability_max,uv_index_max,sunrise,sunset",
                    "timezone": "auto", "forecast_days": 7})
                response.raise_for_status()
                reply = response.json()
            except (requests.RequestException, ValueError) as error:
                raise WeatherError("I could not reach the weather service.") from error
            data = parse(reply, config.weather_name)
            self._cache = (where, time.monotonic(), data)
            return data
