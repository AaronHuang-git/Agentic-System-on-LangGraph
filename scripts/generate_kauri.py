"""Generate the synthetic 'Kauri Manufacturing Co' ERP as a single DuckDB file.

Kauri Manufacturing Co is a FICTIONAL mid-market New Zealand manufacturer. Every value
here is fabricated by Faker - there is no real customer/company data of any kind. The
schema deliberately mirrors the *shape* of ERP data (sales, inventory, production, GL)
so the agent's reasoning is realistic, while remaining fully publishable.

Reproducibility: all RNGs are seeded, so re-running produces a byte-identical dataset.
This matters because the Night 6 eval needs stable ground-truth answers.

Run:  python scripts/generate_kauri.py
Out:  data/kauri.duckdb
"""
from __future__ import annotations

import os
import random
from datetime import date, timedelta

import duckdb
from faker import Faker

SEED = 42
DB_PATH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "data", "kauri.duckdb"))

# Row volumes (dimension tables sized realistically; fact tables are the big ones).
N_CUSTOMERS = 5_000
N_PRODUCTS = 1_000
N_ORDERS = 20_000
N_INVENTORY = 30_000
N_PRODUCTION = 8_000
N_GL = 40_000

DATE_START = date(2024, 1, 1)
DATE_END = date(2025, 12, 31)

NZ_REGIONS = [
    "Auckland", "Waikato", "Bay of Plenty", "Wellington", "Canterbury", "Otago",
    "Manawatu-Whanganui", "Hawke's Bay", "Northland", "Taranaki",
]
SEGMENTS = ["Wholesale", "Retail", "OEM", "Government"]
CHANNELS = ["direct", "distributor", "online"]
ORDER_STATUS = ["open", "shipped", "invoiced", "cancelled"]
PRODUCT_CATEGORIES = [
    "Timber Panels", "Adhesives", "Fasteners", "Coatings", "Joinery", "Flooring",
    "Insulation", "Hardware",
]
UOMS = ["EA", "KG", "M", "L", "PK"]
WAREHOUSES = ["AKL-DC", "CHC-DC", "WLG-DC"]
MOVEMENT_TYPES = ["receipt", "issue", "adjustment"]
PRODUCTION_STATUS = ["planned", "in_progress", "complete"]

fake = Faker("en_NZ")


def rand_date(start: date = DATE_START, end: date = DATE_END) -> date:
    return start + timedelta(days=random.randint(0, (end - start).days))


def build():
    random.seed(SEED)
    Faker.seed(SEED)
    fake.seed_instance(SEED)

    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    con = duckdb.connect(DB_PATH)  # read-write for the build only

    print("Creating schema...")
    con.execute("""
        CREATE TABLE customers (
            customer_id   INTEGER PRIMARY KEY,
            customer_name VARCHAR,
            segment       VARCHAR,
            region        VARCHAR,
            city          VARCHAR,
            credit_limit  DECIMAL(12,2),
            created_date  DATE
        );
        CREATE TABLE products (
            product_id    INTEGER PRIMARY KEY,
            product_name  VARCHAR,
            category      VARCHAR,
            uom           VARCHAR,
            unit_cost     DECIMAL(12,2),
            list_price    DECIMAL(12,2),
            active        BOOLEAN
        );
        CREATE TABLE orders (
            order_id      INTEGER PRIMARY KEY,
            customer_id   INTEGER REFERENCES customers(customer_id),
            order_date    DATE,
            status        VARCHAR,
            channel       VARCHAR
        );
        CREATE TABLE order_lines (
            order_line_id INTEGER PRIMARY KEY,
            order_id      INTEGER REFERENCES orders(order_id),
            product_id    INTEGER REFERENCES products(product_id),
            quantity      INTEGER,
            unit_price    DECIMAL(12,2),
            discount_pct  DECIMAL(5,2),
            line_amount   DECIMAL(14,2)
        );
        CREATE TABLE inventory_movements (
            movement_id   INTEGER PRIMARY KEY,
            product_id    INTEGER REFERENCES products(product_id),
            movement_date DATE,
            movement_type VARCHAR,
            quantity      INTEGER,
            warehouse     VARCHAR
        );
        CREATE TABLE production_runs (
            run_id        INTEGER PRIMARY KEY,
            product_id    INTEGER REFERENCES products(product_id),
            start_date    DATE,
            end_date      DATE,
            planned_qty   INTEGER,
            actual_qty    INTEGER,
            scrap_qty     INTEGER,
            status        VARCHAR
        );
        CREATE TABLE gl_journal (
            journal_id    INTEGER PRIMARY KEY,
            txn_date      DATE,
            account_code  VARCHAR,
            account_name  VARCHAR,
            debit         DECIMAL(14,2),
            credit        DECIMAL(14,2),
            source_module VARCHAR,
            reference_id  INTEGER
        );
    """)

    # ---------------------------------------------------------------- customers
    print(f"customers: {N_CUSTOMERS:,}")
    customers = []
    for cid in range(1, N_CUSTOMERS + 1):
        customers.append((
            cid,
            fake.company(),
            random.choice(SEGMENTS),
            random.choice(NZ_REGIONS),
            fake.city(),
            round(random.choice([5_000, 10_000, 25_000, 50_000, 100_000]) * random.uniform(0.8, 1.5), 2),
            rand_date(date(2020, 1, 1), DATE_END),
        ))
    con.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?)", customers)

    # ----------------------------------------------------------------- products
    print(f"products: {N_PRODUCTS:,}")
    products = []
    for pid in range(1, N_PRODUCTS + 1):
        cost = round(random.uniform(2, 800), 2)
        markup = random.uniform(1.2, 2.6)
        products.append((
            pid,
            f"{random.choice(PRODUCT_CATEGORIES)} {fake.word().capitalize()} {random.randint(100, 999)}",
            random.choice(PRODUCT_CATEGORIES),
            random.choice(UOMS),
            cost,
            round(cost * markup, 2),
            random.random() > 0.1,  # ~90% active
        ))
    con.executemany("INSERT INTO products VALUES (?,?,?,?,?,?,?)", products)
    price_by_product = {p[0]: p[5] for p in products}  # product_id -> list_price

    # ------------------------------------------------------------------- orders
    print(f"orders: {N_ORDERS:,}")
    orders = []
    for oid in range(1, N_ORDERS + 1):
        orders.append((
            oid,
            random.randint(1, N_CUSTOMERS),
            rand_date(),
            random.choices(ORDER_STATUS, weights=[10, 25, 60, 5])[0],
            random.choice(CHANNELS),
        ))
    con.executemany("INSERT INTO orders VALUES (?,?,?,?,?)", orders)

    # -------------------------------------------------------------- order_lines
    print("order_lines: ~1-5 per order")
    order_lines = []
    olid = 0
    for oid in range(1, N_ORDERS + 1):
        for _ in range(random.randint(1, 5)):
            olid += 1
            pid = random.randint(1, N_PRODUCTS)
            qty = random.randint(1, 200)
            unit_price = round(price_by_product[pid] * random.uniform(0.95, 1.05), 2)
            discount = round(random.choice([0, 0, 0, 0.05, 0.1, 0.15, 0.2]), 2)
            line_amount = round(qty * unit_price * (1 - discount), 2)
            order_lines.append((olid, oid, pid, qty, unit_price, discount, line_amount))
    con.executemany("INSERT INTO order_lines VALUES (?,?,?,?,?,?,?)", order_lines)
    print(f"  -> {olid:,} order_lines")

    # ------------------------------------------------------ inventory_movements
    print(f"inventory_movements: {N_INVENTORY:,}")
    movements = []
    for mid in range(1, N_INVENTORY + 1):
        mtype = random.choice(MOVEMENT_TYPES)
        qty = random.randint(1, 500)
        if mtype == "issue":
            qty = -qty
        elif mtype == "adjustment":
            qty = random.randint(-50, 50)
        movements.append((
            mid, random.randint(1, N_PRODUCTS), rand_date(), mtype, qty, random.choice(WAREHOUSES),
        ))
    con.executemany("INSERT INTO inventory_movements VALUES (?,?,?,?,?,?)", movements)

    # ---------------------------------------------------------- production_runs
    print(f"production_runs: {N_PRODUCTION:,}")
    runs = []
    for rid in range(1, N_PRODUCTION + 1):
        start = rand_date()
        end = start + timedelta(days=random.randint(1, 14))
        planned = random.randint(50, 2000)
        actual = int(planned * random.uniform(0.85, 1.05))
        scrap = int(actual * random.uniform(0, 0.08))
        runs.append((
            rid, random.randint(1, N_PRODUCTS), start, end, planned, actual, scrap,
            random.choices(PRODUCTION_STATUS, weights=[15, 20, 65])[0],
        ))
    con.executemany("INSERT INTO production_runs VALUES (?,?,?,?,?,?,?,?)", runs)

    # ---------------------------------------------------------------- gl_journal
    print(f"gl_journal: {N_GL:,}")
    accounts = [
        ("4000", "Sales Revenue", "AR"), ("5000", "Cost of Goods Sold", "INV"),
        ("1200", "Accounts Receivable", "AR"), ("2000", "Accounts Payable", "AP"),
        ("6000", "Operating Expenses", "GL"), ("1300", "Inventory", "INV"),
        ("7000", "Production Overhead", "PROD"), ("1100", "Cash", "GL"),
    ]
    gl = []
    for jid in range(1, N_GL + 1):
        code, name, module = random.choice(accounts)
        amount = round(random.uniform(50, 25_000), 2)
        is_debit = random.random() > 0.5
        gl.append((
            jid, rand_date(), code, name,
            amount if is_debit else 0.0,
            0.0 if is_debit else amount,
            module, random.randint(1, N_ORDERS),
        ))
    con.executemany("INSERT INTO gl_journal VALUES (?,?,?,?,?,?,?,?)", gl)

    # ------------------------------------------------------------------- summary
    print("\nRow counts:")
    for (tname,) in con.execute("SHOW TABLES").fetchall():
        n = con.execute(f"SELECT COUNT(*) FROM {tname}").fetchone()[0]
        print(f"  {tname:<22} {n:>8,}")
    con.close()
    size_mb = os.path.getsize(DB_PATH) / 1e6
    print(f"\nWrote {DB_PATH}  ({size_mb:.1f} MB)")


if __name__ == "__main__":
    build()
