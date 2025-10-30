# GeoNearest.spec
# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_all

def grab(pkg):
    """Всегда собираем данные/бинарники/скрытые импорты для установленного пакета."""
    datas, binaries, hiddenimports = collect_all(pkg)
    return datas, binaries, hiddenimports

def maybe_grab(pkg):
    """Пробуем собрать пакет, если он установлен; иначе — тихо пропускаем."""
    try:
        return grab(pkg)
    except Exception:
        return [], [], []

# --- Пакеты, которые используются приложением (в т.ч. внутри app.py) ---
core_pkgs = [
    "streamlit",
    "requests",
    "requests_cache",        # pip: requests-cache → модуль: requests_cache
    "dotenv",                # pip: python-dotenv → модуль: dotenv
    "urllib3",
    "certifi",
    "idna",
    "charset_normalizer",
]

# Возможные зависимости (встречаются в разных версиях окружений)
optional_pkgs = [
    "keyring",
    "attrs",
    "cattrs",
    "url_normalize",
]

all_datas, all_bins, all_hidden = [], [], []

for p in core_pkgs:
    d, b, h = grab(p)
    all_datas += d; all_bins += b; all_hidden += h

for p in optional_pkgs:
    d, b, h = maybe_grab(p)
    all_datas += d; all_bins += b; all_hidden += h

# --- Наши файлы приложения: кладём рядом с GeoNearest.exe ---
extra_datas = [
    ("app.py", "."),
    ("geodb_client.py", "."),
    ("nearest_presence.py", "."),
    ("config_store.py", "."),
    ("hq_cities.py", "."),
    # Если будет build_info.json — добавь сюда: ("build_info.json", "."),
]

block_cipher = None

a = Analysis(
    ["launcher.py"],           # входная точка — лаунчер
    pathex=["."],
    binaries=all_bins,
    datas=all_datas + extra_datas,
    hiddenimports=all_hidden,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="GeoNearest",
    console=False,             # как --noconsole
    # icon="icon.ico",         # при необходимости — добавь иконку
    debug=False,
    strip=False,
    upx=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    name="GeoNearest",         # onedir-выкладка (как --onedir)
)
