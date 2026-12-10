"""
Playwright-based login helper for hy3d.tencent.ai.

Opens a browser window so you can log in manually.
Saves cookies to cookies.json for the API client and MCP server.

Usage:
    python login.py
"""

import asyncio
import json
from pathlib import Path

COOKIE_FILE = Path(__file__).parent / "cookies.json"
SITE_URL = "https://hy3d.tencent.ai/studio"


async def login():
    from playwright.async_api import async_playwright

    print("🌐 Tarayıcı açılıyor... Lütfen hy3d.tencent.ai'ye giriş yapın.")
    print("   Giriş yaptıktan sonra studio sayfasını görünce bu pencereyi kapatın.\n")

    async with async_playwright() as p:
        # Use a persistent context so Chrome-like features work
        user_data_dir = Path(__file__).parent / ".browser_data"
        user_data_dir.mkdir(exist_ok=True)

        browser = await p.chromium.launch_persistent_context(
            user_data_dir=str(user_data_dir),
            headless=False,
            viewport={"width": 1280, "height": 800},
            args=["--disable-blink-features=AutomationControlled"],
        )

        page = browser.pages[0] if browser.pages else await browser.new_page()
        await page.goto(SITE_URL, wait_until="domcontentloaded")

        print("⏳ Giriş bekleniyor...")
        print("   (Giriş yapıp studio sayfasına ulaştığınızda otomatik algılanacak)\n")

        # Wait until we're on the studio page (not login)
        while True:
            url = page.url
            if "/studio" in url and "/login" not in url:
                # Also check if we can get user info
                try:
                    resp = await page.request.get(f"{SITE_URL.split('/studio')[0]}/api/3d/getuserinfo")
                    if resp.status == 200:
                        break
                except Exception:
                    pass

            await asyncio.sleep(2)

        # Save cookies
        cookies = await browser.cookies()

        # Save ALL cookies for hy3d.tencent.ai — TencentEdgeOne WAF cookies are required
        site_cookies = [
            c for c in cookies
            if "tencent" in c.get("domain", "")
            or "hunyuan" in c.get("domain", "")
            or "hy3d" in c.get("domain", "")
            or "qcloud" in c.get("domain", "")
            or "edgeone" in c.get("domain", "")
        ]
        # If that's too narrow, grab everything the browser has for this site
        if len(site_cookies) < 6:
            site_cookies = cookies  # save all — WAF cookies may be on unexpected domains

        with open(COOKIE_FILE, "w", encoding="utf-8") as f:
            json.dump(site_cookies, f, indent=2, ensure_ascii=False)

        print(f"✅ {len(site_cookies)} cookie kaydedildi: {COOKIE_FILE}")

        # Also get user info for verification
        try:
            resp = await page.request.get(f"{SITE_URL.split('/studio')[0]}/api/3d/getuserinfo")
            if resp.status == 200:
                user = await resp.json()
                username = user.get("data", {}).get("nickname", user.get("data", {}).get("name", "?"))
                print(f"👤 Kullanıcı: {username}")
        except Exception:
            pass

        # Get remaining credits
        try:
            resp = await page.request.post(
                f"{SITE_URL.split('/studio')[0]}/api/3d/quotainfo",
                data=json.dumps({}),
                headers={"Content-Type": "application/json"},
            )
            if resp.status == 200:
                quota = await resp.json()
                print(f"🎯 Kalan kredi bilgisi: {json.dumps(quota.get('data', quota), ensure_ascii=False)}")
        except Exception:
            pass

        await browser.close()

    print("\n🎉 Giriş tamamlandı! Artık MCP server veya client kullanabilirsiniz.")
    print("   python client.py credits    — Kredi kontrolü")
    print("   python server.py            — MCP server başlat")


if __name__ == "__main__":
    asyncio.run(login())
