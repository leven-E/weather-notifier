import json
from datetime import datetime, timedelta
from unittest.mock import Mock

import pandas as pd
import pytest

import teams_alert
from notifier import TeamsNotifier
from teams_alert import JST, check_pressure
from weather_service import WeatherService


@pytest.mark.parametrize(("end_pressure", "direction"), [(1007.0, "低下"), (1013.0, "上昇")])
def test_alert_sends_text_and_forecast_across_midnight(monkeypatch, end_pressure, direction):
    now = datetime(2026, 12, 14, 21, tzinfo=JST)
    weather = {
        "city": "東京",
        "hourly_dataframe": pd.DataFrame({
            "date": pd.date_range(start=now, periods=4, freq="h"),
            "surface_pressure": [1010.0, 1010.2, 1010.3, end_pressure],
        }),
    }
    service = Mock(spec=WeatherService)
    service.get_formatted_weather_info.return_value = weather
    post = Mock(return_value=Mock(status_code=202))
    monkeypatch.setattr("notifier.requests.post", post)

    assert check_pressure(service, TeamsNotifier("https://example.test"), now)

    service.get_formatted_weather_info.assert_called_once_with("Tokyo,JP")
    post.assert_called_once()
    body = post.call_args.kwargs["data"]
    assert len(body) <= 28 * 1024
    card = json.loads(body)["attachments"][0]["content"]
    assert "12/15 00:00" in card["body"][1]["text"]
    assert f"3.0 hPa {direction}" in card["body"][1]["text"]
    assert all(element["type"] == "TextBlock" for element in card["body"])
    assert "12/15 00:00 JST" in card["body"][2]["text"]
    assert any("●" in element["text"] for element in card["body"][3:])
    assert all(element["fontType"] == "monospace" for element in card["body"][3:])
    service.generate_pressure_graph.assert_not_called()


def test_small_change_skips_notification():
    now = datetime(2026, 12, 14, 7, tzinfo=JST)
    service = Mock()
    service.get_formatted_weather_info.return_value = {
        "hourly_dataframe": pd.DataFrame({
            "date": [now, now + timedelta(hours=3)],
            "surface_pressure": [1010.0, 1012.9],
        }),
    }
    notifier = Mock()

    assert not check_pressure(service, notifier, now)
    service.generate_pressure_graph.assert_not_called()
    notifier.send.assert_not_called()


@pytest.mark.parametrize("hour", [6, 22])
def test_outside_notification_hours_skips_weather_lookup(hour):
    now = datetime(2026, 12, 14, hour, tzinfo=JST)
    service = Mock()
    notifier = Mock()

    assert not check_pressure(service, notifier, now)
    service.get_formatted_weather_info.assert_not_called()
    notifier.send.assert_not_called()


@pytest.mark.parametrize("teams_url", ["", "https://teams.example.test"])
def test_main_accepts_existing_webhook_url(monkeypatch, teams_url):
    shared_url = "https://shared.example.test"
    monkeypatch.setenv("WEBHOOK_URL", shared_url)
    monkeypatch.setenv("TEAMS_WEBHOOK_URL", teams_url)
    monkeypatch.setattr(teams_alert, "load_dotenv", Mock())
    monkeypatch.setattr(teams_alert, "WeatherService", Mock())
    monkeypatch.setattr(teams_alert, "check_pressure", Mock(return_value=False))
    notifier = Mock()
    monkeypatch.setattr(teams_alert, "TeamsNotifier", notifier)

    teams_alert.main([])

    notifier.assert_called_once_with(shared_url)


def test_test_mode_sends_one_labeled_card_without_checking_threshold(monkeypatch, capsys):
    monkeypatch.setenv("WEBHOOK_URL", "https://shared.example.test")
    monkeypatch.delenv("TEAMS_WEBHOOK_URL", raising=False)
    monkeypatch.setattr(teams_alert, "load_dotenv", Mock())
    service = Mock()
    monkeypatch.setattr(teams_alert, "WeatherService", service)
    post = Mock(return_value=Mock(status_code=200))
    monkeypatch.setattr("notifier.requests.post", post)
    check = Mock()
    monkeypatch.setattr(teams_alert, "check_pressure", check)

    teams_alert.main(["--test"])

    check.assert_not_called()
    service.assert_not_called()
    post.assert_called_once()
    assert post.call_args.args == ("https://shared.example.test",)
    assert post.call_args.kwargs["headers"] == {"Content-Type": "application/json"}
    payload = json.loads(post.call_args.kwargs["data"])
    assert payload["type"] == "message"
    attachment, = payload["attachments"]
    assert attachment["contentType"] == "application/vnd.microsoft.card.adaptive"
    assert attachment["contentUrl"] is None
    card = attachment["content"]
    assert card["version"] == "1.2"
    assert [element["type"] for element in card["body"]] == ["TextBlock", "TextBlock"]
    assert card["body"][0]["text"] == "【テスト】気圧通知"
    output = capsys.readouterr().out
    assert "HTTP 200" in output and "確認してください" in output
    assert output.splitlines()[-1].removeprefix("照合 ID: ") in card["body"][1]["text"]


@pytest.mark.parametrize(("previous_start", "expect_sent"), [(1010.0, True), (1013.0, False)])
def test_alert_is_sent_only_at_the_start_of_a_pressure_change(previous_start, expect_sent):
    now = datetime(2026, 12, 14, 12, tzinfo=JST)
    # 11:00 は previous_start、12:00 以降は 1010.0 → 1007.0。11:00→14:00 の判定は 14:00 に 1007.0 とする。
    pressures = [previous_start, 1010.0, 1009.0, 1008.0, 1007.0]
    service = Mock()
    service.get_formatted_weather_info.return_value = {
        "city": "東京",
        "hourly_dataframe": pd.DataFrame({
            "date": pd.date_range(start=now - timedelta(hours=1), periods=5, freq="h"),
            "surface_pressure": pressures,
        }),
    }
    notifier = Mock()

    # 12:00 の判定は 1010.0 → 1007.0（-3.0）。1時間前は previous_start → 1008.0。
    assert check_pressure(service, notifier, now) is expect_sent
    assert notifier.send.called is expect_sent


def _series(start, pressures):
    return {
        "city": "東京",
        "hourly_dataframe": pd.DataFrame({
            "date": pd.date_range(start=start, periods=len(pressures), freq="h"),
            "surface_pressure": pressures,
        }),
    }


def test_first_check_hour_is_not_suppressed_by_the_hour_before_it():
    now = datetime(2026, 12, 14, 7, tzinfo=JST)
    # 6:00 の判定（6:00→9:00）は -4.0 だが、6:00 は通知対象外。7:00（7:00→10:00）は -3.0。
    service = Mock()
    service.get_formatted_weather_info.return_value = _series(
        now - timedelta(hours=1), [1014.0, 1010.0, 1009.0, 1008.0, 1007.0])
    notifier = Mock()

    assert check_pressure(service, notifier, now)
    notifier.send.assert_called_once()


def test_reversed_direction_is_a_new_change():
    now = datetime(2026, 12, 14, 12, tzinfo=JST)
    # 11:00→14:00 は -4.0、12:00→15:00 は +3.0。向きが反転したので送る。
    service = Mock()
    service.get_formatted_weather_info.return_value = _series(
        now - timedelta(hours=1), [1014.0, 1010.0, 1009.0, 1010.0, 1013.0])
    notifier = Mock()

    assert check_pressure(service, notifier, now)
    notifier.send.assert_called_once()


def test_city_threshold_and_hours_are_configurable():
    now = datetime(2026, 12, 14, 5, tzinfo=JST)
    service = Mock()
    service.get_formatted_weather_info.return_value = _series(
        now, [1010.0, 1010.0, 1010.0, 1009.0])
    notifier = Mock()

    # 既定では 5:00 は通知対象外。時間帯を広げ、閾値を 1.0 にし、地点を変えると送る。
    assert not check_pressure(service, notifier, now)
    service.get_formatted_weather_info.assert_not_called()
    assert check_pressure(
        service, notifier, now, city="Osaka,JP", threshold=1.0, start_hour=5, end_hour=22)
    service.get_formatted_weather_info.assert_called_once_with("Osaka,JP")
    notifier.send.assert_called_once()


def test_main_reads_location_threshold_and_hours_from_environment(monkeypatch):
    monkeypatch.setenv("WEBHOOK_URL", "https://shared.example.test")
    monkeypatch.setenv("ALERT_CITY", "Sapporo,JP")
    monkeypatch.setenv("ALERT_LATITUDE", "43.0621")
    monkeypatch.setenv("ALERT_LONGITUDE", "141.3544")
    monkeypatch.setenv("ALERT_LOCATION_NAME", "札幌")
    monkeypatch.setenv("PRESSURE_ALERT_THRESHOLD_HPA", "2.5")
    monkeypatch.setenv("ALERT_START_HOUR", "8")
    monkeypatch.setenv("ALERT_END_HOUR", "20")
    monkeypatch.setattr(teams_alert, "load_dotenv", Mock())
    service = Mock()
    monkeypatch.setattr(teams_alert, "WeatherService", Mock(return_value=service))
    monkeypatch.setattr(teams_alert, "TeamsNotifier", Mock())
    check = Mock(return_value=False)
    monkeypatch.setattr(teams_alert, "check_pressure", check)

    teams_alert.main([])

    service.register_location.assert_called_once_with("Sapporo,JP", 43.0621, 141.3544, "札幌")
    assert check.call_args.kwargs == {
        "city": "Sapporo,JP", "threshold": 2.5, "start_hour": 8, "end_hour": 20}
