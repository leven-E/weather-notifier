import json
import sys
import types

# The runner need not install the bot's optional/runtime dependencies to test
# config, geocoding, and the webhook-only entry point.
discord = types.ModuleType("discord")
discord.__path__ = []
discord.app_commands = types.ModuleType("discord.app_commands")
discord.ext = types.ModuleType("discord.ext")
discord.ext.__path__ = []
discord.commands = types.ModuleType("discord.ext.commands")
discord.commands.Bot = type("Bot", (), {})
discord.tasks = types.ModuleType("discord.ext.tasks")

def loop(**kwargs):
    def decorate(func):
        func.before_loop = lambda before: before
        return func
    return decorate

discord.tasks.loop = loop
sys.modules.update({"discord": discord, "discord.app_commands": discord.app_commands,
                    "discord.ext": discord.ext,
                    "discord.ext.commands": discord.commands,
                    "discord.ext.tasks": discord.tasks})

uvicorn = types.ModuleType("uvicorn")
sys.modules["uvicorn"] = uvicorn
api_server = types.ModuleType("api_server")
api_server.app = object()
sys.modules["api_server"] = api_server

openmeteo_requests = types.ModuleType("openmeteo_requests")
openmeteo_requests.Client = lambda **kwargs: object()
sys.modules["openmeteo_requests"] = openmeteo_requests
requests_cache = types.ModuleType("requests_cache")
requests_cache.CachedSession = lambda *args, **kwargs: object()
sys.modules["requests_cache"] = requests_cache
retry_requests = types.ModuleType("retry_requests")
retry_requests.retry = lambda session, **kwargs: session
sys.modules["retry_requests"] = retry_requests

import main
from weather_service import WeatherService


def test_city_resolution_uses_mocked_geocoder(monkeypatch):
    class Response:
        def json(self):
            return {"results": [{"latitude": 1.25, "longitude": 2.5, "name": "Sample City"}]}

    monkeypatch.setattr("weather_service.requests.get", lambda *args, **kwargs: Response())
    result = WeatherService().geocode("Sample City")
    assert result == {"lat": 1.25, "lon": 2.5, "name": "Sample City"}


def test_config_path_and_default_city_are_environment_overrides(tmp_path, monkeypatch):
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps({"city_name": "Osaka,JP"}), encoding="utf-8")
    monkeypatch.setenv("WEATHER_DEFAULT_CITY", "Sapporo,JP")
    monkeypatch.setattr(main, "CONFIG_PATH", str(config_path))
    assert main.load_config()["city_name"] == "Sapporo,JP"


def test_user_settings_path_is_overridable(tmp_path, monkeypatch):
    settings_path = tmp_path / "user_settings.json"
    settings_path.write_text('{"sample-user": {"default_city": "Osaka,JP"}}', encoding="utf-8")
    monkeypatch.setattr(main, "USER_SETTINGS_PATH", str(settings_path))
    assert main.load_user_settings()["sample-user"]["default_city"] == "Osaka,JP"


def test_once_sends_one_webhook_without_bot_token(monkeypatch, capsys):
    monkeypatch.delenv("WEBHOOK_URL", raising=False)
    sent = []

    class FakeWeatherService:
        def get_formatted_weather_info(self, city):
            assert city == "Tokyo,JP"
            return {"city": "東京", "temperature": 20, "data_time": "now",
                    "description": "sunny", "temp_max": 22, "temp_min": 18,
                    "pressure": 1010, "humidity": 50}

        def generate_pressure_graph(self, weather_info):
            return None

    class FakeNotifier:
        def __init__(self, webhook_url=None):
            assert webhook_url == "secret-webhook"

        def send(self, message, file=None):
            sent.append(message)

    monkeypatch.setattr(main, "load_config", lambda: {"city_name": "Tokyo,JP", "discord_webhook_url": "secret-webhook"})
    monkeypatch.setattr(main, "WeatherService", FakeWeatherService)
    monkeypatch.setattr(main, "DiscordNotifier", FakeNotifier)
    monkeypatch.setattr(main, "load_history", lambda: {})
    monkeypatch.setattr(main, "save_history", lambda history: None)
    monkeypatch.setattr(sys, "argv", ["main.py", "--once"])

    try:
        main.main()
    except SystemExit as exc:
        assert exc.code == 0

    assert len(sent) == 1
    assert "secret-webhook" not in capsys.readouterr().out
