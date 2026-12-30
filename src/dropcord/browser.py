import asyncio
import os
from urllib.parse import urlsplit

from .discovery import Page, inspect_html
from .errors import DropError, Exit
from .network import Http, media_type, read_small
from .resources import require_component
from .urls import origin


async def render(http: Http, url: str, previous: Page) -> Page:
    executable = require_component("chromium", "chrome-headless-shell.exe")
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError as error:
        raise DropError(Exit.DEPENDENCY, "The bundled Playwright driver is missing.") from error

    count = 0
    issued_bytes = 0
    allowed_origin = origin(url)
    terminal_error = None
    landed = url
    environment: dict[str, str | float | bool] = {
        **os.environ,
        "PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD": "1",
    }
    for key in (
        "DEBUG",
        "PWDEBUG",
        "NODE_OPTIONS",
        "NODE_PATH",
        "PLAYWRIGHT_NODEJS_PATH",
        "PLAYWRIGHT_BROWSERS_PATH",
    ):
        environment.pop(key, None)
    try:
        # Playwright's driver process reads these before Chromium receives its
        # own environment. Dropcord runs one browser job per process.
        for key in ("NODE_OPTIONS", "NODE_PATH", "PLAYWRIGHT_NODEJS_PATH", "PWDEBUG", "DEBUG"):
            os.environ.pop(key, None)
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(
                executable_path=executable,
                chromium_sandbox=True,
                headless=True,
                env=environment,
                args=[
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                    "--disable-quic",
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--no-pings",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                ],
                timeout=10_000,
            )
            try:
                context = await browser.new_context(
                    accept_downloads=False, service_workers="block", offline=True
                )
                try:

                    async def fulfill(route):
                        nonlocal count, issued_bytes, terminal_error, landed
                        request = route.request
                        if (
                            count >= 24
                            or request.method != "GET"
                            or request.resource_type not in {"document", "script", "xhr", "fetch"}
                            or urlsplit(request.url).scheme not in {"http", "https"}
                            or origin(request.url) != allowed_origin
                        ):
                            await route.abort()
                            return
                        count += 1
                        try:
                            async with http.open(request.url, session=False, tries=1) as response:
                                mime = media_type(response)
                                if origin(
                                    str(response.url)
                                ) != allowed_origin or not mime.startswith(
                                    (
                                        "text/",
                                        "application/json",
                                        "application/javascript",
                                        "application/ecmascript",
                                    )
                                ):
                                    await route.abort()
                                    return
                                body = await read_small(
                                    response,
                                    max(0, min(1024 * 1024, 4 * 1024 * 1024 - issued_bytes)),
                                )
                                issued_bytes += len(body)
                                if request.is_navigation_request():
                                    landed = str(response.url)
                                await route.fulfill(
                                    status=response.status_code, body=body, content_type=mime
                                )
                        except DropError as error:
                            if error.stops_discovery:
                                terminal_error = error
                            await route.abort()

                    async def close_socket(socket):
                        await socket.close()

                    await context.route("**/*", fulfill)
                    await context.route_web_socket("**/*", close_socket)
                    page = await context.new_page()
                    async with asyncio.timeout(9):
                        try:
                            await page.goto(url, wait_until="domcontentloaded", timeout=7000)
                        except Error:
                            if terminal_error:
                                raise terminal_error
                            raise
                        await asyncio.sleep(0.8)
                        # Limit DOM serialization before it crosses the driver pipe.
                        html = await page.evaluate(
                            "() => document.documentElement.outerHTML.slice(0, 2000000)"
                        )
                    if terminal_error:
                        raise terminal_error
                    result = inspect_html(
                        landed, html, video_only=previous.video and not previous.collection
                    )
                    if result.restricted:
                        raise DropError(
                            Exit.RESTRICTED, "The rendered page indicates downloads are disabled."
                        )
                    return result
                finally:
                    await context.close()
            finally:
                await browser.close()
    except (Error, TimeoutError) as error:
        raise DropError(
            Exit.NO_MEDIA, "The dynamic page could not be inspected within the browser budget."
        ) from error
