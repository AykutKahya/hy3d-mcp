"""Capture real API traffic from hy3d.tencent.ai using the saved browser session."""
import asyncio
import json
from pathlib import Path

async def capture():
    from playwright.async_api import async_playwright

    captured = []

    async with async_playwright() as p:
        user_data_dir = Path(__file__).parent / ".browser_data"
        browser = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={"width": 1280, "height": 800},
            args=["--disable-blink-features=AutomationControlled"],
        )

        page = browser.pages[0] if browser.pages else await browser.new_page()

        # Intercept all API requests
        async def on_response(response):
            url = response.url
            if "/api/" in url:
                try:
                    body = await response.text()
                    captured.append({
                        "url": url,
                        "status": response.status,
                        "method": response.request.method,
                        "request_headers": dict(response.request.headers),
                        "body": body[:2000],
                    })
                    print(f"  [{response.status}] {response.request.method} {url.split('tencent.ai')[1][:80]}")
                except:
                    pass

        page.on("response", on_response)

        print("Navigating to studio...")
        await page.goto("https://hy3d.tencent.ai/studio", wait_until="networkidle", timeout=30000)
        print(f"\nCaptured {len(captured)} API calls. Waiting 5s for more...")
        await asyncio.sleep(5)

        # Also save all current cookies
        cookies = await browser.cookies()
        with open(Path(__file__).parent / "cookies_full.json", "w") as f:
            json.dump(cookies, f, indent=2)
        print(f"Saved {len(cookies)} full cookies")

        await browser.close()

    # Save captured traffic
    with open(Path(__file__).parent / "captured_traffic.json", "w") as f:
        json.dump(captured, f, indent=2, ensure_ascii=False)
    print(f"\nTotal captured: {len(captured)} API calls")
    print("Saved to captured_traffic.json")

asyncio.run(capture())
