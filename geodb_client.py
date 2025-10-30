# -*- coding: utf-8 -*-
import os
import time
import threading
from typing import Any, Dict, List, Optional

import requests
import requests_cache
from dotenv import load_dotenv
from config_store import get_api_key as _get_api_key  # <-- добавлено

# ==========================
# Настройки кэша HTTP
# ==========================
ttl = int(os.getenv("GEODB_HTTP_TTL_SECONDS", str(60 * 60 * 24)))  # по умолчанию 24ч
requests_cache.install_cache("geodb_cache", expire_after=ttl)

# ==========================
# Жёстко заданные настройки фолбэка (без .env)
# ==========================
ENABLE_FALLBACK_TO_FREE_SERVICE = True  # включить/выключить фолбэк при HTTP 451
FALLBACK_BASE_URL = "http://geodb-free-service.wirefreethought.com"  # ВНИМАНИЕ: HTTP, не HTTPS

def _norm(s: str) -> str:
    return s.strip().lower().replace("ё", "е")

class GeoDBClient:
    """
    GeoDB Cities API-клиент:

    - Основной хост: RapidAPI (https://wft-geo-db.p.rapidapi.com)
    - Троттлинг: не чаще 1 запрос / ~2.5с (по умолчанию)
    - Экспоненциальный бэк-офф и ретраи при 429/5xx
    - Фолбэк: при HTTP 451 с RapidAPI один раз переключается на geodb-free-service (HTTP)
    """

    def __init__(
        self,
        base_url: str = "https://wft-geo-db.p.rapidapi.com",
        timeout: int = 20,
        max_retries: Optional[int] = None,
        min_interval_sec: Optional[float] = None,
        api_key: Optional[str] = None,  # <-- добавлено
    ):
        load_dotenv()
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries if max_retries is not None else int(os.getenv("GEODB_MAX_RETRIES", "8"))
        self.min_interval = (
            min_interval_sec if min_interval_sec is not None else float(os.getenv("GEODB_MIN_INTERVAL_SEC", "2.5"))
        )

        # Определяем, RapidAPI это или нет — только для RapidAPI нужен ключ и спец-заголовки
        self._use_rapidapi = "rapidapi" in self.base_url

        if self._use_rapidapi:
            # <-- ключ берём в приоритете из аргумента (из UI), затем из keyring, потом из env
            api_key = api_key or _get_api_key() or os.getenv("RAPIDAPI_KEY")
            if not api_key:
                raise RuntimeError(
                    "Отсутствует RapidAPI ключ. Задайте его в UI (Настройки) или через переменную окружения."
                )
            self.headers = {
                "X-RapidAPI-Key": api_key,
                "X-RapidAPI-Host": "wft-geo-db.p.rapidapi.com",
            }
        else:
            # Для free-service заголовки RapidAPI не нужны
            self.headers = {}

        # Фолбэк можно включить/выключить константой (без .env)
        self._fallback_enabled = ENABLE_FALLBACK_TO_FREE_SERVICE
        self._fallback_used = False

        # «Однониточная» заслонка для серийных вызовов
        self._lock = threading.Lock()
        self._last_call_ts = 0.0

    # --- троттлинг перед каждым реальным вызовом ---
    def _respect_ratelimit_before_call(self):
        with self._lock:
            now = time.monotonic()
            wait = self.min_interval - (now - self._last_call_ts)
            if wait > 0:
                time.sleep(wait)
            self._last_call_ts = time.monotonic()

    def _sleep_backoff(self, attempt: int, resp: Optional[requests.Response] = None):
        wait = 0.0
        if resp is not None:
            ra = resp.headers.get("Retry-After")
            if ra:
                try:
                    wait = float(ra)
                except Exception:
                    wait = 0.0
            if wait <= 0:
                reset = (
                    resp.headers.get("x-ratelimit-requests-reset")
                    or resp.headers.get("X-RateLimit-Reset")
                )
                if reset:
                    try:
                        wait = max(wait, float(reset))
                    except Exception:
                        pass
        # экспонента + базовый интервал
        wait = max(wait, self.min_interval, 0.7 * (2 ** attempt))
        time.sleep(wait)

    def _switch_to_free_service(self):
        """
        Единоразово переключаемся на free-service (HTTP) и чистим RapidAPI-заголовки.
        """
        self.base_url = FALLBACK_BASE_URL
        self.headers = {}
        self._use_rapidapi = False
        self._fallback_used = True

    def _get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        url = f"{self.base_url}{path}"
        last_exc: Optional[Exception] = None
        for attempt in range(self.max_retries + 1):
            try:
                self._respect_ratelimit_before_call()
                resp = requests.get(url, headers=self.headers, params=params or {}, timeout=self.timeout)

                # ---- спец-обработка 451 с RapidAPI: пробуем фолбэк ----
                if resp.status_code == 451 and self._use_rapidapi and self._fallback_enabled and not self._fallback_used:
                    # Переключились и повторили запрос заново уже на free-service
                    self._switch_to_free_service()
                    return self._get(path, params)

                # 429 — слишком часто: пауза и повтор
                if resp.status_code == 429:
                    self._sleep_backoff(attempt, resp)
                    last_exc = requests.HTTPError("429 Too Many Requests", response=resp)
                    continue

                resp.raise_for_status()
                return resp.json()

            except requests.HTTPError as e:
                status = getattr(e.response, "status_code", None)
                if status in (500, 502, 503, 504):
                    # временные проблемы — подождём и повторим
                    self._sleep_backoff(attempt, e.response)
                    last_exc = e
                    continue
                # для прочих HTTP-ошибок выходим (будет показано в UI через __cause__)
                last_exc = e
                break
            except Exception as e:
                # сеть/таймаут/прочее — подождём и повторим
                self._sleep_backoff(attempt)
                last_exc = e
        # проброшенная «человечная» ошибка с цепочкой причины
        raise RuntimeError("GeoDB API error") from last_exc

    # --------- публичные методы ---------
    def find_cities_ru(self, name_prefix: str, limit: int = 10) -> List[Dict[str, Any]]:
        """
        Поиск городов в РФ на русском.
        Free-план RapidAPI: limit <= 10.
        (На free-service ограничения другие, но limit=10 — безопасно и быстро)
        """
        params = {
            "namePrefix": name_prefix,
            "countryIds": "RU",
            "types": "CITY",
            "languageCode": "ru",
            "limit": min(limit, 10),
            "sort": "-population",
        }
        data = self._get("/v1/geo/places", params)
        return data.get("data", []) or []

    def get_place(self, place_id: str) -> Dict[str, Any]:
        data = self._get(f"/v1/geo/places/{place_id}")
        return data.get("data", {}) or {}

    def get_distance_km(self, from_place_id: str, to_place_id: str) -> Optional[float]:
        params = {"toPlaceId": to_place_id, "distanceUnit": "KM"}
        try:
            data = self._get(f"/v1/geo/places/{from_place_id}/distance", params)
            dist = data.get("data")
            if isinstance(dist, (int, float)):
                return float(dist)
            if isinstance(dist, dict) and "distance" in dist:
                return float(dist["distance"])
        except Exception:
            return None
        return None

    @staticmethod
    def label_for_place_summary(place_summary: Dict[str, Any], details: Optional[Dict[str, Any]] = None) -> str:
        name = place_summary.get("name") or (details.get("name") if details else "")
        region_name = ""
        region = place_summary.get("region")
        if isinstance(region, dict):
            region_name = region.get("name") or ""
        elif isinstance(region, str):
            region_name = region
        if not region_name and details and isinstance(details.get("region"), dict):
            region_name = details["region"].get("name") or ""
        return f"{name} — {region_name}" if region_name else (name or "Неизвестный город")

    @staticmethod
    def normalize_equals(a: str, b: str) -> bool:
        return _norm(a) == _norm(b)
