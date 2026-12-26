"""Headless Chromium regression for the protected console and its live route."""

import httpx
from playwright.sync_api import expect, sync_playwright

from scripts.sandbox import sandbox
from scripts.simulate import auth
from tests.helpers import World
from tomato.db import transaction
from tomato.security import actor


def check_idle_return(page):
    # Advance the browser clock past demo expiry and hold the new snapshot.
    page.evaluate("() => { const now = Date.now; Date.now = () => now() + 91000; }")
    held = []
    page.route("**/lab/state", lambda route: held.append(route), times=1)
    with page.expect_request("**/lab/state"):
        page.click('[data-tab="dispatch"]')
    expect(page.locator("#dispatch")).to_be_hidden()
    expect(page.locator("#connection")).to_have_text("Connecting")
    expect(page.locator("#new")).to_be_disabled()
    held.pop().continue_()
    expect(page.locator("#connection")).to_have_text("Live demo")
    expect(page.locator("#dispatch")).to_be_visible()


def check():
    with (
        sandbox() as base,
        httpx.Client(base_url=base + "/api", trust_env=False) as api,
        sync_playwright() as pw,
    ):
        world = World(api, 1)
        rider = world.riders[0]
        first = world.ready()
        world.accept(rider, world.wait(rider)[0]).raise_for_status()
        second = (
            api.post(
                "/orders",
                headers={**auth(world.customer), "Idempotency-Key": "batch"},
                json={
                    "restaurant_id": world.shop["id"],
                    "dropoff": {"lat": 12.01, "lng": 77},
                    "total": 300,
                },
            )
            .raise_for_status()
            .json()["id"]
        )
        world.pay(world.payment(second)).raise_for_status()
        for status in ("ACCEPTED", "READY"):
            world.change(second, status).raise_for_status()
        world.accept(rider, world.wait(rider)[0]).raise_for_status()
        with transaction() as db:
            admin = actor(db, "admin", 12, 77)
        route = (
            api.get("/riders/" + rider["id"] + "/route", headers=auth(rider))
            .raise_for_status()
            .json()["stops"]
        )
        board = api.get("/admin/board", headers=auth(admin)).raise_for_status().json()
        assert route == board["routes"][rider["id"]]
        assert route[-1]["order_id"] == first and route[-2]["order_id"] == second
        assert board["orders"][0]["additional_seconds"] > 0
        browser = pw.chromium.launch()
        try:
            for width in [1440, 390, 320]:
                page = browser.new_page(viewport={"width": width, "height": 850})
                errors = []
                page.on(
                    "pageerror", lambda error, errors=errors: errors.append(str(error))
                )
                page.goto(base + "/ops/")
                expect(page.locator('link[rel="icon"]')).to_have_attribute(
                    "href", "/studio/mark.svg"
                )
                page.fill("#token", world.customer["token"])
                page.click("#login button")
                expect(page.locator("#authError")).to_contain_text("admin")
                page.fill("#token", admin["token"])
                page.click("#login button")
                page.click(f'[data-oid="{first}"]')
                expect(page.locator("#itinerary li")).to_have_count(4)
                for li, stop in zip(page.locator("#itinerary li").all(), route):
                    expect(li).to_contain_text(stop["order_id"][:6].upper())
                expect(page.locator("#focus")).to_contain_text("Batch adds")
                page.click("#plus")
                page.click("#reset")
                page.click('[data-filter="trip"]')
                expect(page.locator("#list")).to_contain_text("No orders")
                page.click('[data-page="fleet"]')
                page.fill("#search", rider["id"])
                page.click("[data-rid]")
                expect(page.locator("#itinerary li")).to_have_count(4)
                page.click('[data-page="activity"]')
                expect(page.locator("#eventRows")).to_contain_text("Rider assigned")
                assert not errors, errors
                page.click("#logout")
                expect(page.locator("#login")).to_be_visible()
                # A static benchmark page must not boot the demo or keep it running.
                requests = []
                page.on("request", lambda r, seen=requests: seen.append(r.url))
                page.goto(base + "/#benchmarks")
                expect(page.locator("#race")).to_be_visible()
                page.wait_for_timeout(1700)
                assert not any(url.endswith("/lab/state") for url in requests)
                page.click("#race")
                expect(page.locator("#mode")).to_have_value("race", timeout=30000)
                page.click("#close")
                page.click('[data-tab="dispatch"]')
                expect(page.locator("#riderCard button")).to_be_visible(timeout=30000)
                assert page.evaluate("document.body.scrollWidth") <= width
                expect(page.locator("#riderCard .eta")).to_be_visible()
                assert page.locator("#new").bounding_box()["height"] < 50
                assert page.locator("#riderCard").evaluate(
                    "el => el.scrollWidth <= el.clientWidth"
                )
                page.click("#new")
                if width == 320:
                    page.click("#submitOrder")
                    expect(page.locator("#stream")).to_contain_text("Kitchen preparing")
                    page.click("#close")
                    page.click("#new")
                page.evaluate("""() => {
                    const Feed = window.EventSource;
                    window.EventSource = class extends Feed {
                        constructor(url) {
                            super(url);
                            window.completeOrder = () => this.onmessage({
                                data: JSON.stringify({status: "DELIVERED", eta_seconds: 0})
                            });
                        }
                    };
                }""")
                page.select_option("#mode", "race")
                page.click("#submitOrder")
                expect(page.locator("#proof .ok")).to_contain_text("200", timeout=30000)
                expect(page.locator("#proof .reject")).to_contain_text("409")
                expect(page.locator("#proof")).to_contain_text("One rider")
                page.click(".asks button:first-child")
                expect(page.locator("#answer")).to_contain_text(
                    "get_tracking", timeout=15000
                )
                # Simulate an SSE finish ahead of a stale in-flight fleet poll.
                page.evaluate("window.completeOrder()")
                expect(page.locator("#stream")).to_have_text("Delivery confirmed")
                expect(page.locator("#summary .status")).to_have_text("Delivered")
                expect(page.locator("#summary .hit")).to_have_count(4)
                expect(page.locator("#eta")).to_be_empty()
                expect(page.locator("#answer")).to_be_empty()
                page.wait_for_event(
                    "response", predicate=lambda r: r.url.endswith("/lab/state")
                )
                expect(page.locator("#summary .status")).to_have_text("Delivered")
                expect(page.locator("#locate")).to_be_hidden()
                page.click("#close")
                page.click('[data-tab="activity"]')
                expect(page.locator("#allEvents")).to_contain_text("Rider assigned")
                page.click('[data-tab="benchmarks"]')
                expect(page.locator("#race")).to_be_visible()
                check_idle_return(page)
                assert not errors, errors
                page.close()
                print("Dashboard passed at width", width)
        finally:
            browser.close()


if __name__ == "__main__":
    check()
