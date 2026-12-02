# =====================================================================
#  Progresio — API-ШЛЮЗ (порт 8000)
# =====================================================================
#  Единая точка входа для браузера:
#    • раздаёт фронтенд (папка frontend/);
#    • проксирует /api/<service>/... на нужный микросервис.
#  Так браузер всегда общается только с портом 8000, а микросервисы
#  остаются «за шлюзом» — это классический паттерн API Gateway.

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import Response, JSONResponse
from fastapi.staticfiles import StaticFiles

import config

app = FastAPI(title="Progresio · API Gateway")


@app.api_route("/api/{service}/{path:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "OPTIONS"], include_in_schema=False)
async def proxy(service: str, path: str, request: Request):
    port = config.SERVICE_PORTS.get(service)
    if not port:
        return JSONResponse({"detail": f"Неизвестный сервис: {service}"}, status_code=404)

    target = f"http://127.0.0.1:{port}/{path}"
    headers = {k: v for k, v in request.headers.items() if k.lower() not in ("host", "content-length")}
    body = await request.body()

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5)) as client:
            resp = await client.request(
                request.method,
                target,
                headers=headers,
                content=body,
                params=dict(request.query_params),
            )
    except httpx.ConnectError:
        return JSONResponse({"detail": f"Сервис {service} недоступен"}, status_code=502)
    except httpx.TimeoutException:
        return JSONResponse({"detail": f"Сервис {service} не ответил вовремя"}, status_code=504)
    except httpx.HTTPError:
        return JSONResponse({"detail": f"Ошибка связи с сервисом {service}"}, status_code=502)

    return Response(
        content=resp.content,
        status_code=resp.status_code,
        media_type=resp.headers.get("content-type", "application/json"),
    )


# Фронтенд монтируется ПОСЛЕ api-маршрутов, чтобы /api/* не перехватывался.
app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")
