"""Open-Meteo model-based current conditions and forecast, with explicit staleness."""
import math
import time
from datetime import datetime
from urllib.parse import urlencode
from .net_service import NetworkError
from .service_store import local_day

WEATHER_CODES = {0:'晴', 1:'大致晴朗', 2:'局部多云', 3:'阴', 45:'雾', 48:'冻雾',
 51:'小毛毛雨',53:'毛毛雨',55:'强毛毛雨',56:'冻毛毛雨',57:'强冻毛毛雨',
 61:'小雨',63:'中雨',65:'大雨',66:'冻雨',67:'强冻雨',71:'小雪',73:'中雪',75:'大雪',
 77:'雪粒',80:'小阵雨',81:'阵雨',82:'强阵雨',85:'阵雪',86:'强阵雪',95:'雷暴',96:'雷暴伴冰雹',99:'强雷暴伴冰雹'}

def validate_city(city):
    if not isinstance(city, dict) or not isinstance(city.get('name'), str):
        raise ValueError('无效城市')
    lat, lon = city.get('latitude'), city.get('longitude')
    if not all(isinstance(value, (int, float)) and math.isfinite(value) for value in (lat, lon)) or not -90 <= lat <= 90 or not -180 <= lon <= 180:
        raise ValueError('无效的城市经纬度')
    return {'name': city['name'][:100], 'latitude': lat, 'longitude': lon}

def weather_key(city):
    city = validate_city(city)
    return f'weather:{city["latitude"]:.3f}:{city["longitude"]:.3f}'

def parse_weather(data, city):
    current = data.get('current') or {}
    required = ('time', 'temperature_2m', 'apparent_temperature', 'weather_code')
    if any(current.get(key) is None for key in required):
        raise NetworkError('天气接口缺少当前条件，未补造数值')
    for key in ('temperature_2m', 'apparent_temperature', 'weather_code'):
        if not isinstance(current[key], (int, float)) or not math.isfinite(current[key]):
            raise NetworkError('天气接口包含无效数值')
    hourly = data.get('hourly') or {}
    times, probabilities = hourly.get('time', []), hourly.get('precipitation_probability', [])
    upcoming = [(when, probability) for when, probability in zip(times, probabilities)
                if when >= current['time'] and probability is not None]
    daily = data.get('daily') or {}
    forecast = []
    for index, date in enumerate(daily.get('time', [])[:5]):
        def value(key):
            values = daily.get(key, [])
            return values[index] if index < len(values) else None
        forecast.append(dict(date=date, code=value('weather_code'), high=value('temperature_2m_max'),
                             low=value('temperature_2m_min'), rain=value('precipitation_probability_max')))
    return {'city': validate_city(city), 'current': current, 'rain_next_hours': upcoming[:6],
            'forecast': forecast, 'timezone': data.get('timezone'), 'utc_offset_seconds': data.get('utc_offset_seconds', 0),
            'source': 'Open-Meteo', 'source_url': 'https://open-meteo.com/',
            'model_note': '当前条件来自天气模型，并非本地气象站实测；提醒不是官方气象预警。'}

class WeatherService:
    def __init__(self, store, client):
        self.store, self.client = store, client

    def city_search(self, name):
        name = name.strip()
        if not name:
            raise ValueError('请输入城市名')
        data = self.client.json('https://geocoding-api.open-meteo.com/v1/search?' + urlencode({'name':name,'count':6,'language':'zh','format':'json'}))
        results = data.get('results') or []
        # The upstream geocoder sometimes needs English transliteration for Chinese names.
        alias = {'深圳':'Shenzhen','广州':'Guangzhou','北京':'Beijing','上海':'Shanghai','香港':'Hong Kong','杭州':'Hangzhou','成都':'Chengdu','南京':'Nanjing','武汉':'Wuhan'}
        if not results and name in alias:
            data = self.client.json('https://geocoding-api.open-meteo.com/v1/search?' + urlencode({'name':alias[name],'count':6,'language':'zh','format':'json'}))
            results = data.get('results') or []
        return [validate_city({'name':row['name']+' · '+row.get('admin1', row.get('country','')), 'latitude':row['latitude'],'longitude':row['longitude']}) for row in results]

    def locate_once(self, consent=False):
        if not consent:
            raise PermissionError('尚未授权城市级 IP 定位')
        data = self.client.json('https://ipapi.co/json/')
        if data.get('error') or not data.get('city'):
            raise NetworkError('定位服务不可用，请手动设置城市')
        # Deliberately do not store the IP address, carrier, postal code or full response.
        return validate_city({'name':data['city']+'（IP 估算）','latitude':data.get('latitude'),'longitude':data.get('longitude')})

    def refresh(self, force=False, now=None):
        now = time.time() if now is None else now
        city = validate_city(self.store.setting('city'))
        key = weather_key(city)
        cache = self.store.cache(key)
        if not self.store.setting('network'):
            return {**cache, 'key':key, 'cached':True, 'error':'联网已关闭；展示缓存' if cache['payload'] else '联网已关闭，尚无该城市缓存'}
        if cache['attempted'] and now-cache['attempted'] < 900:
            return {**cache, 'key':key, 'cached':True, 'rate_limited':True}
        params = {'latitude':city['latitude'], 'longitude':city['longitude'],
                  'current':'temperature_2m,apparent_temperature,weather_code,precipitation,wind_speed_10m',
                  'hourly':'precipitation_probability',
                  'daily':'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max',
                  'timezone':'auto','forecast_days':5}
        try:
            data = self.client.json('https://api.open-meteo.com/v1/forecast?' + urlencode(params))
            result = parse_weather(data, city)
            self.store.cache_success(key, result, now)
            self.check_alerts(result, now)
            return {**self.store.cache(key), 'key':key, 'cached':False}
        except Exception as exc:
            self.store.cache_failure(key, str(exc), now)
            return {**self.store.cache(key), 'key':key, 'cached':True}

    def check_alerts(self, payload, now=None):
        now = time.time() if now is None else now
        if not self.store.setting('weather_alerts'):
            return
        current = payload['current']
        code, temp = current['weather_code'], current['temperature_2m']
        key = weather_key(payload['city'])
        parts = []
        upcoming = payload['rain_next_hours'][:3]
        if upcoming and max(probability for _, probability in upcoming) >= 65:
            parts.append('未来数小时降雨概率较高，出门前再查看预报')
        if code >= 95:
            parts.append('模型显示雷暴天气，请关注本地官方气象预警')
        if temp >= 35:
            parts.append('模型气温较高，注意补水并关注官方高温预警')
        if temp <= 5:
            parts.append('气温较低，外出注意保暖')
        if current.get('wind_speed_10m', 0) >= 60:
            parts.append('模型风速较高，请留意官方预警')
        if parts:
            self.store.enqueue('weather-alert:'+key+':'+local_day(now), '天气小提醒', payload['city']['name']+'：'+'；'.join(parts), 'weather', now)

def weather_action(payload):
    current = payload['current']
    if current['weather_code'] in (51,53,55,56,57,61,63,65,66,67,80,81,82,95,96,99):
        return 'umbrella', ''
    if current['apparent_temperature'] >= 32:
        return 'wave', 'hot'
    if current['apparent_temperature'] <= 10:
        return 'surprised', 'cold'
    return 'curious', ''
