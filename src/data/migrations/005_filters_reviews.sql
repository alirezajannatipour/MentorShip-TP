-- فیلتر شهر و امتیاز، و نظرات محصول.

-- شهر غرفه؛ فیلتر شهر در لیست محصولات از join همین ستون استفاده می‌کند.
-- عمداً ایندکس روی shops(city) نگذاشتیم: با چند هزار غرفه PostgreSQL کل جدول کوچک shops را
-- ارزان‌تر می‌خواند و ایندکس بی‌استفاده می‌ماند (اندازه‌گیری شد). با صدها هزار غرفه دوباره بررسی شود.
ALTER TABLE shops ADD COLUMN city VARCHAR(100);

-- امتیاز: جمع و تعداد را نگه می‌داریم و میانگین را خود PostgreSQL حساب می‌کند.
-- (میانگین رُندشده را با هر نظر به‌روز کردن، خطای رُند شدن جمع می‌کند.)
ALTER TABLE products
    ADD COLUMN rating_sum   BIGINT  NOT NULL DEFAULT 0,
    ADD COLUMN rating_count INTEGER NOT NULL DEFAULT 0,
    ADD COLUMN rating_avg   NUMERIC(3, 2) GENERATED ALWAYS AS (
        CASE WHEN rating_count = 0 THEN 0 ELSE round(rating_sum::numeric / rating_count, 2) END
    ) STORED,
    ADD CONSTRAINT products_rating_check CHECK (rating_count >= 0 AND rating_sum >= 0);

CREATE TABLE reviews (
    id                   INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id           INTEGER     NOT NULL REFERENCES products (id),
    user_id              INTEGER     NOT NULL REFERENCES users (id),
    rating               SMALLINT    NOT NULL,
    comment              TEXT,
    is_verified_purchase BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
    CONSTRAINT reviews_rating_check CHECK (rating BETWEEN 1 AND 5)
);
-- unique: هر کاربر برای هر محصول فقط یک نظر (جلوی نظر تکراری حتی با دو درخواست همزمان)
CREATE UNIQUE INDEX reviews_product_user_key ON reviews (product_id, user_id);
-- لیست نظرات یک محصول، جدیدترین اول
CREATE INDEX reviews_product_id_id_idx ON reviews (product_id, id DESC);

-- فیلتر «حداقل امتیاز» و مرتب‌سازی بر اساس امتیاز. partial: فقط محصولات فعال و دارای نظر
-- (بیشتر محصولات نظر ندارند، پس ایندکس کوچک می‌ماند). کوئری باید rating_count > 0 را هم بنویسد
-- تا PostgreSQL بفهمد شرط ایندکس برقرار است. بدون آن شمارش ۷۰ms بود، با آن ۳ تا ۱۰ms.
CREATE INDEX products_active_rating_idx ON products (rating_avg DESC, id DESC)
    WHERE is_active AND rating_count > 0;

-- صفحه‌ی غرفه با مرتب‌سازی «پرفروش‌ترین». بدون این ایندکس PostgreSQL ایندکس سراسری sold_count را
-- می‌خواند و ردیف‌های غرفه‌های دیگر را رد می‌کند (۴۹ هزار ردیف رد‌شده، ۲۷ تا ۸۰ms)؛ با آن زیر ۱ms.
-- ترتیب ستون‌ها مهم است: اول ستون برابری (shop_id)، بعد ستون مرتب‌سازی (sold_count).
-- برای مرتب‌سازی قیمت و تاریخ داخل غرفه ایندکس جدا نگذاشتیم: اندازه‌گیری شد و لازم نبود.
CREATE INDEX products_active_shop_sold_idx ON products (shop_id, sold_count DESC, id DESC) WHERE is_active;
