"""Run the editor's DOM-to-PPTX engine without a signed-in browser."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import aiohttp

from .project_cover_renderer import PREVIEW_URL, PublicResolver, RenderResources

_STATIC = Path(__file__).resolve().parents[2] / "web/static"
_EDITOR = _STATIC / "js/pages/project/slides_editor"
_RENDER_SLOTS = asyncio.Semaphore(1)
_SLIDE_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; sandbox allow-scripts allow-same-origin; "
        "script-src 'unsafe-inline' 'unsafe-eval' https:; "
        "style-src 'unsafe-inline' https: http: data:; "
        "img-src https: http: data: blob:; font-src https: http: data:; "
        "connect-src 'none'; frame-src 'none'; form-action 'none'; "
        "frame-ancestors 'self'; base-uri https: http:"
    ),
    "Referrer-Policy": "no-referrer",
    "X-DNS-Prefetch-Control": "off",
}


async def render_client_pptx(
    slides: list[str], notes: list[str], user_id: int, base_url: str, output: Path
) -> None:
    from playwright.async_api import async_playwright

    # Do not reuse the PDF browser, which permits local files and disables web
    # security. Chromium only sees synthetic or intercepted, credential-free URLs.
    async with _RENDER_SLOTS, asyncio.timeout(600), async_playwright() as playwright:
        browser = await playwright.chromium.launch(
            headless=True,
            args=[
                "--proxy-server=http://landppt-render-proxy.invalid:9",
                "--proxy-bypass-list=<-loopback>",
                "--host-resolver-rules=MAP * ~NOTFOUND",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            ],
        )
        try:
            await _render(browser, slides, notes, user_id, base_url, output)
        finally:
            await browser.close()


async def _render(browser, slides, notes, user_id, base_url, output):
    context = await browser.new_context(
        viewport={"width": 1280, "height": 720},
        service_workers="block",
        accept_downloads=True,
    )
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=PublicResolver()),
        timeout=aiohttp.ClientTimeout(total=5),
        cookie_jar=aiohttp.DummyCookieJar(),
        trust_env=False,
    ) as session:
        page = await context.new_page()
        page.set_default_timeout(15000)
        slides_served = 0
        root_served = False
        resources = RenderResources(user_id, base_url, session)

        async def fulfill(route):
            nonlocal root_served, slides_served, resources
            request = route.request
            if request.method != "GET":
                await route.abort()
                return
            if request.is_navigation_request():
                if not root_served and request.url == PREVIEW_URL and request.frame == page.main_frame:
                    root_served = True
                    await route.fulfill(
                        body="<!doctype html><html><body></body></html>",
                        content_type="text/html; charset=utf-8",
                        headers={"Referrer-Policy": "no-referrer", "X-DNS-Prefetch-Control": "off"},
                    )
                    return
                if (
                    slides_served < len(slides)
                    and request.url == f"{PREVIEW_URL}slide/{slides_served}"
                    and request.frame.parent_frame == page.main_frame
                    and request.frame.name == "pptx-slide"
                ):
                    html = slides[slides_served]
                    slides_served += 1
                    resources = RenderResources(user_id, base_url, session)
                    await route.fulfill(
                        body=html, content_type="text/html; charset=utf-8", headers=_SLIDE_HEADERS
                    )
                    return
                await route.abort()
                return
            kind = request.resource_type
            if kind in {"fetch", "xhr"}:
                # Only the exporter loads assets with fetch; slide CSP disallows it.
                kind = "asset" if request.frame == page.main_frame else ""
            try:
                result = await resources.read(request.url, kind)
            except (aiohttp.ClientError, OSError, TimeoutError, ValueError):
                result = None
            if result:
                await route.fulfill(
                    body=result[0], content_type=result[1],
                    headers={"Access-Control-Allow-Origin": "*"},
                )
            else:
                await route.abort()

        await context.route("**/*", fulfill)
        await page.goto(PREVIEW_URL)
        await page.add_script_tag(path=_STATIC / "js/dom-to-pptx.bundle.js")
        await page.add_script_tag(path=_EDITOR / "projectSlidesEditor.exportBase.js")
        await page.add_script_tag(path=_EDITOR / "projectSlidesEditor.exportIcons.js")
        await page.add_script_tag(path=Path(__file__).with_suffix(".js"))
        icon_rules = json.loads((_STATIC / "config/icon-export-rules.json").read_text(encoding="utf-8"))
        # The exporter creates the only download; slide response CSP disallows downloads.
        async with page.expect_download(timeout=600_000) as pending:
            await page.evaluate(
                "([count, notes, rules]) => exportSavedSlidesToPptx(count, notes, rules)",
                [len(slides), notes, icon_rules],
            )
        download = await pending.value
        await download.save_as(output)
    await context.close()
