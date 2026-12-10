"""Open studio, capture ALL API traffic including generation."""
import asyncio, json
from pathlib import Path

async def main():
    from playwright.async_api import async_playwright

    captured = []

    async with async_playwright() as p:
        user_data_dir = Path(__file__).parent / ".browser_data"
        browser = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )

        page = browser.pages[0] if browser.pages else await browser.new_page()

        async def on_request(request):
            url = request.url
            if "/api/" in url:
                body = request.post_data
                captured.append({
                    "type": "request",
                    "method": request.method,
                    "url": url,
                    "headers": dict(request.headers),
                    "body": body[:2000] if body else None,
                })
                short_url = url.split("tencent.ai")[1][:100] if "tencent.ai" in url else url[:100]
                print(f"  >> {request.method} {short_url}", flush=True)
                if body:
                    print(f"     body: {body[:300]}", flush=True)

        async def on_response(response):
            url = response.url
            if "/api/" in url:
                try:
                    text = await response.text()
                    captured.append({
                        "type": "response",
                        "url": url,
                        "status": response.status,
                        "body": text[:3000],
                    })
                    short_url = url.split("tencent.ai")[1][:100] if "tencent.ai" in url else url[:100]
                    print(f"  << [{response.status}] {short_url}", flush=True)
                except:
                    pass

        page.on("request", on_request)
        page.on("response", on_response)

        print("Opening studio page...", flush=True)
        await page.goto("https://hy3d.tencent.ai/studio", wait_until="domcontentloaded", timeout=60000)
        print(f"\nPage loaded. Captured {len(captured)} calls.", flush=True)
        print("\n>>> Generation yap, bitince tarayiciyi KAPAT <<<\n", flush=True)

        # Wait until browser is closed by user
        try:
            await page.wait_for_event("close", timeout=600000)
        except:
            pass
        
        try:
            await browser.close()
        except:
            pass

    out = Path(__file__).parent / "generation_traffic.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(captured, f, indent=2, ensure_ascii=False)
    print(f"\nDone! Saved {len(captured)} entries to {out}", flush=True)

asyncio.run(main())
