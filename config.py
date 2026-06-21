import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")

FACTORIO_DIR = "/home/ubuntu/factorio/factorio"
FACTORIO_BIN = os.path.join(FACTORIO_DIR, "bin", "x64", "factorio")
MODS_DIR = os.path.join(FACTORIO_DIR, "mods")
SAVES_DIR = os.path.join(FACTORIO_DIR, "saves")
CONFIG_DIR = os.path.join(FACTORIO_DIR, "config")
SERVER_SETTINGS = os.path.join(CONFIG_DIR, "server-settings.json")
MOD_LIST = os.path.join(MODS_DIR, "mod-list.json")

APP_HOST = os.environ.get("APP_HOST", "0.0.0.0")
APP_PORT = int(os.environ.get("APP_PORT", "23145"))
SECRET_KEY = os.environ.get("SECRET_KEY", "change-me-in-production")

RCON_PORT_START = int(os.environ.get("RCON_PORT_START", "27015"))
RCON_PORT_END = int(os.environ.get("RCON_PORT_END", "27100"))

ADMIN_USERNAME = "abliger"
ADMIN_PASSWORD = "Ff9980511_"

DATABASE_PATH = os.path.join(DATA_DIR, "app.db")

# seconds between time-deduction checks
TIME_CHECK_INTERVAL = 10
