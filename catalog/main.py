from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from router import router as catalog_router
from checkout import router as checkout_router
from kits_public import router as kits_router
from tecnicos import router as tecnicos_router
from reservas import router as reservas_router
from encomendas import router as encomendas_router


app = FastAPI(title="M.T.F Refrigeração — Catálogo")

app.add_middleware(GZipMiddleware, minimum_size=500)


class _HeadComoGet:
    """HEAD = GET sem corpo (FastAPI responde 405 a HEAD em rotas @get). Verificadores de link e alguns robôs
    usam HEAD; assim recebem 200 com os mesmos cabeçalhos da página."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") == "http" and scope.get("method") == "HEAD":
            scope = dict(scope, method="GET")

            async def send_sem_corpo(msg):
                if msg.get("type") == "http.response.body":
                    msg = {"type": "http.response.body", "body": b"", "more_body": False}
                    if getattr(send_sem_corpo, "done", False):
                        return
                    send_sem_corpo.done = True
                await send(msg)
            return await self.app(scope, receive, send_sem_corpo)
        return await self.app(scope, receive, send)


app.add_middleware(_HeadComoGet)
app.include_router(checkout_router)
app.include_router(kits_router)
app.include_router(tecnicos_router)
app.include_router(reservas_router)
app.include_router(encomendas_router)

app.include_router(catalog_router)

from fastapi.staticfiles import StaticFiles

app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/healthz", include_in_schema=False)
async def healthz():
    """Railway (Settings → Deploy → Healthcheck Path = /healthz): só manda tráfego para a versão nova
    quando ela já responde — sem segundos de erro 502 a cada deploy."""
    return {"ok": True}

from fastapi import Request
from fastapi.responses import RedirectResponse

@app.middleware("http")
async def force_domain(request: Request, call_next):
    host = request.headers.get("host", "").split(":")[0].lower()

    if host == "mtf-catalog.up.railway.app" or host == "mtfrefrigeracao.com.br":
        # sempre https direto (atrás do proxy da Railway request.url vem como http -> 2 redirecionamentos)
        q = request.url.query
        new_url = "https://www.mtfrefrigeracao.com.br" + request.url.path + (("?" + q) if q else "")
        return RedirectResponse(new_url, status_code=301)

    response = await call_next(request)

    # Cache for static files (30 days)
    if request.url.path.startswith("/static/"):
        response.headers["Cache-Control"] = "public, max-age=2592000, immutable"

    # Block Kaspersky and other injected third-party scripts
    response.headers["Content-Security-Policy"] = (
        "script-src 'self' 'unsafe-inline' https://www.googletagmanager.com "
        "https://connect.facebook.net https://www.google-analytics.com "
        "https://www.gstatic.com https://cdn.jsdelivr.net "
        "https://googleads.g.doubleclick.net https://www.googleadservices.com "
        "https://www.clarity.ms https://scripts.clarity.ms; "
        "object-src 'none';"
    )

    return response

# from gsc_cron import router as gsc_router, start_gsc_scheduler
# app.include_router(gsc_router)
#
# @app.on_event("startup")
# async def startup():
#     import asyncio
#     from gsc_cron import _scheduler
#     asyncio.create_task(_scheduler())

# ── AVISO DE ERROS NO TELEGRAM ─────────────────────────────────────────────────
# Fica por fora de tudo (último middleware = o mais externo), então pega:
#   • erro 500 / exceção no código  → 🚨 com o tipo do erro e a linha
#   • 404 em página de produto/categoria/blog (link quebrado; avisa também se foi o Googlebot)
#   • página que demorou mais de 4 s (como o travamento do ALTER TABLE em 21/11)
# Não repete o mesmo aviso: 500 = 1 a cada 30 min por erro; 404/lento = 1 por endereço a cada 12 h.
import time as _time
import traceback as _tb
from html import escape as _esc
from fastapi.responses import PlainTextResponse as _Plain

_erro_avisado: dict = {}


def _pode_avisar(chave: str, segundos: int) -> bool:
    agora = _time.time()
    if agora - _erro_avisado.get(chave, 0) < segundos:
        return False
    if len(_erro_avisado) > 2000:
        _erro_avisado.clear()
    _erro_avisado[chave] = agora
    return True


def _quem(request: Request) -> str:
    from router import _is_bot
    ua = request.headers.get("user-agent", "")
    if "googlebot" in ua.lower() or "google-inspectiontool" in ua.lower() or "storebot-google" in ua.lower():
        return "🤖 Googlebot"
    return "🤖 robô" if _is_bot(ua) else ("📱 pessoa (celular)" if any(m in ua.lower() for m in ("mobile", "android", "iphone")) else "🖥 pessoa (computador)")


async def _avisa(msg: str):
    try:
        from router import _send_tg
        await _send_tg(msg)
    except Exception:
        pass


@app.middleware("http")
async def avisa_erros(request: Request, call_next):
    path = request.url.path
    if path.startswith("/static/") or path in ("/healthz", "/favicon.ico"):
        return await call_next(request)
    t0 = _time.time()
    try:
        response = await call_next(request)
    except Exception as e:
        quadro = _tb.extract_tb(e.__traceback__)
        onde = next((f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno} ({f.name})" for f in reversed(quadro)
                     if "site-packages" not in f.filename), "?")
        if _pode_avisar(f"500|{type(e).__name__}|{onde}", 1800):
            await _avisa(f"🚨 <b>Erro no site (500)</b>\nPágina: <code>{_esc(path[:150])}</code>\n"
                         f"Erro: <code>{_esc(type(e).__name__)}: {_esc(str(e)[:300])}</code>\n"
                         f"Onde: <code>{_esc(onde)}</code>\nQuem: {_quem(request)}")
        return _Plain("Erro interno — tente de novo em instantes.", status_code=500)
    dur = _time.time() - t0
    st = response.status_code
    if st >= 500 and _pode_avisar(f"5xx|{st}|{path}", 1800):
        await _avisa(f"🚨 <b>Erro no site ({st})</b>\nPágina: <code>{_esc(path[:150])}</code>\nQuem: {_quem(request)}")
    elif st == 404 and path.startswith(("/product/", "/category/", "/blog/", "/kit/")) and _pode_avisar(f"404|{path}", 43200):
        ref = request.headers.get("referer", "")
        await _avisa(f"⚠️ <b>Página não encontrada (404)</b>\n<code>{_esc(path[:150])}</code>\n"
                     f"Veio de: {_esc(ref[:100]) or 'sem referência'}\nQuem: {_quem(request)}")
    elif dur > 4 and request.method in ("GET", "HEAD") and not path.startswith(("/api/", "/img-proxy")) and _pode_avisar(f"lento|{path}", 43200):
        await _avisa(f"🐢 <b>Página lenta</b>: {dur:.1f} s\n<code>{_esc(path[:150])}</code>\nQuem: {_quem(request)}")
    return response
