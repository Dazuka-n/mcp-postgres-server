-- Demo e-commerce schema for mcp-postgres-server. Everything lives in schema public of
-- database demo. Idempotent: safe to re-run under `psql -v ON_ERROR_STOP=1`.

CREATE TABLE IF NOT EXISTS customers (
    id          serial PRIMARY KEY,
    email       text NOT NULL UNIQUE,
    full_name   text NOT NULL,
    country     char(2) NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE customers IS 'People who have placed at least one order or signed up.';
COMMENT ON COLUMN customers.country IS 'ISO 3166-1 alpha-2 country code.';

CREATE TABLE IF NOT EXISTS products (
    id          serial PRIMARY KEY,
    sku         text NOT NULL UNIQUE,
    name        text NOT NULL,
    category    text NOT NULL,
    price_cents integer NOT NULL CHECK (price_cents >= 0),
    active      boolean NOT NULL DEFAULT true
);
COMMENT ON TABLE products IS 'Catalog items. Prices are in cents to avoid float rounding.';

CREATE TABLE IF NOT EXISTS orders (
    id          serial PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES customers(id),
    status      text NOT NULL CHECK (status IN ('pending', 'paid', 'shipped', 'cancelled')),
    ordered_at  timestamptz NOT NULL DEFAULT now(),
    total_cents integer NOT NULL DEFAULT 0
);
COMMENT ON TABLE orders IS 'One row per checkout. total_cents is denormalised from order_items.';
CREATE INDEX IF NOT EXISTS orders_customer_id_idx ON orders (customer_id);
CREATE INDEX IF NOT EXISTS orders_status_idx ON orders (status);

CREATE TABLE IF NOT EXISTS order_items (
    id              serial PRIMARY KEY,
    order_id        integer NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    product_id      integer NOT NULL REFERENCES products(id),
    quantity        integer NOT NULL CHECK (quantity > 0),
    unit_price_cents integer NOT NULL
);
COMMENT ON TABLE order_items IS 'Line items; unit_price_cents is the price at time of order.';
CREATE INDEX IF NOT EXISTS order_items_order_id_idx ON order_items (order_id);

INSERT INTO customers (id, email, full_name, country) VALUES
    (1, 'ana@example.com', 'Ana Silva', 'BR'),
    (2, 'ben@example.com', 'Ben Carter', 'US'),
    (3, 'chloe@example.com', 'Chloe Dubois', 'FR'),
    (4, 'dev@example.com', 'Dev Patel', 'IN'),
    (5, 'emma@example.com', 'Emma Fischer', 'DE'),
    (6, 'farid@example.com', 'Farid Haddad', 'AE'),
    (7, 'grace@example.com', 'Grace Kim', 'KR'),
    (8, 'hiro@example.com', 'Hiro Tanaka', 'JP'),
    (9, 'ines@example.com', 'Ines Lopez', 'ES'),
    (10, 'jack@example.com', 'Jack Murphy', 'IE'),
    (11, 'kai@example.com', 'Kai Nguyen', 'VN'),
    (12, 'lena@example.com', 'Lena Novak', 'CZ')
ON CONFLICT DO NOTHING;

INSERT INTO products (id, sku, name, category, price_cents, active) VALUES
    (1, 'KB-001', 'Mechanical Keyboard', 'peripherals', 12900, true),
    (2, 'MS-002', 'Wireless Mouse', 'peripherals', 4900, true),
    (3, 'MN-003', '27in 4K Monitor', 'displays', 39900, true),
    (4, 'HS-004', 'USB-C Hub', 'accessories', 5900, true),
    (5, 'CB-005', 'Braided USB-C Cable 2m', 'accessories', 1500, true),
    (6, 'LS-006', 'Laptop Stand', 'accessories', 3900, true),
    (7, 'WC-007', '1080p Webcam', 'peripherals', 7900, true),
    (8, 'HP-008', 'Noise-cancelling Headphones', 'audio', 24900, true),
    (9, 'SP-009', 'Desk Speakers', 'audio', 9900, false),
    (10, 'DK-010', 'Standing Desk', 'furniture', 59900, true)
ON CONFLICT DO NOTHING;

INSERT INTO orders (id, customer_id, status, ordered_at, total_cents) VALUES
    (1, 1, 'paid', '2026-01-05 10:00+00', 17800),
    (2, 2, 'shipped', '2026-01-07 11:30+00', 39900),
    (3, 3, 'cancelled', '2026-01-09 09:15+00', 4900),
    (4, 4, 'paid', '2026-01-12 14:45+00', 7400),
    (5, 5, 'pending', '2026-01-15 08:00+00', 24900),
    (6, 1, 'shipped', '2026-01-20 16:20+00', 5900),
    (7, 6, 'paid', '2026-02-01 12:00+00', 59900),
    (8, 7, 'shipped', '2026-02-03 13:10+00', 12900),
    (9, 8, 'cancelled', '2026-02-05 10:30+00', 9900),
    (10, 9, 'paid', '2026-02-10 15:00+00', 3000),
    (11, 10, 'shipped', '2026-02-14 09:00+00', 32800),
    (12, 2, 'paid', '2026-02-20 17:45+00', 7900),
    (13, 11, 'pending', '2026-03-01 11:00+00', 3900),
    (14, 12, 'paid', '2026-03-03 10:10+00', 29800),
    (15, 3, 'shipped', '2026-03-05 12:30+00', 1500),
    (16, 4, 'cancelled', '2026-03-08 14:00+00', 39900)
ON CONFLICT DO NOTHING;

INSERT INTO order_items (id, order_id, product_id, quantity, unit_price_cents) VALUES
    (1, 1, 1, 1, 12900), (2, 1, 2, 1, 4900),
    (3, 2, 3, 1, 39900),
    (4, 3, 2, 1, 4900),
    (5, 4, 4, 1, 5900), (6, 4, 5, 1, 1500),
    (7, 5, 8, 1, 24900),
    (8, 6, 4, 1, 5900),
    (9, 7, 10, 1, 59900),
    (10, 8, 1, 1, 12900),
    (11, 9, 9, 1, 9900),
    (12, 10, 5, 2, 1500),
    (13, 11, 8, 1, 24900), (14, 11, 7, 1, 7900),
    (15, 12, 7, 1, 7900),
    (16, 13, 6, 1, 3900),
    (17, 14, 8, 1, 24900), (18, 14, 2, 1, 4900),
    (19, 15, 5, 1, 1500),
    (20, 16, 3, 1, 39900)
ON CONFLICT DO NOTHING;

-- Keep the serial sequences ahead of the explicit ids above.
SELECT setval(pg_get_serial_sequence('customers', 'id'), (SELECT max(id) FROM customers));
SELECT setval(pg_get_serial_sequence('products', 'id'), (SELECT max(id) FROM products));
SELECT setval(pg_get_serial_sequence('orders', 'id'), (SELECT max(id) FROM orders));
SELECT setval(pg_get_serial_sequence('order_items', 'id'), (SELECT max(id) FROM order_items));

ANALYZE customers, products, orders, order_items;
