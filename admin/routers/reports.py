from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import text

from dependencies import engine, templates, basic_auth

router = APIRouter()


def _to_date(value):
    """Преобразует date или datetime в date, безопасно."""
    if isinstance(value, datetime):
        return value.date()
    return value


@router.get("/reports/price-history", response_class=HTMLResponse)
async def price_history(
    request: Request,
    product_id: int = Query(None),
    _=Depends(basic_auth),
):
    async with engine.connect() as conn:
        # Все продукты у которых есть история — для фильтра
        prods_res = await conn.execute(text("""
            SELECT DISTINCT p.id, p.name
            FROM price_history ph
            JOIN products p ON p.id = ph.product_id
            ORDER BY p.name
        """))
        products = prods_res.mappings().all()

        # История изменений
        where = "WHERE ph.product_id = :pid" if product_id else ""
        params = {"pid": product_id} if product_id else {}
        rows_res = await conn.execute(text(f"""
            SELECT
                ph.id,
                p.name              AS product_name,
                p.unit              AS unit,
                ph.old_price,
                ph.new_price,
                ph.changed_at
            FROM price_history ph
            JOIN products p ON p.id = ph.product_id
            {where}
            ORDER BY ph.changed_at DESC
            LIMIT 200
        """), params)
        rows = rows_res.mappings().all()

    return templates.TemplateResponse("price_history.html", {
        "request": request,
        "rows": rows,
        "products": products,
        "selected_product_id": product_id,
    })


@router.get("/reports/stock-alert", response_class=HTMLResponse)
async def stock_alert(
    request: Request,
    threshold: float = Query(2.0),
    _=Depends(basic_auth),
):
    async with engine.connect() as conn:
        res = await conn.execute(text("""
            SELECT
                p.id,
                p.name,
                p.unit,
                p.min_stock,
                COALESCE(c.name, 'Outro') AS category_name,
                COALESCE(SUM(sm.qty), 0) AS current_stock
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN stock_movements sm ON sm.product_id = p.id
            WHERE p.active = TRUE
            GROUP BY p.id, p.name, p.unit, p.min_stock, c.name
            HAVING COALESCE(SUM(sm.qty), 0) < :threshold
            ORDER BY COALESCE(SUM(sm.qty), 0) ASC, p.name ASC
        """), {"threshold": threshold})
        rows = res.mappings().all()

    return templates.TemplateResponse("stock_alert.html", {
        "request": request,
        "rows": rows,
        "threshold": threshold,
    })


@router.get("/reports/stock-forecast", response_class=HTMLResponse)
async def stock_forecast(
    request: Request,
    days: int = Query(30),
    _=Depends(basic_auth),
):
    from datetime import date as _date
    today = _date.today()
    since = today - timedelta(days=days)

    async with engine.connect() as conn:
        res = await conn.execute(text("""
            SELECT
                p.id                                        AS product_id,
                p.name,
                p.unit,
                COALESCE(stock_sub.stock, 0)               AS stock,
                COALESCE(sales_sub.sold_in_period, 0)      AS sold_in_period
            FROM products p
            LEFT JOIN (
                SELECT product_id, SUM(qty) AS stock
                FROM stock_movements
                GROUP BY product_id
            ) stock_sub ON stock_sub.product_id = p.id
            LEFT JOIN (
                SELECT product_id, SUM(qty) AS sold_in_period
                FROM sales_rel
                WHERE sold_at::date >= :since
                GROUP BY product_id
            ) sales_sub ON sales_sub.product_id = p.id
            WHERE p.active = TRUE
              AND COALESCE(stock_sub.stock, 0) > 0
            ORDER BY p.name
        """), {"since": since})
        rows = res.mappings().all()

    critical, warning, ok, no_sales = [], [], [], []
    for r in rows:
        stock = float(r["stock"])
        sold  = float(r["sold_in_period"])
        daily_avg = sold / days if sold > 0 else 0
        days_left = int(stock / daily_avg) if daily_avg > 0 else None
        item = {
            "product_id": r["product_id"],
            "name": r["name"],
            "unit": r["unit"],
            "stock": stock,
            "daily_avg": daily_avg,
            "days_left": days_left,
        }
        if daily_avg == 0:
            no_sales.append(item)
        elif days_left is not None and days_left <= 7:
            critical.append(item)
        elif days_left is not None and days_left <= 30:
            warning.append(item)
        else:
            ok.append(item)

    critical.sort(key=lambda x: x["days_left"] if x["days_left"] is not None else 0)
    warning.sort(key=lambda x: x["days_left"])
    ok.sort(key=lambda x: x["days_left"])

    return templates.TemplateResponse("stock_forecast.html", {
        "request": request,
        "days": days,
        "critical": critical,
        "warning": warning,
        "ok": ok,
        "no_sales": no_sales,
    })




async def stock_alert(
    request: Request,
    threshold: float = Query(2.0),
    _=Depends(basic_auth),
):
    async with engine.connect() as conn:
        res = await conn.execute(text("""
            SELECT
                p.id,
                p.name,
                p.unit,
                p.min_stock,
                COALESCE(c.name, 'Outro') AS category_name,
                COALESCE(SUM(sm.qty), 0) AS current_stock
            FROM products p
            LEFT JOIN categories c ON c.id = p.category_id
            LEFT JOIN stock_movements sm ON sm.product_id = p.id
            WHERE p.active = TRUE
            GROUP BY p.id, p.name, p.unit, p.min_stock, c.name
            HAVING COALESCE(SUM(sm.qty), 0) < :threshold
            ORDER BY COALESCE(SUM(sm.qty), 0) ASC, p.name ASC
        """), {"threshold": threshold})
        rows = res.mappings().all()

    return templates.TemplateResponse("stock_alert.html", {
        "request": request,
        "rows": rows,
        "threshold": threshold,
    })


@router.get("/reports", response_class=HTMLResponse)
async def reports(
    request: Request,
    period: str = Query("month"),   # day | week | month | year | custom
    date_from: str = Query(""),
    date_to: str = Query(""),
    _=Depends(basic_auth),
):
    today = date.today()

    # Вычисляем диапазон
    if period == "day":
        d_from = d_to = today
    elif period == "week":
        d_from = today - timedelta(days=today.weekday())
        d_to = today
    elif period == "year":
        d_from = date(today.year, 1, 1)
        d_to = today
    elif period == "custom" and date_from and date_to:
        try:
            d_from = date.fromisoformat(date_from)
            d_to = date.fromisoformat(date_to)
        except Exception:
            d_from = date(today.year, today.month, 1)
            d_to = today
    else:  # month default
        d_from = date(today.year, today.month, 1)
        d_to = today

    if d_from > d_to:
        d_from, d_to = d_to, d_from

    params = {"d_from": d_from, "d_to": d_to}

    async with engine.connect() as conn:
        # 1. РЕЗЮМЕ ПО ПРОДАЖАМ
        summary_res = await conn.execute(text("""
            SELECT
                COUNT(*)                        AS total_sales,
                COALESCE(SUM(s.total), 0)      AS total_revenue,
                COALESCE(AVG(s.total), 0)      AS avg_ticket,
                COALESCE(MAX(s.total), 0)      AS max_sale
            FROM sales_rel s
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
        """), params)
        summary = summary_res.mappings().first()

        # 1b. БЛОК СРЕДНИХ ЗНАЧЕНИЙ
        # Средние считаются только по рабочим дням (пн-пт), а не по дням с продажами.
        avg_res = await conn.execute(text("""
            WITH bounds AS (
                SELECT
                    CURRENT_DATE::date AS today,
                    (CURRENT_DATE - INTERVAL '6 days')::date AS week_7_from,
                    date_trunc('week', CURRENT_DATE)::date AS week_from,
                    date_trunc('month', CURRENT_DATE)::date AS month_from
            )
            SELECT
                COALESCE((
                    SELECT SUM(s.total)
                    FROM sales_rel s
                    WHERE s.sold_at::date = b.today
                ), 0) AS today_revenue,

                COALESCE((
                    SELECT SUM(s.total)
                    FROM sales_rel s
                    WHERE s.sold_at::date BETWEEN b.week_7_from AND b.today
                      AND EXTRACT(ISODOW FROM s.sold_at::date) BETWEEN 1 AND 6
                ), 0)
                /
                GREATEST((
                    SELECT COUNT(*)
                    FROM generate_series(b.week_7_from, b.today, '1 day'::interval) AS d
                    WHERE EXTRACT(ISODOW FROM d) BETWEEN 1 AND 6
                ), 1) AS avg_day_week,

                COALESCE((
                    SELECT SUM(s.total)
                    FROM sales_rel s
                    WHERE s.sold_at::date BETWEEN b.month_from AND b.today
                      AND EXTRACT(ISODOW FROM s.sold_at::date) BETWEEN 1 AND 6
                ), 0)
                /
                GREATEST((
                    SELECT COUNT(*)
                    FROM generate_series(b.month_from, b.today, '1 day'::interval) AS d
                    WHERE EXTRACT(ISODOW FROM d) BETWEEN 1 AND 6
                ), 1) AS avg_day_month,

                COALESCE((
                    SELECT SUM(s.total)
                    FROM sales_rel s
                    WHERE s.sold_at::date BETWEEN b.week_from AND b.today
                ), 0) AS this_week,

                COALESCE((
                    SELECT SUM(s.total)
                    FROM sales_rel s
                    WHERE s.sold_at::date BETWEEN b.month_from AND b.today
                ), 0) AS this_month,

                (
                    SELECT COUNT(*)
                    FROM generate_series(b.week_7_from, b.today, '1 day'::interval) AS d
                    WHERE EXTRACT(ISODOW FROM d) BETWEEN 1 AND 6
                ) AS week_workdays,

                (
                    SELECT COUNT(*)
                    FROM generate_series(b.month_from, b.today, '1 day'::interval) AS d
                    WHERE EXTRACT(ISODOW FROM d) BETWEEN 1 AND 6
                ) AS month_workdays
            FROM bounds b
        """))
        avg_data = dict(avg_res.mappings().first())

        # 1c. ЛУКРО СЧИТАЕТСЯ ТОЛЬКО ПО ПОЗИЦИЯМ, У КОТОРЫХ ЗАПОЛНЕН COST_PRICE.
        # Продажи без закупочной цены в lucro не участвуют.
        profit_res = await conn.execute(text("""
            SELECT
                COALESCE(SUM(CASE WHEN p.cost_price IS NOT NULL AND p.cost_price > 0 THEN s.total ELSE 0 END), 0) AS revenue_with_cost,
                COALESCE(SUM(CASE WHEN p.cost_price IS NOT NULL AND p.cost_price > 0 THEN s.qty * p.cost_price ELSE 0 END), 0) AS cost_with_cost,
                COALESCE(SUM(CASE WHEN p.cost_price IS NULL OR p.cost_price <= 0 THEN s.total ELSE 0 END), 0) AS revenue_without_cost,
                COUNT(*) FILTER (WHERE p.cost_price IS NULL OR p.cost_price <= 0) AS sales_without_cost
            FROM sales_rel s
            JOIN products p ON p.id = s.product_id
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
        """), params)
        profit_row = profit_res.mappings().first()

        revenue_with_cost = float(profit_row["revenue_with_cost"] or 0)
        cost_with_cost = float(profit_row["cost_with_cost"] or 0)
        revenue_without_cost = float(profit_row["revenue_without_cost"] or 0)
        total_revenue = float(summary["total_revenue"] or 0)
        total_profit = revenue_with_cost - cost_with_cost
        profit_summary = {
            "revenue_with_cost": revenue_with_cost,
            "cost_with_cost": cost_with_cost,
            "revenue_without_cost": revenue_without_cost,
            "sales_without_cost": int(profit_row["sales_without_cost"] or 0),
            "total_profit": total_profit,
        }

        # 2. ВЫРУЧКА ПО ДНЯМ
        daily_res = await conn.execute(text("""
            SELECT
                s.sold_at::date AS sold_at,
                COUNT(*) AS cnt,
                COALESCE(SUM(s.total), 0) AS revenue
            FROM sales_rel s
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
            GROUP BY s.sold_at::date
            ORDER BY s.sold_at::date ASC
        """), params)
        daily = daily_res.mappings().all()

        # 3. ТОП ПРОДУКТОВ
        top_res = await conn.execute(text("""
            SELECT
                p.id,
                p.name,
                p.unit,
                p.cost_price,
                COUNT(*) AS sales_count,
                COALESCE(SUM(s.qty), 0) AS total_qty,
                COALESCE(SUM(s.total), 0) AS total_revenue,
                COALESCE(SUM(CASE WHEN p.cost_price IS NOT NULL AND p.cost_price > 0 THEN s.qty * p.cost_price ELSE 0 END), 0) AS total_cost
            FROM sales_rel s
            JOIN products p ON p.id = s.product_id
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
            GROUP BY p.id, p.name, p.unit, p.cost_price
            ORDER BY total_revenue DESC, p.name ASC
            LIMIT 10
        """), params)
        top_rows = top_res.mappings().all()

        top_products = []
        for row in top_rows:
            revenue = float(row["total_revenue"] or 0)
            cost = float(row["total_cost"] or 0)
            has_cost = row["cost_price"] is not None and float(row["cost_price"]) > 0
            profit = (revenue - cost) if has_cost else None
            margin = ((profit / revenue) * 100) if has_cost and revenue > 0 else None

            top_products.append({
                "id": row["id"],
                "name": row["name"],
                "unit": row["unit"],
                "cost_price": float(row["cost_price"]) if row["cost_price"] is not None else None,
                "sales_count": int(row["sales_count"] or 0),
                "total_qty": float(row["total_qty"] or 0),
                "total_revenue": revenue,
                "total_cost": cost,
                "has_cost": has_cost,
                "profit_est": profit,
                "margin_pct": margin,
            })

        margin_products = sorted(
            [p for p in top_products if p["has_cost"] and p["margin_pct"] is not None],
            key=lambda item: item["margin_pct"] if item["margin_pct"] is not None else -10**9,
            reverse=True,
        )
        products_no_cost = [p["name"] for p in top_products if not p["has_cost"]]

        # 4. ПО СПОСОБУ ОПЛАТЫ
        payment_res = await conn.execute(text("""
            SELECT
                s.payment_type,
                COUNT(*) AS cnt,
                COALESCE(SUM(s.total), 0) AS revenue
            FROM sales_rel s
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
            GROUP BY s.payment_type
            ORDER BY revenue DESC
        """), params)
        by_payment = payment_res.mappings().all()

        # 4b. ВЫРУЧКА ПО ДНЯМ НЕДЕЛИ
        dow_res = await conn.execute(text("""
            SELECT
                EXTRACT(DOW FROM s.sold_at::date)::int AS dow,
                COUNT(*) AS cnt,
                COALESCE(SUM(s.total), 0) AS revenue
            FROM sales_rel s
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
            GROUP BY EXTRACT(DOW FROM s.sold_at::date)
            ORDER BY dow
        """), params)
        by_dow = dow_res.mappings().all()

        # 4c. ВЫРУЧКА ПО ДНЯМ МЕСЯЦА
        dom_res = await conn.execute(text("""
            SELECT
                EXTRACT(DAY FROM s.sold_at::date)::int AS dom,
                COUNT(*) AS cnt,
                COALESCE(SUM(s.total), 0) AS revenue
            FROM sales_rel s
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
            GROUP BY EXTRACT(DAY FROM s.sold_at::date)
            ORDER BY dom
        """), params)
        by_dom = dom_res.mappings().all()

        # 5. ДВИЖЕНИЕ СКЛАДА
        stock_res = await conn.execute(text("""
            SELECT
                sm.movement_type,
                COALESCE(SUM(sm.qty), 0) AS total_qty
            FROM stock_movements sm
            WHERE sm.moved_at::date BETWEEN :d_from AND :d_to
            GROUP BY sm.movement_type
        """), params)
        stock_moves = {r["movement_type"]: float(r["total_qty"]) for r in stock_res.mappings().all()}

        # 5b. GASTO EM MATERIAIS (entradas com unit_cost preenchido)
        mat_res = await conn.execute(text("""
            SELECT
                p.name,
                COALESCE(c.name, 'Outro') AS category_name,
                SUM(sm.qty)               AS total_qty,
                p.unit,
                sm.unit_cost,
                SUM(sm.qty * sm.unit_cost) AS total_cost
            FROM stock_movements sm
            JOIN products p ON p.id = sm.product_id
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE sm.moved_at::date BETWEEN :d_from AND :d_to
              AND sm.movement_type IN ('entrada', 'saldo_inicial')
              AND sm.unit_cost IS NOT NULL
              AND sm.unit_cost > 0
              AND sm.qty > 0
            GROUP BY p.name, c.name, p.unit, sm.unit_cost
            ORDER BY total_cost DESC
        """), params)
        material_rows = mat_res.mappings().all()
        material_total = sum(float(r["total_cost"] or 0) for r in material_rows)

        # 6. ТОП КАТЕГОРИЙ
        cat_res = await conn.execute(text("""
            SELECT
                COALESCE(c.name, 'Outro') AS category,
                COALESCE(SUM(s.total), 0) AS revenue,
                COUNT(*) AS cnt
            FROM sales_rel s
            JOIN products p ON p.id = s.product_id
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
            GROUP BY COALESCE(c.name, 'Outro')
            ORDER BY revenue DESC, category ASC
        """), params)
        by_category = cat_res.mappings().all()

        # 7. СРАВНЕНИЕ МЕСЯЦЕВ (последние 6 месяцев)
        monthly_res = await conn.execute(text("""
            SELECT
                DATE_TRUNC('month', s.sold_at::date)::date AS month,
                COALESCE(SUM(s.total), 0)                  AS revenue,
                COUNT(*)                                    AS cnt
            FROM sales_rel s
            WHERE s.sold_at::date >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '5 months'
            GROUP BY DATE_TRUNC('month', s.sold_at::date)
            ORDER BY month ASC
        """))
        monthly_raw = monthly_res.mappings().all()

        # 7b. GASTO EM MATERIAIS POR MÊS (mesmos últimos 6 meses)
        monthly_cost_res = await conn.execute(text("""
            SELECT
                DATE_TRUNC('month', sm.moved_at::date)::date AS month,
                COALESCE(SUM(sm.qty * sm.unit_cost), 0)       AS material_cost
            FROM stock_movements sm
            WHERE sm.moved_at::date >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '5 months'
              AND sm.movement_type IN ('entrada', 'saldo_inicial')
              AND sm.unit_cost IS NOT NULL
              AND sm.unit_cost > 0
              AND sm.qty > 0
            GROUP BY DATE_TRUNC('month', sm.moved_at::date)
        """))
        monthly_cost_raw = monthly_cost_res.mappings().all()
        cost_map = {r["month"]: float(r["material_cost"]) for r in monthly_cost_raw}

        # Заполняем все 6 месяцев (даже пустые)
        from datetime import date as _date
        month_map = {r["month"]: {"revenue": float(r["revenue"]), "cnt": int(r["cnt"])} for r in monthly_raw}
        monthly = []
        for i in range(5, -1, -1):
            # первый день месяца i месяцев назад
            ref = today.replace(day=1)
            m = ref.month - i
            y = ref.year
            while m <= 0:
                m += 12
                y -= 1
            key = _date(y, m, 1)
            m_revenue = month_map.get(key, {}).get("revenue", 0)
            m_cost = cost_map.get(key, 0)
            m_cash_flow = m_revenue - m_cost
            monthly.append({
                "month": key,
                "revenue": m_revenue,
                "cnt": month_map.get(key, {}).get("cnt", 0),
                "material_cost": m_cost,
                "cash_flow": m_cash_flow,
                "cash_flow_pct": (m_cash_flow / m_revenue * 100) if m_revenue > 0 else None,
            })

        # 7c. MARGEM REAL POR MÊS (receita dos produtos vendidos vs. custo desses produtos, por cost_price)
        margin_res = await conn.execute(text("""
            SELECT
                DATE_TRUNC('month', s.sold_at::date)::date AS month,
                COALESCE(SUM(CASE WHEN p.cost_price IS NOT NULL AND p.cost_price > 0 THEN s.total ELSE 0 END), 0) AS revenue_with_cost,
                COALESCE(SUM(CASE WHEN p.cost_price IS NOT NULL AND p.cost_price > 0 THEN s.qty * p.cost_price ELSE 0 END), 0) AS cogs,
                COALESCE(SUM(CASE WHEN p.cost_price IS NULL OR p.cost_price <= 0 THEN s.total ELSE 0 END), 0) AS revenue_no_cost
            FROM sales_rel s
            JOIN products p ON p.id = s.product_id
            WHERE s.sold_at::date >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '5 months'
            GROUP BY DATE_TRUNC('month', s.sold_at::date)
        """))
        margin_raw = margin_res.mappings().all()
        margin_map = {
            r["month"]: {
                "revenue_with_cost": float(r["revenue_with_cost"]),
                "cogs": float(r["cogs"]),
                "revenue_no_cost": float(r["revenue_no_cost"]),
            } for r in margin_raw
        }
        for m_item in monthly:
            key = m_item["month"]
            mm = margin_map.get(key, {"revenue_with_cost": 0, "cogs": 0, "revenue_no_cost": 0})
            gross_profit = mm["revenue_with_cost"] - mm["cogs"]
            m_item["revenue_with_cost"] = mm["revenue_with_cost"]
            m_item["cogs"] = mm["cogs"]
            m_item["revenue_no_cost"] = mm["revenue_no_cost"]
            m_item["revenue_total"] = mm["revenue_with_cost"] + mm["revenue_no_cost"]
            m_item["gross_profit"] = gross_profit
            m_item["gross_margin_pct"] = (gross_profit / mm["revenue_with_cost"] * 100) if mm["revenue_with_cost"] > 0 else None

        # 7d. VALOR EM ESTOQUE NO FIM DE CADA MÊS (valorizado por p.cost_price)
        import calendar as _calendar
        for m_item in monthly:
            key = m_item["month"]
            last_day = _calendar.monthrange(key.year, key.month)[1]
            month_end = _date(key.year, key.month, last_day)
            if month_end > today:
                month_end = today
            stock_value_res = await conn.execute(text("""
                SELECT COALESCE(SUM(sq.stock_qty * p.cost_price), 0) AS stock_value
                FROM (
                    SELECT product_id, SUM(qty) AS stock_qty
                    FROM stock_movements
                    WHERE moved_at::date <= :month_end
                    GROUP BY product_id
                ) sq
                JOIN products p ON p.id = sq.product_id
                WHERE p.cost_price IS NOT NULL AND p.cost_price > 0
            """), {"month_end": month_end})
            m_item["stock_value"] = float(stock_value_res.scalar() or 0)

        # 7d. VALOR EM ESTOQUE AGORA (neste exato momento, não por período)
        stock_value_now_res = await conn.execute(text("""
            SELECT COALESCE(SUM(sq.stock_qty * p.cost_price), 0) AS stock_value
            FROM (
                SELECT product_id, SUM(qty) AS stock_qty
                FROM stock_movements
                GROUP BY product_id
            ) sq
            JOIN products p ON p.id = sq.product_id
            WHERE p.cost_price IS NOT NULL AND p.cost_price > 0
        """))
        stock_value_now = float(stock_value_now_res.scalar() or 0)

        # produtos sem cost_price que têm estoque (para nota informativa)
        stock_no_cost_res = await conn.execute(text("""
            SELECT COUNT(*) FROM (
                SELECT sm.product_id, SUM(sm.qty) AS stock_qty
                FROM stock_movements sm
                JOIN products p ON p.id = sm.product_id
                WHERE p.cost_price IS NULL OR p.cost_price <= 0
                GROUP BY sm.product_id
                HAVING SUM(sm.qty) > 0
            ) sub
        """))
        stock_no_cost_count = int(stock_no_cost_res.scalar() or 0)

        # 7e. GIRO DE ESTOQUE POR MÊS (COGS do mês / estoque médio do mês)
        first_month_key = monthly[0]["month"]
        stock_value_before_res = await conn.execute(text("""
            SELECT COALESCE(SUM(sq.stock_qty * p.cost_price), 0) AS stock_value
            FROM (
                SELECT product_id, SUM(qty) AS stock_qty
                FROM stock_movements
                WHERE moved_at::date < :d
                GROUP BY product_id
            ) sq
            JOIN products p ON p.id = sq.product_id
            WHERE p.cost_price IS NOT NULL AND p.cost_price > 0
        """), {"d": first_month_key})
        stock_value_before_first = float(stock_value_before_res.scalar() or 0)

        prev_stock_value = stock_value_before_first
        for m_item in monthly:
            avg_stock = (prev_stock_value + m_item["stock_value"]) / 2
            m_item["giro_estoque"] = (m_item["cogs"] / avg_stock) if avg_stock > 0 else None
            prev_stock_value = m_item["stock_value"]

        # 7f. PRODUTOS PARADOS (em estoque, sem venda nos últimos 60 dias)
        parados_res = await conn.execute(text("""
            SELECT p.id, p.name, p.unit, p.cost_price, sq.stock_qty, ls.last_sale
            FROM (
                SELECT product_id, SUM(qty) AS stock_qty
                FROM stock_movements
                GROUP BY product_id
                HAVING SUM(qty) > 0
            ) sq
            JOIN products p ON p.id = sq.product_id
            LEFT JOIN (
                SELECT product_id, MAX(sold_at) AS last_sale
                FROM sales_rel
                GROUP BY product_id
            ) ls ON ls.product_id = p.id
            WHERE ls.last_sale IS NULL OR ls.last_sale::date < CURRENT_DATE - INTERVAL '60 days'
            ORDER BY (sq.stock_qty * COALESCE(p.cost_price, 0)) DESC
            LIMIT 30
        """))
        produtos_parados = []
        for row in parados_res.mappings().all():
            qty = float(row["stock_qty"] or 0)
            cost_price = float(row["cost_price"]) if row["cost_price"] is not None else None
            produtos_parados.append({
                "name": row["name"],
                "unit": row["unit"],
                "stock_qty": qty,
                "cost_price": cost_price,
                "stock_value": (qty * cost_price) if cost_price else None,
                "last_sale": row["last_sale"],
                "days_since_sale": (today - _to_date(row["last_sale"])).days if row["last_sale"] else None,
            })
        parados_total_value = sum(p["stock_value"] or 0 for p in produtos_parados)

        # 7g. RUPTURA DE ESTOQUE (produtos zerados/negativos, com histórico de venda)
        zerados_res = await conn.execute(text("""
            SELECT product_id, SUM(qty) AS stock_qty
            FROM stock_movements
            GROUP BY product_id
            HAVING SUM(qty) <= 0
        """))
        zerado_ids = [r["product_id"] for r in zerados_res.mappings().all()]

        ruptura_estoque = []
        if zerado_ids:
            moves_res = await conn.execute(text("""
                SELECT sm.product_id, sm.qty, sm.moved_at, p.name, p.unit
                FROM stock_movements sm
                JOIN products p ON p.id = sm.product_id
                WHERE sm.product_id = ANY(:ids)
                ORDER BY sm.product_id, sm.moved_at ASC
            """), {"ids": zerado_ids})
            moves_by_product = {}
            names_by_product = {}
            for r in moves_res.mappings().all():
                moves_by_product.setdefault(r["product_id"], []).append((r["moved_at"], float(r["qty"])))
                names_by_product[r["product_id"]] = (r["name"], r["unit"])

            for pid, moves in moves_by_product.items():
                running = 0.0
                stockout_start = None
                for moved_at, qty in moves:
                    prev_running = running
                    running += qty
                    if prev_running > 0 and running <= 0:
                        stockout_start = moved_at
                    elif running > 0:
                        stockout_start = None
                if stockout_start is None:
                    continue  # nunca teve estoque positivo, ou zerou há muito e reabasteceu depois
                stockout_date = _to_date(stockout_start)
                days_out = (today - stockout_date).days
                if days_out <= 0:
                    continue

                sales_before_res = await conn.execute(text("""
                    SELECT COALESCE(SUM(total), 0) AS rev, COUNT(DISTINCT sold_at::date) AS days_with_sale
                    FROM sales_rel
                    WHERE product_id = :pid
                      AND sold_at::date >= :d_start AND sold_at::date < :d_end
                """), {"pid": pid, "d_start": stockout_date - timedelta(days=30), "d_end": stockout_date})
                sb = sales_before_res.mappings().first()
                rev_before = float(sb["rev"] or 0)
                avg_daily_revenue = rev_before / 30.0
                if avg_daily_revenue <= 0:
                    continue  # sem histórico de venda relevante, não é ruptura significativa

                name, unit = names_by_product[pid]
                ruptura_estoque.append({
                    "name": name,
                    "unit": unit,
                    "stockout_since": stockout_date,
                    "days_out": days_out,
                    "avg_daily_revenue": avg_daily_revenue,
                    "estimated_lost_revenue": avg_daily_revenue * days_out,
                })

        ruptura_estoque.sort(key=lambda x: x["estimated_lost_revenue"], reverse=True)
        ruptura_estoque = ruptura_estoque[:30]
        ruptura_total_estimado = sum(r["estimated_lost_revenue"] for r in ruptura_estoque)

        # 8b. VENDAS DIÁRIAS POR MÊS (últimos 3 meses)
        three_months_ago = today.replace(day=1)
        m = three_months_ago.month - 3
        y = three_months_ago.year
        while m <= 0:
            m += 12
            y -= 1
        three_months_start = _date(y, m, 1)

        daily_by_month_res = await conn.execute(text("""
            SELECT
                DATE_TRUNC('month', s.sold_at::date)::date AS month,
                s.sold_at::date AS day,
                COALESCE(SUM(s.total), 0) AS revenue,
                COUNT(*) AS cnt
            FROM sales_rel s
            WHERE s.sold_at::date >= :since
            GROUP BY DATE_TRUNC('month', s.sold_at::date), s.sold_at::date
            ORDER BY month ASC, day ASC
        """), {"since": three_months_start})
        daily_by_month_raw = daily_by_month_res.mappings().all()

        # Строим структуру: список месяцев, каждый с массивом дней
        import calendar
        from collections import defaultdict as _defaultdict
        months_daily = {}
        for r in daily_by_month_raw:
            mk = r["month"]
            if mk not in months_daily:
                months_daily[mk] = {}
            months_daily[mk][r["day"]] = {"revenue": float(r["revenue"]), "cnt": int(r["cnt"])}

        monthly_daily = []
        for i in range(3, -1, -1):
            ref = today.replace(day=1)
            mo = ref.month - i
            yr = ref.year
            while mo <= 0:
                mo += 12
                yr -= 1
            first = _date(yr, mo, 1)
            last_day = calendar.monthrange(yr, mo)[1]
            last = _date(yr, mo, last_day)
            days_data = months_daily.get(first, {})
            days_list = []
            for d in range(1, last_day + 1):
                dk = _date(yr, mo, d)
                entry = days_data.get(dk, {"revenue": 0, "cnt": 0})
                days_list.append({"day": d, "date": dk.isoformat(), "revenue": entry["revenue"], "cnt": entry["cnt"]})
            monthly_daily.append({
                "month": first,
                "label": first.strftime('%B %Y'),
                "days": days_list,
                "total": sum(d["revenue"] for d in days_list),
            })


        gas_res = await conn.execute(text("""
            SELECT
                DATE_TRUNC('month', s.sold_at::date)::date AS month,
                p.name                                      AS gas_name,
                COALESCE(SUM(s.qty), 0)                    AS total_qty,
                COALESCE(SUM(s.total), 0)                  AS total_revenue
            FROM sales_rel s
            JOIN products p ON p.id = s.product_id
            JOIN categories c ON c.id = p.category_id
            WHERE s.sold_at::date >= DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '11 months'
              AND c.name ILIKE '%gases refrigerantes%'
            GROUP BY DATE_TRUNC('month', s.sold_at::date), p.name
            ORDER BY month ASC, total_qty DESC
        """))
        gas_raw = gas_res.mappings().all()

        # Строим структуру: {gas_name: {month: qty}}
        from collections import defaultdict
        gas_by_name = defaultdict(dict)
        gas_months_set = set()
        for r in gas_raw:
            gas_by_name[r["gas_name"]][r["month"]] = {
                "qty": float(r["total_qty"]),
                "revenue": float(r["total_revenue"]),
            }
            gas_months_set.add(r["month"])

        # Все 12 месяцев
        gas_months = []
        for i in range(11, -1, -1):
            ref = today.replace(day=1)
            m = ref.month - i
            y = ref.year
            while m <= 0:
                m += 12
                y -= 1
            gas_months.append(_date(y, m, 1))

        # Сортируем газы по суммарному объёму
        gas_names = sorted(
            gas_by_name.keys(),
            key=lambda n: sum(v["qty"] for v in gas_by_name[n].values()),
            reverse=True
        )
        gas_seasonality = {
            "months": gas_months,
            "gases": [
                {
                    "name": n,
                    "data": [gas_by_name[n].get(m, {"qty": 0, "revenue": 0}) for m in gas_months],
                }
                for n in gas_names
            ],
        }

    return templates.TemplateResponse("reports.html", {
        "request": request,
        "period": period,
        "date_from": d_from.isoformat(),
        "date_to": d_to.isoformat(),
        "date_from_input": date_from,
        "date_to_input": date_to,
        "summary": summary,
        "profit_summary": profit_summary,
        "daily": daily,
        "top_products": top_products,
        "margin_products": margin_products,
        "products_no_cost": products_no_cost,
        "by_payment": by_payment,
        "by_category": by_category,
        "stock_moves": stock_moves,
        "material_rows": material_rows,
        "material_total": material_total,
        "total_revenue": total_revenue,
        "by_dow": by_dow,
        "by_dom": by_dom,
        "avg_data": avg_data,
        "monthly": monthly,
        "stock_value_now": stock_value_now,
        "stock_no_cost_count": stock_no_cost_count,
        "produtos_parados": produtos_parados,
        "parados_total_value": parados_total_value,
        "ruptura_estoque": ruptura_estoque,
        "ruptura_total_estimado": ruptura_total_estimado,
        "gas_seasonality": gas_seasonality,
        "monthly_daily": monthly_daily,
    })


MESES_PT = [
    "Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho",
    "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro",
]


def _month_bounds(year: int, month: int):
    d_from = date(year, month, 1)
    if month == 12:
        d_to = date(year, 12, 31)
    else:
        d_to = date(year, month + 1, 1) - timedelta(days=1)
    return d_from, d_to


def _shift_month(year: int, month: int, delta: int):
    idx = (year * 12 + (month - 1)) + delta
    return idx // 12, idx % 12 + 1


@router.get("/reports/monthly-sales", response_class=HTMLResponse)
async def monthly_sales_report(
    request: Request,
    month: int = Query(None, ge=1, le=12),
    year: int = Query(None),
    _=Depends(basic_auth),
):
    today = date.today()
    month = month or today.month
    year = year or today.year
    d_from, d_to = _month_bounds(year, month)

    prev_year, prev_month = _shift_month(year, month, -1)
    next_year, next_month = _shift_month(year, month, 1)

    async with engine.connect() as conn:
        res = await conn.execute(text("""
            SELECT
                p.id,
                p.name,
                p.unit,
                p.cost_price,
                COALESCE(SUM(s.qty), 0)   AS total_qty,
                COALESCE(SUM(s.total), 0) AS total_revenue,
                COALESCE(SUM(
                    CASE WHEN p.cost_price IS NOT NULL AND p.cost_price > 0
                         THEN s.qty * p.cost_price ELSE 0 END
                ), 0) AS total_cost
            FROM sales_rel s
            JOIN products p ON p.id = s.product_id
            WHERE s.sold_at::date BETWEEN :d_from AND :d_to
            GROUP BY p.id, p.name, p.unit, p.cost_price
            ORDER BY total_revenue DESC, p.name ASC
        """), {"d_from": d_from, "d_to": d_to})
        rows = res.mappings().all()

    products = []
    grand_qty = grand_revenue = grand_cost = 0.0
    for r in rows:
        qty = float(r["total_qty"] or 0)
        revenue = float(r["total_revenue"] or 0)
        cost_price = float(r["cost_price"]) if r["cost_price"] is not None else None
        has_cost = cost_price is not None and cost_price > 0
        # Sem preço de custo cadastrado -> custo assumido = 0 (o produto participa
        # normalmente do relatório e dos totais; lucro fica igual à receita).
        cost_total = float(r["total_cost"] or 0)
        avg_sale_price = (revenue / qty) if qty > 0 else 0.0
        profit = revenue - cost_total
        margin_pct = (profit / revenue) * 100 if revenue > 0 else None

        products.append({
            "id": r["id"],
            "name": r["name"],
            "unit": r["unit"],
            "qty": qty,
            "cost_price": cost_price,
            "has_cost": has_cost,
            "avg_sale_price": avg_sale_price,
            "revenue": revenue,
            "cost_total": cost_total,
            "profit": profit,
            "margin_pct": margin_pct,
        })
        grand_qty += qty
        grand_revenue += revenue
        grand_cost += cost_total

    grand_profit = grand_revenue - grand_cost
    products_no_cost = [p["name"] for p in products if not p["has_cost"]]

    # Últimos 24 meses para o seletor
    month_options = []
    for i in range(24):
        y, m = _shift_month(today.year, today.month, -i)
        month_options.append({"year": y, "month": m, "label": f"{MESES_PT[m - 1]} {y}"})

    return templates.TemplateResponse("monthly_sales_report.html", {
        "request": request,
        "year": year,
        "month": month,
        "month_name": MESES_PT[month - 1],
        "d_from": d_from.isoformat(),
        "d_to": d_to.isoformat(),
        "prev_year": prev_year,
        "prev_month": prev_month,
        "next_year": next_year,
        "next_month": next_month,
        "is_current_month": (year == today.year and month == today.month),
        "month_options": month_options,
        "products": products,
        "products_no_cost": products_no_cost,
        "grand_qty": grand_qty,
        "grand_revenue": grand_revenue,
        "grand_cost": grand_cost,
        "grand_profit": grand_profit,
    })


@router.get("/reports/product-views", response_class=HTMLResponse)
async def product_views_report(
    request: Request,
    days: int = Query(None),
    period: str = Query(None),    # today | yesterday | custom
    date_from: str = Query(""),
    date_to: str = Query(""),
    _=Depends(basic_auth),
):
    from datetime import date as _date
    today = _date.today()

    if period == "today":
        since = today
        date_end = today
        days = 1
    elif period == "yesterday":
        since = today - timedelta(days=1)
        date_end = since
        days = 1
    elif period == "custom" and date_from and date_to:
        try:
            since = _date.fromisoformat(date_from)
            date_end = _date.fromisoformat(date_to)
            if since > date_end:
                since, date_end = date_end, since
            days = (date_end - since).days + 1
        except Exception:
            since = today - timedelta(days=30)
            date_end = today
            days = 30
    else:
        days = days or 30
        since = today - timedelta(days=days)
        date_end = today

    async with engine.begin() as conn:   # tabela de eventos do site (o catálogo cria; aqui só garante que existe)
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS product_events (
                id          SERIAL PRIMARY KEY,
                product_id  INTEGER NOT NULL,
                event       VARCHAR(20) NOT NULL,
                ip          VARCHAR(64),
                created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """))
        await conn.execute(text("ALTER TABLE product_views ADD COLUMN IF NOT EXISTS lang VARCHAR(60)"))
    async with engine.connect() as conn:

        # 1. Топ товаров по просмотрам
        top_res = await conn.execute(text("""
            SELECT
                pv.slug,
                pv.product_id,
                p.name,
                COALESCE(c.name, 'Outro') AS category_name,
                COUNT(*)                  AS views,
                COUNT(DISTINCT pv.ip)     AS unique_ips
            FROM (SELECT * FROM product_views WHERE COALESCE(ip, '') !~ '^(127\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|::1|66\.249\.|192\.178\.|66\.102\.|64\.233\.|72\.14\.|74\.125\.|209\.85\.|216\.239\.|108\.177\.|173\.194\.|142\.250\.|172\.217\.|3\.|18\.|20\.|34\.|35\.|40\.|52\.|54\.|44\.(19[2-9]|2[0-5][0-9])\.|43\.(12[89]|1[3-8][0-9]|19[01])\.|82\.156\.|62\.234\.|192\.144\.|49\.51\.|49\.232\.|49\.233\.|101\.3[2-5]\.|101\.4[23]\.|119\.2[89]\.|124\.156\.|129\.226\.|150\.109\.|162\.62\.|170\.106\.|1\.1[2-5]\.|81\.6[89]\.|81\.7[01]\.|106\.5[2-5]\.|111\.2(29|3[01])\.|118\.(25|89|126)\.|121\.[45]\.|122\.51\.|129\.(204|211)\.|134\.175\.|139\.(155|186|199)\.|140\.143\.|150\.158\.|152\.136\.|159\.75\.|175\.2[47]\.|182\.254\.|193\.112\.|203\.195\.|212\.64\.|42\.19[2-4]\.|47\.(7[4-9]|8[0-9]|9[0-9]|2[3-5][0-9])\.|8\.2(09|1[0-9]|2[0-2])\.|119\.13\.|159\.138\.|190\.92\.)' AND (lang IS NULL OR lang = '' OR lang ILIKE '%pt%') AND LENGTH(COALESCE(user_agent, '')) >= 20 AND COALESCE(user_agent, '') !~* 'bot[^a-z]|bot$|spider|crawl|headless|lighthouse|pagespeed|facebookexternalhit|meta-external|whatsapp|python|curl|wget|okhttp|axios|node-fetch|go-http|java/|scrapy|mediapartners|google-|googleother|feedfetcher') pv
            LEFT JOIN products p  ON p.id  = pv.product_id
            LEFT JOIN categories c ON c.id = p.category_id
            WHERE pv.viewed_at::date >= :since AND pv.viewed_at::date <= :date_end
            GROUP BY pv.slug, pv.product_id, p.name, c.name
            ORDER BY views DESC
            LIMIT 30
        """), {"since": since, "date_end": date_end})
        top_viewed = top_res.mappings().all()

        # 2. Просмотры vs WA-клики (без конверсии)
        no_conv_res = await conn.execute(text("""
            SELECT
                pv.slug,
                pv.product_id,
                p.name,
                COALESCE(c.name, 'Outro')     AS category_name,
                COUNT(*)                       AS views,
                COUNT(DISTINCT pv.ip)          AS unique_ips,
                COALESCE(wa.clicks, 0)         AS wa_clicks,
                COALESCE(ev.compra, 0)         AS compra,
                COALESCE(ev.checkout, 0)       AS checkout,
                COALESCE(ev.ligacao, 0)        AS ligacao
            FROM (SELECT * FROM product_views WHERE COALESCE(ip, '') !~ '^(127\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|::1|66\.249\.|192\.178\.|66\.102\.|64\.233\.|72\.14\.|74\.125\.|209\.85\.|216\.239\.|108\.177\.|173\.194\.|142\.250\.|172\.217\.|3\.|18\.|20\.|34\.|35\.|40\.|52\.|54\.|44\.(19[2-9]|2[0-5][0-9])\.|43\.(12[89]|1[3-8][0-9]|19[01])\.|82\.156\.|62\.234\.|192\.144\.|49\.51\.|49\.232\.|49\.233\.|101\.3[2-5]\.|101\.4[23]\.|119\.2[89]\.|124\.156\.|129\.226\.|150\.109\.|162\.62\.|170\.106\.|1\.1[2-5]\.|81\.6[89]\.|81\.7[01]\.|106\.5[2-5]\.|111\.2(29|3[01])\.|118\.(25|89|126)\.|121\.[45]\.|122\.51\.|129\.(204|211)\.|134\.175\.|139\.(155|186|199)\.|140\.143\.|150\.158\.|152\.136\.|159\.75\.|175\.2[47]\.|182\.254\.|193\.112\.|203\.195\.|212\.64\.|42\.19[2-4]\.|47\.(7[4-9]|8[0-9]|9[0-9]|2[3-5][0-9])\.|8\.2(09|1[0-9]|2[0-2])\.|119\.13\.|159\.138\.|190\.92\.)' AND (lang IS NULL OR lang = '' OR lang ILIKE '%pt%') AND LENGTH(COALESCE(user_agent, '')) >= 20 AND COALESCE(user_agent, '') !~* 'bot[^a-z]|bot$|spider|crawl|headless|lighthouse|pagespeed|facebookexternalhit|meta-external|whatsapp|python|curl|wget|okhttp|axios|node-fetch|go-http|java/|scrapy|mediapartners|google-|googleother|feedfetcher') pv
            LEFT JOIN products p   ON p.id  = pv.product_id
            LEFT JOIN categories c ON c.id  = p.category_id
            LEFT JOIN (
                SELECT product_name, COUNT(*) AS clicks
                FROM catalog_clicks
                WHERE clicked_at::date >= :since AND clicked_at::date <= :date_end
                GROUP BY product_name
            ) wa ON wa.product_name = p.name
            LEFT JOIN (
                -- carrinho/checkout: pessoas (IPs) diferentes; ligação: cliques no telefone na página do produto
                SELECT product_id,
                       COUNT(DISTINCT ip) FILTER (WHERE event = 'cart')     AS compra,
                       COUNT(DISTINCT ip) FILTER (WHERE event = 'checkout') AS checkout,
                       COUNT(*)           FILTER (WHERE event = 'phone')               AS ligacao
                FROM product_events
                WHERE created_at::date >= :since AND created_at::date <= :date_end
                GROUP BY product_id
            ) ev ON ev.product_id = pv.product_id
            WHERE pv.viewed_at::date >= :since AND pv.viewed_at::date <= :date_end
            GROUP BY pv.slug, pv.product_id, p.name, c.name, wa.clicks, ev.compra, ev.checkout, ev.ligacao
            -- produto com clique em comprar/checkout/WhatsApp/ligação aparece sempre, mesmo com poucas views
            HAVING COUNT(*) >= 3 OR COALESCE(ev.compra, 0) + COALESCE(ev.checkout, 0) + COALESCE(ev.ligacao, 0)
                                    + COALESCE(wa.clicks, 0) > 0
            ORDER BY COUNT(DISTINCT pv.ip) DESC, COUNT(*) DESC
            LIMIT 80
        """), {"since": since, "date_end": date_end})
        no_conversion = no_conv_res.mappings().all()

        # 3. Динамика по дням недели
        dow_res = await conn.execute(text("""
            SELECT
                EXTRACT(DOW FROM pv.viewed_at)::int AS dow,
                COUNT(*)                             AS views,
                COUNT(DISTINCT pv.ip)                AS unique_ips
            FROM (SELECT * FROM product_views WHERE COALESCE(ip, '') !~ '^(127\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|::1|66\.249\.|192\.178\.|66\.102\.|64\.233\.|72\.14\.|74\.125\.|209\.85\.|216\.239\.|108\.177\.|173\.194\.|142\.250\.|172\.217\.|3\.|18\.|20\.|34\.|35\.|40\.|52\.|54\.|44\.(19[2-9]|2[0-5][0-9])\.|43\.(12[89]|1[3-8][0-9]|19[01])\.|82\.156\.|62\.234\.|192\.144\.|49\.51\.|49\.232\.|49\.233\.|101\.3[2-5]\.|101\.4[23]\.|119\.2[89]\.|124\.156\.|129\.226\.|150\.109\.|162\.62\.|170\.106\.|1\.1[2-5]\.|81\.6[89]\.|81\.7[01]\.|106\.5[2-5]\.|111\.2(29|3[01])\.|118\.(25|89|126)\.|121\.[45]\.|122\.51\.|129\.(204|211)\.|134\.175\.|139\.(155|186|199)\.|140\.143\.|150\.158\.|152\.136\.|159\.75\.|175\.2[47]\.|182\.254\.|193\.112\.|203\.195\.|212\.64\.|42\.19[2-4]\.|47\.(7[4-9]|8[0-9]|9[0-9]|2[3-5][0-9])\.|8\.2(09|1[0-9]|2[0-2])\.|119\.13\.|159\.138\.|190\.92\.)' AND (lang IS NULL OR lang = '' OR lang ILIKE '%pt%') AND LENGTH(COALESCE(user_agent, '')) >= 20 AND COALESCE(user_agent, '') !~* 'bot[^a-z]|bot$|spider|crawl|headless|lighthouse|pagespeed|facebookexternalhit|meta-external|whatsapp|python|curl|wget|okhttp|axios|node-fetch|go-http|java/|scrapy|mediapartners|google-|googleother|feedfetcher') pv
            WHERE pv.viewed_at::date >= :since AND pv.viewed_at::date <= :date_end
            GROUP BY dow
            ORDER BY dow
        """), {"since": since, "date_end": date_end})
        by_dow_raw = {r["dow"]: {"views": int(r["views"]), "uniq": int(r["unique_ips"])}
                      for r in dow_res.mappings().all()}
        dow_labels = ["Dom", "Seg", "Ter", "Qua", "Qui", "Sex", "Sáb"]
        by_dow = [{"label": dow_labels[i], **by_dow_raw.get(i, {"views": 0, "uniq": 0})}
                  for i in range(7)]

        # 4. Динамика по дням
        daily_res = await conn.execute(text("""
            SELECT
                pv.viewed_at::date AS day,
                COUNT(*)            AS views,
                COUNT(DISTINCT pv.ip) AS unique_ips
            FROM (SELECT * FROM product_views WHERE COALESCE(ip, '') !~ '^(127\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|::1|66\.249\.|192\.178\.|66\.102\.|64\.233\.|72\.14\.|74\.125\.|209\.85\.|216\.239\.|108\.177\.|173\.194\.|142\.250\.|172\.217\.|3\.|18\.|20\.|34\.|35\.|40\.|52\.|54\.|44\.(19[2-9]|2[0-5][0-9])\.|43\.(12[89]|1[3-8][0-9]|19[01])\.|82\.156\.|62\.234\.|192\.144\.|49\.51\.|49\.232\.|49\.233\.|101\.3[2-5]\.|101\.4[23]\.|119\.2[89]\.|124\.156\.|129\.226\.|150\.109\.|162\.62\.|170\.106\.|1\.1[2-5]\.|81\.6[89]\.|81\.7[01]\.|106\.5[2-5]\.|111\.2(29|3[01])\.|118\.(25|89|126)\.|121\.[45]\.|122\.51\.|129\.(204|211)\.|134\.175\.|139\.(155|186|199)\.|140\.143\.|150\.158\.|152\.136\.|159\.75\.|175\.2[47]\.|182\.254\.|193\.112\.|203\.195\.|212\.64\.|42\.19[2-4]\.|47\.(7[4-9]|8[0-9]|9[0-9]|2[3-5][0-9])\.|8\.2(09|1[0-9]|2[0-2])\.|119\.13\.|159\.138\.|190\.92\.)' AND (lang IS NULL OR lang = '' OR lang ILIKE '%pt%') AND LENGTH(COALESCE(user_agent, '')) >= 20 AND COALESCE(user_agent, '') !~* 'bot[^a-z]|bot$|spider|crawl|headless|lighthouse|pagespeed|facebookexternalhit|meta-external|whatsapp|python|curl|wget|okhttp|axios|node-fetch|go-http|java/|scrapy|mediapartners|google-|googleother|feedfetcher') pv
            WHERE pv.viewed_at::date >= :since AND pv.viewed_at::date <= :date_end
            GROUP BY pv.viewed_at::date
            ORDER BY day ASC
        """), {"since": since, "date_end": date_end})
        daily_raw = {r["day"]: {"views": int(r["views"]), "uniq": int(r["unique_ips"])}
                     for r in daily_res.mappings().all()}

        from datetime import timedelta as _td
        daily = []
        for i in range((date_end - since).days + 1):
            d = since + _td(days=i)
            entry = daily_raw.get(d, {"views": 0, "uniq": 0})
            daily.append({"date": d.isoformat(), "label": d.strftime("%-d/%m"), **entry})

        # 5. Итоговые цифры
        total_res = await conn.execute(text("""
            SELECT COUNT(*) AS total, COUNT(DISTINCT ip) AS uniq_visitors,
                   COUNT(DISTINCT slug) AS uniq_products
            FROM (SELECT * FROM product_views WHERE COALESCE(ip, '') !~ '^(127\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|::1|66\.249\.|192\.178\.|66\.102\.|64\.233\.|72\.14\.|74\.125\.|209\.85\.|216\.239\.|108\.177\.|173\.194\.|142\.250\.|172\.217\.|3\.|18\.|20\.|34\.|35\.|40\.|52\.|54\.|44\.(19[2-9]|2[0-5][0-9])\.|43\.(12[89]|1[3-8][0-9]|19[01])\.|82\.156\.|62\.234\.|192\.144\.|49\.51\.|49\.232\.|49\.233\.|101\.3[2-5]\.|101\.4[23]\.|119\.2[89]\.|124\.156\.|129\.226\.|150\.109\.|162\.62\.|170\.106\.|1\.1[2-5]\.|81\.6[89]\.|81\.7[01]\.|106\.5[2-5]\.|111\.2(29|3[01])\.|118\.(25|89|126)\.|121\.[45]\.|122\.51\.|129\.(204|211)\.|134\.175\.|139\.(155|186|199)\.|140\.143\.|150\.158\.|152\.136\.|159\.75\.|175\.2[47]\.|182\.254\.|193\.112\.|203\.195\.|212\.64\.|42\.19[2-4]\.|47\.(7[4-9]|8[0-9]|9[0-9]|2[3-5][0-9])\.|8\.2(09|1[0-9]|2[0-2])\.|119\.13\.|159\.138\.|190\.92\.)' AND (lang IS NULL OR lang = '' OR lang ILIKE '%pt%') AND LENGTH(COALESCE(user_agent, '')) >= 20 AND COALESCE(user_agent, '') !~* 'bot[^a-z]|bot$|spider|crawl|headless|lighthouse|pagespeed|facebookexternalhit|meta-external|whatsapp|python|curl|wget|okhttp|axios|node-fetch|go-http|java/|scrapy|mediapartners|google-|googleother|feedfetcher') pvx
            WHERE viewed_at::date >= :since AND viewed_at::date <= :date_end
        """), {"since": since, "date_end": date_end})
        totals = dict(total_res.mappings().first() or {})

    return templates.TemplateResponse("product_views.html", {
        "request":       request,
        "days":          days,
        "period":        period or "",
        "since":         since.isoformat(),
        "date_end":      date_end.isoformat(),
        "date_from_input": date_from,
        "date_to_input":   date_to,
        "top_viewed":    top_viewed,
        "no_conversion": no_conversion,
        "by_dow":        by_dow,
        "daily":         daily,
        "totals":        totals,
    })

# ── Acessos de um produto (para conferir se são pessoas ou robôs) ──────────────
_BOT_RE_PY = r"bot[^a-z]|bot$|spider|crawl|headless|lighthouse|pagespeed|facebookexternalhit|meta-external|whatsapp|python|curl|wget|okhttp|axios|node-fetch|go-http|java/|scrapy|mediapartners|google-|googleother|feedfetcher"
_DC_RE_PY = r"^(127\.|10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|::1|66\.249\.|192\.178\.|66\.102\.|64\.233\.|72\.14\.|74\.125\.|209\.85\.|216\.239\.|108\.177\.|173\.194\.|142\.250\.|172\.217\.|3\.|18\.|20\.|34\.|35\.|40\.|52\.|54\.|44\.(19[2-9]|2[0-5][0-9])\.|43\.(12[89]|1[3-8][0-9]|19[01])\.|82\.156\.|62\.234\.|192\.144\.|49\.51\.|49\.232\.|49\.233\.|101\.3[2-5]\.|101\.4[23]\.|119\.2[89]\.|124\.156\.|129\.226\.|150\.109\.|162\.62\.|170\.106\.|1\.1[2-5]\.|81\.6[89]\.|81\.7[01]\.|106\.5[2-5]\.|111\.2(29|3[01])\.|118\.(25|89|126)\.|121\.[45]\.|122\.51\.|129\.(204|211)\.|134\.175\.|139\.(155|186|199)\.|140\.143\.|150\.158\.|152\.136\.|159\.75\.|175\.2[47]\.|182\.254\.|193\.112\.|203\.195\.|212\.64\.|42\.19[2-4]\.|47\.(7[4-9]|8[0-9]|9[0-9]|2[3-5][0-9])\.|8\.2(09|1[0-9]|2[0-2])\.|119\.13\.|159\.138\.|190\.92\.)"
_GOOGLE_NETS = ("66.249.", "192.178.", "66.102.", "64.233.", "72.14.", "74.125.", "209.85.", "216.239.", "108.177.", "173.194.",
                "142.250.", "172.217.", "34.", "35.")


def _device(ua: str) -> str:
    u = (ua or "").lower()
    if not u:
        return "sem navegador"
    so = ("iPhone" if "iphone" in u else "Android" if "android" in u else "Windows" if "windows" in u
          else "Mac" if "macintosh" in u else "Linux" if "linux" in u else "?")
    nav = ("Edge" if "edg/" in u else "Samsung" if "samsungbrowser" in u else "Chrome" if "chrome" in u
           else "Safari" if "safari" in u else "Firefox" if "firefox" in u else "")
    return f"{so} {nav}".strip()


@router.get("/reports/product-views/raw")
async def product_views_raw(product_id: int, since: str, date_end: str, _=Depends(basic_auth)):
    import re as _re
    from fastapi.responses import JSONResponse
    try:
        d1, d2 = date.fromisoformat(since), date.fromisoformat(date_end)
    except ValueError:
        return JSONResponse({"error": "datas inválidas"}, status_code=400)
    async with engine.connect() as conn:
        rows = (await conn.execute(text("""
            SELECT viewed_at AT TIME ZONE 'America/Sao_Paulo' AS t, ip, user_agent, lang
            FROM product_views
            WHERE product_id = :pid AND viewed_at::date >= :d1 AND viewed_at::date <= :d2
            ORDER BY viewed_at DESC
            LIMIT 300
        """), {"pid": product_id, "d1": d1, "d2": d2})).mappings().all()
    bot = _re.compile(_BOT_RE_PY, _re.I)
    out = []
    for r in rows:
        ua, ip = r["user_agent"] or "", r["ip"] or ""
        lang = r["lang"]
        motivo = ("sem navegador (programa)" if len(ua.strip()) < 20 else
                  "seu PC (teste local)" if ip.startswith(("127.", "10.", "192.168.")) or ip == "::1" else
                  "robô (nome do navegador)" if bot.search(ua) else
                  "IP do Google" if ip.startswith(_GOOGLE_NETS) else
                  "IP de nuvem (Tencent/Alibaba…)" if _re.match(_DC_RE_PY, ip) else
                  f"navegador não está em português ({lang[:15]})" if lang and "pt" not in lang.lower() else "")
        out.append({"t": r["t"].strftime("%d/%m %H:%M:%S"), "ip": ip, "device": _device(ua),
                    "ua": ua[:200], "lang": lang or "", "suspeito": motivo})
    # muitos acessos no mesmo minuto = provavelmente robô
    por_min: dict = {}
    for o in out:
        por_min[o["t"][:11]] = por_min.get(o["t"][:11], 0) + 1
    for o in out:
        if not o["suspeito"] and por_min[o["t"][:11]] >= 3:
            o["suspeito"] = f"{por_min[o['t'][:11]]} acessos no mesmo minuto"
    return {"rows": out}


@router.post("/reports/product-views/limpar")
async def product_views_limpar(_=Depends(basic_auth)):
    """Apaga de vez os acessos de robôs já gravados (mesmo critério que o relatório usa para esconder)."""
    from fastapi.responses import RedirectResponse
    async with engine.begin() as conn:
        await conn.execute(text("ALTER TABLE product_views ADD COLUMN IF NOT EXISTS lang VARCHAR(60)"))
        n = (await conn.execute(text("""
            DELETE FROM product_views
            WHERE LENGTH(COALESCE(user_agent, '')) < 20
               OR COALESCE(user_agent, '') ~* :bot
               OR COALESCE(ip, '') ~ :dc
               OR (COALESCE(lang, '') <> '' AND lang NOT ILIKE '%pt%')
               OR (ip, (viewed_at AT TIME ZONE 'America/Sao_Paulo')::date) IN (
                    -- robô disfarçado de navegador: mesmo IP com mais de 30 produtos diferentes no dia
                    SELECT ip, (viewed_at AT TIME ZONE 'America/Sao_Paulo')::date FROM product_views
                    GROUP BY 1, 2 HAVING COUNT(DISTINCT product_id) > 30)
        """), {"bot": _BOT_RE_PY, "dc": _DC_RE_PY})).rowcount
    return RedirectResponse(f"/reports/product-views?days=90&limpos={n}", status_code=303)


# ── QUEM QUIS COMPRAR: o caminho de cada pessoa que clicou em comprar / abriu o checkout / fez pedido ──
def _to_brt(t, BRT):
    from datetime import timezone as _tz
    if t is None:
        return None
    if t.tzinfo is None:                 # coluna sem fuso (catalog_clicks grava em UTC)
        t = t.replace(tzinfo=_tz.utc)
    return t.astimezone(BRT)


@router.get("/reports/interesse", response_class=HTMLResponse)
async def interesse_report(request: Request, period: str = Query("today"), _=Depends(basic_auth)):
    from datetime import timezone as _tz
    from zoneinfo import ZoneInfo
    BRT = ZoneInfo("America/Sao_Paulo")
    hoje = datetime.now(BRT).date()
    periodos = {
        "today": (hoje, hoje, "Hoje"),
        "yesterday": (hoje - timedelta(days=1), hoje - timedelta(days=1), "Ontem"),
        "7": (hoje - timedelta(days=6), hoje, "7 dias"),
        "30": (hoje - timedelta(days=29), hoje, "30 dias"),
    }
    if period not in periodos:
        period = "today"
    d1, d2, _label = periodos[period]
    t0 = datetime.combine(d1, datetime.min.time(), BRT)
    t1 = datetime.combine(d2 + timedelta(days=1), datetime.min.time(), BRT)
    t0u = t0.astimezone(_tz.utc).replace(tzinfo=None)
    t1u = t1.astimezone(_tz.utc).replace(tzinfo=None)
    win = {"t0": t0, "t1": t1}

    # colunas novas (o catálogo cria; aqui só garante, para a página não quebrar antes do 1º evento)
    for sql in ("ALTER TABLE product_events ADD COLUMN IF NOT EXISTS detail VARCHAR(20)",
                "ALTER TABLE product_events ADD COLUMN IF NOT EXISTS src VARCHAR(80)",
                "ALTER TABLE site_orders ADD COLUMN IF NOT EXISTS ip VARCHAR(64)",
                "ALTER TABLE site_orders ADD COLUMN IF NOT EXISTS src VARCHAR(80)",
                "ALTER TABLE frete_log ADD COLUMN IF NOT EXISTS veio_de VARCHAR(80)"):
        try:
            async with engine.begin() as conn:
                await conn.execute(text(sql))
        except Exception:
            pass

    async def q(sql, params):
        try:
            async with engine.connect() as conn:
                return (await conn.execute(text(sql), params)).mappings().all()
        except Exception:
            return []

    ips = [r["ip"] for r in await q("""
        SELECT ip, MAX(t) AS t FROM (
            SELECT ip, created_at AS t FROM product_events
             WHERE event IN ('cart', 'checkout', 'reserva') AND created_at >= :t0 AND created_at < :t1
            UNION ALL
            SELECT ip, created_at AS t FROM site_orders
             WHERE created_at >= :t0 AND created_at < :t1
            UNION ALL
            SELECT ip, created_at AS t FROM frete_log          -- quem só calculou o frete também entra
             WHERE created_at >= :t0 AND created_at < :t1
        ) x WHERE ip IS NOT NULL AND ip <> '' GROUP BY ip ORDER BY MAX(t) DESC LIMIT 100
    """, win)]
    import re as _re_i
    _dc = _re_i.compile(_DC_RE_PY)
    ips = [ip for ip in ips if not _dc.match(ip)]      # robôs do Google/nuvem que "abriram o checkout"

    pessoas = []
    if ips:
        p = dict(win, ips=ips)
        eventos = await q("""
            SELECT e.ip, e.created_at AS t, e.event, e.detail, e.src, p.name
            FROM product_events e LEFT JOIN products p ON p.id = e.product_id
            WHERE e.ip = ANY(:ips) AND e.created_at >= :t0 AND e.created_at < :t1""", p)
        views = await q("""
            SELECT pv.ip, pv.viewed_at AS t, pv.product_id, p.name, pv.user_agent
            FROM product_views pv LEFT JOIN products p ON p.id = pv.product_id
            WHERE pv.ip = ANY(:ips) AND pv.viewed_at >= :t0 AND pv.viewed_at < :t1
            ORDER BY pv.viewed_at LIMIT 3000""", p)
        fretes = await q("""
            SELECT ip, created_at AS t, cep, bairro, cidade, menor_frete, resultado, produto, precos, origem,
                   distance_km, veio_de
            FROM frete_log WHERE ip = ANY(:ips) AND created_at >= :t0 AND created_at < :t1""", p)
        whats = await q("""
            SELECT ip, clicked_at AS t, product_name FROM catalog_clicks
            WHERE ip = ANY(:ips) AND clicked_at >= :t0u AND clicked_at < :t1u""",
                        {"ips": ips, "t0u": t0u, "t1u": t1u})
        pedidos = await q("""
            SELECT id, ip, created_at AS t, status, total, pay_method, delivery_type, src
            FROM site_orders WHERE ip = ANY(:ips) AND created_at >= :t0 AND created_at < :t1""", p)
        acoes = await q("""
            SELECT ip, created_at AS t, ev, msg FROM checkout_eventos
            WHERE ip = ANY(:ips) AND created_at >= :t0 AND created_at < :t1
              AND ev IN ('clique', 'erro', 'whatsapp', 'ml')""", p)    # o frete já vem do frete_log

        por_ip = {ip: {"ip": ip, "linhas": [], "src": "", "device": "", "pago": False, "pedido": False,
                       "checkout": False, "carrinho": False, "whats": False, "frete": False} for ip in ips}

        ultimo_produto: dict = {}
        for r in views:
            pe = por_ip.get(r["ip"])
            if not pe:
                continue
            if not pe["device"] and r["user_agent"]:
                pe["device"] = _device(r["user_agent"])
            if ultimo_produto.get(r["ip"]) == r["product_id"]:      # recarregou a mesma página: não repete
                continue
            ultimo_produto[r["ip"]] = r["product_id"]
            pe["linhas"].append((_to_brt(r["t"], BRT), "👁", f"viu {r['name'] or 'produto #' + str(r['product_id'])}"))
        for r in eventos:
            pe = por_ip.get(r["ip"])
            if not pe:
                continue
            if r["src"] and not pe["src"]:
                pe["src"] = r["src"]
            nome = r["name"] or "?"
            if r["event"] == "cart":
                pe["carrinho"] = True
                botao = {"comprar": "⚡ Comprar agora", "carrinho": "🛒 Adicionar ao carrinho"}.get(r["detail"] or "", "comprar/carrinho")
                pe["linhas"].append((_to_brt(r["t"], BRT), "🛒", f"clicou em {botao}: {nome}"))
            elif r["event"] == "checkout":
                pe["checkout"] = True
                pe["linhas"].append((_to_brt(r["t"], BRT), "👀", f"abriu o checkout com {nome}"))
            elif r["event"] == "reserva":
                pe["reserva"] = True
                pe["linhas"].append((_to_brt(r["t"], BRT), "🏪", f"reservou para retirar na loja: {nome}"))
            elif r["event"] == "phone":
                pe["linhas"].append((_to_brt(r["t"], BRT), "📞", f"clicou em ligar ({nome})"))
        nomes_frete = {"LALAGO": "Motoboy", "LALAPRO": "Moto com baú", "HATCHBACK": "Carro", "UBER": "Uber"}
        onde = {"produto": "na página do produto", "checkout": "no checkout", "home": "na página inicial"}
        for r in fretes:
            pe = por_ip.get(r["ip"])
            if not pe:
                continue
            pe["frete"] = True
            if r.get("veio_de") and not pe["src"]:
                pe["src"] = r["veio_de"]
            lugar = ", ".join(x for x in (r["bairro"], r["cidade"]) if x) or r["cep"] or "?"
            cep = r["cep"] or ""
            cep_fmt = f"CEP {cep[:5]}-{cep[5:]}" if len(cep) == 8 else ""
            km = f" · {str(r['distance_km']).replace('.', ',')} km" if r.get("distance_km") else ""
            origem = onde.get(r.get("origem") or "", "")
            if r["resultado"] == "ok" and r["menor_frete"] is not None:
                precos = r.get("precos") or {}
                if isinstance(precos, str):
                    try:
                        import json as _js
                        precos = _js.loads(precos)
                    except Exception:
                        precos = {}
                def _brl(v):
                    return f"R$ {float(v or 0):.2f}".replace(".", ",")
                opcoes = " · ".join(
                    f"{nomes_frete.get(k) or ((str(k).split('|', 1)[1] or 'Correios/transportadora') if '|' in str(k) else 'Correios/transportadora' if str(k).startswith('ME-') else k)} {_brl(v)}"
                    for k, v in sorted(precos.items(), key=lambda kv: float(kv[1] or 0)))
                menor = f"{float(r['menor_frete']):.2f}".replace(".", ",")
                txt = f"calculou o frete {origem} para {lugar} ({cep_fmt}{km}): {opcoes or 'a partir de R$ ' + menor}"
            elif r["resultado"] == "combinar":
                txt = f"calculou o frete {origem} para {lugar} ({cep_fmt}): fora da área (a combinar)"
            elif r["resultado"] == "cep_errado":
                txt = f"digitou um CEP que não existe ({cep_fmt}) — o site avisou \"CEP não encontrado\""
            else:
                txt = f"tentou calcular o frete {origem} para {lugar or cep_fmt} ({cep_fmt}): ❌ erro — não viu preço"
            if r["produto"]:
                txt += f" · {r['produto']}"
            pe["linhas"].append((_to_brt(r["t"], BRT), "🚚", txt))
        for r in whats:
            pe = por_ip.get(r["ip"])
            if not pe:
                continue
            pe["whats"] = True
            pe["linhas"].append((_to_brt(r["t"], BRT), "💬", f"foi para o WhatsApp ({r['product_name']})"))
        for r in acoes:   # dentro do checkout: tocou em Pagar, erro mostrado, WhatsApp (desde 12/11/2026)
            pe = por_ip.get(r["ip"])
            if not pe:
                continue
            if r["ev"] == "clique":
                pe["clicou_pagar"] = True
                pe["linhas"].append((_to_brt(r["t"], BRT), "👆", f"tocou em Pagar ({r['msg'] or ''})"))
            elif r["ev"] == "erro":
                pe["erro_pagar"] = True
                pe["linhas"].append((_to_brt(r["t"], BRT), "⚠️", f"o site mostrou: {r['msg'] or 'erro'}"))
            elif r["ev"] == "whatsapp":
                pe["whats"] = True
                pe["linhas"].append((_to_brt(r["t"], BRT), "💬", "no checkout, foi para o WhatsApp"))
            elif r["ev"] == "ml":
                pe["ml"] = True
                pe["linhas"].append((_to_brt(r["t"], BRT), "🟡", f"foi para o Mercado Livre ({r['msg'] or 'kit'})"))
        for r in pedidos:
            pe = por_ip.get(r["ip"])
            if not pe:
                continue
            pe["pedido"] = True
            pago = r["status"] == "paid"
            pe["pago"] = pe["pago"] or pago
            if r["src"] and not pe["src"]:
                pe["src"] = r["src"]
            forma = "cartão" if r["pay_method"] == "card" else "Pix"
            valor = f"{float(r['total'] or 0):.2f}".replace(".", ",")
            txt = (f"pedido #{int(r['id']) + 1000} ({forma}) R$ {valor} — "
                   f"{'PAGO ✅' if pago else 'não pagou (' + (r['status'] or '?') + ')'}")
            pe["linhas"].append((_to_brt(r["t"], BRT), "💰" if pago else "📝", txt))
            pe.setdefault("pedido_ids", []).append(r["id"])

        for ip in ips:
            pe = por_ip[ip]
            pe["linhas"].sort(key=lambda x: x[0] or t0)
            pe["linhas"] = [{"t": x[0].strftime("%d/%m %H:%M") if x[0] else "", "icon": x[1], "txt": x[2]}
                            for x in pe["linhas"]]
            if pe["pago"]:
                pe["resultado"], pe["cor"] = "💰 Comprou e pagou", "ok"
            elif pe.get("reserva"):
                pe["resultado"], pe["cor"] = "🏪 Reservou para retirar na loja", "ok"
            elif pe["pedido"]:
                pe["resultado"], pe["cor"] = "📝 Fez o pedido, mas não pagou", "warn"
            elif pe["checkout"] and pe.get("erro_pagar"):
                pe["resultado"], pe["cor"] = "⚠️ Tocou em Pagar, viu erro e desistiu", "bad"
            elif pe["checkout"] and pe.get("clicou_pagar"):
                pe["resultado"], pe["cor"] = "👆 Tocou em Pagar e desistiu", "warn"
            elif pe["checkout"]:
                pe["resultado"], pe["cor"] = "👀 Abriu o checkout e desistiu", "warn"
            elif pe["frete"] and not pe["carrinho"]:
                pe["resultado"], pe["cor"] = "🚚 Só calculou o frete", "info"
            else:
                pe["resultado"], pe["cor"] = "🛒 Clicou em comprar e saiu antes do checkout", "bad"
            if pe["whats"] and not pe["pago"]:
                pe["resultado"] += " · 💬 foi para o WhatsApp"
            if pe.get("ml") and not pe["pago"]:
                pe["resultado"] += " · 🟡 foi para o Mercado Livre"
            pessoas.append(pe)

    resumo = {
        "pessoas": len(pessoas),
        "pagaram": sum(1 for x in pessoas if x["pago"]),
        "reservas": sum(1 for x in pessoas if x.get("reserva") and not x["pago"]),
        "pedido": sum(1 for x in pessoas if x["pedido"] and not x["pago"]),
        "checkout": sum(1 for x in pessoas if x["checkout"] and not x["pedido"]),
        "carrinho": sum(1 for x in pessoas if x["carrinho"] and not x["checkout"] and not x["pedido"]),
        "frete": sum(1 for x in pessoas if x["frete"] and not x["carrinho"] and not x["checkout"] and not x["pedido"]),
    }
    return templates.TemplateResponse("interesse.html", {
        "request": request, "pessoas": pessoas, "resumo": resumo, "period": period,
        "periodos": [(k, v[2]) for k, v in periodos.items()],
    })


# ── BUSCAS NO SITE: o que as pessoas procuram — e o que procuram e NÃO acham ──
@router.get("/reports/buscas", response_class=HTMLResponse)
async def buscas_report(request: Request, dias: int = Query(30), _=Depends(basic_auth)):
    dias = dias if dias in (7, 30, 90) else 30
    rows = []
    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(text("""
                SELECT LOWER(TRIM(query)) AS q, COUNT(*) AS vezes, COUNT(DISTINCT ip) AS pessoas,
                       MAX(n_results) AS max_n, MAX(created_at) AS ultima
                FROM site_searches
                WHERE created_at >= NOW() - make_interval(days => :d) AND LENGTH(TRIM(query)) >= 2
                GROUP BY LOWER(TRIM(query))
                ORDER BY COUNT(DISTINCT ip) DESC, COUNT(*) DESC
                LIMIT 400"""), {"d": dias})).mappings().all()
    except Exception:
        rows = []   # tabela ainda não existe (nenhuma busca desde a atualização)
    from zoneinfo import ZoneInfo
    BRT = ZoneInfo("America/Sao_Paulo")
    def fmt(r):
        t = r["ultima"]
        return {"q": r["q"], "vezes": r["vezes"], "pessoas": r["pessoas"], "max_n": r["max_n"],
                "ultima": t.astimezone(BRT).strftime("%d/%m %H:%M") if t else ""}
    nada = [fmt(r) for r in rows if r["max_n"] == 0]
    achou = [fmt(r) for r in rows if r["max_n"] and r["max_n"] > 0][:60]
    return templates.TemplateResponse("buscas.html", {
        "request": request, "dias": dias, "nada": nada, "achou": achou,
        "total": sum(r["vezes"] for r in rows),
    })


# ── CHECKOUTS ABANDONADOS: deixou o WhatsApp no checkout e não fez o pedido ──
@router.get("/reports/abandonados", response_class=HTMLResponse)
async def abandonados_report(request: Request, dias: int = Query(7), _=Depends(basic_auth)):
    import json as _json
    from urllib.parse import quote
    from zoneinfo import ZoneInfo
    BRT = ZoneInfo("America/Sao_Paulo")
    dias = dias if dias in (1, 7, 30) else 7
    rows = []
    try:
        async with engine.connect() as conn:
            rows = (await conn.execute(text("""
                SELECT id, created_at, updated_at, phone, name, items, subtotal, src, contatado_at, ip
                FROM checkout_leads
                WHERE order_id IS NULL AND created_at >= NOW() - make_interval(days => :d)
                  AND updated_at < NOW() - INTERVAL '20 minutes'          -- dá tempo de terminar o pedido
                ORDER BY created_at DESC LIMIT 200"""), {"d": dias})).mappings().all()
    except Exception:
        rows = []   # tabela ainda não existe
    # o que cada pessoa fez no checkout (gravado pelo site desde 12/11/2026)
    eventos, nao_pagos = [], 0
    try:
        async with engine.connect() as conn:
            eventos = (await conn.execute(text("""
                SELECT created_at, ip, phone, ev, msg FROM checkout_eventos
                WHERE created_at >= NOW() - make_interval(days => :d) - INTERVAL '3 hours'
                ORDER BY created_at"""), {"d": dias})).mappings().all()
    except Exception:
        eventos = []
    try:
        async with engine.connect() as conn:
            nao_pagos = (await conn.execute(text("""
                SELECT COUNT(*) FROM site_orders
                WHERE status <> 'paid' AND created_at >= NOW() - make_interval(days => :d)
                  AND created_at < NOW() - INTERVAL '30 minutes'"""), {"d": dias})).scalar() or 0
    except Exception:
        nao_pagos = 0
    from datetime import timedelta as _td
    ICONE = {"frete": "🚚", "frete_erro": "❌", "clique": "👆", "erro": "⚠️", "whatsapp": "💬", "ml": "🟡"}
    NOME = {"frete": "frete", "frete_erro": "erro no frete", "clique": "tocou em Pagar", "erro": "erro mostrado", "whatsapp": "foi pro WhatsApp", "ml": "foi pro Mercado Livre"}
    resumo = {"total": 0, "com_dados": 0, "clicou": 0, "erro": 0, "viu_frete": 0, "whatsapp": 0}
    erros_cont: dict = {}
    leads = []
    for r in rows:
        itens = r["items"] if isinstance(r["items"], list) else _json.loads(r["items"] or "[]")
        nomes = ", ".join(f"{i.get('name')}" + (f" × {i.get('qty')}" if (i.get('qty') or 1) != 1 else "") for i in itens)
        primeiro = (r["name"] or "").split(" ")[0].strip().title()
        msg = (f"Olá{(', ' + primeiro) if primeiro else ''}! Aqui é da MTF Refrigeração 😊 "
               f"Vi que você estava finalizando o pedido de {nomes} no nosso site. "
               f"Ficou alguma dúvida — sobre compatibilidade, frete ou pagamento? Posso ajudar por aqui.")
        p = r["phone"] or ""
        ini, fim = r["created_at"] - _td(hours=2), r["updated_at"] + _td(hours=3)
        evs = [e for e in eventos if ini <= e["created_at"] <= fim
               and ((p and e["phone"] == p) or (r["ip"] and e["ip"] == r["ip"]))]
        tl = [{"hora": e["created_at"].astimezone(BRT).strftime("%H:%M"), "ic": ICONE.get(e["ev"], "•"),
               "ev": NOME.get(e["ev"], e["ev"]), "msg": e["msg"] or "", "tipo": e["ev"]} for e in evs]
        tipos = {e["ev"] for e in evs}
        resumo["total"] += 1
        if evs or (eventos and r["created_at"] >= eventos[0]["created_at"]):   # lead de antes da gravação: sem dados
            resumo["com_dados"] += 1
            resumo["clicou"] += "clique" in tipos
            resumo["erro"] += "erro" in tipos
            resumo["viu_frete"] += "frete" in tipos
            resumo["whatsapp"] += "whatsapp" in tipos
            for e in evs:
                if e["ev"] == "erro" and e["msg"]:
                    erros_cont[e["msg"]] = erros_cont.get(e["msg"], 0) + 1
        if "erro" in tipos:
            conclusao = "Tocou em Pagar e o site mostrou erro — provavelmente travou no formulário"
        elif "clique" in tipos:
            conclusao = "Tocou em Pagar"
        elif "whatsapp" in tipos:
            conclusao = "Não tocou em Pagar, foi pro WhatsApp"
        elif "frete" in tipos:
            conclusao = "Viu o frete e saiu sem tocar em Pagar"
        elif evs:
            conclusao = "Saiu sem tocar em Pagar"
        else:
            conclusao = ""
        leads.append({
            "eventos": tl, "conclusao": conclusao,
            "id": r["id"], "nome": r["name"] or "Sem nome",
            "tel": f"({p[:2]}) {p[2:7]}-{p[7:]}" if len(p) == 11 else p,
            "quando": r["created_at"].astimezone(BRT).strftime("%d/%m %H:%M"),
            "itens": nomes, "subtotal": f"{float(r['subtotal'] or 0):.2f}".replace(".", ","),
            "src": r["src"] or "", "wa": f"https://wa.me/55{p}?text={quote(msg)}",
            "contatado": r["contatado_at"].astimezone(BRT).strftime("%d/%m %H:%M") if r["contatado_at"] else "",
        })
    erros_top = sorted(erros_cont.items(), key=lambda x: -x[1])[:5]
    return templates.TemplateResponse("abandonados.html", {"request": request, "leads": leads, "dias": dias,
                                                           "resumo": resumo, "erros_top": erros_top, "nao_pagos": nao_pagos})


@router.post("/reports/abandonados/{lead_id}/contatado")
async def abandonados_contatado(lead_id: int, _=Depends(basic_auth)):
    from fastapi.responses import RedirectResponse
    try:
        async with engine.begin() as conn:
            await conn.execute(text("UPDATE checkout_leads SET contatado_at = COALESCE(contatado_at, NOW()) WHERE id = :id"),
                               {"id": lead_id})
    except Exception:
        pass
    return RedirectResponse(url="/reports/abandonados", status_code=303)
