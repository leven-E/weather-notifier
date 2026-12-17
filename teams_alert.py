"""指定した地点の気圧を1回チェックし、急変の予報を Teams に通知する。"""

import argparse
import os
from datetime import datetime, timedelta, timezone
from math import ceil, floor, isfinite
from uuid import uuid4

from dotenv import load_dotenv

from notifier import TeamsNotifier
from weather_service import WeatherService


JST = timezone(timedelta(hours=9))
ALERT_THRESHOLD_HPA = 3.0
DEFAULT_CITY = "Tokyo,JP"
DEFAULT_START_HOUR = 7
DEFAULT_END_HOUR = 21


def format_pressure_chart(hourly_pressure, forecast_hour):
    hours = [forecast_hour - timedelta(hours=offset) for offset in range(23, -1, -1)]
    readings = [float(hourly_pressure.get(hour, float("nan"))) for hour in hours]
    valid = [reading for reading in readings if isfinite(reading)]
    step = max(2, ceil((max(valid) - min(valid)) / 6))
    top = ceil(max(valid) / step) * step
    bottom = min(floor(min(valid) / step) * step, top - step)
    levels = [round(reading / step) * step if isfinite(reading) else None for reading in readings]

    lines = [f"地表気圧 hPa · {hours[0]:%m/%d %H:%M}〜{hours[-1]:%m/%d %H:%M} JST"]
    for level in range(top, bottom - 1, -step):
        marks = " ".join("●" if point == level else " " for point in levels)
        lines.append(f"{level:>4} │ {marks}".rstrip())
    lines.append("     └" + "─" * 48)
    ticks = [hours[index].strftime("%H") for index in (0, 6, 12, 18, 23)]
    lines.append(f'       {"".join(tick.ljust(12) for tick in ticks[:4])[:-2]}{ticks[-1]}時')
    return lines


def check_pressure(
    weather_service, notifier, now, *, city=DEFAULT_CITY, threshold=ALERT_THRESHOLD_HPA,
    start_hour=DEFAULT_START_HOUR, end_hour=DEFAULT_END_HOUR,
):
    check_hour = now.astimezone(JST).replace(minute=0, second=0, microsecond=0)
    if not start_hour <= check_hour.hour <= end_hour:
        return False

    weather = weather_service.get_formatted_weather_info(city)
    if weather is None:
        raise RuntimeError(f"{city} の気圧予報を取得できませんでした。")

    forecast_hour = check_hour + timedelta(hours=3)
    hourly_pressure = weather["hourly_dataframe"].set_index("date")["surface_pressure"]
    start_pressure = float(hourly_pressure.get(check_hour, float("nan")))
    end_pressure = float(hourly_pressure.get(forecast_hour, float("nan")))
    if not (isfinite(start_pressure) and isfinite(end_pressure)):
        raise RuntimeError("判定に必要な時刻の地表気圧データがありません。")

    change = round(end_pressure - start_pressure, 1)
    if abs(change) < threshold:
        return False

    # 同じ急変では最初の1回だけ送る。直前の通知対象時刻（1時間前）の判定が同じ向きで基準以上なら、
    # 続いている急変として送らない。基準を下回るか向きが反転すれば、新しい急変として送る。
    # 前回の結果は保存せず、同じ時系列から求める。通知対象外の時刻（開始時刻の前の時刻）は前回とみなさない。
    previous_hour = check_hour - timedelta(hours=1)
    if start_hour <= previous_hour.hour <= end_hour:
        previous_start = float(hourly_pressure.get(previous_hour, float("nan")))
        previous_end = float(hourly_pressure.get(forecast_hour - timedelta(hours=1), float("nan")))
        if isfinite(previous_start) and isfinite(previous_end):
            previous_change = round(previous_end - previous_start, 1)
            if abs(previous_change) >= threshold and (previous_change > 0) == (change > 0):
                return False

    direction = "上昇" if change > 0 else "低下"
    message = (
        f"{weather['city']}では、{check_hour:%m/%d %H:%M}から"
        f"{forecast_hour:%m/%d %H:%M}（日本時間）にかけて、"
        f"地表気圧が **{abs(change):.1f} hPa {direction}**する見込みです。\n\n"
        f"{start_pressure:,.1f} hPa → {end_pressure:,.1f} hPa\n\n"
        "Open-Meteo の予報"
    )
    notifier.send(message, chart_lines=format_pressure_chart(hourly_pressure, forecast_hour))
    return True


def send_test(notifier):
    test_id = uuid4().hex[:12]
    message = f"気圧通知の表示テストです。\n\n照合 ID: `{test_id}`"
    status_code = notifier.send(message, title="【テスト】気圧通知")
    print(f"Webhook 応答 HTTP {status_code}。Teams 側で通知文を確認してください。")
    print(f"照合 ID: {test_id}")


def _env_number(name, default, cast):
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError:
        raise SystemExit(f"{name} の値が不正です: {raw}") from None


def build_service_and_city():
    """環境変数から地点を決める。ALERT_LATITUDE / ALERT_LONGITUDE があれば、その座標を使う。"""
    service = WeatherService()
    city = os.environ.get("ALERT_CITY", "").strip() or DEFAULT_CITY
    latitude = os.environ.get("ALERT_LATITUDE", "").strip()
    longitude = os.environ.get("ALERT_LONGITUDE", "").strip()
    if latitude or longitude:
        if not (latitude and longitude):
            raise SystemExit("ALERT_LATITUDE と ALERT_LONGITUDE は両方設定してください。")
        name = os.environ.get("ALERT_LOCATION_NAME", "").strip() or city
        service.register_location(city, float(latitude), float(longitude), name)
    return service, city


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true", help="Teams に通知文の表示テストを1回送信する")
    args = parser.parse_args(argv)
    load_dotenv()
    webhook_url = (
        os.environ.get("WEBHOOK_URL", "").strip()
        or os.environ.get("TEAMS_WEBHOOK_URL", "").strip()
    )
    if not webhook_url:
        raise SystemExit("WEBHOOK_URL または TEAMS_WEBHOOK_URL を設定してください。")

    notifier = TeamsNotifier(webhook_url)
    try:
        if args.test:
            send_test(notifier)
            return
        service, city = build_service_and_city()
        sent = check_pressure(
            service, notifier, datetime.now(JST), city=city,
            threshold=_env_number("PRESSURE_ALERT_THRESHOLD_HPA", ALERT_THRESHOLD_HPA, float),
            start_hour=_env_number("ALERT_START_HOUR", DEFAULT_START_HOUR, int),
            end_hour=_env_number("ALERT_END_HOUR", DEFAULT_END_HOUR, int),
        )
    except (RuntimeError, ValueError) as error:
        raise SystemExit(str(error)) from None
    print("Webhook が気圧急変通知を受け付けました。" if sent else "今回の Teams 通知はありません。")


if __name__ == "__main__":
    main()
