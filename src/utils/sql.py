def escape_like(value: str) -> str:
    """کاراکترهای ویژه‌ی LIKE (% و _ و \\) را معمولی می‌کند تا جستجوی کاربر wildcard نشود."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
