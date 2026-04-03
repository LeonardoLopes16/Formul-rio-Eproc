"""
Script para exportar cookies do Chrome usando Playwright
Execute este script após fazer login e desativar o 2FA no Chrome
"""
from playwright.sync_api import sync_playwright
import json
import os


def exportar_cookies_do_chrome(url: str, output_file: str = "cookies.json"):
    """
    Exporta cookies do Chrome para um arquivo JSON
    
    Args:
        url: URL do site (domínio) para exportar cookies
        output_file: Nome do arquivo para salvar os cookies
    """
    with sync_playwright() as p:
        # Usa o Chrome instalado
        browser = p.chromium.launch(
            headless=False,
            channel="chrome"  # Usa o Chrome instalado
        )
        
        # Cria uma nova página
        page = browser.new_page()
        
        print(f"Navegando para: {url}")
        print("Por favor, faça login e configure tudo necessário no navegador que abriu.")
        print("Depois que estiver pronto, pressione ENTER aqui...")
        
        # Navega para a URL
        page.goto(url)
        
        # Aguarda o usuário fazer login
        input("Pressione ENTER após fazer login e configurar tudo...")
        
        # Obtém todos os cookies
        cookies = page.context.cookies()
        
        # Salva os cookies em um arquivo JSON
        with open(output_file, 'w', encoding='utf-8') as f:
            json.dump(cookies, f, indent=2, ensure_ascii=False)
        
        print(f"\nCookies exportados com sucesso para: {output_file}")
        print(f"Total de cookies: {len(cookies)}")
        
        # Mostra alguns cookies para verificação
        if cookies:
            print("\nAlguns cookies exportados:")
            for cookie in cookies[:5]:  # Mostra os primeiros 5
                print(f"  - {cookie.get('name', 'N/A')}: {cookie.get('domain', 'N/A')}")
        
        browser.close()


if __name__ == "__main__":
    # URL do eproc
    url_eproc = "https://eproc1g.tjsp.jus.br"
    
    # Exporta os cookies
    exportar_cookies_do_chrome(url_eproc, "cookies.json")

