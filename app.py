# -*- coding: utf-8 -*-
# API price: https://geodb-cities-api.wirefreethought.com/pricing
# Тут выложен API на маркетплейсе: https://rapidapi.com/wirefreethought/api/geodb-cities
# По этой ссылке секретный ключ: https://rapidapi.com/wirefreethought/api/geodb-cities/playground/apiendpoint_b648c05d-eef2-429f-a25a-1f3a743d8a3d
# Инструкция по получению ключа: https://rapidapi.com/wirefreethought/api/geodb-cities/documentation/authentication
import os, signal, hashlib
import streamlit as st

from geodb_client import GeoDBClient
import requests, traceback
from nearest_presence import (
    ensure_presence_cache,
    choose_city_from_candidates,
    nearest_hq_for_place,
    load_presence_cache,
)
import requests_cache

from config_store import get_api_key, save_api_key, delete_api_key

APP_NAME = "GeoNearest"
APP_VERSION = "0.2.0"
COMPANY = "Mikhail Orlov"
SITE = "https://example.com"
EMAIL = "orlov.msr1@gmail.com"
COPYRIGHT = "© 2025 Mikhail Orlov"

st.set_page_config(page_title="Ближайший город присутствия", page_icon="🗺️", layout="centered")

st.title("🗺️ Расстояние до ближайшего города присутствия")
st.caption("Введите город по-русски. Если одноимённых несколько — выберите нужный по региону.\n" \
"Чтобы проверить другой город — просто замените название и снова запустите поиск.")

# --------------------- утилиты ---------------------
def _region_name_from_place(place: dict) -> str:
    """Безопасно выдаёт название региона из place (region может быть dict или str)."""
    region = place.get("region")
    if isinstance(region, dict):
        return region.get("name") or ""
    if isinstance(region, str):
        return region
    return ""

def _shutdown_server():
    # Пытаемся послать мягкий SIGTERM; если не получилось — принудительно выходим
    try:
        os.kill(os.getpid(), signal.SIGTERM)
    except Exception:
        os._exit(0)

def _key_fp(s: str | None) -> str:
    """Фингерпринт ключа: для инвалидации cache_resource при замене ключа."""
    return hashlib.sha256((s or "").encode()).hexdigest()

# --------- Сайдбар: управление RapidAPI-ключом ----------
with st.sidebar.expander("⚙️ Настройки / RapidAPI ключ", expanded=False):
    current_key = get_api_key()  # берём из keyring/файла
    masked = ("•" * 8 + (current_key[-4:] if current_key else "")) if current_key else "нет ключа"
    st.write(f"Текущий ключ: `{masked}`")
    new_key = st.text_input("Новый ключ", type="password", placeholder="вставьте RapidAPI ключ…")

    c1, c2, c3 = st.columns(3)
    if c1.button("Сохранить", use_container_width=True):
        if not new_key.strip():
            st.warning("Введите ключ перед сохранением.")
        else:
            save_api_key(new_key.strip())
            st.success("Ключ сохранён.")
            # Сбрасываем кэши, чтобы пересоздать клиент с новым ключом
            st.cache_resource.clear()
            st.rerun()

    if c2.button("Удалить ключ", use_container_width=True):
        delete_api_key()
        st.warning("Ключ удалён. Введите новый для продолжения работы.")
        st.cache_resource.clear()
        st.rerun()

    if c3.button("Проверить ключ", use_container_width=True):
        try:
            # Лёгкая «проверка боем»: поищем короткий префикс (не создаёт кэши домена)
            test_client = GeoDBClient(api_key=get_api_key())
            _ = test_client.find_cities_ru("м", limit=1)
            st.success("Ключ валиден (запрос выполнен).")
        except Exception as e:
            root = e.__cause__ or e
            if isinstance(root, requests.HTTPError) and getattr(root, "response", None) is not None:
                st.error(f"HTTP {root.response.status_code} — ключ/доступ не прошёл.")
            else:
                st.error(str(root))

st.sidebar.divider()
st.sidebar.button("⏻  Выйти из приложения", use_container_width=True, on_click=_shutdown_server)

@st.cache_resource(show_spinner=False)
def get_client(key_fp: str) -> GeoDBClient:
    # Важно: передаём ключ в клиент; key_fp участвует в ключе кэша
    return GeoDBClient(api_key=get_api_key())

client = get_client(_key_fp(get_api_key()))

# Состояние шага
if "search_results" not in st.session_state:
    st.session_state.search_results = []
if "selected_place_id" not in st.session_state:
    st.session_state.selected_place_id = None
if "selected_label" not in st.session_state:
    st.session_state.selected_label = None

# ------------------------ Шаг 1: поиск города ----------------------------
with st.form("search_form", clear_on_submit=False):
    user_city = st.text_input("Город в России", "", placeholder="Например: Луга, Ставрополь, Якутск")
    submitted = st.form_submit_button("Найти город")

if submitted:
    city_query = user_city.strip()
    if not city_query:
        st.error("Введите, пожалуйста, название города.")
        st.stop()

    try:
        candidates = client.find_cities_ru(city_query, limit=10)  # Free plan: <= 10
        if not candidates and "ё" in city_query:
            candidates = client.find_cities_ru(city_query.replace("ё", "е"), limit=10)
    except Exception as e:
        root = e.__cause__ or e  # первопричина, если есть чейнинг

        # Если это HTTPError — покажем статус, URL и тело ответа
        if isinstance(root, requests.HTTPError) and getattr(root, "response", None) is not None:
            resp = root.response
            req = resp.request
            st.error(f"HTTP {resp.status_code} {req.method} {req.url}")
            # тело ответа может быть длинным — усечём
            with st.expander("Тело ответа"):
                st.code((resp.text or "")[:4000], language="text")
        else:
            st.error(str(root))

        with st.expander("Полный трейсбек"):
            st.code(traceback.format_exc(), language="text")
        st.stop()

    st.session_state.search_results = candidates
    st.session_state.selected_place_id = None
    st.session_state.selected_label = None

# Если есть результаты поиска — шаг уточнения/расчёта
if st.session_state.search_results:
    candidates = st.session_state.search_results

    if len(candidates) == 1:
        st.session_state.selected_place_id = candidates[0]["id"]
        st.session_state.selected_label = client.label_for_place_summary(candidates[0])
        # Автоматически переходим к расчёту ниже
    else:
        st.subheader("Уточните город")
        options = choose_city_from_candidates(client, candidates)
        labels = [lbl for (lbl, _) in options]
        ids = {lbl: pid for (lbl, pid) in options}

        st.session_state.selected_label = st.selectbox(
            "Выберите регион/область для точности:",
            labels,
            index=0,
            key="disambiguation_select",
        )

        do_calc = st.button("Рассчитать расстояние")
        if do_calc:
            st.session_state.selected_place_id = ids[st.session_state.selected_label]

# ------------------------ Шаг 2: расчёт расстояния ------------------------
if st.session_state.selected_place_id:
    try:
        source_place = client.get_place(st.session_state.selected_place_id)
    except Exception:
        st.error(
            "Не удалось получить детали города (лимит/сеть). "
            "Попробуйте повторить действие через пару секунд."
        )
        st.stop()

    src_name = source_place.get("name", "")
    src_region = _region_name_from_place(source_place)

    # Покажем предупреждение только если кэш отсутствует
    need_build = load_presence_cache() is None
    if need_build:
        st.info("При первом расчёте подготовим список городов присутствия — это займёт несколько минут.")

    # Кэш городов присутствия собираем только при необходимости
    @st.cache_data(show_spinner=True)
    def get_presence_cache_cached():
        return ensure_presence_cache(client)

    presence_cache = get_presence_cache_cached()

    with st.spinner("Ищу ближайший город присутствия…"):
        result = nearest_hq_for_place(
            client,
            {"id": st.session_state.selected_place_id, **source_place},
            presence_cache,
        )

    if "error" in result:
        st.error(result["error"])
        st.stop()

    st.success(
        f"Ближайший офис: **{result['hq_name']}** — **{round(result['distance_km']):,} км**".replace(",", " ")
    )
    st.caption(
        f"Ваш город: {src_name}{f' — {src_region}' if src_region else ''} • метод: "
        f"{'через API' if result['method']=='api' else 'по формуле'}"
    )

    # Ссылка «Открыть маршрут на карте»
    try:
        lat1 = source_place.get("latitude")
        lon1 = source_place.get("longitude")
        if lat1 is not None and lon1 is not None:
            from nearest_presence import _norm, load_presence_cache
            pc = load_presence_cache() or {}
            hq_lat = hq_lon = None
            for v in pc.values():
                if _norm(v.get("name", "")) == _norm(result["hq_name"]):
                    hq_lat, hq_lon = v.get("latitude"), v.get("longitude")
                    break
            if hq_lat is not None and hq_lon is not None:
                link = f"https://yandex.ru/maps/?rtext={lat1}%2C{lon1}~{hq_lat}%2C{hq_lon}"
                st.link_button("Открыть маршрут на карте", link)
    except Exception:
        pass


st.divider()
with st.expander("Управление кэшем"):
    if st.button("Стереть сохраненные запросы (очистить кэш)"):
        try:
            requests_cache.clear()  # HTTP-кэш
        except Exception:
            pass
        st.success("Кэш очищен. Следующие запросы пойдут в API.")

with st.expander("Пояснения и отладочная информация"):
    st.write(
        "Результаты запросов к GeoDB кэшируются по умолчанию на 24 часа. \n"
        "Список городов присутствия сохраняется в presence_cache.json. \n"
        "На Free Plan возможно не более 1 запроса в секунду, \n"
        "а лимит городов в рамках одного запроса — 10 городов (при уточнении). \n"
        "Ошибка 429 — это лимит Free-плана по запросам. \nОшибка 451 — блокировка по гео."
    )

st.divider()
st.caption(
    f"{APP_NAME} v{APP_VERSION} · {EMAIL} · {COPYRIGHT}"  # {SITE} {COMPANY}
)
