"""SQLite schema, connection helper and dataset seeding."""
import json
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
  diet TEXT NOT NULL CHECK(diet IN ('veg','jain','eggetarian','nonveg')),
  allergens TEXT NOT NULL DEFAULT '[]', city TEXT NOT NULL, address TEXT NOT NULL,
  lat REAL NOT NULL, lng REAL NOT NULL, budget INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tokens(
  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS restaurants(
  id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL, cuisine TEXT NOT NULL,
  description TEXT NOT NULL, lat REAL NOT NULL, lng REAL NOT NULL, rating REAL NOT NULL,
  open_hours TEXT NOT NULL, is_open INTEGER NOT NULL, price_band INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS dishes(
  id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id), name TEXT NOT NULL,
  veg_type TEXT NOT NULL, jain_friendly INTEGER NOT NULL, spice_level INTEGER NOT NULL,
  allergens TEXT NOT NULL, price INTEGER NOT NULL, prep_minutes INTEGER NOT NULL, rating REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_dishes_restaurant ON dishes(restaurant_id);
-- One cart per user. Restrictions stated mid-conversation stick to the cart.
CREATE TABLE IF NOT EXISTS carts(
  user_id INTEGER PRIMARY KEY REFERENCES users(id), restaurant_id TEXT REFERENCES restaurants(id),
  extra_allergens TEXT NOT NULL DEFAULT '[]', extra_diet TEXT, max_total INTEGER, high_value_hash TEXT);
CREATE TABLE IF NOT EXISTS cart_items(
  user_id INTEGER NOT NULL REFERENCES users(id), dish_id TEXT NOT NULL REFERENCES dishes(id),
  quantity INTEGER NOT NULL CHECK(quantity > 0), PRIMARY KEY(user_id, dish_id));
CREATE TABLE IF NOT EXISTS confirmations(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), cart_hash TEXT NOT NULL,
  expires_at REAL NOT NULL, used_at REAL);
CREATE TABLE IF NOT EXISTS group_links(
  token TEXT PRIMARY KEY, host_id INTEGER NOT NULL REFERENCES users(id), restaurant_id TEXT NOT NULL,
  expires_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS group_additions(
  token TEXT NOT NULL, name TEXT NOT NULL, dish_name TEXT NOT NULL, quantity INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS orders(
  id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
  restaurant_id TEXT NOT NULL REFERENCES restaurants(id), items TEXT NOT NULL, total INTEGER NOT NULL,
  address TEXT NOT NULL, eta_minutes INTEGER NOT NULL, status TEXT NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id, created_at);
"""


@contextmanager
def connect(write: bool = False):
    """One connection per unit of work. write=True takes the write lock up front."""
    conn = sqlite3.connect(config.db_path(), timeout=10, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Create tables and load the dataset once."""
    conn = sqlite3.connect(config.db_path())
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(SCHEMA)
    if conn.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 0:
        restaurants = json.loads((config.DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
        dishes = json.loads((config.DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
        conn.executemany(
            "INSERT INTO restaurants VALUES(:id,:name,:city,:cuisine,:description,:lat,:lng,"
            ":rating,:open_hours,:is_open,:price_band)", restaurants)
        conn.executemany(
            "INSERT INTO dishes VALUES(:id,:restaurant_id,:name,:veg_type,:jain_friendly,"
            ":spice_level,:allergens,:price,:prep_minutes,:rating)",
            [{**d, "allergens": json.dumps(d["allergens"])} for d in dishes])
    conn.commit()
    conn.close()
