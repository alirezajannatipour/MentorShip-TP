-- ایندکس‌های لیست و جستجوی محصولات برای حجم بالا (صدها هزار محصول).
-- ایندکس‌های ترتیب‌دار partial هستند (فقط محصولات فعال)، چون همه‌ی لیست‌های عمومی is_active = TRUE دارند.
-- نکته: روی دیتابیس پرترافیک این ایندکس‌ها را با CREATE INDEX CONCURRENTLY بساز (داخل ترنزکشن نمی‌شود).

-- جستجوی عنوان با ILIKE '%...%' (بدون این ایندکس هر جستجو کل جدول را می‌خواند)
CREATE EXTENSION IF NOT EXISTS pg_trgm;
-- عمداً partial نیست: جستجوی سفارش‌ها باید محصول غیرفعال‌شده‌ی قبلاً خریداری‌شده را هم پیدا کند
-- (با partial بودن، آن جستجو ایندکس را استفاده نمی‌کرد و ۳۰۰ms طول می‌کشید)
CREATE INDEX products_title_trgm_idx ON products USING gin (title gin_trgm_ops);

-- لیست پیش‌فرض (-created_at) و مرتب‌سازی‌ها؛ id آخر کلید است تا ترتیب ثابت و قابل‌پیش‌بینی بماند
CREATE INDEX products_active_created_idx ON products (created_at DESC, id DESC) WHERE is_active;
CREATE INDEX products_active_sold_idx    ON products (sold_count DESC, id DESC)  WHERE is_active;
CREATE INDEX products_active_price_idx   ON products (price, id)                 WHERE is_active;

-- فیلتر دسته و فیلتر غرفه با همان مرتب‌سازی‌ها
CREATE INDEX products_active_category_created_idx ON products (category_id, created_at DESC, id DESC) WHERE is_active;
CREATE INDEX products_active_category_price_idx   ON products (category_id, price, id)                 WHERE is_active;
CREATE INDEX products_active_shop_created_idx     ON products (shop_id, created_at DESC, id DESC)       WHERE is_active;
