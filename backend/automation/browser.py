from __future__ import annotations

import asyncio
from typing import Any, Optional
from urllib.parse import quote_plus

from .security import (
    AutomationSecurityError,
    is_sensitive_browser_action,
    validate_browser_url,
    wrap_untrusted_content,
)


class BrowserAutomationError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class BrowserAutomationService:
    """
    Real Playwright (`playwright.async_api`) browser automation controller.
    Enforces URL/SSRF safety checks, untrusted DOM isolation, sensitive form/payment/CAPTCHA
    refusal guards, and clean Emergency Stop teardown.
    Supports an optional injectable `driver` for offline integration testing when Chromium is absent.
    """

    def __init__(self, *, driver: Optional[Any] = None) -> None:
        self._driver = driver
        self._playwright: Any = None
        self._browser: Any = None
        self._context: Any = None
        self._pages: list[Any] = []
        self._active_page: Any = None
        self._lock = asyncio.Lock()

    async def _ensure_browser(self) -> Any:
        if self._driver is not None:
            return self._driver
        if self._active_page is not None and not self._active_page.is_closed():
            return self._active_page

        try:
            from playwright.async_api import async_playwright
        except Exception as exc:
            raise BrowserAutomationError(
                "playwright_unavailable",
                f"Playwright is not available in this Python environment ({exc}).",
            ) from exc

        try:
            if self._playwright is None:
                self._playwright = await async_playwright().start()
            if self._browser is None:
                self._browser = await self._playwright.chromium.launch(headless=False)
            if self._context is None:
                self._context = await self._browser.new_context()
            page = await self._context.new_page()
            self._pages.append(page)
            self._active_page = page
            return page
        except Exception as exc:
            await self.close()
            raise BrowserAutomationError(
                "browser_launch_failed",
                f"Unable to start Chromium browser via Playwright ({exc}). Ensure Chromium is installed (`playwright install chromium`).",
            ) from exc

    async def navigate(
        self,
        *,
        url: str,
        allow_local: bool = False,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        try:
            safe_url = validate_browser_url(url, allow_local=allow_local, resolve_dns=True)
        except AutomationSecurityError as exc:
            raise BrowserAutomationError(exc.code, exc.message) from exc

        async with self._lock:
            target = await self._ensure_browser()
            if self._driver is not None:
                return await target.navigate(safe_url, timeout_ms=timeout_ms)

            try:
                resp = await target.goto(safe_url, wait_until="domcontentloaded", timeout=timeout_ms)
                status = resp.status if resp is not None else None
                title = await target.title()
                final_url = target.url
                if status is not None and status >= 400:
                    return {
                        "ok": False,
                        "url": final_url,
                        "title": title,
                        "http_status": status,
                        "warning": f"Page responded with HTTP {status}.",
                    }
                return {
                    "ok": True,
                    "url": final_url,
                    "title": title,
                    "http_status": status or 200,
                }
            except Exception as exc:
                raise BrowserAutomationError(
                    "navigation_failed",
                    f"Failed to navigate to '{safe_url}': {exc}",
                ) from exc

    async def new_tab(
        self,
        *,
        url: Optional[str] = None,
        allow_local: bool = False,
        timeout_ms: int = 18000,
    ) -> dict[str, Any]:
        async with self._lock:
            if self._driver is not None:
                return await self._driver.new_tab(url=url)

            await self._ensure_browser()
            try:
                if self._context is None:
                    raise BrowserAutomationError("browser_context_missing", "Browser context is not initialized.")
                page = await self._context.new_page()
                self._pages.append(page)
                self._active_page = page
                if url:
                    safe_url = validate_browser_url(url, allow_local=allow_local, resolve_dns=True)
                    await page.goto(safe_url, wait_until="domcontentloaded", timeout=timeout_ms)
                return {
                    "ok": True,
                    "url": self._active_page.url,
                    "title": await self._active_page.title(),
                    "tab_count": len(self._pages),
                }
            except Exception as exc:
                if isinstance(exc, BrowserAutomationError):
                    raise exc
                raise BrowserAutomationError("new_tab_failed", f"Failed to open new browser tab: {exc}") from exc

    async def read_page(self, *, max_chars: int = 5000) -> dict[str, Any]:
        async with self._lock:
            target = await self._ensure_browser()
            if self._driver is not None:
                return await target.read_page(max_chars=max_chars)

            try:
                url = target.url
                title = await target.title()
                text = await target.evaluate("() => document.body ? document.body.innerText : ''")
                clean_text = wrap_untrusted_content("webpage_content", text, max_chars=max_chars)
                return {
                    "ok": True,
                    "url": url,
                    "title": title,
                    "text": clean_text,
                }
            except Exception as exc:
                raise BrowserAutomationError("read_page_failed", f"Failed to read webpage content: {exc}") from exc

    async def click_element(
        self,
        *,
        selector: str,
        confirmed_sensitive: bool = False,
        timeout_ms: int = 8000,
    ) -> dict[str, Any]:
        if not selector or not selector.strip():
            raise BrowserAutomationError("invalid_selector", "CSS selector cannot be empty.")

        async with self._lock:
            target = await self._ensure_browser()
            if self._driver is not None:
                return await target.click_element(selector=selector, confirmed_sensitive=confirmed_sensitive)

            url = target.url
            if is_sensitive_browser_action(url, selector) and not confirmed_sensitive:
                raise BrowserAutomationError(
                    "sensitive_form_requires_confirmation",
                    "Clicking this element interacts with a sensitive form, login, or payment action and requires user confirmation.",
                )

            try:
                await target.click(selector, timeout=timeout_ms)
                return {"ok": True, "clicked": selector, "url": target.url}
            except Exception as exc:
                raise BrowserAutomationError("click_failed", f"Failed to click selector '{selector}': {exc}") from exc

    async def fill_field(
        self,
        *,
        selector: str,
        value: str,
        confirmed_sensitive: bool = False,
        timeout_ms: int = 8000,
    ) -> dict[str, Any]:
        if not selector or not selector.strip():
            raise BrowserAutomationError("invalid_selector", "CSS selector cannot be empty.")

        async with self._lock:
            target = await self._ensure_browser()
            if self._driver is not None:
                return await target.fill_field(selector=selector, value=value, confirmed_sensitive=confirmed_sensitive)

            url = target.url
            if is_sensitive_browser_action(url, selector) and not confirmed_sensitive:
                raise BrowserAutomationError(
                    "sensitive_form_requires_confirmation",
                    "Filling this field interacts with a password, payment, or authentication form and requires user confirmation.",
                )

            try:
                await target.fill(selector, value or "", timeout=timeout_ms)
                return {"ok": True, "filled": selector, "url": target.url}
            except Exception as exc:
                raise BrowserAutomationError("fill_failed", f"Failed to fill selector '{selector}': {exc}") from exc

    async def search_site(
        self,
        *,
        query: str,
        site: str = "duckduckgo",
        allow_local: bool = False,
    ) -> dict[str, Any]:
        clean_q = (query or "").strip()
        if not clean_q:
            raise BrowserAutomationError("invalid_query", "Search query cannot be empty.")

        search_urls = {
            "duckduckgo": f"https://duckduckgo.com/?q={quote_plus(clean_q)}",
            "google": f"https://www.google.com/search?q={quote_plus(clean_q)}",
            "github": f"https://github.com/search?q={quote_plus(clean_q)}",
            "stackoverflow": f"https://stackoverflow.com/search?q={quote_plus(clean_q)}",
        }
        target_url = search_urls.get(site.lower(), search_urls["duckduckgo"])
        return await self.navigate(url=target_url, allow_local=allow_local)

    async def emergency_stop(self) -> None:
        try:
            await self.close()
        except Exception:
            pass

    async def close(self) -> None:
        async with self._lock:
            try:
                if self._context is not None:
                    await self._context.close()
                if self._browser is not None:
                    await self._browser.close()
                if self._playwright is not None:
                    await self._playwright.stop()
            finally:
                self._pages.clear()
                self._active_page = None
                self._context = None
                self._browser = None
                self._playwright = None
