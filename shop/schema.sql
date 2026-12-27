-- PostgreSQL 容器第一次启动时自动执行

-- 库存表
CREATE TABLE stock (
    sku         text PRIMARY KEY,
    available   integer NOT NULL CHECK (available >= 0),
    price_cents integer NOT NULL CHECK (price_cents > 0)
);

-- 订单表
CREATE TABLE orders (
    order_id     uuid PRIMARY KEY,
    sku          text NOT NULL,
    quantity     integer NOT NULL,
    amount_cents integer NOT NULL,
    status       text NOT NULL CHECK (status IN ('pending', 'paid')),
    created_at   timestamptz NOT NULL DEFAULT now()
);

-- 发布记录，由 shop/ops/release.py 写入；没有发布过时是空表
CREATE TABLE releases (
    released_at timestamptz NOT NULL,
    service     text NOT NULL,
    old_version text NOT NULL,
    new_version text NOT NULL,
    note        text NOT NULL,
    diff        text NOT NULL
);

-- 20 种商品：sku-001 到 sku-020，单价 1 到 20 元，各 100 万件（初始化）
INSERT INTO stock (sku, available, price_cents)
SELECT 'sku-' || lpad(n::text, 3, '0'), 1000000, n * 100
FROM generate_series(1, 20) AS n;
