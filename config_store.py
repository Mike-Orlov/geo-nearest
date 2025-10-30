# config_store.py
import json, os, pathlib
try:
    import keyring  # системный ключник, если доступен
except Exception:
    keyring = None

APP_NAME = "geo-nearest"
FILE_STORE = pathlib.Path.home() / ".geo-nearest" / "config.json"

def _file_read() -> dict:
    if FILE_STORE.exists():
        try:
            return json.loads(FILE_STORE.read_text(encoding="utf-8")) or {}
        except Exception:
            return {}
    return {}

def _file_write(d: dict) -> None:
    FILE_STORE.parent.mkdir(parents=True, exist_ok=True)
    FILE_STORE.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")

def get_api_key() -> str | None:
    if keyring:
        try:
            return keyring.get_password(APP_NAME, "rapidapi_key")
        except Exception:
            pass
    return _file_read().get("rapidapi_key")

def save_api_key(new_key: str) -> None:
    if keyring:
        try:
            keyring.set_password(APP_NAME, "rapidapi_key", new_key)
            return
        except Exception:
            pass
    data = _file_read()
    data["rapidapi_key"] = new_key
    _file_write(data)

def delete_api_key() -> None:
    if keyring:
        try:
            keyring.delete_password(APP_NAME, "rapidapi_key")
            return
        except Exception:
            pass
    if FILE_STORE.exists():
        try:
            FILE_STORE.unlink()
        except Exception:
            pass
