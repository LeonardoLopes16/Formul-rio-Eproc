from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    context = browser.new_context(
        accept_downloads=True
    )
    page = context.new_page()

    page.goto("https://eproc.tjsc.jus.br")

    print("⚠️ Faça o login manualmente e conclua o 2FA")
    page.wait_for_url("**/dashboard**", timeout=0)

    print("✅ Login detectado, iniciando automação")
