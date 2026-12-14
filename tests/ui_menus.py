"""Helpers for item actions that live in the shared overflow menu (MoreMenu)."""

import re

from playwright.sync_api import Locator, Page

ANY_MORE = re.compile(r" 更多操作$")


def first_more(scope: Page | Locator) -> Locator:
    """The first visible MoreMenu trigger in ``scope``, whatever its item."""
    return scope.get_by_role("button", name=ANY_MORE).filter(visible=True).first


def choose_first(scope: Page | Locator, item: str) -> None:
    """Open the first visible overflow menu in ``scope`` and click ``item``."""
    page = scope if isinstance(scope, Page) else scope.page
    first_more(scope).click()
    menu = page.locator(".ant-dropdown:not(.ant-dropdown-hidden) [role=menu]").last
    menu.get_by_role("menuitem", name=item, exact=True).click()


def more_trigger(scope: Page | Locator, label: str) -> Locator:
    """The overflow trigger rendered by MoreMenu for ``label``."""
    return scope.get_by_role("button", name=f"{label} 更多操作", exact=True)


def open_menu(scope: Page | Locator, label: str) -> Locator:
    """Open the overflow menu for ``label`` and return the visible menu."""
    page = scope if isinstance(scope, Page) else scope.page
    more_trigger(scope, label).click()
    menu = page.locator(".ant-dropdown:not(.ant-dropdown-hidden) [role=menu]").last
    menu.wait_for()
    return menu


def menu_item(scope: Page | Locator, label: str, item: str) -> Locator:
    """Open the overflow menu for ``label`` and return the named item."""
    return open_menu(scope, label).get_by_role("menuitem", name=item, exact=True)


def choose(scope: Page | Locator, label: str, item: str) -> None:
    """Open the overflow menu for ``label`` and click ``item``."""
    menu_item(scope, label, item).click()
