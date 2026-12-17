import openmeteo_requests
import requests_cache
import pandas as pd
from retry_requests import retry
from datetime import datetime, timezone, timedelta
import requests
import matplotlib
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.font_manager as fm
import io

# GUIを必要としないバックエンド設定
matplotlib.use('Agg')

def _setup_japanese_font():
    """利用可能な日本語フォントを検出し、matplotlibのデフォルトに設定する"""
    # 優先順にフォントを探す
    candidates = [
        'Noto Sans CJK JP',  # Linux (dnf install google-noto-sans-cjk-jp-fonts)
        'Noto Sans JP',
        'IPAexGothic',
        'IPAGothic',
        'VL Gothic',
        'MS Gothic',         # Windows
        'Yu Gothic',         # Windows 10+
        'Hiragino Sans',     # macOS
    ]
    available_fonts = {f.name for f in fm.fontManager.ttflist}
    for font_name in candidates:
        if font_name in available_fonts:
            plt.rcParams['font.family'] = font_name
            print(f"[matplotlib] 日本語フォント設定: {font_name}")
            return
    print("[matplotlib] 警告: 日本語フォントが見つかりません。グラフの日本語が文字化けする可能性があります。")

_setup_japanese_font()

class WeatherService:
    # フォールバック用の主要都市座標（Geocoding APIが使えない場合に利用）
    CITY_COORDS = {
        "Tokyo,JP":    {"lat": 35.6895, "lon": 139.6917, "name": "東京"},
        "Osaka,JP":    {"lat": 34.6937, "lon": 135.5023, "name": "大阪"},
        "Nagoya,JP":   {"lat": 35.1815, "lon": 136.9066, "name": "名古屋"},
        "Fukuoka,JP":  {"lat": 33.5902, "lon": 130.4017, "name": "福岡"},
        "Sapporo,JP":  {"lat": 43.0618, "lon": 141.3545, "name": "札幌"},
    }
    
    GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"

    def __init__(self, api_key=None):
        self.api_key = api_key
        
        # Open-Meteo クライアントのセットアップ (キャッシュとリトライ付き)
        cache_session = requests_cache.CachedSession('.cache', expire_after=3600)
        retry_session = retry(cache_session, retries=5, backoff_factor=0.2)
        self.openmeteo = openmeteo_requests.Client(session=retry_session)
        self.url = "https://api.open-meteo.com/v1/forecast"
        
        # Geocoding結果のキャッシュ（セッション中の重複APIコールを防ぐ）
        self._geocode_cache = {}

    def geocode(self, city_name):
        """都市名からGeocoding APIで座標と正式名称を取得する"""
        # キャッシュにあればそれを使う
        if city_name in self._geocode_cache:
            return self._geocode_cache[city_name]
        
        # フォールバック辞書にあればそれを使う
        if city_name in self.CITY_COORDS:
            result = self.CITY_COORDS[city_name]
            self._geocode_cache[city_name] = result
            return result
        
        # Geocoding API で検索
        lat, lon, name = None, None, None
        try:
            resp = requests.get(self.GEOCODING_URL, params={
                "name": city_name,
                "count": 1,
                "language": "ja",
                "format": "json"
            }, timeout=10)
            data = resp.json()
            
            if "results" in data and len(data["results"]) > 0:
                hit = data["results"][0]
                lat = hit["latitude"]
                lon = hit["longitude"]
                name = hit.get("name", city_name)
                print(f"Geocoded '{city_name}' -> {name} ({lat}, {lon})")
        except Exception as e:
            print(f"Geocoding error for '{city_name}': {e}")
        
        if lat is None:
            # 何も見つからない場合は東京にフォールバック
            print(f"Geocoding failed for '{city_name}', falling back to Tokyo")
            return self.CITY_COORDS["Tokyo,JP"]

        # 取得した name が ASCII のみ（日本語未取得）の場合、Nominatim で日本語名を補完する
        if name and all(ord(c) < 128 for c in name):
            try:
                nominatim_resp = requests.get(
                    "https://nominatim.openstreetmap.org/reverse",
                    params={
                        "lat": lat,
                        "lon": lon,
                        "format": "json",
                        "accept-language": "ja",
                        "zoom": 10  # 市区町村レベル
                    },
                    headers={"User-Agent": "WeatherBot/1.0"},
                    timeout=10
                )
                nominatim_data = nominatim_resp.json()
                address = nominatim_data.get("address", {})
                # 市区町村 → 郡 → 都道府県 の優先順で日本語名を取得
                ja_name = (
                    address.get("city")
                    or address.get("town")
                    or address.get("village")
                    or address.get("county")
                    or address.get("state")
                    or name  # 見つからなければ元の英語名
                )
                print(f"Nominatim補完: '{name}' -> '{ja_name}'")
                name = ja_name
            except Exception as e:
                print(f"Nominatim fallback error: {e}")

        result = {"lat": lat, "lon": lon, "name": name}
        self._geocode_cache[city_name] = result
        return result

    def register_location(self, key, lat, lon, name):
        """都市名のキーに対して、任意の座標と表示名を登録する（Geocoding を使わない固定の地点用）。"""
        self._geocode_cache[key] = {"lat": lat, "lon": lon, "name": name}

    def get_coords(self, city_name):
        """都市名から座標を取得（Geocoding API経由）"""
        return self.geocode(city_name)

    def _get_weather_code_description(self, code):
        """WMO Weather interpretation codes (Open-Meteo) を日本語に変換"""
        weather_codes = {
            0: "晴れ",
            1: "概ね晴れ", 2: "一部曇り", 3: "曇り",
            45: "霧", 48: "霧氷",
            51: "霧雨(弱)", 53: "霧雨(中)", 55: "霧雨(強)",
            56: "着氷性の霧雨(弱)", 57: "着氷性の霧雨(強)",
            61: "雨(弱)", 63: "雨(中)", 65: "雨(強)",
            66: "着氷性の雨(弱)", 67: "着氷性の雨(強)",
            71: "雪(弱)", 73: "雪(中)", 75: "雪(強)",
            77: "雪粒",
            80: "にわか雨(弱)", 81: "にわか雨(中)", 82: "にわか雨(強)",
            85: "にわか雪(弱)", 86: "にわか雪(強)",
            95: "雷雨",
            96: "雷雨(弱を伴う雹)", 99: "雷雨(強を伴う雹)"
        }
        return weather_codes.get(code, f"不明({code})")

    def _get_weather_emoji(self, code):
        """WMO Weather interpretation codes をDiscord絵文字に変換"""
        emoji_map = {
            0: "☀️",
            1: "🌤️", 2: "⛅", 3: "☁️",
            45: "🌫️", 48: "🌫️",
            51: "🌦️", 53: "🌦️", 55: "🌦️",
            56: "🌧️", 57: "🌧️",
            61: "🌧️", 63: "🌧️", 65: "🌧️",
            66: "🌧️", 67: "🌧️",
            71: "🌨️", 73: "🌨️", 75: "🌨️",
            77: "🌨️",
            80: "🌦️", 81: "🌦️", 82: "🌦️",
            85: "🌨️", 86: "🌨️",
            95: "⛈️",
            96: "⛈️", 99: "⛈️"
        }
        return emoji_map.get(code, "🌡️")

    def get_formatted_weather_info(self, city_name):
        """
        Open-Meteo から現在の天気、および当日の予報、未来の気圧変動を取得しフォーマットします。
        """
        geo_result = self.geocode(city_name)
        coords = geo_result
        
        # パラメータの構築: 現在の天気、1時間ごとの予報（気温・気圧・湿度）を取得。
        # 過去1日分(past_days=1)も含めて取得し、前日比算出や当日の極値抽出に備えます。
        params = {
            "latitude": coords["lat"],
            "longitude": coords["lon"],
            "current": ["temperature_2m", "relative_humidity_2m", "surface_pressure", "weather_code"],
            "hourly": ["temperature_2m", "surface_pressure", "precipitation_probability", "precipitation"],
            "daily": ["temperature_2m_max", "temperature_2m_min"],
            "timezone": "Asia/Tokyo",
            "past_days": 1,
            "forecast_days": 3  # 今日、明日、明後日
        }

        try:
            responses = self.openmeteo.weather_api(self.url, params=params)
            response = responses[0] # 最初(1つのみ)のロケーション
            
            # --- 現在の気象データの処理 ---
            current = response.Current()
            current_temp = round(float(current.Variables(0).Value()), 1)
            current_humidity = round(float(current.Variables(1).Value()))
            current_pressure = round(float(current.Variables(2).Value()), 1)
            weather_code = int(current.Variables(3).Value())
            weather_desc = self._get_weather_code_description(weather_code)
            weather_emoji = self._get_weather_emoji(weather_code)
        
            # 取得時間
            current_time = datetime.fromtimestamp(current.Time(), tz=timezone(timedelta(hours=9)))
            data_time_str = current_time.strftime('%Y-%m-%d %H:%M')

            # --- 当日の極値の処理 (Daily) ---
            daily = response.Daily()
            # past_days=1 だと index 0 が昨日、index 1 が今日、index 2 が明日
            temp_max_yesterday = round(float(daily.Variables(0).ValuesAsNumpy()[0]), 1)
            temp_max_today = round(float(daily.Variables(0).ValuesAsNumpy()[1]), 1)
            temp_min_today = round(float(daily.Variables(1).ValuesAsNumpy()[1]), 1)

            # --- 時間単位の予測の処理 (Hourly) ---
            hourly = response.Hourly()
            hourly_temperature_2m = hourly.Variables(0).ValuesAsNumpy()
            hourly_surface_pressure = hourly.Variables(1).ValuesAsNumpy()
            hourly_precipitation_prob = hourly.Variables(2).ValuesAsNumpy()
            hourly_precipitation = hourly.Variables(3).ValuesAsNumpy()

            hourly_data = {"date": pd.date_range(
                start = pd.to_datetime(hourly.Time(), unit = "s", utc = True),
                end = pd.to_datetime(hourly.TimeEnd(), unit = "s", utc = True),
                freq = pd.Timedelta(seconds = hourly.Interval()),
                inclusive = "left"
            )}
            hourly_data["precipitation_prob"] = hourly_precipitation_prob
            hourly_data["precipitation"] = hourly_precipitation
            hourly_data["temperature_2m"] = hourly_temperature_2m
            hourly_data["surface_pressure"] = hourly_surface_pressure
            
            hourly_dataframe = pd.DataFrame(data = hourly_data)
            # タイムゾーンをJSTに変換
            hourly_dataframe['date'] = hourly_dataframe['date'].dt.tz_convert('Asia/Tokyo')
            
            # 1. 今日の気圧の変動幅 (今日の日付に該当するものを抽出してmax-min)
            today_str = current_time.strftime('%Y-%m-%d')
            today_hourly_df = hourly_dataframe[hourly_dataframe['date'].dt.strftime('%Y-%m-%d') == today_str]
            
            pressure_diff_today = None
            if not today_hourly_df.empty:
                p_max = float(today_hourly_df['surface_pressure'].max())
                p_min = float(today_hourly_df['surface_pressure'].min())
                pressure_diff_today = round(p_max - p_min, 1)

            # 2. 今後3時間の気圧変動量
            # 現在時刻(分・秒切り捨て)を取得
            current_hour_dt = current_time.replace(minute=0, second=0, microsecond=0)
            target_hour_dt = current_hour_dt + timedelta(hours=3)
            
            # データフレームから3時間後の気圧を取得
            future_row = hourly_dataframe[hourly_dataframe['date'] == target_hour_dt]
            next_3h_pressure_diff = None
            if not future_row.empty:
                future_pressure = float(future_row.iloc[0]['surface_pressure'])
                next_3h_pressure_diff = round(future_pressure - current_pressure, 1)

            # 3. 今後3時間の降水アラート用最大確率と推定量
            next_3h_mask = (hourly_dataframe['date'] > current_hour_dt) & (hourly_dataframe['date'] <= target_hour_dt)
            next_3h_df = hourly_dataframe[next_3h_mask]
            
            max_precip_prob = None
            max_precip_mm = None
            if not next_3h_df.empty:
                max_precip_prob = int(next_3h_df['precipitation_prob'].max())
                max_precip_mm = float(next_3h_df['precipitation'].max())

            return {
                "description": weather_desc,
                "weather_code": weather_code,
                "weather_emoji": weather_emoji,
                "temperature": current_temp,
                "pressure": current_pressure,
                "humidity": current_humidity,
                "city": geo_result.get("name", city_name),
                "data_time": data_time_str,
                "temp_max_yesterday": temp_max_yesterday,
                "temp_max": temp_max_today,
                "temp_min": temp_min_today,
                "pressure_diff_today": pressure_diff_today,
                "next_3h_pressure_diff": next_3h_pressure_diff,
                "max_precip_prob_3h": max_precip_prob,
                "max_precip_mm_3h": max_precip_mm,
                "hourly_dataframe": hourly_dataframe  # グラフ描画用にDataFrameを渡す
            }

        except Exception as e:
            print(f"Error fetching data from Open-Meteo: {e}")
            return None

    def get_tomorrow_weather_info(self, city_name):
        """明日の予報情報と明日の気圧推移を取得してフォーマットします。"""
        geo_result = self.geocode(city_name)
        coords = geo_result
        
        params = {
            "latitude": coords["lat"],
            "longitude": coords["lon"],
            "hourly": ["temperature_2m", "surface_pressure"],
            "daily": ["weather_code", "temperature_2m_max", "temperature_2m_min"],
            "timezone": "Asia/Tokyo",
            "past_days": 1,
            "forecast_days": 3
        }

        try:
            responses = self.openmeteo.weather_api(self.url, params=params)
            response = responses[0]
            
            # --- Daily (明日) ---
            daily = response.Daily()
            # index 0:昨日, 1:今日, 2:明日
            weather_code = int(daily.Variables(0).ValuesAsNumpy()[2])
            temp_max = round(float(daily.Variables(1).ValuesAsNumpy()[2]), 1)
            temp_min = round(float(daily.Variables(2).ValuesAsNumpy()[2]), 1)
            
            weather_desc = self._get_weather_code_description(weather_code)
            weather_emoji = self._get_weather_emoji(weather_code)
            
            # --- Hourly ---
            hourly = response.Hourly()
            hourly_surface_pressure = hourly.Variables(1).ValuesAsNumpy()
            
            df = pd.DataFrame({"date": pd.date_range(
                start = pd.to_datetime(hourly.Time(), unit = "s", utc = True),
                end = pd.to_datetime(hourly.TimeEnd(), unit = "s", utc = True),
                freq = pd.Timedelta(seconds = hourly.Interval()),
                inclusive = "left"
            )})
            df["surface_pressure"] = hourly_surface_pressure
            df['date'] = df['date'].dt.tz_convert('Asia/Tokyo')
            
            # 明日の気圧変動幅
            now = datetime.now(timezone(timedelta(hours=9)))
            tomorrow_date_str = (now + timedelta(days=1)).strftime('%Y-%m-%d')
            tomorrow_df = df[df['date'].dt.strftime('%Y-%m-%d') == tomorrow_date_str]
            
            pressure_diff = None
            if not tomorrow_df.empty:
                p_max = float(tomorrow_df['surface_pressure'].max())
                p_min = float(tomorrow_df['surface_pressure'].min())
                pressure_diff = round(p_max - p_min, 1)
                
            return {
                "city": geo_result.get("name", city_name),
                "date": tomorrow_date_str,
                "description": weather_desc,
                "weather_emoji": weather_emoji,
                "temp_max": temp_max,
                "temp_min": temp_min,
                "pressure_diff": pressure_diff,
                "hourly_dataframe": tomorrow_df,  # 明日の気圧推移グラフ等に利用可能
                "use_full_dataframe": True,  # グラフ描画時に現在時刻フィルタをスキップ
                "graph_title": f"明日の気圧推移 ({geo_result.get('name', city_name)}) - {tomorrow_date_str}"
            }

        except Exception as e:
            print(f"Error fetching tomorrow data: {e}")
            return None

    def generate_pressure_graph(self, weather_info):
        """気圧推移グラフを生成し、バイナリデータ(BytesIO)として返す"""
        if not weather_info or "hourly_dataframe" not in weather_info:
            return None
            
        try:
            df = weather_info["hourly_dataframe"]
            now = datetime.now(timezone(timedelta(hours=9)))

            # use_full_dataframe=True の場合はdfをそのまま使う（明日グラフなど）
            # それ以外は現在時刻を中心に前後でフィルタ
            if weather_info.get("use_full_dataframe", False):
                plot_df = df
                show_now_line = False
            else:
                start_time = now - timedelta(hours=6)
                end_time = now + timedelta(hours=18)
                mask = (df['date'] >= start_time) & (df['date'] <= end_time)
                plot_df = df.loc[mask]
                show_now_line = True
            
            if plot_df.empty:
                return None
                
            fig, ax = plt.subplots(figsize=(10, 4))
            
            # 気圧の折れ線グラフ
            ax.plot(plot_df['date'], plot_df['surface_pressure'], marker='o', linestyle='-', color='#1f77b4', markersize=4)
            
            # 現在時刻の垂直線（通常グラフのみ）
            if show_now_line:
                ax.axvline(x=now, color='red', linestyle='--', alpha=0.5, label='現在')
                ax.legend(fontsize=8)

            # タイトルはグラフ種別で切り替え
            title = weather_info.get("graph_title", f"気圧推移 ({weather_info['city']})")
            ax.set_title(title)
            ax.set_ylabel("気圧 (hPa)")
            ax.grid(True, linestyle=':', alpha=0.6)
            
            # X軸のフォーマット（月/日 時:分 表示）
            ax.xaxis.set_major_formatter(mdates.DateFormatter('%m/%d %H:%M', tz=timezone(timedelta(hours=9))))
            plt.xticks(rotation=45)
            
            # レイアウト調整
            plt.tight_layout()
            
            # 画像データとしてメモリに保存
            buf = io.BytesIO()
            plt.savefig(buf, format='png', dpi=100)
            buf.seek(0)
            plt.close(fig)
            
            return buf
            
        except Exception as e:
            print(f"Error generating pressure graph: {e}")
            return None
