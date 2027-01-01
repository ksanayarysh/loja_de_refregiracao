from sqlalchemy import text
from database import init_db
from routers import products, sales
from fastapi.responses import HTMLResponse
from fastapi import FastAPI, Depends, Request
from dependencies import engine, basic_auth, templates
from routers.stock import router as stock_router
from routers.importar_pedido import router as importar_pedido_router
from routers.onde_comprar import router as onde_comprar_router
from routers.reports import router as reports_router
from routers.reports_cron import router as cron_router
from routers.clients import router as clients_router
from routers.parceiros import router as parceiros_router
from routers.product_sales_history import router as product_sales_history_router
from routers.purchases_history import router as purchases_history_router
from routers.kit_discount import router as kit_discount_router
from routers.site_orders import router as site_orders_router
from routers.pwa import router as pwa_router
from routers.kits import router as kits_router
from routers.tecnicos import router as tecnicos_router
from routers.reservas import router as reservas_router
from routers.cartazes import router as cartazes_router
from routers.faltas import router as faltas_router
from routers.historico_rapido import router as historico_rapido_router
from routers.bulk_category import router as bulk_category_router, separar_capacitores_uma_vez
from routers.devolucao import router as devolucao_router, garantir_coluna_devolucao
from routers.renomear_capacitores import renomear_capacitores_uma_vez
from routers.renomear_sensores import renomear_sensores_uma_vez
from routers.modelos_capacitores import modelos_capacitores_uma_vez
from routers.descr_capacitores import descr_capacitores_uma_vez
from routers.kits_novos import kits_novos_uma_vez, kit_lavadora_uma_vez
from routers.lavadora_seo import lavadora_seo_uma_vez, armador_seo_uma_vez
from routers.nao_repor_fixos import nao_repor_fixos_uma_vez
from routers.reposicao import router as reposicao_router
from routers.indicadores import router as indicadores_router
try:   # se o arquivo não subir, a admin continua no ar (só sem o Lalamove do balcão)
    from routers.lalamove_balcao import router as lalamove_balcao_router
except ImportError:
    lalamove_balcao_router = None

app = FastAPI()


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """Railway (Settings → Deploy → Healthcheck Path = /healthz): só manda tráfego para a versão nova
    quando ela já responde — sem segundos de erro 502 a cada deploy."""
    return {"ok": True}

app.include_router(site_orders_router)
app.include_router(tecnicos_router)
app.include_router(reposicao_router)
app.include_router(indicadores_router)
app.include_router(reservas_router)
app.include_router(pwa_router)

@app.on_event("startup")
async def _startup():
    await init_db()
    await separar_capacitores_uma_vez()
    await garantir_coluna_devolucao()
    await renomear_capacitores_uma_vez()
    await renomear_sensores_uma_vez()
    await modelos_capacitores_uma_vez()
    await descr_capacitores_uma_vez()
    await kits_novos_uma_vez()
    await lavadora_seo_uma_vez()
    await kit_lavadora_uma_vez()
    await armador_seo_uma_vez()
    await nao_repor_fixos_uma_vez()

app.include_router(clients_router)
app.include_router(parceiros_router)
app.include_router(products.router)
app.include_router(sales.router)
app.include_router(reports_router)
app.include_router(importar_pedido_router)
app.include_router(onde_comprar_router)
app.include_router(stock_router)
app.include_router(cron_router)
app.include_router(product_sales_history_router)
app.include_router(purchases_history_router)
app.include_router(kit_discount_router)
app.include_router(kits_router)
app.include_router(cartazes_router)
app.include_router(faltas_router)
app.include_router(historico_rapido_router)
app.include_router(bulk_category_router)
app.include_router(devolucao_router)
if lalamove_balcao_router:
    app.include_router(lalamove_balcao_router)

@app.get("/", response_class=HTMLResponse)
async def index(request: Request, _=Depends(basic_auth)):
    import os
    return templates.TemplateResponse("index.html", {
        "request": request,
        "wa_number": os.environ.get("WA_OWNER_NUMBER", ""),
    })


@app.get("/api/products")
async def api_products(search: str = "", unit: str = "", _=Depends(basic_auth)):
    async with engine.connect() as conn:
        where = ["active = TRUE"]
        params = {}
        if search:
            where.append("name ILIKE :search")
            params["search"] = f"%{search}%"
        if unit:
            where.append("unit = :unit")
            params["unit"] = unit
        res = await conn.execute(
            text(f"SELECT id, name, sale_price, unit FROM products WHERE {' AND '.join(where)} ORDER BY name"),
            params,
        )
        return [dict(r) for r in res.mappings().all()]

@app.get("/calc", response_class=HTMLResponse)
async def calc_page(request: Request, _=Depends(basic_auth)):
    return templates.TemplateResponse("calc.html", {"request": request})

@app.post("/api/categories")
async def create_category(data: dict, _=Depends(basic_auth)):
    async with engine.begin() as conn:
        res = await conn.execute(
            text("INSERT INTO categories (name) VALUES (:name) ON CONFLICT (name) DO UPDATE SET name=EXCLUDED.name RETURNING id, name"),
            {"name": data["name"].strip()}
        )
        row = res.mappings().first()
        return dict(row)


from fastapi.staticfiles import StaticFiles
app.mount("/static", StaticFiles(directory="/app/static"), name="static")

from fastapi.middleware.httpsredirect import HTTPSRedirectMiddleware

@app.middleware("http")
async def add_cache_headers(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=2592000, immutable"
    return response


@app.get("/debug/static")
async def debug_static():
    import os
    path = "/app/static"
    try:
        files = os.listdir(path)
        return {"path": path, "count": len(files), "files": files[:10]}
    except Exception as e:
        return {"error": str(e)}

@app.get("/debug/static/images")
async def debug_static():
    import os
    path = "/app/static/images"
    try:
        files = os.listdir(path)
        return {"path": path, "count": len(files), "files": files[:10]}
    except Exception as e:
        return {"error": str(e)}