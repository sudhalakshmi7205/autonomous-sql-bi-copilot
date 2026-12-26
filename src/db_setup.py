"""Generate a realistic, multi-table SQLite e-commerce database for analytics and evals.

Run directly:
    python -m src.db_setup
"""

from __future__ import annotations

import datetime as dt
import random
import sqlite3
from pathlib import Path

from src.logger import get_logger

logger = get_logger(__name__)

DEFAULT_DB_PATH = Path("data/sample_ecommerce.db")
DEFAULT_SEED = 42

FIRST_NAMES = [
    "Aarav", "Sophia", "Liam", "Olivia", "Noah", "Emma", "Lucas", "Mia",
    "Ethan", "Ava", "Mateo", "Isabella", "Priya", "Daniel", "Chloe", "Henry",
    "Maya", "Sebastian", "Amelia", "Arjun", "Harper", "Julian", "Grace", "Leo",
    "Zara", "Owen", "Nora", "David", "Elena", "Samuel", "Layla", "Jack",
]

LAST_NAMES = [
    "Patel", "Smith", "Johnson", "Williams", "Brown", "Garcia", "Miller", "Davis",
    "Rodriguez", "Martinez", "Hernandez", "Lopez", "Gonzalez", "Wilson", "Anderson",
    "Thomas", "Taylor", "Moore", "Jackson", "Martin", "Lee", "Thompson", "White",
    "Harris", "Clark", "Lewis", "Robinson", "Walker", "Hall", "Young", "Allen", "King",
]

REGIONS = ["North America", "Europe", "Asia-Pacific", "Latin America", "Middle East & Africa"]
REGION_WEIGHTS = [0.36, 0.27, 0.21, 0.10, 0.06]

SEGMENTS = ["Consumer", "SMB", "Corporate", "Enterprise"]
SEGMENT_WEIGHTS = [0.48, 0.26, 0.17, 0.09]

PRODUCT_CATALOG: dict[str, list[tuple[str, list[str], tuple[float, float]]]] = {
    "Electronics": [
        ("Audio", ["Wireless Headphones", "Bluetooth Speaker", "Noise-Canceling Earbuds", "Soundbar", "USB Microphone"], (25, 220)),
        ("Computing", ["Mechanical Keyboard", "Ergonomic Mouse", "USB-C Hub", "4K Monitor", "Laptop Stand"], (18, 420)),
        ("Accessories", ["Phone Case", "Power Bank", "GaN Charger", "Webcam HD", "HDMI Cable"], (6, 85)),
    ],
    "Home & Kitchen": [
        ("Appliances", ["Espresso Maker", "Air Fryer", "Blender Pro", "Smart Kettle", "Toaster Oven"], (22, 240)),
        ("Cookware", ["Cast Iron Skillet", "Chef Knife Set", "Ceramic Dutch Oven", "Baking Sheet Set", "Steamer Basket"], (12, 160)),
        ("Decor", ["Table Lamp", "Throw Blanket", "Wall Clock", "Ceramic Vase", "LED Strip Lights"], (10, 95)),
    ],
    "Apparel": [
        ("Outerwear", ["Insulated Jacket", "Rain Shell", "Fleece Pullover", "Trench Coat", "Windbreaker"], (24, 150)),
        ("Basics", ["Cotton T-Shirt", "Chino Pants", "Merino Sweater", "Linen Shirt", "Athletic Hoodie"], (10, 75)),
        ("Footwear", ["Running Shoes", "Leather Boots", "Canvas Sneakers", "Trail Sandals", "Loafers"], (20, 140)),
    ],
    "Beauty & Personal Care": [
        ("Skincare", ["Vitamin C Serum", "Hydrating Moisturizer", "Mineral Sunscreen", "Gentle Cleanser", "Eye Cream"], (8, 70)),
        ("Haircare", ["Argan Oil Shampoo", "Repair Conditioner", "Hair Dryer", "Styling Balm", "Scalp Brush"], (7, 95)),
    ],
    "Sports & Outdoors": [
        ("Fitness", ["Yoga Mat", "Adjustable Dumbbells", "Resistance Bands", "Foam Roller", "Jump Rope"], (8, 180)),
        ("Camping", ["2-Person Tent", "Sleeping Bag", "Insulated Bottle", "Headlamp LED", "Daypack 25L"], (12, 210)),
    ],
}

ADJECTIVES = ["Aero", "Core", "Nova", "Prime", "Apex", "Edge", "Velo", "Luma", "Terra", "Vertex"]

ORDER_STATUSES = ["Delivered", "Shipped", "Processing", "Cancelled", "Returned"]
ORDER_STATUS_WEIGHTS = [0.68, 0.14, 0.08, 0.05, 0.05]

DISCOUNT_OPTIONS = [0.0, 0.05, 0.10, 0.15, 0.20, 0.25]
DISCOUNT_WEIGHTS = [0.45, 0.15, 0.18, 0.12, 0.07, 0.03]

PAYMENT_METHODS = ["Credit Card", "PayPal", "Debit Card", "Apple Pay", "Bank Transfer"]
PAYMENT_METHOD_WEIGHTS = [0.42, 0.22, 0.18, 0.11, 0.07]


def _create_schema(conn: sqlite3.Connection) -> None:
    """Create tables and indexes for the e-commerce database."""
    conn.executescript(
        """
        PRAGMA foreign_keys = OFF;
        DROP TABLE IF EXISTS payments;
        DROP TABLE IF EXISTS order_items;
        DROP TABLE IF EXISTS orders;
        DROP TABLE IF EXISTS products;
        DROP TABLE IF EXISTS customers;
        PRAGMA foreign_keys = ON;

        CREATE TABLE customers (
            customer_id INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            region TEXT NOT NULL,
            segment TEXT NOT NULL,
            signup_date TEXT NOT NULL
        );

        CREATE TABLE products (
            product_id INTEGER PRIMARY KEY,
            product_name TEXT NOT NULL,
            category TEXT NOT NULL,
            sub_category TEXT NOT NULL,
            unit_cost REAL NOT NULL,
            unit_price REAL NOT NULL
        );

        CREATE TABLE orders (
            order_id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL,
            order_date TEXT NOT NULL,
            order_status TEXT NOT NULL,
            discount_pct REAL NOT NULL,
            shipping_cost REAL NOT NULL,
            FOREIGN KEY (customer_id) REFERENCES customers (customer_id)
        );

        CREATE TABLE order_items (
            item_id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL,
            product_id INTEGER NOT NULL,
            quantity INTEGER NOT NULL,
            line_total REAL NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders (order_id),
            FOREIGN KEY (product_id) REFERENCES products (product_id)
        );

        CREATE TABLE payments (
            payment_id INTEGER PRIMARY KEY,
            order_id INTEGER NOT NULL,
            payment_method TEXT NOT NULL,
            payment_status TEXT NOT NULL,
            paid_amount REAL NOT NULL,
            payment_date TEXT NOT NULL,
            FOREIGN KEY (order_id) REFERENCES orders (order_id)
        );

        CREATE INDEX idx_customers_signup_date ON customers (signup_date);
        CREATE INDEX idx_orders_customer_id ON orders (customer_id);
        CREATE INDEX idx_orders_order_date ON orders (order_date);
        CREATE INDEX idx_order_items_order_id ON order_items (order_id);
        CREATE INDEX idx_order_items_product_id ON order_items (product_id);
        CREATE INDEX idx_payments_order_id ON payments (order_id);
        CREATE INDEX idx_payments_payment_date ON payments (payment_date);
        """
    )


def _generate_customers(rng: random.Random, count: int, start_date: dt.date) -> list[tuple]:
    customers = []
    # Signups span 18 months up to end of the 12-month order window
    signup_start = start_date - dt.timedelta(days=180)
    total_days = 180 + 364

    for cid in range(1, count + 1):
        first = rng.choice(FIRST_NAMES)
        last = rng.choice(LAST_NAMES)
        name = f"{first} {last}"
        email = f"{first.lower()}.{last.lower()}.{cid}@example.com"
        region = rng.choices(REGIONS, weights=REGION_WEIGHTS, k=1)[0]
        segment = rng.choices(SEGMENTS, weights=SEGMENT_WEIGHTS, k=1)[0]
        signup_date = (signup_start + dt.timedelta(days=rng.randint(0, total_days))).isoformat()
        customers.append((cid, name, email, region, segment, signup_date))
    return customers


def _generate_products(rng: random.Random, count: int) -> list[tuple]:
    templates: list[tuple[str, str, str, tuple[float, float]]] = []
    for category, subcats in PRODUCT_CATALOG.items():
        for sub_category, item_names, price_range in subcats:
            for item_name in item_names:
                templates.append((category, sub_category, item_name, price_range))

    products = []
    for pid in range(1, count + 1):
        category, sub_category, base_name, (low, high) = templates[(pid - 1) % len(templates)]
        variant = ADJECTIVES[(pid - 1) % len(ADJECTIVES)]
        suffix = f" v{(pid - 1) // len(templates) + 1}" if pid > len(templates) else ""
        product_name = f"{variant} {base_name}{suffix}"
        unit_cost = round(rng.uniform(low, high), 2)
        margin_multiplier = rng.uniform(1.35, 2.25)
        unit_price = round(unit_cost * margin_multiplier, 2)
        products.append((pid, product_name, category, sub_category, unit_cost, unit_price))
    return products


def _generate_orders_items_payments(
    rng: random.Random,
    customers: list[tuple],
    products: list[tuple],
    order_count: int,
    start_date: dt.date,
) -> tuple[list[tuple], list[tuple], list[tuple]]:
    customer_signups = {c[0]: dt.date.fromisoformat(c[5]) for c in customers}
    customer_ids = [c[0] for c in customers]
    product_prices = {p[0]: p[5] for p in products}
    product_ids = [p[0] for p in products]

    # Mild Q4 seasonal uplift across the 12-month window
    month_weights = [0.75, 0.72, 0.85, 0.88, 0.92, 0.95, 0.98, 1.00, 1.05, 1.15, 1.35, 1.40]
    month_choices = list(range(1, 13))

    orders = []
    order_items = []
    payments = []
    item_id = 1
    end_date = start_date + dt.timedelta(days=364)

    for oid in range(1, order_count + 1):
        cid = rng.choice(customer_ids)
        signup = customer_signups[cid]

        # Pick an order date within the 12-month window and on/after customer signup
        month = rng.choices(month_choices, weights=month_weights, k=1)[0]
        max_day = 28 if month == 2 else (30 if month in (4, 6, 9, 11) else 31)
        order_date = dt.date(start_date.year, month, rng.randint(1, max_day))
        if order_date < signup:
            delta_days = max(0, (end_date - signup).days)
            order_date = signup + dt.timedelta(days=rng.randint(0, delta_days))
        if order_date > end_date:
            order_date = end_date

        status = rng.choices(ORDER_STATUSES, weights=ORDER_STATUS_WEIGHTS, k=1)[0]
        discount_pct = rng.choices(DISCOUNT_OPTIONS, weights=DISCOUNT_WEIGHTS, k=1)[0]

        n_items = rng.choices([1, 2, 3, 4, 5], weights=[0.12, 0.30, 0.32, 0.16, 0.10], k=1)[0]
        chosen_products = rng.sample(product_ids, k=n_items)

        subtotal = 0.0
        for pid in chosen_products:
            qty = rng.choices([1, 2, 3, 4, 5], weights=[0.45, 0.28, 0.14, 0.08, 0.05], k=1)[0]
            line_total = round(qty * product_prices[pid], 2)
            subtotal += line_total
            order_items.append((item_id, oid, pid, qty, line_total))
            item_id += 1

        shipping_cost = 0.0 if subtotal >= 150 else round(rng.uniform(4.99, 19.99), 2)
        orders.append((oid, cid, order_date.isoformat(), status, discount_pct, shipping_cost))

        order_total = round(subtotal * (1.0 - discount_pct) + shipping_cost, 2)
        payment_method = rng.choices(PAYMENT_METHODS, weights=PAYMENT_METHOD_WEIGHTS, k=1)[0]

        if status == "Cancelled":
            payment_status = rng.choices(["Failed", "Refunded"], weights=[0.55, 0.45], k=1)[0]
            paid_amount = 0.0 if payment_status == "Failed" else order_total
        elif status == "Returned":
            payment_status = "Refunded"
            paid_amount = order_total
        elif status == "Processing":
            payment_status = rng.choices(["Paid", "Pending"], weights=[0.65, 0.35], k=1)[0]
            paid_amount = order_total if payment_status == "Paid" else 0.0
        else:
            payment_status = "Paid"
            paid_amount = order_total

        payment_lag = rng.randint(0, 3)
        payment_date = min(end_date, order_date + dt.timedelta(days=payment_lag))
        payments.append((oid, oid, payment_method, payment_status, paid_amount, payment_date.isoformat()))

    return orders, order_items, payments


def build_sample_ecommerce_db(
    db_path: str | Path = DEFAULT_DB_PATH,
    seed: int = DEFAULT_SEED,
    n_customers: int = 1_000,
    n_products: int = 100,
    n_orders: int = 5_000,
) -> Path:
    """Create and populate the sample e-commerce SQLite database."""
    target = Path(db_path)
    target.parent.mkdir(parents=True, exist_ok=True)

    rng = random.Random(seed)
    start_date = dt.date(2025, 1, 1)

    customers = _generate_customers(rng, n_customers, start_date)
    products = _generate_products(rng, n_products)
    orders, order_items, payments = _generate_orders_items_payments(
        rng, customers, products, n_orders, start_date
    )

    conn = sqlite3.connect(target)
    try:
        _create_schema(conn)
        conn.executemany(
            "INSERT INTO customers (customer_id, name, email, region, segment, signup_date) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            customers,
        )
        conn.executemany(
            "INSERT INTO products (product_id, product_name, category, sub_category, unit_cost, unit_price) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            products,
        )
        conn.executemany(
            "INSERT INTO orders (order_id, customer_id, order_date, order_status, discount_pct, shipping_cost) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            orders,
        )
        conn.executemany(
            "INSERT INTO order_items (item_id, order_id, product_id, quantity, line_total) "
            "VALUES (?, ?, ?, ?, ?)",
            order_items,
        )
        conn.executemany(
            "INSERT INTO payments (payment_id, order_id, payment_method, payment_status, paid_amount, payment_date) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            payments,
        )
        conn.commit()
    finally:
        conn.close()

    logger.info(
        "Generated SQLite DB at %s | customers=%d products=%d orders=%d order_items=%d payments=%d",
        target,
        len(customers),
        len(products),
        len(orders),
        len(order_items),
        len(payments),
    )
    return target


if __name__ == "__main__":
    build_sample_ecommerce_db()
