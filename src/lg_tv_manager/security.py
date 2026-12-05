from ipaddress import ip_address, ip_network

from fastapi import Request
from fastapi.responses import JSONResponse

from lg_tv_manager.config import Settings


def security_error(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=403, content={"error": {"code": code, "message": message}})


def check_request(request: Request, settings: Settings) -> JSONResponse | None:
    client = request.client.host if request.client else ""
    test_client = settings.app_env != "production" and client == "testclient"
    if not test_client:
        try:
            address = ip_address(client)
        except ValueError:
            return security_error("forbidden_client", "Недопустимый адрес клиента")
        networks = [ip_network(value) for value in settings.allowed_client_cidrs]
        if not any(address in network for network in networks):
            return security_error("forbidden_client", "Клиент вне разрешённой сети")
    hosts = request.headers.getlist("host")
    host = hosts[0] if len(hosts) == 1 else ""
    if host not in settings.allowed_hosts and not (test_client and host == "testserver"):
        return security_error("forbidden_host", "Недопустимый Host")
    if request.method == "POST":
        if request.headers.get("X-LG-TV-Action") != "1":
            return security_error("forbidden_origin", "Требуется заголовок действия")
        origins = request.headers.getlist("origin")
        if len(origins) > 1:
            return security_error("forbidden_origin", "Недопустимый Origin")
        origin = origins[0] if origins else None
        if origin is None and settings.app_env == "production":
            return security_error("forbidden_origin", "Требуется Origin")
        if origin is not None and (
            origin not in settings.allowed_origins or origin != f"{request.url.scheme}://{host}"
        ):
            return security_error("forbidden_origin", "Недопустимый Origin")
        if request.headers.get("sec-fetch-site") == "cross-site":
            return security_error("forbidden_origin", "Сторонний запрос")
    return None
